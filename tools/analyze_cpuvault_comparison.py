#!/usr/bin/env python3
"""Analyze CPUVault comparison reports without accessing or modifying the CPU DB.

This is a report-only follow-up to compare_cpuvault_csv.py. It classifies fuzzy
candidates for human review, summarizes unmatched records, and distinguishes
obvious socket-label formatting differences from substantive field conflicts.
"""
from __future__ import annotations

import argparse
import csv
import json
import re
from collections import Counter, defaultdict
from pathlib import Path


def read_csv(path: Path) -> list[dict[str, str]]:
    with path.open("r", encoding="utf-8-sig", newline="") as handle:
        return list(csv.DictReader(handle))


def write_csv(path: Path, rows: list[dict], fields: list[str]) -> None:
    with path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=fields, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)


def model_token(name: str) -> tuple[str, str]:
    """Return the trailing model identifier split into numeric and suffix parts."""
    value = re.sub(r"^(?:amd|intel)\s+", "", name.strip(), flags=re.IGNORECASE)
    match = re.search(r"(\d+[a-z]*(?:\+*)?)\s*$", value, flags=re.IGNORECASE)
    if not match:
        return "", ""
    token = match.group(1).casefold()
    number = re.match(r"\d+", token)
    return (number.group(0) if number else "", token[number.end():] if number else "")


def classify_candidate(source: str, candidate: str) -> str:
    source_number, source_suffix = model_token(source)
    candidate_number, candidate_suffix = model_token(candidate)
    if source_number and candidate_number and source_number != candidate_number:
        return "model_number_mismatch"
    if source_number and candidate_number and source_suffix != candidate_suffix:
        return "model_suffix_mismatch"
    if source_number and candidate_number:
        return "same_model_token_prefix_or_family_diff"
    return "identifier_not_parsed_manual_review"


def socket_key(value: str) -> str:
    value = (value or "").strip().upper()
    value = re.sub(r"\s*\([^)]*\)", "", value)
    value = re.sub(r"^F(?=LGA)", "", value)
    value = re.sub(r"\s+", "", value)
    return value


def numeric_value(value: str):
    try:
        return float(str(value).replace(",", "").strip())
    except (TypeError, ValueError):
        return None


def conflict_reason(field: str, db_value: str, source_value: str) -> str:
    if field == "socket" and socket_key(db_value) == socket_key(source_value):
        return "formatting_or_socket_alias_equivalent"
    if field == "cores":
        db_num, source_num = numeric_value(db_value), numeric_value(source_value)
        if db_num is not None and source_num is not None:
            if db_num * 2 == source_num:
                return "db_is_half_of_source_review_definition"
            if source_num * 2 == db_num:
                return "source_is_half_of_db_review_definition"
    return "substantive_conflict_or_unclassified"


