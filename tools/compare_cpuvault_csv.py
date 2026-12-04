#!/usr/bin/env python3
"""Read-only comparison of a CPUVault CSV with the local CPU_Data_offline DB.

The SQLite database is opened with mode=ro and query_only=ON. This tool never
inserts, updates, deletes, migrates, or creates database files.
"""
from __future__ import annotations

import argparse
import csv
import difflib
import json
import os
import re
import sqlite3
import unicodedata
from collections import Counter
from datetime import datetime
from pathlib import Path


HEADER_ALIASES = {
    "name": ("CPU NAME", "CPU_NAME", "NAME", "PROCESSOR", "MODEL"),
    "brand": ("BRAND", "MANUFACTURER", "VENDOR"),
    "family": ("SERIES", "FAMILY", "CPU FAMILY"),
    "cores": ("CORES_NUM", "CORES", "CORE COUNT", "NUMBER OF CORES"),
    "threads": ("THREADS_NUM", "THREADS", "THREAD COUNT", "NUMBER OF THREADS"),
    "base_clock": ("BASE_GHZ_NUM", "BASE CLOCK", "BASE FREQUENCY", "BASE GHZ"),
    "boost_clock": ("BOOST_GHZ_NUM", "BOOST CLOCK", "MAX BOOST", "BOOST FREQUENCY"),
    "tdp": ("TDP_W_NUM", "TDP", "TDP W", "THERMAL DESIGN POWER"),
    "socket": ("SOCKET", "CPU SOCKET"),
    "process": ("NODE", "PROCESS", "PROCESS NODE", "LITHOGRAPHY"),
    "memory_support": ("MEMORY", "MEMORY SUPPORT", "MEMORY TYPE"),
    "category": ("TYPE", "CATEGORY", "SEGMENT", "MARKET SEGMENT"),
}
EXTRA_HEADERS = {
    "l3_cache": ("L3_CACHE", "L3 CACHE", "L3 CACHE MB"),
    "release_year": ("RELEASE_YEAR", "RELEASE YEAR", "YEAR"),
    "score": ("SCORE_NUM", "SCORE", "BENCHMARK SCORE"),
    "msrp": ("MSRP_USD_NUM", "MSRP", "MSRP USD", "PRICE USD"),
    "score_per_usd": ("SCORE_PER_USD", "SCORE PER USD"),
    "score_per_watt": ("SCORE_PER_WATT", "SCORE PER WATT"),
}
NUMERIC_FIELDS = {"cores", "threads", "base_clock", "boost_clock", "tdp"}


def header_key(value: str) -> str:
    return re.sub(r"[^a-z0-9]+", "", unicodedata.normalize("NFKC", value).casefold())


def normalize_name(value: object) -> str:
    if value is None:
        return ""
    value = unicodedata.normalize("NFKC", str(value))
    value = re.sub(r"\s+", " ", value).strip()
    return value.casefold()


def clean(value: object):
    if value is None:
        return None
    value = str(value).strip()
    if not value or value.casefold() in {"unknown", "n/a", "na", "-", "—", "null", "none"}:
        return None
    return value


def normalize_value(field: str, value: object):
    value = clean(value)
    if value is None:
        return None
    if field in NUMERIC_FIELDS:
        match = re.search(r"-?\d+(?:\.\d+)?", value.replace(",", ""))
        if match:
            try:
                return str(round(float(match.group()), 4))
            except ValueError:
                pass
    return normalize_name(value)


def resolve_headers(headers: list[str]):
    lookup = {header_key(header): header for header in headers}
    resolved = {}
    for field, aliases in {**HEADER_ALIASES, **EXTRA_HEADERS}.items():
        for alias in aliases:
            actual = lookup.get(header_key(alias))
            if actual:
                resolved[field] = actual
                break
    if "name" not in resolved:
        raise ValueError(
            "CPU名の列を特定できません。CSVヘッダー: " + ", ".join(headers)
        )
    return resolved


def default_db_path() -> Path:
    override = os.environ.get("CPU_DATA_HOME")
    if override:
        return Path(override).expanduser() / "cpu.db"
    local = os.environ.get("LOCALAPPDATA")
    if local:
        return Path(local) / "CPU_Data_offline" / "cpu.db"
    return Path.home() / "AppData" / "Local" / "CPU_Data_offline" / "cpu.db"


