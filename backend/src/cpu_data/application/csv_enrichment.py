"""Safe PassMark CSV import for all mapped catalogue and benchmark fields.

Only exact canonical-name or PassMark-alias matches are eligible. Non-empty
CSV values are applied; blank and unknown values preserve database values.
"""
from __future__ import annotations

import hashlib
import json
import re
import sqlite3
from collections.abc import Mapping
from contextlib import closing
from dataclasses import dataclass
from datetime import datetime, timezone
from decimal import Decimal, InvalidOperation
from pathlib import Path

from ..domain.identity import normalize_cpu_name
from ..domain.missing_values import normalize_optional_text
from ..infrastructure import database
from ..infrastructure.importers.csv_mapper import CSVPreview
from ..infrastructure.importers.csv_reader import read_csv
from .csv_import import (
    _IMPORT_FIELDS,
    _existing_record_fingerprint,
    preview_csv_import,
)

PASSMARK_SOURCE = "passmark"
PASSMARK_PROFILE = "passmark-csv-full-import-v2"
ENRICHABLE_FIELDS = (
    "number_of_sockets", "cores", "price", "passmark_score", "cpu_value",
    "thread_mark", "thread_value", "tdp", "power_perf", "test_date",
    "socket", "category",
)
_COLUMN_MAPPING = {
    "CPU Name": "name",
    "Number of Sockets": "number_of_sockets",
    "Cores": "cores",
    "Price": "price",
    "CPU Mark": "passmark_score",
    "CPU Value": "cpu_value",
    "Thread Mark": "thread_mark",
    "Thread Value": "thread_value",
    "TDP (W)": "tdp",
    "Power Perf.": "power_perf",
    "Test Date": "test_date",
    "Socket": "socket",
    "Category": "category",
}


@dataclass(frozen=True, slots=True)
class PassMarkCSVEnrichmentResult:
    matched_rows: int
    unmatched_rows: int
    updated_rows: int
    unchanged_rows: int
    applied_fields: Mapping[str, int]
    cpu_count: int
    backup_path: str | None


def preview_passmark_csv_enrichment(
    source: str | Path | bytes | bytearray,
    *,
    encoding: str | None = None,
    delimiter: str = ",",
) -> CSVPreview:
    """Preview the PassMark CSV against the configured DB without writing.

    The CPU name column is required by the CSV mapper. Enrichment attributes
    are optional, so only explicitly mapped columns present in this file are
    passed to the mapper. Other recognized headers (such as Cores and Socket)
    continue to use the importer's standard aliases.
    """
    document = read_csv(source, encoding=encoding, delimiter=delimiter)
    column_mapping = {
        header: target
        for header, target in _COLUMN_MAPPING.items()
        if header in document.headers
    }
    return preview_csv_import(
        source,
        encoding=encoding,
        delimiter=delimiter,
        column_mapping=column_mapping,
        source_name=PASSMARK_SOURCE,
        profile=PASSMARK_PROFILE,
    )


def _is_missing(value: object) -> bool:
    return normalize_optional_text(value) is None


def _normalize_candidate(field: str, value: object, row_number: int):
    if value is None or (isinstance(value, str) and _is_missing(value)):
        return None
    text = str(value).strip()
    if field in {"passmark_score", "thread_mark"}:
        if not re.fullmatch(r"(?:[0-9]+|[0-9]{1,3}(?:,[0-9]{3})+)", text):
            label = "CPU Mark" if field == "passmark_score" else "Thread Mark"
            raise ValueError(
                f"CSV row {row_number}: {label} must be a non-negative whole number"
            )
        return int(text.replace(",", ""))
    if field == "cores":
        if not re.fullmatch(r"[0-9]+", text) or int(text) < 1:
            raise ValueError(
                f"CSV row {row_number}: Cores must be a positive whole number"
            )
        return str(int(text))
    if field == "tdp":
        match = re.fullmatch(
            r"([0-9]+(?:\.[0-9]+)?|\.[0-9]+)\s*(?:w)?",
            text,
            flags=re.IGNORECASE,
        )
        if not match:
            raise ValueError(
                f"CSV row {row_number}: TDP must be a positive number, optionally followed by W"
            )
        try:
            amount = Decimal(match.group(1))
        except InvalidOperation as error:
            raise ValueError(f"CSV row {row_number}: invalid TDP value") from error
        if not amount.is_finite() or amount <= 0:
            raise ValueError(
                f"CSV row {row_number}: TDP must be a positive finite number"
            )
        return format(amount.normalize(), "f")
    if field in ENRICHABLE_FIELDS:
        return text
    raise ValueError(f"Unsupported PassMark CSV field: {field}")


