"""Fetch AMD's public processor specification tables into a reviewable CSV.

This tool performs one GET per explicitly supplied AMD catalogue URL. It does
not crawl individual product pages and never opens or modifies the CPU database.
"""
from __future__ import annotations

import argparse
import csv
import json
import re
import sys
from collections import Counter
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import urljoin, urlparse

from bs4 import BeautifulSoup

from cpu_data.domain.identity import normalize_cpu_name
from cpu_data.infrastructure.http import get

DEFAULT_URL = "https://www.amd.com/en/products/specifications/processors.html"
FIELDS = (
    "name", "brand", "processor_type", "family", "cores", "threads",
    "base_clock", "boost_clock", "tdp", "socket", "process",
    "memory_support", "igpu", "category", "source_url",
    "source_record_id",
)
HEADER_ALIASES = {
    "name": {"name", "processor name", "product name"},
    "family": {"former codename", "codename", "code name"},
    "cores": {"of cpu cores", "cpu cores", "number of cpu cores", "cores"},
    "threads": {"of threads", "threads", "number of threads"},
    "base_clock": {"base clock", "base frequency"},
    "boost_clock": {"max boost clock", "maximum boost clock", "max frequency"},
    "tdp": {"default tdp", "tdp"},
    "process": {"processor technology for cpu cores", "process technology"},
    "socket": {"cpu socket", "socket"},
    "memory_support": {"system memory type", "memory type"},
    "igpu": {"graphics model", "integrated graphics"},
    "category": {"form factor", "category"},
    "source_record_id": {"product id boxed", "product id tray", "product id"},
}


