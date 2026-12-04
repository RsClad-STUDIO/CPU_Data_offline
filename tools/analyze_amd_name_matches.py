#!/usr/bin/env python3
"""Read-only AMD official catalogue name audit against the local CPU database.

This is deliberately a reporting tool: it never inserts aliases or changes the
database. Only conservative typography/vendor-prefix normalization is used.
"""
from __future__ import annotations

import argparse
import csv
import json
import os
import re
import sqlite3
import unicodedata
from collections import Counter, defaultdict
from datetime import datetime
from pathlib import Path


TRADEMARKS = str.maketrans("", "", "™®©")
DASHES = re.compile(r"[‐‑‒–—−]")
WHITESPACE = re.compile(r"\s+")


def normalize_brand(value: object) -> str:
    if value is None:
        return ""
    return WHITESPACE.sub(" ", unicodedata.normalize("NFKC", str(value))).strip().casefold()


def normalize_identity(name: object, brand: object = None) -> str:
    """Normalize harmless AMD name typography without dropping model tokens.

    Keeps meaningful tokens such as AI, PRO, X3D, GE, G, Plus and '+'.
    """
    if name is None:
        return ""
    value = unicodedata.normalize("NFKC", str(name)).translate(TRADEMARKS)
    value = DASHES.sub(" ", value)
    value = WHITESPACE.sub(" ", value).strip().casefold()
    vendor = normalize_brand(brand)
    if vendor:
        value = re.sub(rf"^{re.escape(vendor)}(?:\s+|$)", "", value)
    return value


def read_csv(path: Path) -> tuple[list[dict[str, str]], list[str]]:
    with path.expanduser().resolve().open("r", encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream)
        if not reader.fieldnames:
            raise ValueError("CSVにヘッダー行がありません")
        return list(reader), list(reader.fieldnames)


def open_database(path: Path) -> sqlite3.Connection:
    resolved = path.expanduser().resolve()
    if not resolved.is_file():
        raise FileNotFoundError(f"データベースが見つかりません: {resolved}")
    connection = sqlite3.connect(resolved.as_uri() + "?mode=ro", uri=True, timeout=30)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA query_only = ON")
    connection.execute("PRAGMA busy_timeout = 30000")
    return connection