def open_readonly(path: Path):
    path = path.expanduser().resolve()
    if not path.is_file():
        raise FileNotFoundError(f"データベースが見つかりません: {path}")
    conn = sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA query_only = ON")
    conn.execute("PRAGMA busy_timeout = 30000")
    return conn


def read_csv(path: Path):
    with path.expanduser().resolve().open("r", encoding="utf-8-sig", newline="") as f:
        reader = csv.DictReader(f)
        if not reader.fieldnames:
            raise ValueError("CSVにヘッダー行がありません")
        rows = list(reader)
        return rows, list(reader.fieldnames)


def write_csv(path: Path, rows: list[dict], fields: list[str]):
    with path.open("w", encoding="utf-8-sig", newline="") as f:
        writer = csv.DictWriter(f, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


def main() -> int:
    parser = argparse.ArgumentParser(
        description="CPUVault CSVと既存CPU DBを読み取り専用で照合します"
    )
    parser.add_argument("--csv", required=True, type=Path, help="CPUVault CSV")
    parser.add_argument("--db", type=Path, default=default_db_path(), help="cpu.db")
    parser.add_argument("--output-dir", type=Path, help="レポート保存先")
    args = parser.parse_args()

    csv_path = args.csv.expanduser().resolve()
    source_rows, source_headers = read_csv(csv_path)
    columns = resolve_headers(source_headers)
    stamp = datetime.now().strftime("%Y%m%d_%H%M%S")
    out_dir = args.output_dir or Path.cwd() / f"cpuvault_comparison_{stamp}"
    out_dir.mkdir(parents=True, exist_ok=False)

    conn = open_readonly(args.db)
    try:
        table_names = {
            row["name"] for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            )
        }
        if "cpus" not in table_names:
            raise RuntimeError("DBにcpusテーブルがありません")
        db_rows = [dict(row) for row in conn.execute("SELECT * FROM cpus")]
        aliases = []
        if "cpu_source_aliases" in table_names:
            aliases = [dict(row) for row in conn.execute(
                "SELECT cpu_id, source_name, source_name_key FROM cpu_source_aliases"
            )]
    finally:
        conn.close()

    db_by_id = {int(row["id"]): row for row in db_rows}
    db_by_name = {}
    for row in db_rows:
        db_by_name.setdefault(normalize_name(row.get("name")), []).append(row)
    alias_index = {}
    for row in aliases:
        key = normalize_name(row.get("source_name_key") or row.get("source_name"))
        if key:
            alias_index.setdefault(key, set()).add(int(row["cpu_id"]))

    exact, alias_matches, unmatched = [], [], []
    source_name_counts = Counter(normalize_name(row.get(columns["name"])) for row in source_rows)
    for source in source_rows:
        name = clean(source.get(columns["name"]))
        key = normalize_name(name)
        direct = db_by_name.get(key, [])
        if len(direct) == 1:
            exact.append((source, direct[0]))
        elif len(direct) > 1:
            unmatched.append({**source, "MATCH_STATUS": "ambiguous_db_duplicate"})
        else:
            ids = [i for i in alias_index.get(key, set()) if i in db_by_id]
            if len(ids) == 1:
                alias_matches.append((source, db_by_id[ids[0]]))
            else:
                status = "ambiguous_alias" if len(ids) > 1 else "unmatched"
                unmatched.append({**source, "MATCH_STATUS": status})

    # Fuzzy candidates are review-only; they are never promoted to matches.
    db_by_brand = {}
    for row in db_rows:
        db_by_brand.setdefault(normalize_name(row.get("brand")), []).append(row)
    fuzzy = []
    for source in unmatched:
        source_name = clean(source.get(columns["name"]))
        brand = normalize_name(source.get(columns.get("brand", "")))
        candidates = db_by_brand.get(brand, []) if brand else db_rows
        candidate_names = [normalize_name(row.get("name")) for row in candidates]
        for candidate in difflib.get_close_matches(
            normalize_name(source_name), candidate_names, n=3, cutoff=0.86
        ):
            target = next(row for row in candidates if normalize_name(row.get("name")) == candidate)
            fuzzy.append({
                "CPUVault_CPU": source_name or "",
                "CPUVault_Brand": source.get(columns.get("brand", ""), ""),
                "Candidate_DB_CPU": target.get("name", ""),
                "Candidate_DB_ID": target.get("id", ""),
                "Similarity": round(difflib.SequenceMatcher(
                    None, normalize_name(source_name), candidate
                ).ratio(), 4),
                "Review_Required": "YES",
            })

    matched = exact + alias_matches
    field_stats = {}
    field_rows = []
    for db_field in HEADER_ALIASES:
        source_field = columns.get(db_field)
        if not source_field:
            continue
        source_values = same = fillable = conflicts = 0
        for source, target in matched:
            incoming = source.get(source_field)
            current = target.get(db_field)
            incoming_norm = normalize_value(db_field, incoming)
            current_norm = normalize_value(db_field, current)
            if incoming_norm is None:
                continue
            source_values += 1
            status = None
            if current_norm is None:
                fillable += 1
                status = "db_missing_candidate"
            elif incoming_norm == current_norm:
                same += 1
            else:
                conflicts += 1
                status = "conflict_review"
            if status:
                field_rows.append({
                    "FIELD": db_field,
                    "CPUVault_CPU": source.get(source_field, ""),
                    "DB_CPU": target.get("name", ""),
                    "DB_ID": target.get("id", ""),
                    "DB_VALUE": current or "",
                    "CPUVault_VALUE": incoming or "",
                    "STATUS": status,
                })
        field_stats[db_field] = {
            "source_has_value_on_matched_rows": source_values,
            "db_missing_but_source_has_value": fillable,
            "same_value": same,
            "conflicting_values_review_required": conflicts,
        }

    duplicate_names = [
        {"NORMALIZED_CPU_NAME": key, "COUNT": count}
        for key, count in source_name_counts.items() if key and count > 1
    ]
    unmatched_fields = source_headers + ["MATCH_STATUS"]
    write_csv(out_dir / "unmatched.csv", unmatched, unmatched_fields)
    write_csv(out_dir / "possible_name_matches_review_only.csv", fuzzy, [
        "CPUVault_CPU", "CPUVault_Brand", "Candidate_DB_CPU",
        "Candidate_DB_ID", "Similarity", "Review_Required",
    ])
    write_csv(out_dir / "field_comparison.csv", field_rows, [
        "FIELD", "CPUVault_CPU", "DB_CPU", "DB_ID",
        "DB_VALUE", "CPUVault_VALUE", "STATUS",
    ])
    write_csv(out_dir / "duplicate_source_names.csv", duplicate_names, [
        "NORMALIZED_CPU_NAME", "COUNT",
    ])

    summary = {
        "generated_at": datetime.now().astimezone().isoformat(timespec="seconds"),
        "csv_path": str(csv_path),
        "database_path": str(args.db.expanduser().resolve()),
        "database_access": "SQLite mode=ro; PRAGMA query_only=ON",
        "database_modified": False,
        "cpuvault_rows": len(source_rows),
        "database_cpu_rows": len(db_rows),
        "resolved_csv_columns": columns,
        "cpuvault_brand_counts": dict(Counter(
            str(row.get(columns.get("brand", ""), "")) for row in source_rows
        )),
        "cpuvault_type_counts": dict(Counter(
            str(row.get(columns.get("category", ""), "")) for row in source_rows
        )),
        "exact_name_matches": len(exact),
        "source_alias_matches": len(alias_matches),
        "unmatched_or_ambiguous": len(unmatched),
        "fuzzy_candidates_review_only": len(fuzzy),
        "duplicate_cpuvault_names": duplicate_names,
        "field_comparison": field_stats,
        "additional_csv_columns_not_mapped_to_current_db": {
            field: source_headers for field in EXTRA_HEADERS
            if field in columns
        },
        "reports": [
            "unmatched.csv",
            "possible_name_matches_review_only.csv",
            "field_comparison.csv",
            "duplicate_source_names.csv",
        ],
    }
    (out_dir / "summary.json").write_text(
        json.dumps(summary, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    print("CPUVault照合（読み取り専用）が完了しました。")
    print(f"CSV: {len(source_rows):,}件 / DB: {len(db_rows):,}件")
    print(f"CPU名完全一致: {len(exact):,}件")
    print(f"既存エイリアス一致: {len(alias_matches):,}件")
    print(f"未一致・曖昧: {len(unmatched):,}件")
    print(f"類似名候補（要目視確認）: {len(fuzzy):,}件")
    print(f"レポート: {out_dir.resolve()}")
    print("DB変更: なし")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"エラー: {exc}", file=__import__("sys").stderr)
        raise SystemExit(1)
