"""One-shot CSV -> PassMark score staging workflow.

This developer utility creates a fresh disposable SQLite database in a
TemporaryDirectory, imports only validated unique CSV rows, and updates
PassMark scores only for exact normalized-name matches. It never accepts a
database path and never targets the configured application database. The
temporary database is deleted after verification; this is not a production
CSV Apply or database-publication mechanism.
"""
from __future__ import annotations

import argparse
import json
import sys
import tempfile
from collections import defaultdict
from collections.abc import Callable, Iterable, Mapping
from dataclasses import replace
from datetime import datetime, timezone
from pathlib import Path

from cpu_data.domain.cpu import CPURecord
from cpu_data.domain.identity import normalize_cpu_name
from cpu_data.infrastructure import database
from cpu_data.infrastructure.importers.csv_mapper import CSVPreview, preview_csv
from cpu_data.infrastructure.sources.passmark import CPU_LIST_URL, fetch_cpu_list


def match_passmark_scores(
    preview: CSVPreview,
    passmark_rows: Iterable[Mapping[str, object]],
) -> tuple[list[CPURecord], dict[str, object]]:
    """Enrich valid unique CSV records using exact normalized PassMark names."""
    by_name: dict[str, list[Mapping[str, object]]] = defaultdict(list)
    source_rows = list(passmark_rows)
    for item in source_rows:
        name = item.get("name")
        if isinstance(name, str) and name.strip():
            by_name[normalize_cpu_name(name)].append(item)

    records: list[CPURecord] = []
    matched = []
    unmatched = []
    passmark_ambiguous = []
    csv_ambiguous = []
    errors = []

    for row in preview.rows:
        if row.status == "error" or row.record is None:
            errors.append({"row": row.row_number, "errors": list(row.errors)})
            continue
        if row.status == "ambiguous":
            csv_ambiguous.append({"row": row.row_number, "name": row.record.name, "errors": list(row.errors)})
            continue
        if row.status != "new":
            errors.append({"row": row.row_number, "errors": [f"Unexpected CSV status: {row.status}"]})
            continue

        record = row.record
        candidates = by_name.get(normalize_cpu_name(record.name), [])
        if len(candidates) > 1:
            passmark_ambiguous.append({
                "row": row.row_number,
                "name": record.name,
                "candidate_count": len(candidates),
                "csv_score": record.passmark_score,
            })
        elif len(candidates) == 1:
            score = candidates[0].get("passmark_score")
            if isinstance(score, int) and not isinstance(score, bool) and score >= 0:
                records.append(replace(record, passmark_score=score))
                matched.append({
                    "row": row.row_number,
                    "name": record.name,
                    "csv_score": record.passmark_score,
                    "passmark_score": score,
                })
                continue
            unmatched.append({
                "row": row.row_number,
                "name": record.name,
                "csv_score": record.passmark_score,
                "reason": "PassMark row has no valid integer score",
            })
        else:
            unmatched.append({
                "row": row.row_number,
                "name": record.name,
                "csv_score": record.passmark_score,
                "reason": "No exact normalized-name match",
            })
        # An unmatched or ambiguous PassMark result preserves the CSV score.
        records.append(record)

    return records, {
        "passmark_rows": len(source_rows),
        "matched": matched,
        "unmatched": unmatched,
        "passmark_ambiguous": passmark_ambiguous,
        "csv_ambiguous": csv_ambiguous,
        "errors": errors,
    }


