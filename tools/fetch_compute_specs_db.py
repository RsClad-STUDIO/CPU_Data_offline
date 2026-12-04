"""Fetch and normalize the validated server CPU CSV from Compute Specs DB.

This is a narrow adapter for an existing public dataset, not a general crawler.
Only rows marked Validated=true are included. The production database is never
opened or modified.
"""
from __future__ import annotations

import argparse
import csv
import hashlib
import json
import re
import sys
from collections import Counter
from io import StringIO
from pathlib import Path
from urllib.parse import urlparse

from cpu_data.infrastructure.http import get as _default_get

SOURCE_CSV_URL = (
    "https://raw.githubusercontent.com/elokwentnie/compute-specs-db/"
    "main/cpu_spec_validated.csv"
)
SOURCE_PAGE_URL = "https://computespecsdb.com/about"
MAX_SOURCE_BYTES = 10 * 1024 * 1024
CANONICAL_FIELDS = (
    "name", "brand", "processor_type", "cores", "threads",
    "boost_clock", "tdp", "category", "source_url",
)
REQUIRED_COLUMNS = (
    "CPU Model Name", "Cores", "Threads", "Max Turbo Frequency (GHz)",
    "TDP (W)", "Validated",
)


def _slug(value: str) -> str:
    value = re.sub(r"[^a-z0-9]+", "_", value.casefold().strip()).strip("_")
    return value or "field"


def _brand(name: str) -> str:
    folded = name.casefold()
    if folded.startswith("amd "):
        return "AMD"
    if folded.startswith("intel "):
        return "Intel"
    return ""


def _with_unit(value: str, unit: str) -> str:
    value = (value or "").strip()
    if not value:
        return ""
    if re.search(r"[a-z]", value, flags=re.IGNORECASE):
        return value
    return f"{value} {unit}"


def _canonical_cpu_name(value: str) -> str:
    """Remove source display decorations without changing model identifiers."""
    name = (value or "").strip()
    name = re.sub(r"\((?:R|TM|C)\)", "", name, flags=re.IGNORECASE)
    name = re.sub(
        r"\s+\d+-Core Processor$",
        "",
        name,
        flags=re.IGNORECASE,
    )
    name = re.sub(
        r"\s+(?:CPU\s*)?@\s*\d+(?:\.\d+)?(?:\s*GHz)?$",
        "",
        name,
        flags=re.IGNORECASE,
    )
    name = re.sub(
        r"\b(Xeon|Core|Opteron)\s+(?:CPU|Processor)\s+",
        r"\1 ",
        name,
        flags=re.IGNORECASE,
    )
    name = re.sub(r"\s+", " ", name).strip()
    return name


