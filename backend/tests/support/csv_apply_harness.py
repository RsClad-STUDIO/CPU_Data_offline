"""Test-only CSV apply harness; never use this module as a production write path.

Path and file-identity checks below are best-effort regression guards, not a
security boundary or a complete TOCTOU defense. Production CSV Apply remains
disabled in the runtime package.
"""
from __future__ import annotations

import os
import sqlite3
import stat
import tempfile
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from cpu_data.application.csv_import import (
    _IMPORT_FIELDS,
    _existing_record_fingerprint,
)
from cpu_data.domain.identity import normalize_cpu_name
from cpu_data.infrastructure import database
from cpu_data.infrastructure.importers.csv_mapper import CSVPreview

_CLEARABLE_FIELDS = frozenset(_IMPORT_FIELDS) - {"name", "processor_type"}


@dataclass(frozen=True, slots=True)
class CSVImportResult:
    inserted: int
    updated: int
    unchanged: int


def _absolute_path_without_links(path: str | Path) -> Path:
    """Best-effort test guard against links; not a production security boundary.

    Check every existing path component with lstat so deterministic link
    cases are rejected in regression tests. The check is not atomic with the
    later SQLite open and cannot eliminate a hostile path-replacement race.
    """
    absolute = Path(os.path.abspath(os.path.expanduser(os.fspath(path))))
    current = Path(absolute.anchor)
    for component in absolute.parts[1:]:
        current = current / component
        info = current.lstat()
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
        # Detect some deterministic path replacements in tests. This does
        # not bind SQLite to the inspected file object and is not complete
        # TOCTOU protection; Python sqlite3 does not expose that native handle.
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
            field: ("INTEGER" if field in {"passmark_score", "thread_mark"} else "TEXT")
            for field in _IMPORT_FIELDS
        },
        "updated_at": "TEXT",
    }
    if not set(expected_cpu_types).issubset(cpu_info):
        raise sqlite3.DatabaseError("Import target CPU schema is incomplete")
    for column, expected_type in expected_cpu_types.items():
        if str(cpu_info[column]["type"]).upper() != expected_type:
            raise sqlite3.DatabaseError("Import target CPU schema has incompatible column types")
    if (
        cpu_info["id"]["pk"] != 1
        or cpu_info["name"]["notnull"] != 1
        or cpu_info["processor_type"]["notnull"] != 1
        or cpu_info["processor_type"]["dflt_value"] != "'unknown'"
    ):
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
                if values.get("processor_type") is None:
                    values["processor_type"] = "unknown"
                now = datetime.now(timezone.utc).isoformat()  # noqa: UP017 - retain Python 3.10 compatibility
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
            params.extend((datetime.now(timezone.utc).isoformat(), existing["id"]))  # noqa: UP017 - retain Python 3.10 compatibility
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