def main() -> int:
    parser = argparse.ArgumentParser(
        description="既存CPUVault照合レポートを読み取り専用で詳細分析します"
    )
    parser.add_argument("--report-dir", required=True, type=Path,
                        help="compare_cpuvault_csv.py が出力したレポートフォルダー")
    args = parser.parse_args()
    report_dir = args.report_dir.expanduser().resolve()
    required = {
        name: report_dir / name for name in (
            "summary.json", "unmatched.csv",
            "possible_name_matches_review_only.csv", "field_comparison.csv",
        )
    }
    missing = [str(path) for path in required.values() if not path.is_file()]
    if missing:
        raise FileNotFoundError("必要なレポートがありません: " + ", ".join(missing))

    summary = json.loads(required["summary.json"].read_text(encoding="utf-8"))
    unmatched = read_csv(required["unmatched.csv"])
    fuzzy = read_csv(required["possible_name_matches_review_only.csv"])
    fields = read_csv(required["field_comparison.csv"])

    fuzzy_review = []
    for row in fuzzy:
        reason = classify_candidate(row["CPUVault_CPU"], row["Candidate_DB_CPU"])
        fuzzy_review.append({
            **row,
            "IDENTIFIER_REVIEW": reason,
            "AUTO_MATCH_ALLOWED": "NO",
        })

    unmatched_groups = Counter(
        (row.get("BRAND", ""), row.get("TYPE", ""),
         row.get("SERIES", ""), row.get("YEAR", ""))
        for row in unmatched
    )
    group_rows = [
        {"BRAND": brand, "TYPE": kind, "SERIES": series,
         "YEAR": year, "UNMATCHED_COUNT": count}
        for (brand, kind, series, year), count in unmatched_groups.items()
    ]
    group_rows.sort(key=lambda row: (-int(row["UNMATCHED_COUNT"]),
                                     row["BRAND"], row["SERIES"], row["YEAR"]))

    brand_year = Counter((row.get("BRAND", ""), row.get("YEAR", ""))
                         for row in unmatched)
    brand_year_rows = [
        {"BRAND": brand, "YEAR": year, "UNMATCHED_COUNT": count}
        for (brand, year), count in brand_year.items()
    ]
    brand_year_rows.sort(key=lambda row: (row["BRAND"], row["YEAR"]))

    conflict_rows = []
    conflict_counts = Counter()
    for row in fields:
        if row.get("STATUS") != "conflict_review":
            continue
        reason = conflict_reason(row.get("FIELD", ""), row.get("DB_VALUE", ""),
                                 row.get("CPUVault_VALUE", ""))
        conflict_counts[(row.get("FIELD", ""), reason)] += 1
        conflict_rows.append({**row, "CONFLICT_CLASSIFICATION": reason})

    fuzzy_reason_counts = Counter(row["IDENTIFIER_REVIEW"] for row in fuzzy_review)
    fuzzy_score_counts = Counter()
    for row in fuzzy_review:
        score = numeric_value(row.get("Similarity", ""))
        if score is None:
            band = "unknown"
        elif score >= 0.95:
            band = "0.95_and_above"
        elif score >= 0.90:
            band = "0.90_to_0.9499"
        else:
            band = "below_0.90"
        fuzzy_score_counts[band] += 1

    write_csv(report_dir / "fuzzy_candidate_risk_review.csv", fuzzy_review, [
        "CPUVault_CPU", "CPUVault_Brand", "Candidate_DB_CPU", "Candidate_DB_ID",
        "Similarity", "Review_Required", "IDENTIFIER_REVIEW", "AUTO_MATCH_ALLOWED",
    ])
    write_csv(report_dir / "unmatched_by_series_year.csv", group_rows, [
        "BRAND", "TYPE", "SERIES", "YEAR", "UNMATCHED_COUNT",
    ])
    write_csv(report_dir / "unmatched_by_brand_year.csv", brand_year_rows, [
        "BRAND", "YEAR", "UNMATCHED_COUNT",
    ])
    write_csv(report_dir / "field_conflict_classification.csv", conflict_rows, [
        "FIELD", "CPUVault_CPU", "DB_CPU", "DB_ID", "DB_VALUE",
        "CPUVault_VALUE", "STATUS", "CONFLICT_CLASSIFICATION",
    ])

    result = {
        "source_report_generated_at": summary.get("generated_at"),
        "analysis_generated_at_local": __import__("datetime").datetime.now().astimezone().isoformat(timespec="seconds"),
        "database_access": "none; consumes existing CSV/JSON reports only",
        "database_modified": False,
        "unmatched_rows": len(unmatched),
        "fuzzy_candidate_rows": len(fuzzy_review),
        "fuzzy_identifier_review_counts": dict(fuzzy_reason_counts),
        "fuzzy_similarity_bands": dict(fuzzy_score_counts),
        "field_conflict_classification_counts": {
            f"{field}::{reason}": count
            for (field, reason), count in sorted(conflict_counts.items())
        },
        "reports": [
            "fuzzy_candidate_risk_review.csv",
            "unmatched_by_series_year.csv",
            "unmatched_by_brand_year.csv",
            "field_conflict_classification.csv",
        ],
        "safety": "All fuzzy candidates remain review-only. No candidate is promoted to a match.",
    }
    (report_dir / "analysis_summary.json").write_text(
        json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8"
    )

    print("CPUVault照合レポートの詳細分析が完了しました。")
    print(f"未照合: {len(unmatched):,}件 / 類似候補: {len(fuzzy_review):,}件")
    print("類似候補の識別子差分:")
    for reason, count in sorted(fuzzy_reason_counts.items()):
        print(f"  {reason}: {count:,}件")
    print("DBアクセス: なし / DB変更: なし")
    print(f"分析結果: {report_dir}")
    return 0


if __name__ == "__main__":
    try:
        raise SystemExit(main())
    except Exception as exc:
        print(f"エラー: {exc}")
        raise SystemExit(1)