def normalize_csv(
    raw: bytes,
) -> tuple[list[str], list[dict[str, str]], dict[str, object]]:
    if len(raw) > MAX_SOURCE_BYTES:
        raise ValueError("Compute Specs DB CSV exceeds the 10 MiB safety limit")
    try:
        text = raw.decode("utf-8-sig")
    except UnicodeDecodeError as error:
        raise ValueError("Compute Specs DB CSV is not valid UTF-8") from error

    reader = csv.DictReader(StringIO(text, newline=""), strict=True)
    if reader.fieldnames is None:
        raise ValueError("Compute Specs DB CSV has no header row")
    headers = list(reader.fieldnames)
    if len(headers) != len(set(headers)):
        raise ValueError("Compute Specs DB CSV contains duplicate headers")
    missing = [field for field in REQUIRED_COLUMNS if field not in headers]
    if missing:
        raise ValueError(
            "Compute Specs DB CSV is missing required columns: "
            + ", ".join(missing)
        )

    raw_columns = {header: "compute_specs_" + _slug(header) for header in headers}
    if len(set(raw_columns.values())) != len(raw_columns):
        raise ValueError("Compute Specs DB columns collide after normalization")

    output_headers = [*CANONICAL_FIELDS, *raw_columns.values()]
    output_rows: list[dict[str, str]] = []
    duplicate_names: list[str] = []
    name_counts: Counter[str] = Counter()
    validated_rows = 0
    unvalidated_rows = 0
    missing_name_rows = 0

    for source_row in reader:
        if (source_row.get("Validated") or "").strip().casefold() not in {
            "true", "1", "yes"
        }:
            unvalidated_rows += 1
            continue

        name = (source_row.get("CPU Model Name") or "").strip()
        if not name:
            missing_name_rows += 1
            continue

        validated_rows += 1
        name_counts[name.casefold()] += 1
        row = {field: "" for field in output_headers}
        row.update({
            # Keep the source's full display name in the raw column below.
            # The trailing core-count phrase is not part of CPU model identity.
            "name": _canonical_cpu_name(name),
            "brand": _brand(name),
            "processor_type": "cpu",
            "cores": (source_row.get("Cores") or "").strip(),
            "threads": (source_row.get("Threads") or "").strip(),
            "boost_clock": _with_unit(
                source_row.get("Max Turbo Frequency (GHz)") or "", "GHz"
            ),
            "tdp": _with_unit(source_row.get("TDP (W)") or "", "W"),
            "category": "Server",
            "source_url": SOURCE_PAGE_URL,
        })
        for source, target in raw_columns.items():
            row[target] = source_row.get(source, "") or ""
        output_rows.append(row)

    duplicate_names = [
        name for name, count in name_counts.items() if count > 1
    ]
    summary: dict[str, object] = {
        "source_name": "compute_specs_db",
        "source_csv_url": SOURCE_CSV_URL,
        "source_page_url": SOURCE_PAGE_URL,
        "source_sha256": hashlib.sha256(raw).hexdigest(),
        "rows_read": validated_rows + unvalidated_rows,
        "validated_rows_written": len(output_rows),
        "unvalidated_rows_skipped": unvalidated_rows,
        "missing_name_rows_skipped": missing_name_rows,
        "duplicate_validated_names": duplicate_names,
        "source_columns": len(headers),
        "output_columns": len(output_headers),
        "database_access": "none",
        "database_changes": "none",
    }
    return output_headers, output_rows, summary


def fetch_catalog(
    output: Path,
    summary_path: Path,
    *,
    get=_default_get,
) -> dict[str, object]:
    if output.exists() or summary_path.exists():
        raise FileExistsError("Output already exists; choose new output paths")

    response = get(SOURCE_CSV_URL)
    final_host = urlparse(getattr(response, "url", SOURCE_CSV_URL)).hostname
    if final_host != "raw.githubusercontent.com":
        raise ValueError("Unexpected redirect host for Compute Specs DB CSV")

    headers, rows, summary = normalize_csv(response.content)
    output.parent.mkdir(parents=True, exist_ok=True)
    summary_path.parent.mkdir(parents=True, exist_ok=True)

    with output.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=headers, extrasaction="raise")
        writer.writeheader()
        writer.writerows(rows)

    summary["normalized_csv"] = str(output)
    summary["summary_file"] = str(summary_path)
    with summary_path.open("w", encoding="utf-8", newline="") as handle:
        json.dump(summary, handle, ensure_ascii=False, indent=2)
        handle.write("\n")
    return summary


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument(
        "--output", type=Path,
        default=Path("compute_specs_db_server_normalized.csv"),
    )
    parser.add_argument(
        "--summary", type=Path,
        default=Path("compute_specs_db_server_summary.json"),
    )
    args = parser.parse_args(argv)
    try:
        summary = fetch_catalog(args.output, args.summary)
    except (OSError, ValueError, csv.Error) as error:
        print(f"Compute Specs DB fetch failed: {error}", file=sys.stderr)
        return 1

    print("Compute Specs DB server CPU dataset fetched.")
    print(f"Validated CPUs written: {summary['validated_rows_written']}")
    print(f"Unvalidated rows skipped: {summary['unvalidated_rows_skipped']}")
    print(f"Duplicate names: {len(summary['duplicate_validated_names'])}")
    print(f"SHA-256: {summary['source_sha256']}")
    print(f"Normalized CSV: {args.output}")
    print(f"Summary: {args.summary}")
    print("Database access: none / Database changes: none")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