def write_csv(path: Path, rows: list[dict], fields: list[str]) -> None:
    with path.open("w", encoding="utf-8-sig", newline="") as stream:
        writer = csv.DictWriter(stream, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


def main() -> int:
    parser = argparse.ArgumentParser(
        description="AMD公式CSVと既存CPU DBの名前を保守的に照合する読み取り専用レポート"
    )
    parser.add_argument("--csv", required=True, type=Path, help="AMD正規化済みCSV")
    parser.add_argument("--db", type=Path, default=None, help="cpu.db (省略時は既定パス)")
    parser.add_argument("--output-dir", type=Path, default=None, help="新規レポート保存先")
    args = parser.parse_args()

    csv_path = args.csv.expanduser().resolve()
    db_path = args.db or default_db_path()
    source_rows, headers = read_csv(csv_path)
    if "name" not in headers:
        raise ValueError("CSVに name 列がありません")
    if "brand" not in headers:
        raise ValueError("CSVに brand 列がありません")

    connection = open_database(db_path)
    try:
        tables = {
            row["name"] for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            )
        }
        if "cpus" not in tables:
            raise RuntimeError("DBに cpus テーブルがありません")
        database_rows = [
            dict(row) for row in connection.execute("SELECT id, name, brand FROM cpus")
        ]
    finally:
        connection.close()

    db_index: dict[tuple[str, str], list[dict]] = defaultdict(list)
    for record in database_rows:
        key = (
            normalize_brand(record.get("brand")),
            normalize_identity(record.get("name"), record.get("brand")),
        )
        if key[1]:
            db_index[key].append(record)

    source_key_counts = Counter(
        (
            normalize_brand(row.get("brand")),
            normalize_identity(row.get("name"), row.get("brand")),
        )
        for row in source_rows
    )
    report_rows: list[dict] = []
    possible_new: list[dict] = []

    for row_number, source in enumerate(source_rows, start=2):
        source_name = (source.get("name") or "").strip()
        source_brand = (source.get("brand") or "").strip()
        key = (normalize_brand(source_brand), normalize_identity(source_name, source_brand))
        matches = db_index.get(key, [])
        if not source_name or not key[1]:
            status = "invalid_source_name"
            matched = []
        elif source_key_counts[key] > 1:
            status = "duplicate_source_identity"
            matched = []
        elif len(matches) > 1:
            status = "ambiguous_database_identity"
            matched = matches
        elif len(matches) == 1:
            matched = matches
            db_name = str(matches[0].get("name") or "")
            status = (
                "same_name_identity_match"
                if normalize_brand(source_name) == normalize_brand(db_name)
                else "format_only_identity_match"
            )
        else:
            status = "possible_new"
            matched = []

        matched_record = matched[0] if len(matched) == 1 else {}
        item = {
            "source_row": row_number,
            "source_name": source_name,
            "source_brand": source_brand,
            "status": status,
            "matched_db_id": matched_record.get("id", ""),
            "matched_db_name": matched_record.get("name", ""),
            "normalized_identity": key[1],
            "candidate_count": len(matches),
        }
        report_rows.append(item)
        if status == "possible_new":
            possible_new.append(item)

    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    output_dir = args.output_dir or Path.cwd() / f"amd_name_audit_{stamp}"
    output_dir.mkdir(parents=True, exist_ok=False)
    fields = [
        "source_row", "source_name", "source_brand", "status",
        "matched_db_id", "matched_db_name", "normalized_identity", "candidate_count",
    ]
    write_csv(output_dir / "name_match_report.csv", report_rows, fields)
    write_csv(output_dir / "possible_new_amd_cpus.csv", possible_new, fields)

    counts = Counter(row["status"] for row in report_rows)
    summary = {
        "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "source_csv": str(csv_path),
        "database_path": str(db_path.expanduser().resolve()),
        "source_rows": len(source_rows),
        "database_cpu_rows": len(database_rows),
        "database_access": "SQLite mode=ro; PRAGMA query_only=ON",
        "database_modified": False,
        "normalization_rules": [
            "Unicode NFKC",
            "remove trademark/copyright symbols ™ ® ©",
            "normalize Unicode dash variants to spaces",
            "collapse whitespace and casefold",
            "remove only the leading vendor name from the name when brand is supplied",
            "preserve all model tokens and suffixes including AI, PRO, X3D, GE, G and +",
        ],
        "status_counts": dict(counts),
        "possible_new_count": len(possible_new),
        "reports": ["name_match_report.csv", "possible_new_amd_cpus.csv"],
        "automatic_alias_creation": False,
        "automatic_database_import": False,
    }
    (output_dir / "summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    print("AMD公式CPU名の照合レポートが完了しました。")
    print(f"公式CSV: {len(source_rows):,}件 / DB: {len(database_rows):,}件")
    for status in (
        "same_name_identity_match", "format_only_identity_match",
        "ambiguous_database_identity", "duplicate_source_identity",
        "possible_new", "invalid_source_name",
    ):
        print(f"{status}: {counts[status]:,}件")
    print(f"レポート: {output_dir.resolve()}")
    print("DBアクセス: 読み取り専用 / DB変更: なし / 自動登録: なし")
    return 0


def default_db_path() -> Path:
    override = os.environ.get("CPU_DATA_HOME")
    if override:
        return Path(override).expanduser() / "cpu.db"
    local = os.environ.get("LOCALAPPDATA")
    if local:
        return Path(local) / "CPU_Data_offline" / "cpu.db"
    return Path.home() / "AppData" / "Local" / "CPU_Data_offline" / "cpu.db"


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"エラー: {exc}", file=__import__("sys").stderr)
        raise SystemExit(1)
