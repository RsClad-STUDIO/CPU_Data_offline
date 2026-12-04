"""SQLite persistence layer for CPU records; public functions remain CLI-compatible."""
from __future__ import annotations

import os
import re
import sqlite3
import tempfile
from contextlib import closing, contextmanager
from datetime import datetime, timezone
from pathlib import Path

from ..config import SETTINGS
from ..domain.cpu import PROCESSOR_TYPES
from ..domain.identity import normalize_cpu_name
from ..domain.missing_values import normalize_optional_text

PROJECT_ROOT = os.fspath(SETTINGS.project_root)
DB_PATH = SETTINGS.db_path
SCHEMA_VERSION = 5
CPU_COLUMNS = (
    "name", "brand", "family", "cores", "threads", "base_clock",
    "boost_clock", "tdp", "socket", "process", "memory_support",
    "igpu", "passmark_score", "source_url", "processor_type",
    "number_of_sockets", "price", "cpu_value", "thread_mark",
    "thread_value", "power_perf", "test_date", "category", "updated_at",
)
INSERT_COLUMNS = (
    "name", "name_key", "brand", "family", "cores", "threads",
    "base_clock", "boost_clock", "tdp", "socket", "process",
    "memory_support", "igpu", "passmark_score", "source_url", "processor_type",
    "number_of_sockets", "price", "cpu_value", "thread_mark",
    "thread_value", "power_perf", "test_date", "category", "updated_at",
)