def _logical_database_fingerprint(connection: sqlite3.Connection) -> str:
    """Hash every application table's logical rows in deterministic order."""
    digest = hashlib.sha256()
    tables = connection.execute(
        "SELECT name FROM sqlite_master "
        "WHERE type = 'table' AND name NOT LIKE 'sqlite_%' ORDER BY name"
    ).fetchall()
    for table_row in tables:
        table = str(table_row[0])
        escaped_table = table.replace('"', '""')
        info = connection.execute(
            f'PRAGMA table_info("{escaped_table}")'
        ).fetchall()
        columns = [str(row[1]) for row in info]
        primary_key = [
            str(row[1]) for row in sorted(info, key=lambda item: int(item[5]))
            if int(row[5]) > 0
        ]
        order_by = primary_key or columns
        escaped_order = ", ".join(
            '"' + column.replace('"', '""') + '"' for column in order_by
        )
        digest.update(json.dumps(
            ["table", table, columns],
            ensure_ascii=False,
            separators=(",", ":"),
        ).encode("utf-8"))
        query = f'SELECT * FROM "{escaped_table}" ORDER BY {escaped_order}'
        for row in connection.execute(query):
            digest.update(json.dumps(
                list(row),
                ensure_ascii=False,
                separators=(",", ":"),
                default=str,
            ).encode("utf-8"))
            digest.update(b"\n")
    return digest.hexdigest()


def _build_update_plan(
    connection: sqlite3.Connection,
    preview: CSVPreview,
) -> tuple[dict[int, dict[str, object]], int, int]:
    counts = preview.counts
    if counts["ambiguous"] or counts["error"]:
        raise ValueError(
            "CSV preview contains ambiguous or invalid rows; no changes were applied"
        )
    if preview.source_name != PASSMARK_SOURCE or preview.profile != PASSMARK_PROFILE:
        raise ValueError("Preview is not a PassMark CSV enrichment preview")

    updates: dict[int, dict[str, object]] = {}
    matched_rows = 0
    unmatched_rows = 0
    seen_keys: set[str] = set()

    for row in preview.rows:
        if row.status == "new":
            # No new CPU records are created by this enrichment workflow.
            unmatched_rows += 1
            continue
        if row.status != "update" or row.record is None or row.errors:
            raise ValueError(
                f"CSV row {row.row_number}: unsupported preview state {row.status!r}"
            )
        if row.expected_existing_sha256 is None:
            raise ValueError(
                "CSV preview lacks an existing-record fingerprint; create a fresh preview"
            )

        record_values = row.record.to_mapping()
        name_key = normalize_cpu_name(row.record.name)
        if name_key in seen_keys:
            raise ValueError("CSV preview contains duplicate normalized CPU identities")
        seen_keys.add(name_key)

        existing = connection.execute(
            "SELECT id, " + ", ".join(_IMPORT_FIELDS) + ", updated_at "
            "FROM cpus WHERE name_key = ?",
            (name_key,),
        ).fetchone()
        if existing is None:
            raise ValueError(
                f"CSV preview is stale; matched CPU no longer exists: {row.record.name}"
            )
        if _existing_record_fingerprint(existing) != row.expected_existing_sha256:
            raise ValueError(
                f"CSV preview is stale; CPU changed after preview: {row.record.name}"
            )

        matched_rows += 1
        fields_to_apply: dict[str, object] = {}
        for field in ENRICHABLE_FIELDS:
            candidate = _normalize_candidate(
                field, record_values.get(field), row.row_number
            )
            if candidate is not None and candidate != existing[field]:
                fields_to_apply[field] = candidate
        if fields_to_apply:
            updates[int(existing["id"])] = fields_to_apply

    return updates, matched_rows, unmatched_rows


def _verify_backup(path: Path, expected_fingerprint: str, expected_count: int) -> None:
    with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as connection:
        connection.row_factory = sqlite3.Row
        integrity = connection.execute("PRAGMA integrity_check").fetchone()
        if not integrity or integrity[0] != "ok":
            raise sqlite3.DatabaseError(
                f"CSV enrichment backup integrity check failed: {integrity[0] if integrity else 'no result'}"
            )
        version = connection.execute(
            "SELECT value FROM meta WHERE key = 'schema_version'"
        ).fetchone()
        count = int(connection.execute("SELECT COUNT(*) FROM cpus").fetchone()[0])
        fingerprint = _logical_database_fingerprint(connection)
        if version is None or str(version[0]) != str(database.SCHEMA_VERSION):
            raise sqlite3.DatabaseError("CSV enrichment backup has an unsupported schema version")
        if count != expected_count or fingerprint != expected_fingerprint:
            raise sqlite3.DatabaseError(
                "CSV enrichment backup does not match the pre-apply database snapshot"
            )
        if connection.execute("PRAGMA foreign_key_check").fetchone() is not None:
            raise sqlite3.DatabaseError("CSV enrichment backup has a foreign-key violation")


