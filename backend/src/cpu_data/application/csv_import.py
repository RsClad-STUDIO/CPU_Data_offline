"""Read-only CSV import preview use cases."""
from __future__ import annotations

import hashlib
import json
import sqlite3
from collections.abc import Mapping
from contextlib import closing
from dataclasses import replace
from pathlib import Path

from ..domain.cpu import CPURecord
from ..domain.identity import normalize_cpu_name
from ..infrastructure import database
from ..infrastructure.importers.csv_mapper import CSVPreview, preview_csv


def preview_csv_import(
    source: str | Path | bytes | bytearray,
    *,
    encoding: str | None = None,
    delimiter: str = ",",
    column_mapping: Mapping[str, str] | None = None,
    source_name: str | None = None,
    retrieved_at: str | None = None,
    profile: str | None = None,
) -> CSVPreview:
    """Preview a CSV against existing CPU names using a read-only DB connection.

    The database must already exist and contain the current CPU table. This
    function never initializes, migrates, or writes to the database. Provenance
    values are caller-supplied; retrieved_at is not inferred from local time.
    """
    with closing(database.get_readonly_connection()) as connection:
        table_exists = connection.execute(
            "SELECT 1 FROM sqlite_master WHERE type = 'table' AND name = 'cpus'"
        ).fetchone()
        if table_exists is None:
            # Preserve the historical sqlite3.OperationalError contract for
            # databases that exist but have not been initialized.
            connection.execute("SELECT name FROM cpus LIMIT 0")

        available_columns = {
            row["name"] for row in connection.execute("PRAGMA table_info(cpus)")
        }
        # Preview historically supports minimal CPU tables containing only
        # id/name. Capture a stale-write fingerprint only when the complete
        # application schema is present; the test-only apply harness
        # independently validates that full schema before test writes.
        fingerprint_fields = {"id", *_IMPORT_FIELDS, "updated_at"}
        can_fingerprint = fingerprint_fields.issubset(available_columns)
        selected_columns = [
            field for field in ("id", *_IMPORT_FIELDS, "updated_at")
            if field in available_columns
        ]
        if "name" not in selected_columns:
            raise sqlite3.DatabaseError("CPU table is missing the required name column")
        existing_records = connection.execute(
            "SELECT " + ", ".join(selected_columns) + " FROM cpus ORDER BY id"
        ).fetchall()
        existing_aliases = []
        tables = {
            row["name"] for row in connection.execute(
                "SELECT name FROM sqlite_master WHERE type = 'table'"
            )
        }
        if source_name and "cpu_source_aliases" in tables:
            alias_cursor = connection.execute(
                "SELECT a.source_name, c.* FROM cpu_source_aliases a "
                "JOIN cpus c ON c.id = a.cpu_id WHERE a.source = ? "
                "ORDER BY a.alias_id",
                (source_name.strip().casefold(),),
            )
            alias_columns = [column[0] for column in alias_cursor.description]
            existing_aliases = [
                {
                    "source_name": alias[0],
                    "canonical_record": {
                        key: alias[index]
                        for index, key in enumerate(alias_columns)
                        if key != "source_name"
                    },
                }
                for alias in alias_cursor.fetchall()
            ]

    preview = preview_csv(
        source,
        existing_records=existing_records,
        existing_aliases=existing_aliases,
        encoding=encoding,
        delimiter=delimiter,
        column_mapping=column_mapping,
        source_name=source_name,
        retrieved_at=retrieved_at,
        profile=profile,
    )
    existing_by_key = {
        normalize_cpu_name(record["name"]): record
        for record in existing_records
    }
    rows = tuple(
        replace(
            row,
            expected_existing_sha256=(
                _existing_record_fingerprint(
                    existing_by_key[normalize_cpu_name(row.record.name)]
                )
                if can_fingerprint
                else None
            ),
        )
        if row.status == "update" and row.record is not None
        else row
        for row in preview.rows
    )
    return replace(preview, rows=rows)



_IMPORT_FIELDS = tuple(CPURecord.__dataclass_fields__)


def _existing_record_fingerprint(record: Mapping[str, object]) -> str:
    fields = ("id", *_IMPORT_FIELDS, "updated_at")
    snapshot = {field: record[field] for field in fields}
    payload = json.dumps(snapshot, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()