def get_connection() -> sqlite3.Connection:
    """Create a configured connection. Internal callers close it in _connection."""
    directory = os.path.dirname(DB_PATH)
    if directory:
        os.makedirs(directory, exist_ok=True)
    conn = sqlite3.connect(DB_PATH, timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA busy_timeout = 30000")
    return conn


@contextmanager
def _connection():
    conn = get_connection()
    try:
        with conn:
            yield conn
    finally:
        conn.close()


def get_readonly_connection() -> sqlite3.Connection:
    """Open an existing database in read-only mode; never create paths or files."""
    path = Path(DB_PATH).expanduser().resolve()
    if not path.is_file():
        raise FileNotFoundError(path)
    conn = sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA busy_timeout = 30000")
    return conn


@contextmanager
def _readonly_connection():
    conn = get_readonly_connection()
    try:
        yield conn
    finally:
        conn.close()


def _columns(conn, table):
    return {row["name"] for row in conn.execute(f"PRAGMA table_info({table})")}


def _create_archive(conn):
    conn.execute("""
        CREATE TABLE IF NOT EXISTS cpus_duplicate_archive (
            archive_id INTEGER PRIMARY KEY AUTOINCREMENT,
            original_id INTEGER NOT NULL, archived_at TEXT NOT NULL,
            name TEXT NOT NULL, name_key TEXT, brand TEXT, family TEXT,
            cores TEXT, threads TEXT, base_clock TEXT, boost_clock TEXT,
            tdp TEXT, socket TEXT, process TEXT, memory_support TEXT,
            igpu TEXT, passmark_score INTEGER, source_url TEXT,
            number_of_sockets TEXT, price TEXT, cpu_value TEXT, thread_mark INTEGER,
            thread_value TEXT, power_perf TEXT, test_date TEXT, category TEXT,
            processor_type TEXT NOT NULL DEFAULT 'unknown'
                CHECK(processor_type IN ('cpu', 'soc', 'apu', 'accelerator', 'unknown')),
            updated_at TEXT
        )
    """)
    if "processor_type" not in _columns(conn, "cpus_duplicate_archive"):
        conn.execute(
            "ALTER TABLE cpus_duplicate_archive ADD COLUMN processor_type TEXT NOT NULL DEFAULT 'unknown' "
            "CHECK(processor_type IN ('cpu', 'soc', 'apu', 'accelerator', 'unknown'))"
        )


def _create_source_aliases(conn):
    conn.execute("""
        CREATE TABLE IF NOT EXISTS cpu_source_aliases (
            alias_id INTEGER PRIMARY KEY AUTOINCREMENT,
            cpu_id INTEGER NOT NULL REFERENCES cpus(id) ON DELETE CASCADE,
            source TEXT NOT NULL, source_name TEXT NOT NULL, source_name_key TEXT NOT NULL,
            source_record_id TEXT, source_url TEXT,
            first_seen_at TEXT NOT NULL, last_seen_at TEXT NOT NULL,
            UNIQUE(source, source_name_key)
        )
    """)
    conn.execute(
        "CREATE UNIQUE INDEX IF NOT EXISTS ux_cpu_source_alias_record "
        "ON cpu_source_aliases(source, source_record_id) WHERE source_record_id IS NOT NULL"
    )
    conn.execute("CREATE INDEX IF NOT EXISTS idx_cpu_source_alias_cpu ON cpu_source_aliases(cpu_id)")


def _timestamp_key(value):
    if not value:
        return 0.0
    try:
        value = value.removesuffix("Z")
        parsed = datetime.fromisoformat(value)
        if parsed.tzinfo is None:
            parsed = datetime(
                parsed.year,
                parsed.month,
                parsed.day,
                parsed.hour,
                parsed.minute,
                parsed.second,
                parsed.microsecond,
                tzinfo=timezone.utc,  # noqa: UP017 - retain Python 3.10 compatibility
            )
        return parsed.timestamp()
    except (TypeError, ValueError, OverflowError):
        return 0.0


def _completeness(row):
    count = sum(row[c] not in (None, "") for c in CPU_COLUMNS if c != "updated_at")
    return count, _timestamp_key(row["updated_at"]), -int(row["id"])


def _merge(rows):
    ordered = sorted(rows, key=_completeness, reverse=True)
    merged = {c: ordered[0][c] for c in CPU_COLUMNS}
    for row in ordered[1:]:
        for column in CPU_COLUMNS:
            if (
                column != "updated_at"
                and merged[column] in (None, "")
                and row[column] not in (None, "")
            ):
                merged[column] = row[column]
    for score_field in ("passmark_score", "thread_mark"):
        scored = [r for r in rows if r[score_field] is not None]
        if scored:
            newest = max(scored, key=lambda r: (_timestamp_key(r["updated_at"]), -int(r["id"])))
            merged[score_field] = newest[score_field]
    known_types = {r["processor_type"] for r in rows if r["processor_type"] != "unknown"}
    merged["processor_type"] = next(iter(known_types)) if len(known_types) == 1 else "unknown"
    dates = [r["updated_at"] for r in rows if r["updated_at"]]
    if dates:
        merged["updated_at"] = max(dates, key=_timestamp_key)
    return merged



_OPTIONAL_CPU_TEXT_COLUMNS = (
    "brand", "family", "cores", "threads", "base_clock", "boost_clock",
    "tdp", "socket", "process", "memory_support", "igpu", "source_url",
    "number_of_sockets", "price", "cpu_value", "thread_value",
    "power_perf", "test_date", "category",
)


def _migrate_passmark_csv_columns(conn):
    """Add all PassMark CSV columns without changing existing values."""
    declarations = {
        "number_of_sockets": "TEXT", "price": "TEXT", "cpu_value": "TEXT",
        "thread_mark": "INTEGER", "thread_value": "TEXT", "power_perf": "TEXT",
        "test_date": "TEXT", "category": "TEXT",
    }
    for table in ("cpus", "cpus_duplicate_archive"):
        available = _columns(conn, table)
        for column, sql_type in declarations.items():
            if column not in available:
                conn.execute(f'ALTER TABLE "{table}" ADD COLUMN "{column}" {sql_type}')
                available.add(column)


def _migrate_missing_values(conn):
    """Convert legacy textual missing-value sentinels to SQL NULL."""
    tables = {
        row[0] for row in conn.execute(
            "SELECT name FROM sqlite_master WHERE type = 'table'"
        )
    }
    for table, id_column in (("cpus", "id"), ("cpus_duplicate_archive", "archive_id")):
        if table not in tables:
            continue
        available = _columns(conn, table)
        fields = [field for field in _OPTIONAL_CPU_TEXT_COLUMNS if field in available]
        if not fields:
            continue
        escaped_fields = ", ".join(f'"{field}"' for field in fields)
        rows = conn.execute(
            f'SELECT "{id_column}", {escaped_fields} FROM "{table}"'
        ).fetchall()
        for row in rows:
            updates = {
                field: None
                for index, field in enumerate(fields, start=1)
                if row[index] is not None
                and normalize_optional_text(row[index]) is None
            }
            if updates:
                assignments = ", ".join(f'"{field}" = ?' for field in updates)
                conn.execute(
                    f'UPDATE "{table}" SET {assignments} WHERE "{id_column}" = ?',
                    (*updates.values(), row[0]),
                )


def _migrate_name_key(conn):
    if "name_key" not in _columns(conn, "cpus"):
        conn.execute("ALTER TABLE cpus ADD COLUMN name_key TEXT")
    # Backfill only missing or stale keys. A current schema no longer incurs
    # one UPDATE per CPU every time init_db() is called.
    rows = conn.execute(
        "SELECT id, name, name_key FROM cpus ORDER BY id"
    ).fetchall()
    for row in rows:
        key = (
            normalize_cpu_name(row["name"])
            if row["name"] and row["name"].strip()
            else f"__legacy_id__:{row['id']}"
        )
        if row["name_key"] != key:
            conn.execute(
                "UPDATE cpus SET name_key = ? WHERE id = ?",
                (key, row["id"]),
            )

    duplicates = conn.execute("""
        SELECT name_key FROM cpus GROUP BY name_key HAVING COUNT(*) > 1
    """).fetchall()
    _create_archive(conn)
    archive_columns = (
        "original_id", "archived_at", "name", "name_key", "brand", "family",
        "cores", "threads", "base_clock", "boost_clock", "tdp", "socket",
        "process", "memory_support", "igpu", "passmark_score", "source_url", "processor_type",
        "number_of_sockets", "price", "cpu_value", "thread_mark", "thread_value",
        "power_perf", "test_date", "category", "updated_at",
    )
    archive_sql = (
        f"INSERT INTO cpus_duplicate_archive ({', '.join(archive_columns)}) "
        f"VALUES ({', '.join('?' for _ in archive_columns)})"
    )
    for item in duplicates:
        group = conn.execute(
            "SELECT * FROM cpus WHERE name_key = ? ORDER BY id",
            (item["name_key"],),
        ).fetchall()
        merged = _merge(group)
        survivor = max(group, key=_completeness)["id"]
        archived_at = datetime.now(timezone.utc).isoformat()  # noqa: UP017 - retain Python 3.10 compatibility
        for row in group:
            if row["id"] == survivor:
                continue
            conn.execute(archive_sql, (
                row["id"], archived_at, row["name"], row["name_key"], row["brand"],
                row["family"], row["cores"], row["threads"], row["base_clock"],
                row["boost_clock"], row["tdp"], row["socket"], row["process"],
                row["memory_support"], row["igpu"], row["passmark_score"],
                row["source_url"], row["processor_type"], row["number_of_sockets"],
                row["price"], row["cpu_value"], row["thread_mark"], row["thread_value"],
                row["power_perf"], row["test_date"], row["category"], row["updated_at"],
            ))
            conn.execute("DELETE FROM cpus WHERE id = ?", (row["id"],))
        conn.execute(
            "UPDATE cpus SET " + ", ".join(f"{c} = ?" for c in CPU_COLUMNS) + " WHERE id = ?",
            tuple(merged[c] for c in CPU_COLUMNS) + (survivor,),
        )
    conn.execute("CREATE UNIQUE INDEX IF NOT EXISTS ux_cpus_name_key ON cpus(name_key)")


def _backup_to_path(source: sqlite3.Connection, destination: Path) -> None:
    """Write a SQLite online backup to a new temporary destination file."""
    destination_connection = sqlite3.connect(destination)
    try:
        source.backup(destination_connection)
    finally:
        destination_connection.close()


def backup_database(destination) -> Path:
    """Create and validate a backup, publishing it atomically without overwrite."""
    target = Path(destination).expanduser().resolve()
    source_path = Path(DB_PATH).expanduser().resolve()
    if target == source_path:
        raise ValueError("Backup destination must differ from the active database")
    if not source_path.is_file():
        raise FileNotFoundError(source_path)
    target.parent.mkdir(parents=True, exist_ok=True)
    if target.exists():
        raise FileExistsError(target)

    descriptor, temporary_name = tempfile.mkstemp(
        prefix=f".{target.name}.", suffix=".tmp", dir=target.parent
    )
    os.close(descriptor)
    temporary = Path(temporary_name)
    try:
        with _connection() as source:
            _backup_to_path(source, temporary)

        # Validate the completed temporary backup before publishing it.
        with closing(sqlite3.connect(
            temporary.as_uri() + "?mode=ro", uri=True
        )) as verification:
            result = verification.execute("PRAGMA integrity_check").fetchone()
            if not result or result[0] != "ok":
                raise sqlite3.DatabaseError(
                    f"Backup integrity check failed: {result[0] if result else 'no result'}"
                )

        # A same-directory hard link is an atomic create-if-absent operation.
        # Unlike os.replace(), it cannot overwrite a destination created by
        # another process after the initial existence check.
        os.link(temporary, target)
        return target
    finally:
        try:
            temporary.unlink()
        except FileNotFoundError:
            pass


def verify_database() -> tuple[bool, str]:
    """Validate SQLite integrity and the complete application schema read-only."""
    path = Path(DB_PATH).expanduser().resolve()
    if not path.is_file():
        return False, "database_not_found"

    uri = path.as_uri() + "?mode=ro"
    try:
        with closing(sqlite3.connect(uri, uri=True)) as conn:
            conn.row_factory = sqlite3.Row
            integrity = conn.execute("PRAGMA integrity_check").fetchone()
            message = integrity[0] if integrity else "no_result"
            if message != "ok":
                return False, message

            tables = {
                row[0] for row in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='table'"
                )
            }
            if not {"cpus", "meta"}.issubset(tables):
                return False, "schema_missing"

            cpu_info = {
                row["name"]: row
                for row in conn.execute("PRAGMA table_info(cpus)")
            }
            expected_cpu_types = {
                "id": "INTEGER",
                "name": "TEXT",
                "name_key": "TEXT",
                "brand": "TEXT",
                "family": "TEXT",
                "cores": "TEXT",
                "threads": "TEXT",
                "base_clock": "TEXT",
                "boost_clock": "TEXT",
                "tdp": "TEXT",
                "socket": "TEXT",
                "process": "TEXT",
                "memory_support": "TEXT",
                "igpu": "TEXT",
                "passmark_score": "INTEGER",
                "source_url": "TEXT",
                "processor_type": "TEXT",
                "number_of_sockets": "TEXT",
                "price": "TEXT",
                "cpu_value": "TEXT",
                "thread_mark": "INTEGER",
                "thread_value": "TEXT",
                "power_perf": "TEXT",
                "test_date": "TEXT",
                "category": "TEXT",
                "updated_at": "TEXT",
            }
            if not set(expected_cpu_types).issubset(cpu_info):
                return False, "schema_invalid"
            for column, expected_type in expected_cpu_types.items():
                if str(cpu_info[column]["type"]).upper() != expected_type:
                    return False, "schema_invalid"
            if (
                cpu_info["id"]["pk"] != 1
                or cpu_info["name"]["notnull"] != 1
                or cpu_info["processor_type"]["notnull"] != 1
                or cpu_info["processor_type"]["dflt_value"] != "'unknown'"
            ):
                return False, "schema_invalid"

            type_sql_row = conn.execute(
                "SELECT sql FROM sqlite_master WHERE type='table' AND name='cpus'"
            ).fetchone()
            type_sql = type_sql_row[0] if type_sql_row else ""
            # SQLite column collations affect CHECK comparisons. In particular,
            # NOCASE would permit values such as "CPU" despite the exact literal
            # allow-list below. The current cpus schema defines no collations.
            if re.search(r"\bCOLLATE\b", type_sql, flags=re.IGNORECASE):
                return False, "schema_invalid"
            check_expressions = re.findall(
                r"CHECK\s*\(\s*processor_type\s+IN\s*\(([^()]*)\)\s*\)",
                type_sql,
                flags=re.IGNORECASE,
            )
            if len(check_expressions) != 1:
                return False, "schema_invalid"
            check_values_sql = check_expressions[0]
            if not re.fullmatch(
                r"\s*'(?:''|[^'])*'(?:\s*,\s*'(?:''|[^'])*')*\s*",
                check_values_sql,
            ):
                return False, "schema_invalid"
            check_values = re.findall(r"'((?:''|[^'])*)'", check_values_sql)
            if len(check_values) != len(PROCESSOR_TYPES) or {
                value.replace("''", "'") for value in check_values
            } != set(PROCESSOR_TYPES):
                return False, "schema_invalid"

            if "cpu_source_aliases" not in tables:
                return False, "schema_invalid"
            expected_alias_columns = {
                "alias_id": ("INTEGER", 0, 1),
                "cpu_id": ("INTEGER", 1, 0),
                "source": ("TEXT", 1, 0),
                "source_name": ("TEXT", 1, 0),
                "source_name_key": ("TEXT", 1, 0),
                "source_record_id": ("TEXT", 0, 0),
                "source_url": ("TEXT", 0, 0),
                "first_seen_at": ("TEXT", 1, 0),
                "last_seen_at": ("TEXT", 1, 0),
            }
            alias_info = {
                row["name"]: row
                for row in conn.execute("PRAGMA table_info(cpu_source_aliases)")
            }
            if set(alias_info) != set(expected_alias_columns):
                return False, "schema_invalid"
            for column, (expected_type, expected_notnull, expected_pk) in expected_alias_columns.items():
                info = alias_info[column]
                if (
                    str(info["type"]).upper() != expected_type
                    or info["notnull"] != expected_notnull
                    or info["pk"] != expected_pk
                    or info["dflt_value"] is not None
                ):
                    return False, "schema_invalid"

            foreign_keys = list(conn.execute("PRAGMA foreign_key_list(cpu_source_aliases)"))
            if len(foreign_keys) != 1:
                return False, "schema_invalid"
            foreign_key = foreign_keys[0]
            if (
                foreign_key["table"] != "cpus"
                or foreign_key["from"] != "cpu_id"
                or foreign_key["to"] != "id"
                or foreign_key["on_update"].upper() != "NO ACTION"
                or foreign_key["on_delete"].upper() != "CASCADE"
                or foreign_key["match"].upper() != "NONE"
            ):
                return False, "schema_invalid"

            # integrity_check does not report foreign-key violations. Check
            # existing rows explicitly because databases may have been written
            # by connections that did not enable PRAGMA foreign_keys.
            if conn.execute("PRAGMA foreign_key_check").fetchone() is not None:
                return False, "foreign_key_violation"

            alias_unique = False
            alias_record_unique = False
            for index in conn.execute("PRAGMA index_list('cpu_source_aliases')"):
                if not index["unique"]:
                    continue
                escaped = str(index["name"]).replace('"', '""')
                indexed = [
                    row["name"] for row in conn.execute(f'PRAGMA index_info("{escaped}")')
                ]
                index_sql_row = conn.execute(
                    "SELECT sql FROM sqlite_master WHERE type='index' AND name = ?",
                    (index["name"],),
                ).fetchone()
                index_sql = " ".join((index_sql_row[0] or "").lower().split()) if index_sql_row else ""
                if indexed == ["source", "source_name_key"] and not index["partial"]:
                    alias_unique = True
                if (
                    indexed == ["source", "source_record_id"]
                    and index["partial"]
                    and re.search(
                        r"\bwhere\s+source_record_id\s+is\s+not\s+null\s*$",
                        index_sql,
                        flags=re.IGNORECASE,
                    )
                ):
                    alias_record_unique = True
            if not alias_unique or not alias_record_unique:
                return False, "schema_invalid"
            invalid_types = conn.execute(
                "SELECT 1 FROM cpus WHERE processor_type NOT IN "
                "('cpu', 'soc', 'apu', 'accelerator', 'unknown') LIMIT 1"
            ).fetchone()
            if invalid_types:
                return False, "schema_invalid"

            meta_info = {
                row["name"]: row
                for row in conn.execute("PRAGMA table_info(meta)")
            }
            if not {"key", "value"}.issubset(meta_info):
                return False, "schema_invalid"
            if (
                str(meta_info["key"]["type"]).upper() != "TEXT"
                or str(meta_info["value"]["type"]).upper() != "TEXT"
                or meta_info["key"]["pk"] != 1
            ):
                return False, "schema_invalid"

            version_row = conn.execute(
                "SELECT value FROM meta WHERE key = 'schema_version'"
            ).fetchone()
            if version_row is None:
                return False, "schema_version_missing"
            try:
                schema_version = int(version_row[0])
            except (TypeError, ValueError):
                return False, "schema_version_invalid"
            if schema_version != SCHEMA_VERSION:
                return False, "schema_version_unsupported"

            has_unique_name_key = False
            for index in conn.execute("PRAGMA index_list('cpus')"):
                if not index["unique"] or index["partial"]:
                    continue
                escaped_name = str(index["name"]).replace('"', '""')
                indexed_columns = [
                    row["name"]
                    for row in conn.execute(
                        f'PRAGMA index_info("{escaped_name}")'
                    )
                ]
                if indexed_columns == ["name_key"]:
                    has_unique_name_key = True
                    break
            if not has_unique_name_key:
                return False, "schema_unique_index_missing"

            invalid_keys = conn.execute(
                "SELECT 1 FROM cpus "
                "WHERE name_key IS NULL OR name_key = '' LIMIT 1"
            ).fetchone()
            if invalid_keys:
                return False, "schema_name_key_invalid"

            return True, "ok"
    except sqlite3.DatabaseError as error:
        return False, str(error)


