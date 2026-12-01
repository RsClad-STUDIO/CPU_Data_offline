"""CSV import preview and isolated transactional application use cases."""
from __future__ import annotations

from contextlib import closing
from dataclasses import dataclass, replace
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import sqlite3
import stat
import tempfile
from typing import Mapping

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
        # application schema is present; apply_csv_import independently
        # validates that full schema before any write.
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

    preview = preview_csv(
        source,
        existing_records=existing_records,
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



# The write path requires an explicit database path. It never falls back to
# SETTINGS/DB_PATH and never initializes or migrates the target database.
@dataclass(frozen=True, slots=True)
class CSVImportResult:
    inserted: int
    updated: int
    unchanged: int


_IMPORT_FIELDS = tuple(CPURecord.__dataclass_fields__)
_CLEARABLE_FIELDS = frozenset(_IMPORT_FIELDS) - {"name"}


def _existing_record_fingerprint(record: Mapping[str, object]) -> str:
    fields = ("id", *_IMPORT_FIELDS, "updated_at")
    snapshot = {field: record[field] for field in fields}
    payload = json.dumps(snapshot, sort_keys=True, separators=(",", ":"), ensure_ascii=False)
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _absolute_path_without_links(path: str | Path) -> Path:
    """Return an absolute lexical path, rejecting symlinks and reparse points.

    Check every existing path component with lstat so links inside the
    temporary root are rejected too. This is defense in depth; it does not
    provide an atomic guarantee against a hostile process changing the path.
    """
    absolute = Path(os.path.abspath(os.path.expanduser(os.fspath(path))))
    current = Path(absolute.anchor)
    for component in absolute.parts[1:]:
        current = current / component
        try:
            info = current.lstat()
        except FileNotFoundError:
            raise
        attributes = getattr(info, "st_file_attributes", 0)
        is_reparse_point = bool(attributes & 0x400)
        if stat.S_ISLNK(info.st_mode) or is_reparse_point:
            raise ValueError(
                "CSV import writes are restricted to temporary SQLite databases "
                "(symbolic links and reparse points are not allowed)"
            )
    return absolute


def _temporary_database_identity(path: Path) -> tuple[int, int]:
    """Return a verifiable identity for a regular, single-link SQLite file."""
    try:
        info = path.lstat()
    except OSError as error:
        raise ValueError(
            "Could not verify the temporary SQLite database file identity"
        ) from error
    if not stat.S_ISREG(info.st_mode):
        raise ValueError(
            "CSV import writes are restricted to existing regular SQLite files"
        )
    if info.st_nlink != 1:
        raise ValueError(
            "CSV import writes are restricted to unlinked temporary SQLite databases"
        )
    inode = getattr(info, "st_ino", 0)
    if not inode:
        raise ValueError(
            "Could not verify the temporary SQLite database file identity"
        )
    return info.st_dev, inode


def _open_existing_import_database(database_path: str | Path) -> sqlite3.Connection:
    path = Path(os.path.abspath(os.path.expanduser(os.fspath(database_path))))
    configured_path = Path(
        os.path.abspath(os.path.expanduser(os.fspath(database.DB_PATH)))
    )
    if os.path.normcase(str(path)) == os.path.normcase(str(configured_path)):
        raise ValueError("CSV import writes are disabled for the configured application database")

    temporary_root = Path(
        os.path.abspath(os.path.expanduser(tempfile.gettempdir()))
    )
    try:
        common_path = os.path.commonpath((str(path), str(temporary_root)))
    except ValueError as error:
        raise ValueError(
            "CSV import writes are restricted to temporary SQLite databases"
        ) from error
    if os.path.normcase(common_path) != os.path.normcase(str(temporary_root)):
        raise ValueError("CSV import writes are restricted to temporary SQLite databases")

    # Reject links in every component before resolving or opening the target.
    path = _absolute_path_without_links(path)
    if configured_path.is_file() and os.path.samefile(path, configured_path):
        raise ValueError("CSV import writes are disabled for the configured application database")

    before_identity = _temporary_database_identity(path)
    connection = sqlite3.connect(
        path.as_uri() + "?mode=rw",
        uri=True,
        timeout=30,
    )
    try:
        # Detect a path replacement that remains in place while SQLite opens
        # the database. This does not eliminate the residual TOCTOU window:
        # SQLite's native file handle is not exposed by Python's public API.
        _absolute_path_without_links(path)
        after_identity = _temporary_database_identity(path)
        if after_identity != before_identity:
            raise ValueError(
                "Temporary SQLite database file changed while opening; refusing CSV import"
            )
        connection.row_factory = sqlite3.Row
        connection.execute("PRAGMA foreign_keys = ON")
        connection.execute("PRAGMA busy_timeout = 30000")
        return connection
    except Exception:
        connection.close()
        raise


def _validate_import_schema(connection: sqlite3.Connection) -> None:
    tables = {
        row[0]
        for row in connection.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table'"
        )
    }
    if not {"cpus", "meta"}.issubset(tables):
        raise sqlite3.DatabaseError("Import target is missing required tables")

    cpu_info = {
        row["name"]: row for row in connection.execute("PRAGMA table_info(cpus)")
    }
    expected_cpu_types = {
        "id": "INTEGER",
        "name": "TEXT",
        "name_key": "TEXT",
        **{
            field: ("INTEGER" if field == "passmark_score" else "TEXT")
            for field in _IMPORT_FIELDS
        },
        "updated_at": "TEXT",
    }
    if not set(expected_cpu_types).issubset(cpu_info):
        raise sqlite3.DatabaseError("Import target CPU schema is incomplete")
    for column, expected_type in expected_cpu_types.items():
        if str(cpu_info[column]["type"]).upper() != expected_type:
            raise sqlite3.DatabaseError("Import target CPU schema has incompatible column types")
    if cpu_info["id"]["pk"] != 1 or cpu_info["name"]["notnull"] != 1:
        raise sqlite3.DatabaseError("Import target CPU schema has incompatible key constraints")

    meta_info = {
        row["name"]: row for row in connection.execute("PRAGMA table_info(meta)")
    }
    if not {"key", "value"}.issubset(meta_info):
        raise sqlite3.DatabaseError("Import target metadata schema is incomplete")
    if (
        str(meta_info["key"]["type"]).upper() != "TEXT"
        or str(meta_info["value"]["type"]).upper() != "TEXT"
        or meta_info["key"]["pk"] != 1
    ):
        raise sqlite3.DatabaseError("Import target metadata schema is incompatible")

    version = connection.execute(
        "SELECT value FROM meta WHERE key = 'schema_version'"
    ).fetchone()
    if version is None or str(version["value"]) != str(database.SCHEMA_VERSION):
        raise sqlite3.DatabaseError("Import target schema version is unsupported")

    unique_name_key = False
    for index in connection.execute("PRAGMA index_list('cpus')"):
        if not index["unique"] or index["partial"]:
            continue
        index_name = str(index["name"]).replace('"', '""')
        indexed_columns = [
            row["name"]
            for row in connection.execute(f'PRAGMA index_info("{index_name}")')
        ]
        if indexed_columns == ["name_key"]:
            unique_name_key = True
            break
    if not unique_name_key:
        raise sqlite3.DatabaseError("Import target is missing the unique CPU identity index")

    for row in connection.execute("SELECT name, name_key FROM cpus"):
        try:
            expected_key = normalize_cpu_name(row["name"])
        except ValueError as error:
            raise sqlite3.DatabaseError("Import target contains an invalid CPU name") from error
        if row["name_key"] != expected_key:
            raise sqlite3.DatabaseError("Import target contains an inconsistent CPU identity key")


