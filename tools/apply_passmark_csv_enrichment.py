#!/usr/bin/env python3
"""Guarded full-field PassMark CSV import; default mode is read-only preview."""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
BACKEND_SRC = REPO_ROOT / "backend" / "src"
if str(BACKEND_SRC) not in sys.path:
    sys.path.insert(0, str(BACKEND_SRC))

from cpu_data.application.csv_enrichment import (
    PASSMARK_PROFILE,
    apply_passmark_csv_enrichment,
    preview_passmark_csv_enrichment,
)
from cpu_data.database_location import configure_database
from cpu_data.infrastructure import database as database_store

CONFIRMATION = "APPLY PASSMARK CSV ENRICHMENT"


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(
        description="PassMark CSVの全対応項目を既存CPUへ反映します。空欄は既存値を維持します。既定は読み取り専用です。"
    )
    parser.add_argument("csv_path", type=Path, help="PassMark CSVファイル")
    parser.add_argument("--encoding", help="CSV文字コードを明示指定")
    parser.add_argument("--delimiter", default=",", help="CSV区切り文字（既定: ,）")
    parser.add_argument(
        "--apply",
        action="store_true",
        help="バックアップ検証後に不足項目を反映（確認フレーズ必須）",
    )
    args = parser.parse_args(argv)

    try:
        configure_database(interactive=False)
        preview = preview_passmark_csv_enrichment(
            args.csv_path,
            encoding=args.encoding,
            delimiter=args.delimiter,
        )
    except Exception as error:  # noqa: BLE001 - CLI boundary reports preflight/apply failures
        print(f"CSV enrichment preflight failed: {error}", file=sys.stderr)
        return 1

    counts = preview.counts
    print(f"Database: {database_store.DB_PATH}")
    print(f"Profile: {PASSMARK_PROFILE}")
    print(f"CSV SHA-256: {preview.sha256}")
    print(f"Rows: {len(preview.rows)}")
    print(
        "Preview: "
        f"matched_existing={counts['update']}, "
        f"unmatched_skipped={counts['new']}, "
        f"ambiguous={counts['ambiguous']}, "
        f"errors={counts['error']}"
    )
    print("Mapped fields: Number of Sockets, Cores, Price, CPU Mark, CPU Value, Thread Mark, Thread Value, TDP (W), Power Perf., Test Date, Socket, Category")
    print("Blank/Unknown CSV values: existing database values are preserved")
    print("Populated CSV values: applied to the matching CPU, replacing that field")
    print("New CPU records: skipped by this enrichment command")

    if counts["ambiguous"] or counts["error"]:
        print("Apply blocked: resolve ambiguous or invalid CSV rows first.", file=sys.stderr)
        return 3

    if not args.apply:
        print("Preview only. No database changes were made.")
        return 0

    print()
    print(f"To continue, type exactly: {CONFIRMATION}")
    try:
        answer = input("> ").strip()
    except (EOFError, KeyboardInterrupt):
        print("Cancelled. No database changes were made.")
        return 130
    if answer != CONFIRMATION:
        print("Confirmation did not match. No database changes were made.")
        return 2

    try:
        result = apply_passmark_csv_enrichment(preview)
    except Exception as error:  # noqa: BLE001 - CLI boundary reports preflight/apply failures
        print(f"CSV enrichment failed: {error}", file=sys.stderr)
        return 1

    print("PassMark CSV enrichment completed.")
    print(f"Matched existing CPUs: {result.matched_rows}")
    print(f"Unmatched CSV rows skipped: {result.unmatched_rows}")
    print(f"Updated CPUs: {result.updated_rows}")
    print(f"Matched CPUs with no missing eligible fields: {result.unchanged_rows}")
    print(f"Applied fields: {dict(result.filled_fields)}")
    print(f"CPU count (unchanged): {result.cpu_count}")
    print(f"Verified backup: {result.backup_path or '(not needed; no changes)'}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