def _read_schema_version():
    path = Path(DB_PATH)
    if not path.exists():
        return None
    with closing(sqlite3.connect(path)) as conn:
        has_meta = conn.execute(
            "SELECT 1 FROM sqlite_master WHERE type='table' AND name='meta'"
        ).fetchone()
        if not has_meta:
            return None
        row = conn.execute(
            "SELECT value FROM meta WHERE key = 'schema_version'"
        ).fetchone()
        if row is None:
            return None
        try:
            version = int(row[0])
        except (TypeError, ValueError) as error:
            raise RuntimeError(
                "Database schema_version is invalid; refusing automatic migration."
            ) from error
        if version < 0:
            raise RuntimeError(
                "Database schema_version is negative; refusing automatic migration."
            )
        return version


def _backup_before_schema_upgrade():
    path = Path(DB_PATH)
    if not path.exists():
        return None
    version = _read_schema_version()
    if version is not None and version > SCHEMA_VERSION:
        raise RuntimeError(
            f"Database schema version {version} is newer than supported version {SCHEMA_VERSION}"
        )
    if version == SCHEMA_VERSION:
        valid, message = verify_database()
        if not valid:
            raise RuntimeError(
                "Existing schema failed validation; refusing automatic "
                f"modification: {message}. Back up the database before repairing it."
            )
        return None

    timestamp = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")  # noqa: UP017 - retain Python 3.10 compatibility
    destination = path.with_name(f"{path.name}.pre-v{SCHEMA_VERSION}-{timestamp}.bak")
    return backup_database(destination)