def run_batch(
    csv_source: str | Path | bytes | bytearray,
    *,
    fetch_rows: Callable[[], list] = fetch_cpu_list,
    encoding: str | None = None,
    delimiter: str = ",",
    temp_parent: str | Path | None = None,
) -> dict[str, object]:
    """Run the complete import/enrichment against a self-created temporary DB."""
    preview = preview_csv(
        csv_source,
        encoding=encoding,
        delimiter=delimiter,
        profile="csv-passmark-temporary-staging",
    )
    # One public PassMark CPU-list request per run; never invoke the full updater,
    # which intentionally imports the entire PassMark catalogue.
    passmark_rows = fetch_rows()
    records, matching = match_passmark_scores(preview, passmark_rows)

    with tempfile.TemporaryDirectory(
        prefix="cpu-data-csv-passmark-",
        dir=temp_parent,
    ) as directory:
        staging_db = Path(directory) / "staging.sqlite3"
        # The only writable database path in this workflow is generated here.
        # Restore the configured application path even if initialization,
        # insertion, or verification fails.
        original_db_path = database.DB_PATH
        try:
            database.DB_PATH = str(staging_db)
            database.init_db()
            database.upsert_many([record.to_mapping() for record in records])
            valid, verification = database.verify_database()
            if not valid:
                raise RuntimeError(f"Temporary staging DB verification failed: {verification}")
            staging_count = database.count_cpus()
        finally:
            database.DB_PATH = original_db_path

    counts = preview.counts
    return {
        "status": "completed",
        "completed_at": datetime.now(timezone.utc).isoformat(),  # noqa: UP017 - retain Python 3.10 compatibility
        "source": {
            "name": Path(csv_source).name if isinstance(csv_source, (str, Path)) else None,
            "sha256": preview.sha256,
            "encoding": preview.encoding,
            "delimiter": "\\t" if preview.delimiter == "\t" else preview.delimiter,
        },
        "passmark": {
            "url": CPU_LIST_URL,
            "fetched_rows": matching["passmark_rows"],
            "matched": len(matching["matched"]),
            "unmatched": len(matching["unmatched"]),
            "ambiguous": len(matching["passmark_ambiguous"]),
            "match_policy": "exact normalized CPU name only",
            "score_precedence": "PassMark score replaces CSV CPU Mark on an exact unique match; otherwise CSV score is retained",
        },
        "csv": {
            "rows": len(preview.rows),
            "new_valid_rows": counts["new"],
            "ambiguous_rows": counts["ambiguous"],
            "error_rows": counts["error"],
            "imported_rows": len(records),
        },
        "temporary_database": {
            "verified": True,
            "cpu_count": staging_count,
            "retained": False,
        },
        "details": matching,
    }


def _write_report(path: str | Path, report: dict[str, object]) -> Path:
    destination = Path(path).expanduser()
    destination.parent.mkdir(parents=True, exist_ok=True)
    # Refuse overwrite so a previous audit report is never silently lost.
    with destination.open("x", encoding="utf-8", newline="\n") as stream:
        json.dump(report, stream, ensure_ascii=False, indent=2)
        stream.write("\n")
    return destination


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Import a CSV into a disposable SQLite DB and enrich exact PassMark matches."
    )
    parser.add_argument("csv", help="CSV file path (production cpu.db is never used)")
    parser.add_argument("--encoding", help="Force CSV encoding, e.g. cp932")
    parser.add_argument("--delimiter", choices=[",", "\\t", ";"], default=",")
    parser.add_argument("--report", required=True, help="New JSON report path; existing files are not overwritten")
    args = parser.parse_args(argv)

    delimiter = "\t" if args.delimiter == "\\t" else args.delimiter
    try:
        report = run_batch(args.csv, encoding=args.encoding, delimiter=delimiter)
        report_path = _write_report(args.report, report)
    except FileExistsError as error:
        print(f"Report already exists; choose a new path: {error}", file=sys.stderr)
        return 2
    except Exception as error:  # noqa: BLE001 - CLI boundary reports staging failures
        print(f"CSV/PassMark staging failed: {error}", file=sys.stderr)
        return 1

    print(json.dumps(report, ensure_ascii=False, indent=2))
    print(f"Report saved: {report_path}", file=sys.stderr)
    if report["csv"]["ambiguous_rows"] or report["csv"]["error_rows"] or report["passmark"]["ambiguous"]:
        return 3
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