def apply_csv_import(
    preview: CSVPreview,
    *,
    database_path: str | Path,
) -> CSVImportResult:
    """Atomically apply a validated preview to an explicitly selected SQLite file.

    The caller must supply an existing, initialized database path. This
    function does not use the application's configured DB_PATH, create a
    database, run migrations, or fetch external data. Blank values preserve
    existing fields; clear_fields explicitly sets selected fields to NULL.
    Any invalid/stale row or SQL error rolls the entire batch back.
    """
    if not isinstance(preview, CSVPreview):
        raise TypeError("preview must be a CSVPreview")

    rejected = [
        row for row in preview.rows
        if row.status not in {"new", "update"} or row.record is None or row.errors
    ]
    if rejected:
        raise ValueError("CSV preview contains ambiguous or invalid rows")
    if any(
        row.status == "update" and row.expected_existing_sha256 is None
        for row in preview.rows
    ):
        raise ValueError("CSV preview is missing the existing-record snapshot; create a fresh preview")

    seen_keys: set[str] = set()
    for row in preview.rows:
        if row.record is None:
            raise ValueError("CSV preview row has no CPU record")
        key = normalize_cpu_name(row.record.name)
        if key in seen_keys:
            raise ValueError("CSV preview contains duplicate normalized CPU names")
        seen_keys.add(key)
        invalid_clear_fields = set(row.clear_fields) - _CLEARABLE_FIELDS
        if invalid_clear_fields:
            raise ValueError(
                "CSV preview contains unsupported clear fields: "
                + ", ".join(sorted(invalid_clear_fields))
            )

    connection = _open_existing_import_database(database_path)
    inserted = updated = unchanged = 0
    try:
        connection.execute("BEGIN IMMEDIATE")
        _validate_import_schema(connection)

        for row in preview.rows:
            record = row.record
            assert record is not None
            values = record.to_mapping()
            name_key = normalize_cpu_name(record.name)
            existing = connection.execute(
                "SELECT id, " + ", ".join(_IMPORT_FIELDS) + ", updated_at"
                + " FROM cpus WHERE name_key = ?",
                (name_key,),
            ).fetchone()

            if row.status == "new":
                if existing is not None:
                    raise ValueError(
                        f"CSV preview is stale; CPU already exists: {record.name}"
                    )
                columns = ("name_key", *_IMPORT_FIELDS, "updated_at")
                now = datetime.now(timezone.utc).isoformat()
                placeholders = ", ".join("?" for _ in columns)
                connection.execute(
                    f"INSERT INTO cpus ({', '.join(columns)}) "
                    f"VALUES ({placeholders})",
                    (name_key, *(values[field] for field in _IMPORT_FIELDS), now),
                )
                inserted += 1
                continue

            if existing is None:
                raise ValueError(
                    f"CSV preview is stale; CPU no longer exists: {record.name}"
                )
            if _existing_record_fingerprint(existing) != row.expected_existing_sha256:
                raise ValueError(
                    f"CSV preview is stale; existing CPU changed after preview: {record.name}"
                )

            target = {"name": record.name}
            for field in _IMPORT_FIELDS:
                if field == "name":
                    continue
                if field in row.clear_fields:
                    target[field] = None
                elif values[field] is not None:
                    target[field] = values[field]
                else:
                    target[field] = existing[field]

            changed = any(existing[field] != value for field, value in target.items())
            if not changed:
                unchanged += 1
                continue

            assignments = [f"{field} = ?" for field in target]
            params = list(target.values())
            assignments.append("updated_at = ?")
            params.extend((datetime.now(timezone.utc).isoformat(), existing["id"]))
            connection.execute(
                f"UPDATE cpus SET {', '.join(assignments)} WHERE id = ?",
                params,
            )
            updated += 1

        connection.commit()
        return CSVImportResult(
            inserted=inserted,
            updated=updated,
            unchanged=unchanged,
        )
    except Exception:
        connection.rollback()
        raise
    finally:
        connection.close()