def init_db():
    """Create tables and apply an idempotent, data-preserving migration."""
    migration_backup = _backup_before_schema_upgrade()
    with _connection() as conn:
        conn.execute("BEGIN IMMEDIATE")
        conn.execute("""
            CREATE TABLE IF NOT EXISTS cpus (
                id INTEGER PRIMARY KEY AUTOINCREMENT, name TEXT NOT NULL,
                brand TEXT, family TEXT, cores TEXT, threads TEXT,
                base_clock TEXT, boost_clock TEXT, tdp TEXT, socket TEXT,
                process TEXT, memory_support TEXT, igpu TEXT,
                passmark_score INTEGER, source_url TEXT,
                processor_type TEXT NOT NULL DEFAULT 'unknown' CHECK(processor_type IN ('cpu', 'soc', 'apu', 'accelerator', 'unknown')),
                number_of_sockets TEXT, price TEXT, cpu_value TEXT, thread_mark INTEGER,
                thread_value TEXT, power_perf TEXT, test_date TEXT, category TEXT,
                updated_at TEXT DEFAULT (datetime('now'))
            )
        """)
        conn.execute("CREATE TABLE IF NOT EXISTS meta (key TEXT PRIMARY KEY, value TEXT)")
        conn.execute("CREATE INDEX IF NOT EXISTS idx_name ON cpus(name)")
        if "processor_type" not in _columns(conn, "cpus"):
            conn.execute("ALTER TABLE cpus ADD COLUMN processor_type TEXT NOT NULL DEFAULT 'unknown' CHECK(processor_type IN ('cpu', 'soc', 'apu', 'accelerator', 'unknown'))")
        _create_archive(conn)
        _migrate_passmark_csv_columns(conn)
        _create_source_aliases(conn)
        _migrate_missing_values(conn)
        _migrate_name_key(conn)
        conn.execute(
            "INSERT INTO meta(key, value) VALUES('schema_version', ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (str(SCHEMA_VERSION),),
        )
        if migration_backup is not None:
            conn.execute(
                "INSERT INTO meta(key, value) VALUES('last_migration_backup', ?) "
                "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
                (str(migration_backup),),
            )


