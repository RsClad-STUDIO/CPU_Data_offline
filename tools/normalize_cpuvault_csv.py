"""Normalize the CPUVault CSV into a stable interchange format.

This is a loss-aware transformation only: it does not read or write the CPU database.
CPUVault's score is deliberately kept separate from PassMark CPU Mark.
"""
from __future__ import annotations

import argparse
import csv
import json
import re
from collections import Counter
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Any


OUTPUT_FIELDS = (
    "name",
    "brand",
    "category",
    "family",
    "release_year",
    "cpuvault_tier",
    "cpuvault_score",
    "cores",
    "core_configuration",
    "threads",
    "base_clock_ghz",
    "boost_clock_ghz",
    "tdp_w",
    "l3_cache_mb",
    "socket",
    "process_node",
    "memory_support",
    "msrp_usd",
    "cpuvault_score_per_usd",
    "cpuvault_score_per_watt",
    "source_name",
    "source_row",
)

REQUIRED_COLUMNS = ("CPU NAME", "BRAND", "TYPE")
MISSING_VALUES = {
    "",
    "-",
    "—",
    "–",
    "n/a",
    "na",
    "null",
    "none",
    "not published",
}


def clean_text(value: Any) -> str:
    return str(value or "").strip()


def is_missing(value: Any) -> bool:
    return clean_text(value).casefold() in MISSING_VALUES


def first_value(row: dict[str, str], *keys: str) -> str:
    for key in keys:
        value = clean_text(row.get(key))
        if not is_missing(value):
            return value
    return ""


def decimal_value(*values: Any) -> str:
    for value in values:
        raw = clean_text(value)
        if is_missing(raw):
            continue
        raw = raw.replace(",", "")
        match = re.fullmatch(r"\$?([+-]?(?:\d+(?:\.\d*)?|\.\d+))", raw)
        if not match:
            continue
        try:
            number = Decimal(match.group(1))
        except InvalidOperation:
            continue
        if not number.is_finite():
            continue
        return format(number.normalize(), "f")
    return ""


def integer_value(*values: Any) -> str:
    number = decimal_value(*values)
    if not number:
        return ""
    parsed = Decimal(number)
    if parsed != parsed.to_integral_value():
        return ""
    return str(int(parsed))


def core_configuration(value: str) -> str:
    match = re.search(r"\(([^()]*)\)", value)
    return match.group(1).strip() if match else ""


def normalize_row(row: dict[str, str], source_row: int) -> dict[str, str]:
    core_text = clean_text(row.get("CORES"))
    core_match = re.match(r"\s*(\d+)", core_text)
    cores = integer_value(row.get("CORES_NUM"))
    if not cores and core_match:
        cores = integer_value(core_match.group(1))

    score = decimal_value(row.get("SCORE_NUM"))
    if not score:
        display_score = clean_text(row.get("SCORE"))
        score_match = re.search(r"([0-9]+(?:\.[0-9]+)?)\s*$", display_score)
        score = decimal_value(score_match.group(1) if score_match else "")

    return {
        "name": clean_text(row.get("CPU NAME")),
        "brand": clean_text(row.get("BRAND")).upper(),
        "category": clean_text(row.get("TYPE")).casefold(),
        "family": clean_text(row.get("SERIES")),
        "release_year": integer_value(row.get("YEAR")),
        "cpuvault_tier": first_value(row, "TIER"),
        "cpuvault_score": score,
        "cores": cores,
        "core_configuration": core_configuration(core_text),
        "threads": integer_value(row.get("THREADS_NUM"), row.get("THREADS")),
        "base_clock_ghz": decimal_value(
            row.get("BASE_GHZ_NUM"), row.get("BASE GHz")
        ),
        "boost_clock_ghz": decimal_value(
            row.get("BOOST_GHZ_NUM"), row.get("BOOST GHz")
        ),
        "tdp_w": decimal_value(row.get("TDP_W_NUM"), row.get("TDP W")),
        "l3_cache_mb": decimal_value(row.get("L3_MB_NUM"), row.get("L3 MB")),
        "socket": first_value(row, "SOCKET"),
        "process_node": first_value(row, "NODE"),
        "memory_support": first_value(row, "MEMORY"),
        "msrp_usd": decimal_value(row.get("MSRP_USD_NUM"), row.get("MSRP")),
        "cpuvault_score_per_usd": decimal_value(row.get("SCORE_PER_USD")),
        "cpuvault_score_per_watt": decimal_value(row.get("SCORE_PER_WATT")),
        "source_name": "cpuvault",
        "source_row": str(source_row),
    }


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Convert CPUVault CSV into the CPU_Data_offline interchange format."
    )
    parser.add_argument(
        "--csv", required=True, type=Path, help="Input CPUVault CSV file"
    )
    parser.add_argument(
        "--output",
        type=Path,
        help="Output CSV path (default: <input>_normalized.csv)",
    )
    args = parser.parse_args()

    source = args.csv.expanduser().resolve()
    if not source.is_file():
        parser.error(f"Input CSV does not exist: {source}")
    output = (
        args.output.expanduser().resolve()
        if args.output
        else source.with_name(f"{source.stem}_normalized.csv")
    )
    if output == source:
        parser.error("Output path must not overwrite the input CSV")

    with source.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        headers = tuple(reader.fieldnames or ())
        if not headers:
            parser.error("Input CSV has no header row")
        if len(headers) != len(set(headers)):
            parser.error("Input CSV contains duplicate column names")
        missing = [column for column in REQUIRED_COLUMNS if column not in headers]
        if missing:
            parser.error("Missing required columns: " + ", ".join(missing))

        normalized: list[dict[str, str]] = []
        invalid_names: list[int] = []
        name_counts: Counter[str] = Counter()
        source_rows_read = 0
        for source_row, row in enumerate(reader, start=2):
            if not any(clean_text(value) for value in row.values()):
                continue
            source_rows_read += 1
            item = normalize_row(row, source_row)
            if not item["name"]:
                invalid_names.append(source_row)
                continue
            name_counts[item["name"].casefold()] += 1
            normalized.append(item)

    output.parent.mkdir(parents=True, exist_ok=True)
    with output.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=OUTPUT_FIELDS, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(normalized)

    duplicates = sorted(name for name, count in name_counts.items() if count > 1)
    summary = {
        "source_file": str(source),
        "output_file": str(output),
        "source_rows_read": source_rows_read,
        "source_rows_written": len(normalized),
        "invalid_name_rows_skipped": invalid_names,
        "duplicate_names": duplicates,
        "database_access": False,
        "database_modified": False,
        "score_semantics": (
            "cpuvault_score is kept separate; it is not mapped to PassMark CPU Mark."
        ),
        "output_fields": list(OUTPUT_FIELDS),
    }
    summary_path = output.with_name(f"{output.stem}_summary.json")
    summary_path.write_text(
        json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    print("CPUVault CSV normalization completed.")
    print(f"Rows read: {source_rows_read:,}")
    print(f"Rows written: {len(normalized):,}")
    print(f"Rows skipped (missing CPU name): {len(invalid_names):,}")
    print(f"Duplicate CPU names: {len(duplicates):,}")
    print(f"Normalized CSV: {output}")
    print(f"Summary: {summary_path}")
    print("Database access: none / Database changes: none")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
