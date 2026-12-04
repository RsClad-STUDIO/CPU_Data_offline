"""Normalize AMD's downloaded official Processor Specifications CSV.

The source file is immutable input. Every source column is retained under an
amd_ prefix while canonical columns are emitted for read-only CSV preview.
This utility never accesses the database.
"""
from __future__ import annotations

import argparse
import csv
import json
import re
import sys
from collections import Counter
from pathlib import Path

SOURCE_URL = "https://www.amd.com/en/products/specifications/processors.html"
CANONICAL_FIELDS = (
    "name", "brand", "processor_type", "family", "cores", "threads",
    "base_clock", "boost_clock", "tdp", "socket", "process",
    "memory_support", "igpu", "category", "source_url", "source_record_id",
)
SOURCE_MAP = {
    "name": "Name", "family": "Family", "cores": "# of CPU Cores",
    "threads": "# of Threads", "base_clock": "Base Clock",
    "boost_clock": "Max. Boost Clock", "tdp": "Default TDP",
    "socket": "CPU Socket", "process": "Processor Technology for CPU Cores",
    "memory_support": "System Memory Type", "igpu": "Graphics Model",
    "category": "Form Factor",
}
PRODUCT_ID_FIELDS = ("Product ID Boxed", "Product ID Tray", "Product ID MPK")


def _slug(value: str) -> str:
    value = re.sub(r"[^a-z0-9]+", "_", value.casefold().strip()).strip("_")
    return value or "field"


def normalize_rows(headers: list[str], rows: list[dict[str, str]]) -> tuple[list[str], list[dict[str, str]]]:
    required = ("Name", "Family", "# of CPU Cores", "# of Threads")
    missing = [column for column in required if column not in headers]
    if missing:
        raise ValueError("AMD CSV is missing required columns: " + ", ".join(missing))

    raw_columns = {header: "amd_" + _slug(header) for header in headers}
    if len(set(raw_columns.values())) != len(raw_columns):
        raise ValueError("Duplicate source columns after normalization")
    output_headers = [*CANONICAL_FIELDS, *raw_columns.values()]
    normalized = []
    for source_row in rows:
        row = {field: "" for field in output_headers}
        for target, source in SOURCE_MAP.items():
            row[target] = (source_row.get(source) or "").strip()
        row["brand"] = "AMD"
        row["source_url"] = SOURCE_URL
        row["source_record_id"] = next(
            ((source_row.get(field) or "").strip() for field in PRODUCT_ID_FIELDS
             if (source_row.get(field) or "").strip()), ""
        )
        for source, target in raw_columns.items():
            row[target] = source_row.get(source, "") or ""
        normalized.append(row)
    return output_headers, normalized


def normalize_file(source: Path, output: Path, summary_path: Path) -> dict[str, object]:
    if not source.is_file():
        raise FileNotFoundError(f"AMD source CSV not found: {source}")
    if output.exists() or summary_path.exists():
        raise FileExistsError("Output already exists; choose new output paths")
    with source.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle, strict=True)
        if reader.fieldnames is None:
            raise ValueError("AMD source CSV has no header row")
        headers = list(reader.fieldnames)
        if len(headers) != len(set(headers)):
            raise ValueError("AMD source CSV contains duplicate headers")
        rows = list(reader)

    output_headers, normalized = normalize_rows(headers, rows)
    output.parent.mkdir(parents=True, exist_ok=True)
    summary_path.parent.mkdir(parents=True, exist_ok=True)
    with output.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=output_headers, extrasaction="raise")
        writer.writeheader()
        writer.writerows(normalized)

    duplicate_names = [
        name for name, count in Counter(
            (row.get("Name") or "").strip() for row in rows
            if (row.get("Name") or "").strip()
        ).items() if count > 1
    ]
    summary: dict[str, object] = {
        "source_file": str(source), "source_url": SOURCE_URL,
        "rows_read": len(rows), "rows_written": len(normalized),
        "source_columns": len(headers), "output_columns": len(output_headers),
        "duplicate_names": duplicate_names,
        "missing_name_rows": sum(not (row.get("Name") or "").strip() for row in rows),
        "normalized_csv": str(output), "database_access": "none",
        "database_changes": "none",
    }
    with summary_path.open("w", encoding="utf-8", newline="") as handle:
        json.dump(summary, handle, ensure_ascii=False, indent=2)
        handle.write("\n")
    return summary


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--csv", type=Path, default=Path("Processor Specifications.csv"))
    parser.add_argument("--output", type=Path, default=Path("amd_official_catalog_normalized.csv"))
    parser.add_argument("--summary", type=Path, default=Path("amd_official_catalog_normalized_summary.json"))
    args = parser.parse_args(argv)
    try:
        summary = normalize_file(args.csv, args.output, args.summary)
    except (OSError, ValueError, csv.Error) as error:
        print(f"AMD CSV normalization failed: {error}", file=sys.stderr)
        return 1
    print("AMD official CSV normalization completed.")
    print(f"Rows read: {summary['rows_read']}")
    print(f"Rows written: {summary['rows_written']}")
    print(f"Source columns: {summary['source_columns']}")
    print(f"Output columns: {summary['output_columns']}")
    print(f"Duplicate names: {len(summary['duplicate_names'])}")
    print(f"Normalized CSV: {args.output}")
    print(f"Summary: {args.summary}")
    print("Database access: none / Database changes: none")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