def search_cpus(query: str, limit: int = 20, processor_type: str | None = None):
    if not isinstance(query, str):
        raise TypeError("query must be a string")
    if not isinstance(limit, int) or limit < 1:
        raise ValueError("limit must be a positive integer")
    if processor_type is not None and processor_type not in PROCESSOR_TYPES:
        raise ValueError("Unsupported processor_type")
    escaped = query.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    with _readonly_connection() as conn:
        sql = """
            SELECT * FROM cpus
            WHERE name LIKE ? ESCAPE '\\'
        """
        params = [f"%{escaped}%"]
        if processor_type is not None:
            sql += " AND processor_type = ?"
            params.append(processor_type)
        sql += """
            ORDER BY CASE WHEN name LIKE ? ESCAPE '\\' THEN 0 ELSE 1 END,
                     passmark_score IS NULL ASC, passmark_score DESC
            LIMIT ?
        """
        params.extend((f"{escaped}%", limit))
        return conn.execute(sql, params).fetchall()


def get_cpu_by_name(name: str):
    """Return the CPU with the exact canonical identity key, or None."""
    name_key = normalize_cpu_name(name)
    with _readonly_connection() as conn:
        columns = {
            row["name"] for row in conn.execute("PRAGMA table_info(cpus)")
        }
        if "name_key" in columns:
            return conn.execute(
                "SELECT * FROM cpus WHERE name_key = ?",
                (name_key,),
            ).fetchone()

        # Read-only compatibility for pre-name_key databases. Current schema
        # uses the indexed lookup above; legacy files are scanned only until
        # their normal migration adds the canonical identity column.
        for row in conn.execute("SELECT * FROM cpus"):
            try:
                if normalize_cpu_name(row["name"]) == name_key:
                    return row
            except ValueError:
                continue
        return None