def apply_passmark_csv_enrichment(
    preview: CSVPreview,
) -> PassMarkCSVEnrichmentResult:
    """Back up and atomically apply all populated PassMark CSV fields.

    New CPUs are skipped by this enrichment workflow. Blank/unknown cells
    preserve existing values; populated cells replace their corresponding
    stored values. The configured application database is the only target.
    """
    if not isinstance(preview, CSVPreview):
        raise TypeError("preview must be a CSVPreview")
    if preview.source_name != PASSMARK_SOURCE or preview.profile != PASSMARK_PROFILE:
        raise ValueError("Preview is not a PassMark CSV enrichment preview")

    valid, message = database.verify_database()
    if not valid:
        raise sqlite3.DatabaseError(
            f"Configured database failed validation: {message}"
        )

    db_path = Path(database.DB_PATH).expanduser().resolve()
    if not db_path.is_file():
        raise FileNotFoundError(db_path)

    with closing(database.get_readonly_connection()) as read_connection:
        before_fingerprint = _logical_database_fingerprint(read_connection)
        before_count = int(
            read_connection.execute("SELECT COUNT(*) FROM cpus").fetchone()[0]
        )
        initial_plan, matched_rows, unmatched_rows = _build_update_plan(
            read_connection, preview
        )

    if not initial_plan:
        return PassMarkCSVEnrichmentResult(
            matched_rows=matched_rows,
            unmatched_rows=unmatched_rows,
            updated_rows=0,
            unchanged_rows=matched_rows,
            applied_fields={field: 0 for field in ENRICHABLE_FIELDS},
            cpu_count=before_count,
            backup_path=None,
        )

    timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")  # noqa: UP017 - retain Python 3.10 compatibility
    backup_path = db_path.with_name(
        f"{db_path.name}.pre-passmark-csv-{timestamp}.bak"
    )
    database.backup_database(backup_path)
    _verify_backup(backup_path, before_fingerprint, before_count)

    connection = sqlite3.connect(db_path, timeout=30)
    connection.row_factory = sqlite3.Row
    connection.execute("PRAGMA foreign_keys = ON")
    connection.execute("PRAGMA busy_timeout = 30000")
    applied_fields = {field: 0 for field in ENRICHABLE_FIELDS}
    updated_rows = 0
    unchanged_rows = 0

    try:
        connection.execute("BEGIN IMMEDIATE")
        if _logical_database_fingerprint(connection) != before_fingerprint:
            raise RuntimeError(
                "Database changed after backup; refusing to apply the CSV preview"
            )
        current_plan, current_matched, current_unmatched = _build_update_plan(
            connection, preview
        )
        if (
            current_plan != initial_plan
            or current_matched != matched_rows
            or current_unmatched != unmatched_rows
        ):
            raise RuntimeError(
                "CSV enrichment plan changed after backup; refusing to apply"
            )

        for cpu_id, fields in current_plan.items():
            assignments = [f'"{field}" = ?' for field in fields]
            values = list(fields.values())
            assignments.append('"updated_at" = ?')
            values.extend((datetime.now(timezone.utc).isoformat(), cpu_id))  # noqa: UP017 - retain Python 3.10 compatibility
            connection.execute(
                f'UPDATE cpus SET {", ".join(assignments)} WHERE id = ?',
                values,
            )
            updated_rows += 1
            for field in fields:
                applied_fields[field] += 1

        unchanged_rows = matched_rows - updated_rows
        after_count = int(
            connection.execute("SELECT COUNT(*) FROM cpus").fetchone()[0]
        )
        if after_count != before_count:
            raise sqlite3.DatabaseError("CPU record count changed during CSV enrichment")
        integrity = connection.execute("PRAGMA integrity_check").fetchone()
        if not integrity or integrity[0] != "ok":
            raise sqlite3.DatabaseError(
                f"SQLite integrity check failed before commit: {integrity[0] if integrity else 'no result'}"
            )
        if connection.execute("PRAGMA foreign_key_check").fetchone() is not None:
            raise sqlite3.DatabaseError("Foreign-key check failed before commit")
        connection.commit()
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()

    valid, message = database.verify_database()
    if not valid:
        raise sqlite3.DatabaseError(
            f"Post-apply database verification failed: {message}. "
            f"Verified pre-apply backup is available at {backup_path}"
        )
    with closing(database.get_readonly_connection()) as verify_connection:
        final_count = int(
            verify_connection.execute("SELECT COUNT(*) FROM cpus").fetchone()[0]
        )
    if final_count != before_count:
        raise sqlite3.DatabaseError(
            f"CPU record count changed unexpectedly; backup: {backup_path}"
        )

    return PassMarkCSVEnrichmentResult(
        matched_rows=matched_rows,
        unmatched_rows=unmatched_rows,
        updated_rows=updated_rows,
        unchanged_rows=unchanged_rows,
        applied_fields=applied_fields,
        cpu_count=final_count,
        backup_path=str(backup_path),
    )