def _key(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", value.casefold())


def _header_map(headers: list[str]) -> dict[str, int]:
    normalized = {_key(header): index for index, header in enumerate(headers)}
    result: dict[str, int] = {}
    for field, aliases in HEADER_ALIASES.items():
        for alias in aliases:
            index = normalized.get(_key(alias))
            if index is not None:
                result[field] = index
                break
    required = {"name", "cores", "threads"}
    missing = required - result.keys()
    if missing:
        raise ValueError(
            "AMD specification table is missing required columns: "
            + ", ".join(sorted(missing))
        )
    return result


def parse_amd_catalog_html(html: str, source_url: str) -> list[dict[str, str]]:
    """Parse one AMD processor catalogue page without network access."""
    soup = BeautifulSoup(html, "html.parser")
    selected = None
    selected_headers: list[str] = []
    selected_map: dict[str, int] = {}
    for table in soup.find_all("table"):
        header_row = table.find("thead")
        row = header_row.find("tr") if header_row else None
        if row is None:
            row = next((candidate for candidate in table.find_all("tr")
                        if candidate.find("th")), None)
        if row is None:
            continue
        headers = [cell.get_text(" ", strip=True)
                   for cell in row.find_all(["th", "td"], recursive=False)]
        try:
            mapping = _header_map(headers)
        except ValueError:
            continue
        selected, selected_headers, selected_map = table, headers, mapping
        break
    if selected is None:
        raise ValueError("AMD processor specification table was not found")

    rows = selected.find("tbody")
    source_rows = rows.find_all("tr") if rows else selected.find_all("tr")[1:]
    source_id_indices = [
        index for index, header in enumerate(selected_headers)
        if _key(header) in {
            _key("Product ID Boxed"), _key("Product ID Tray"), _key("Product ID")
        }
    ]
    output: list[dict[str, str]] = []
    for row in source_rows:
        cells = row.find_all(["td", "th"], recursive=False)
        if len(cells) < len(selected_headers):
            continue
        values = [cell.get_text(" ", strip=True) for cell in cells]

        def value(field: str) -> str:
            if field == "source_record_id":
                return next(
                    (values[index].strip() for index in source_id_indices
                     if index < len(values) and values[index].strip()),
                    "",
                )
            index = selected_map.get(field)
            return values[index].strip() if index is not None and index < len(values) else ""

        name = value("name")
        if not name:
            continue
        name_cell = cells[selected_map["name"]]
        link = name_cell.find("a", href=True)
        product_url = urljoin(source_url, link["href"]) if link else source_url
        record = {field: value(field) for field in FIELDS}
        record.update({
            "name": name,
            "brand": "AMD",
            "processor_type": "cpu",
            "source_url": product_url,
        })
        output.append(record)

    if not output:
        raise ValueError("AMD processor specification table contained no product rows")
    return output


def _validate_url(url: str) -> str:
    parsed = urlparse(url)
    if parsed.scheme != "https" or parsed.hostname not in {"amd.com", "www.amd.com"}:
        raise ValueError(f"Only official HTTPS amd.com catalogue URLs are allowed: {url}")
    return url


def fetch_catalogues(urls: list[str]) -> tuple[list[dict[str, str]], dict[str, int]]:
    records: list[dict[str, str]] = []
    page_counts: dict[str, int] = {}
    for url in urls:
        _validate_url(url)
        print(f"[AMD] 仕様一覧取得中: {url}", file=sys.stderr)
        response = get(url)
        _validate_url(response.url)
        parsed = parse_amd_catalog_html(response.text, response.url)
        records.extend(parsed)
        page_counts[url] = len(parsed)
        print(f"[AMD] {len(parsed)}件取得", file=sys.stderr)
    return records, page_counts


def write_outputs(records: list[dict[str, str]], output: Path,
                  summary_path: Path, page_counts: dict[str, int]) -> dict:
    if output.resolve() == summary_path.resolve():
        raise ValueError("CSV output and summary paths must be different")
    if output.exists() or summary_path.exists():
        raise FileExistsError(
            "Output already exists. Choose different paths; existing files are never overwritten."
        )
    output.parent.mkdir(parents=True, exist_ok=True)
    summary_path.parent.mkdir(parents=True, exist_ok=True)
    retrieved_at = datetime.now(timezone.utc).isoformat()
    with output.open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=FIELDS, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(records)

    name_counts = Counter(normalize_cpu_name(row["name"]) for row in records)
    duplicate_names = sorted(name for name, count in name_counts.items() if count > 1)
    summary = {
        "source": "AMD official processor specifications",
        "source_urls": list(page_counts),
        "retrieved_at": retrieved_at,
        "rows_written": len(records),
        "rows_by_url": page_counts,
        "duplicate_normalized_names": len(duplicate_names),
        "duplicate_names": duplicate_names,
        "brand": "AMD",
        "processor_type": "cpu",
        "database_access": "none",
        "database_changes": "none",
        "output_csv": str(output),
    }
    summary_path.write_text(
        json.dumps(summary, ensure_ascii=False, indent=2) + "\n",
        encoding="utf-8",
    )
    return summary


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Fetch AMD official CPU catalogue tables into a staging CSV."
    )
    parser.add_argument("--url", action="append", dest="urls",
                        help="AMD official catalogue URL; repeat for additional catalogue pages.")
    parser.add_argument("--output", type=Path, default=Path("amd_official_catalog.csv"))
    parser.add_argument("--summary", type=Path, default=Path("amd_official_catalog_summary.json"))
    args = parser.parse_args(argv)
    urls = list(dict.fromkeys(args.urls or [DEFAULT_URL]))
    try:
        records, page_counts = fetch_catalogues(urls)
        summary = write_outputs(records, args.output, args.summary, page_counts)
    except Exception as error:  # noqa: BLE001 - stable CLI error boundary
        print(f"AMD catalogue acquisition failed: {error}", file=sys.stderr)
        return 1
    print("AMD official catalogue acquisition completed.")
    print(f"Rows written: {summary['rows_written']}")
    print(f"Duplicate normalized names: {summary['duplicate_normalized_names']}")
    print(f"CSV: {args.output}")
    print(f"Summary: {args.summary}")
    print("Database access: none / Database changes: none")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