def get_cpu_by_id(cpu_id: int):
    with _readonly_connection() as conn:
        return conn.execute("SELECT * FROM cpus WHERE id = ?", (cpu_id,)).fetchone()


def _prepare(data):
    if not isinstance(data, dict):
        raise TypeError("CPU record must be a dictionary")
    name = data.get("name")
    record = {c: data.get(c) for c in INSERT_COLUMNS}
    record["name"] = name.strip() if isinstance(name, str) else name
    record["name_key"] = normalize_cpu_name(name)
    for field in _OPTIONAL_CPU_TEXT_COLUMNS:
        try:
            value = record.get(field)
            record[field] = (
                normalize_optional_text(str(value)) if value is not None else None
            )
        except TypeError as error:
            raise ValueError(f"{field} must be a string or None") from error
    processor_type = data.get("processor_type")
    if processor_type is not None:
        if not isinstance(processor_type, str) or processor_type.strip().casefold() not in PROCESSOR_TYPES:
            raise ValueError("Unsupported processor_type")
        record["processor_type"] = processor_type.strip().casefold()
    else:
        record["processor_type"] = None
    record["updated_at"] = datetime.now(timezone.utc).isoformat()  # noqa: UP017 - retain Python 3.10 compatibility
    return record


def _upsert_sql():
    cols = ", ".join(INSERT_COLUMNS)
    values = ", ".join(
        "COALESCE(:processor_type, 'unknown')" if c == "processor_type" else f":{c}"
        for c in INSERT_COLUMNS
    )
    updates = [
        ("processor_type = CASE WHEN :processor_type IS NULL THEN cpus.processor_type ELSE excluded.processor_type END")
        if c == "processor_type" else f"{c} = COALESCE(excluded.{c}, cpus.{c})"
        for c in INSERT_COLUMNS if c not in ("name_key", "updated_at")
    ]
    updates.append("updated_at = excluded.updated_at")
    return f"INSERT INTO cpus ({cols}) VALUES ({values}) ON CONFLICT(name_key) DO UPDATE SET " + ", ".join(updates)


def upsert_cpu(data: dict):
    with _connection() as conn:
        conn.execute(_upsert_sql(), _prepare(data))


def upsert_many(records: list):
    if not records:
        return
    prepared = [_prepare(record) for record in records]
    with _connection() as conn:
        conn.executemany(_upsert_sql(), prepared)


def _normalize_source(source: str) -> str:
    if not isinstance(source, str) or not source.strip():
        raise ValueError("source must be a non-empty string")
    return source.strip().casefold()


def add_source_alias(
    cpu_id: int, source: str, source_name: str, *,
    source_record_id: str | None = None, source_url: str | None = None,
) -> int:
    """Add or refresh an exact source alias; never silently reassign it."""
    if isinstance(cpu_id, bool) or not isinstance(cpu_id, int) or cpu_id < 1:
        raise ValueError("cpu_id must be a positive integer")
    namespace = _normalize_source(source)
    if not isinstance(source_name, str) or not source_name.strip():
        raise ValueError("source_name must be a non-empty string")
    key = normalize_cpu_name(source_name)
    now = datetime.now(timezone.utc).isoformat()  # noqa: UP017 - retain Python 3.10 compatibility
    with _connection() as conn:
        if conn.execute("SELECT 1 FROM cpus WHERE id = ?", (cpu_id,)).fetchone() is None:
            raise ValueError("CPU record does not exist")
        existing = conn.execute(
            "SELECT alias_id, cpu_id FROM cpu_source_aliases WHERE source = ? AND source_name_key = ?",
            (namespace, key),
        ).fetchone()
        if existing is not None and int(existing["cpu_id"]) != cpu_id:
            raise ValueError("Source alias is already assigned to another CPU")
        if existing is not None:
            conn.execute(
                "UPDATE cpu_source_aliases SET source_name = ?, "
                "source_record_id = COALESCE(?, source_record_id), "
                "source_url = COALESCE(?, source_url), last_seen_at = ? WHERE alias_id = ?",
                (source_name, source_record_id, source_url, now, existing["alias_id"]),
            )
            return int(existing["alias_id"])
        cursor = conn.execute(
            "INSERT INTO cpu_source_aliases "
            "(cpu_id, source, source_name, source_name_key, source_record_id, source_url, first_seen_at, last_seen_at) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (cpu_id, namespace, source_name, key, source_record_id, source_url, now, now),
        )
        return int(cursor.lastrowid)


def resolve_source_alias(source: str, source_name: str):
    """Resolve one exact alias within a source namespace, or return None."""
    namespace = _normalize_source(source)
    key = normalize_cpu_name(source_name)
    with _readonly_connection() as conn:
        return conn.execute(
            "SELECT a.*, c.name AS canonical_name, c.id AS canonical_id "
            "FROM cpu_source_aliases a JOIN cpus c ON c.id = a.cpu_id "
            "WHERE a.source = ? AND a.source_name_key = ?",
            (namespace, key),
        ).fetchone()


def list_source_aliases(cpu_id: int):
    with _readonly_connection() as conn:
        return conn.execute(
            "SELECT * FROM cpu_source_aliases WHERE cpu_id = ? ORDER BY source, source_name_key",
            (cpu_id,),
        ).fetchall()


def resolve_source_alias_by_record_id(source: str, source_record_id: str):
    """Resolve one source record ID to its canonical CPU, or return None."""
    namespace = _normalize_source(source)
    if not isinstance(source_record_id, str) or not source_record_id.strip():
        raise ValueError("source_record_id must be a non-empty string")
    with _readonly_connection() as conn:
        return conn.execute(
            "SELECT a.*, c.name AS canonical_name, c.id AS canonical_id "
            "FROM cpu_source_aliases a JOIN cpus c ON c.id = a.cpu_id "
            "WHERE a.source = ? AND a.source_record_id = ?",
            (namespace, source_record_id.strip()),
        ).fetchone()


def set_meta(key: str, value: str):
    with _connection() as conn:
        conn.execute("""
            INSERT INTO meta(key, value) VALUES(?, ?)
            ON CONFLICT(key) DO UPDATE SET value = excluded.value
        """, (key, value))


def get_meta(key: str):
    with _readonly_connection() as conn:
        row = conn.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
        return row["value"] if row else None


def count_cpus() -> int:
    with _readonly_connection() as conn:
        return conn.execute("SELECT COUNT(*) FROM cpus").fetchone()[0]


def db_exists() -> bool:
    """Return whether an initialized database contains CPU records, without creating it."""
    path = Path(DB_PATH).expanduser().resolve()
    if not path.is_file():
        return False
    try:
        with closing(sqlite3.connect(path.as_uri() + "?mode=ro", uri=True)) as conn:
            has_table = conn.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='cpus'"
            ).fetchone()
            if not has_table:
                return False
            return conn.execute("SELECT COUNT(*) FROM cpus").fetchone()[0] > 0
    except sqlite3.DatabaseError:
        return False
