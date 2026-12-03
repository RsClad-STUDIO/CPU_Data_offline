"""One-time, guarded PassMark v2 -> v3 production database migration.

Default mode is read-only. Use --apply only after reviewing the preflight report.
The script preserves existing CPU primary keys and resolves every record by
PassMark ID extracted from the production source_url and the staging aliases.
"""
from __future__ import annotations

import argparse
import json
import sqlite3
import sys
from contextlib import closing
from datetime import datetime, timezone
from pathlib import Path
from urllib.parse import parse_qs, urlparse

REPO_ROOT = Path(__file__).resolve().parents[1]
BACKEND_SRC = REPO_ROOT / "backend" / "src"
if str(BACKEND_SRC) not in sys.path:
    sys.path.insert(0, str(BACKEND_SRC))

from cpu_data.domain.identity import normalize_cpu_name
from cpu_data.infrastructure import database


EXPECTED_PRODUCTION_COUNT = 6067
EXPECTED_STAGING_COUNT = 6080
EXPECTED_NEW_COUNT = 13
EXPECTED_RENAMED_COUNT = 4
PASSMARK_SOURCE = "passmark"
DEFAULT_STAGING_DB = Path(
    Path.home()
    / "AppData" / "Local" / "Temp"
    / "CPU_Data_offline_passmark_http_retry_112f2eb73d8642adb78111dbb280869d"
    / "cpu.db"
)


def _connect_readonly(path: Path) -> sqlite3.Connection:
    path = path.expanduser().resolve()
    if not path.is_file():
        raise FileNotFoundError(f"Database not found: {path}")
    conn = sqlite3.connect(path.as_uri() + "?mode=ro", uri=True, timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA query_only = ON")
    return conn


def _meta(conn: sqlite3.Connection, key: str) -> str | None:
    if not conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='meta'"
    ).fetchone():
        return None
    row = conn.execute("SELECT value FROM meta WHERE key = ?", (key,)).fetchone()
    return row["value"] if row else None


def _record_id_from_url(url: str | None) -> str:
    if not isinstance(url, str) or not url.strip():
        raise ValueError("A PassMark source_url is missing")
    values = parse_qs(urlparse(url).query).get("id", [])
    if len(values) != 1 or not values[0].strip().isdigit():
        raise ValueError(f"Invalid PassMark ID in source_url: {url}")
    return values[0].strip()


def _check_integrity(conn: sqlite3.Connection, label: str) -> None:
    result = conn.execute("PRAGMA integrity_check").fetchone()
    if not result or result[0] != "ok":
        raise RuntimeError(f"{label} integrity_check failed: {result[0] if result else 'no result'}")


def _production_snapshot(conn: sqlite3.Connection) -> dict:
    _check_integrity(conn, "Production database")
    version = _meta(conn, "schema_version")
    if version != "2":
        raise RuntimeError(f"Expected production schema v2; found {version!r}")
    columns = {row["name"] for row in conn.execute("PRAGMA table_info(cpus)")}
    required = {
        "id", "name", "name_key", "passmark_score", "source_url", "updated_at"
    }
    if not required.issubset(columns):
        raise RuntimeError(f"Production cpus table is missing columns: {sorted(required - columns)}")
    if "processor_type" in columns or conn.execute(
        "SELECT 1 FROM sqlite_master WHERE type='table' AND name='cpu_source_aliases'"
    ).fetchone():
        raise RuntimeError("Production database is not the expected unmigrated v2 layout")

    rows = conn.execute("SELECT * FROM cpus ORDER BY id").fetchall()
    if len(rows) != EXPECTED_PRODUCTION_COUNT:
        raise RuntimeError(
            f"Expected {EXPECTED_PRODUCTION_COUNT} production CPUs; found {len(rows)}"
        )
    by_id: dict[str, dict] = {}
    name_keys: dict[str, int] = {}
    for row in rows:
        item = dict(row)
        record_id = _record_id_from_url(item["source_url"])
        if record_id in by_id:
            raise RuntimeError(f"Duplicate production PassMark ID: {record_id}")
        if not item["name"] or normalize_cpu_name(item["name"]) != item["name_key"]:
            raise RuntimeError(f"Production name_key is stale or invalid for CPU id={item['id']}")
        key = normalize_cpu_name(item["name"])
        if key in name_keys:
            raise RuntimeError(f"Duplicate normalized production CPU name: {item['name']}")
        name_keys[key] = int(item["id"])
        by_id[record_id] = item

    if len(by_id) != EXPECTED_PRODUCTION_COUNT:
        raise RuntimeError("Production PassMark ID coverage is incomplete")
    return {"by_id": by_id, "name_keys": name_keys, "rows": rows}


def _staging_snapshot(conn: sqlite3.Connection) -> dict:
    _check_integrity(conn, "Staging database")
    version = _meta(conn, "schema_version")
    if version != "3":
        raise RuntimeError(f"Expected staging schema v3; found {version!r}")
    cpu_columns = {row["name"] for row in conn.execute("PRAGMA table_info(cpus)")}
    alias_columns = {
        row["name"] for row in conn.execute("PRAGMA table_info(cpu_source_aliases)")
    }
    if not {"id", "name", "passmark_score", "source_url", "processor_type"}.issubset(cpu_columns):
        raise RuntimeError("Staging cpus table does not match the expected v3 schema")
    if not {
        "cpu_id", "source", "source_name", "source_name_key",
        "source_record_id", "source_url",
    }.issubset(alias_columns):
        raise RuntimeError("Staging cpu_source_aliases table is incomplete")

    cpu_rows = conn.execute("SELECT * FROM cpus ORDER BY id").fetchall()
    if len(cpu_rows) != EXPECTED_STAGING_COUNT:
        raise RuntimeError(
            f"Expected {EXPECTED_STAGING_COUNT} staging CPUs; found {len(cpu_rows)}"
        )
    total_passmark_aliases = conn.execute(
        "SELECT COUNT(*) FROM cpu_source_aliases WHERE source = ?",
        (PASSMARK_SOURCE,),
    ).fetchone()[0]
    if total_passmark_aliases != EXPECTED_STAGING_COUNT:
        raise RuntimeError(
            f"Expected {EXPECTED_STAGING_COUNT} total PassMark aliases; found {total_passmark_aliases}"
        )
    alias_rows = conn.execute(
        """
        SELECT a.cpu_id, a.source_name, a.source_name_key,
               a.source_record_id, a.source_url,
               c.name AS cpu_name, c.passmark_score, c.source_url AS cpu_source_url,
               c.brand, c.family, c.cores, c.threads, c.base_clock, c.boost_clock,
               c.tdp, c.socket, c.process, c.memory_support, c.igpu, c.processor_type
        FROM cpu_source_aliases AS a
        JOIN cpus AS c ON c.id = a.cpu_id
        WHERE a.source = ? AND a.source_record_id IS NOT NULL
        ORDER BY a.source_record_id
        """,
        (PASSMARK_SOURCE,),
    ).fetchall()
    if len(alias_rows) != EXPECTED_STAGING_COUNT:
        raise RuntimeError(
            f"Expected {EXPECTED_STAGING_COUNT} PassMark ID aliases; found {len(alias_rows)}"
        )

    by_id: dict[str, dict] = {}
    source_names: dict[str, str] = {}
    cpu_name_keys: set[str] = set()
    staging_cpu_ids: set[int] = set()
    for row in alias_rows:
        item = dict(row)
        cpu_id = int(item["cpu_id"])
        if cpu_id in staging_cpu_ids:
            raise RuntimeError(f"Multiple PassMark ID aliases point to staging CPU id={cpu_id}")
        staging_cpu_ids.add(cpu_id)
        record_id = item["source_record_id"]
        if not isinstance(record_id, str) or not record_id.isdigit():
            raise RuntimeError(f"Invalid staging PassMark ID: {record_id!r}")
        if record_id in by_id:
            raise RuntimeError(f"Duplicate staging PassMark ID: {record_id}")
        if not item["source_name"] or normalize_cpu_name(item["source_name"]) != item["source_name_key"]:
            raise RuntimeError(f"Invalid staging source alias name for PassMark ID {record_id}")
        source_key = normalize_cpu_name(item["source_name"])
        if source_key in source_names:
            raise RuntimeError(f"Duplicate staging PassMark alias name: {item['source_name']}")
        source_names[source_key] = record_id
        if normalize_cpu_name(item["cpu_name"]) != source_key:
            raise RuntimeError(
                f"Staging CPU name and PassMark alias disagree for ID {record_id}"
            )
        score = item["passmark_score"]
        if isinstance(score, bool) or not isinstance(score, int) or score < 0:
            raise RuntimeError(f"Invalid PassMark score for ID {record_id}: {score!r}")
        alias_url = item["source_url"] or item["cpu_source_url"]
        if _record_id_from_url(alias_url) != record_id:
            raise RuntimeError(f"Staging alias URL/ID mismatch for ID {record_id}")
        if _record_id_from_url(item["cpu_source_url"]) != record_id:
            raise RuntimeError(f"Staging CPU URL/ID mismatch for ID {record_id}")
        cpu_name_keys.add(normalize_cpu_name(item["cpu_name"]))
        by_id[record_id] = item

    if len(cpu_name_keys) != EXPECTED_STAGING_COUNT:
        raise RuntimeError("Staging CPU names are not unique")
    if len(staging_cpu_ids) != EXPECTED_STAGING_COUNT:
        raise RuntimeError("Not every staging CPU has exactly one PassMark ID alias")
    if conn.execute("PRAGMA foreign_key_check").fetchone() is not None:
        raise RuntimeError("Staging database contains a foreign-key violation")
    return {"by_id": by_id, "cpu_count": len(cpu_rows)}


def _build_plan(production: dict, staging: dict) -> dict:
    production_ids = set(production["by_id"])
    staging_ids = set(staging["by_id"])
    missing = sorted(production_ids - staging_ids)
    if missing:
        raise RuntimeError(f"Staging is missing {len(missing)} production PassMark IDs: {missing[:10]}")
    new_ids = sorted(staging_ids - production_ids)
    if len(new_ids) != EXPECTED_NEW_COUNT:
        raise RuntimeError(f"Expected {EXPECTED_NEW_COUNT} new PassMark IDs; found {len(new_ids)}")

    renamed = []
    for record_id in sorted(production_ids):
        old = production["by_id"][record_id]
        current = staging["by_id"][record_id]
        old_key = normalize_cpu_name(old["name"])
        current_key = normalize_cpu_name(current["source_name"])
        if old_key != current_key:
            existing_owner = production["name_keys"].get(current_key)
            if existing_owner is not None and existing_owner != int(old["id"]):
                raise RuntimeError(
                    f"Current PassMark name collides with another production CPU: {current['source_name']}"
                )
            renamed.append({
                "passmark_id": record_id,
                "production_cpu_id": int(old["id"]),
                "old_name": old["name"],
                "current_name": current["source_name"],
            })

    if len(renamed) != EXPECTED_RENAMED_COUNT:
        raise RuntimeError(f"Expected {EXPECTED_RENAMED_COUNT} renamed records; found {len(renamed)}")

    for record_id in new_ids:
        item = staging["by_id"][record_id]
        key = normalize_cpu_name(item["cpu_name"])
        if key in production["name_keys"]:
            raise RuntimeError(f"New CPU name collides with production data: {item['cpu_name']}")

    return {
        "production_cpu_count": len(production_ids),
        "staging_cpu_count": staging["cpu_count"],
        "matched_existing_count": len(production_ids),
        "new_cpu_count": len(new_ids),
        "renamed_existing_count": len(renamed),
        "score_update_count": sum(
            production["by_id"][key]["passmark_score"] != staging["by_id"][key]["passmark_score"]
            for key in production_ids
        ),
        "expected_final_cpu_count": EXPECTED_STAGING_COUNT,
        "expected_passmark_id_alias_count": EXPECTED_STAGING_COUNT,
        "expected_total_passmark_alias_count": EXPECTED_STAGING_COUNT + len(renamed),
        "new_cpus": [
            {
                "passmark_id": record_id,
                "name": staging["by_id"][record_id]["cpu_name"],
                "score": staging["by_id"][record_id]["passmark_score"],
            }
            for record_id in new_ids
        ],
        "renamed_cpus": renamed,
    }


def _insert_alias(
    conn: sqlite3.Connection,
    cpu_id: int,
    source_name: str,
    source_record_id: str | None,
    source_url: str | None,
    timestamp: str,
) -> None:
    conn.execute(
        """
        INSERT INTO cpu_source_aliases
            (cpu_id, source, source_name, source_name_key, source_record_id,
             source_url, first_seen_at, last_seen_at)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            cpu_id, PASSMARK_SOURCE, source_name, normalize_cpu_name(source_name),
            source_record_id, source_url, timestamp, timestamp,
        ),
    )


def _verify_backup(path: Path, expected_production: dict) -> None:
    with closing(_connect_readonly(path)) as conn:
        _check_integrity(conn, "Backup")
        if _meta(conn, "schema_version") != "2":
            raise RuntimeError("Backup does not contain the original schema v2")
        count = conn.execute("SELECT COUNT(*) FROM cpus").fetchone()[0]
        if count != EXPECTED_PRODUCTION_COUNT:
            raise RuntimeError(f"Backup CPU count mismatch: {count}")
        backup_snapshot = _production_snapshot(conn)
        expected = expected_production["by_id"]
        actual = backup_snapshot["by_id"]
        if {
            key: (value["id"], value["name"], value["source_url"], value["passmark_score"])
            for key, value in actual.items()
        } != {
            key: (value["id"], value["name"], value["source_url"], value["passmark_score"])
            for key, value in expected.items()
        }:
            raise RuntimeError("Backup contents do not match the production preflight snapshot")


def _apply(
    production_path: Path,
    staging_path: Path,
    production: dict,
    staging: dict,
    plan: dict,
) -> Path:
    production_path = production_path.expanduser().resolve()
    staging_path = staging_path.expanduser().resolve()
    database.DB_PATH = str(production_path)

    timestamp_tag = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%S%fZ")  # noqa: UP017 - retain Python 3.10 compatibility
    backup_path = production_path.with_name(
        f"{production_path.name}.pre-passmark-v3-{timestamp_tag}.bak"
    )
    backup_path = database.backup_database(backup_path)
    _verify_backup(backup_path, production)

    # The backup is complete. Recheck both inputs before opening a write transaction.
    with closing(_connect_readonly(production_path)) as conn:
        latest_production = _production_snapshot(conn)
    if {
        key: (value["id"], value["name"], value["source_url"], value["passmark_score"], value["updated_at"])
        for key, value in latest_production["by_id"].items()
    } != {
        key: (value["id"], value["name"], value["source_url"], value["passmark_score"], value["updated_at"])
        for key, value in production["by_id"].items()
    }:
        raise RuntimeError("Production DB changed after preflight; refusing to apply")

    with closing(_connect_readonly(staging_path)) as conn:
        latest_staging = _staging_snapshot(conn)
    if latest_staging["by_id"] != staging["by_id"]:
        raise RuntimeError("Staging DB contents changed after preflight; refusing to apply")

    conn = sqlite3.connect(production_path, timeout=30)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA busy_timeout = 30000")
    try:
        conn.execute("BEGIN IMMEDIATE")
        current = _production_snapshot(conn)
        if {
            key: (value["id"], value["name"], value["source_url"], value["passmark_score"], value["updated_at"])
            for key, value in current["by_id"].items()
        } != {
            key: (value["id"], value["name"], value["source_url"], value["passmark_score"], value["updated_at"])
            for key, value in production["by_id"].items()
        }:
            raise RuntimeError("Production DB changed before transaction lock was acquired")

        if "cpu_source_aliases" in {
            row["name"] for row in conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table'"
            )
        }:
            raise RuntimeError("Production alias table already exists; refusing repeat migration")
        if "processor_type" not in {
            row["name"] for row in conn.execute("PRAGMA table_info(cpus)")
        }:
            conn.execute(
                "ALTER TABLE cpus ADD COLUMN processor_type TEXT NOT NULL DEFAULT 'unknown' "
                "CHECK(processor_type IN ('cpu', 'soc', 'apu', 'accelerator', 'unknown'))"
            )

        database._create_archive(conn)
        database._create_source_aliases(conn)
        database._migrate_name_key(conn)

        now = datetime.now(timezone.utc).isoformat()  # noqa: UP017 - retain Python 3.10 compatibility
        for record_id, old in production["by_id"].items():
            source = staging["by_id"][record_id]
            cursor = conn.execute(
                "UPDATE cpus SET passmark_score = ?, source_url = ?, updated_at = ? WHERE id = ?",
                (
                    source["passmark_score"], source["source_url"] or source["cpu_source_url"],
                    now, int(old["id"]),
                ),
            )
            if cursor.rowcount != 1:
                raise RuntimeError(f"Failed to update production CPU id={old['id']}")

            old_name = old["name"]
            current_name = source["source_name"]
            if normalize_cpu_name(old_name) == normalize_cpu_name(current_name):
                _insert_alias(
                    conn, int(old["id"]), old_name, record_id,
                    source["source_url"] or source["cpu_source_url"], now,
                )
            else:
                # Keep the original canonical name as the historical ID owner.
                _insert_alias(
                    conn, int(old["id"]), old_name, record_id,
                    source["source_url"] or source["cpu_source_url"], now,
                )
                # The current PassMark display name remains searchable but does
                # not own the ID, matching the application's rename convention.
                _insert_alias(
                    conn, int(old["id"]), current_name, None,
                    source["source_url"] or source["cpu_source_url"], now,
                )

        for record_id in sorted(set(staging["by_id"]) - set(production["by_id"])):
            source = staging["by_id"][record_id]
            record = {
                column: source.get(column)
                for column in database.INSERT_COLUMNS
                if column not in ("name_key", "updated_at")
            }
            record["name"] = source["cpu_name"]
            prepared = database._prepare(record)
            columns = ", ".join(database.INSERT_COLUMNS)
            placeholders = ", ".join("?" for _ in database.INSERT_COLUMNS)
            cursor = conn.execute(
                f"INSERT INTO cpus ({columns}) VALUES ({placeholders})",
                tuple(prepared[column] for column in database.INSERT_COLUMNS),
            )
            _insert_alias(
                conn, int(cursor.lastrowid), source["source_name"], record_id,
                source["source_url"] or source["cpu_source_url"], now,
            )

        conn.execute(
            "INSERT INTO meta(key, value) VALUES('schema_version', '3') "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value"
        )
        conn.execute(
            "INSERT INTO meta(key, value) VALUES('last_migration_backup', ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (str(backup_path),),
        )
        conn.execute(
            "INSERT INTO meta(key, value) VALUES('last_updated', ?) "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value",
            (now,),
        )
        conn.execute(
            "INSERT INTO meta(key, value) VALUES('update_mode', 'fast') "
            "ON CONFLICT(key) DO UPDATE SET value = excluded.value"
        )

        _check_integrity(conn, "Updated production database")
        if conn.execute("PRAGMA foreign_key_check").fetchone() is not None:
            raise RuntimeError("Foreign-key check failed before commit")
        final_count = conn.execute("SELECT COUNT(*) FROM cpus").fetchone()[0]
        if final_count != EXPECTED_STAGING_COUNT:
            raise RuntimeError(f"Final CPU count mismatch before commit: {final_count}")
        alias_count = conn.execute(
            "SELECT COUNT(*) FROM cpu_source_aliases WHERE source = ?",
            (PASSMARK_SOURCE,),
        ).fetchone()[0]
        id_alias_count = conn.execute(
            "SELECT COUNT(*) FROM cpu_source_aliases WHERE source = ? AND source_record_id IS NOT NULL",
            (PASSMARK_SOURCE,),
        ).fetchone()[0]
        if alias_count != plan["expected_total_passmark_alias_count"]:
            raise RuntimeError(f"PassMark alias count mismatch: {alias_count}")
        if id_alias_count != EXPECTED_STAGING_COUNT:
            raise RuntimeError(f"PassMark ID alias count mismatch: {id_alias_count}")

        actual_ids = {
            row["source_record_id"]
            for row in conn.execute(
                "SELECT source_record_id FROM cpu_source_aliases WHERE source = ? AND source_record_id IS NOT NULL",
                (PASSMARK_SOURCE,),
            )
        }
        if actual_ids != set(staging["by_id"]):
            raise RuntimeError("Final PassMark ID alias set does not match staging")
        for record_id, source in staging["by_id"].items():
            row = conn.execute(
                """
                SELECT c.passmark_score
                FROM cpu_source_aliases a
                JOIN cpus c ON c.id = a.cpu_id
                WHERE a.source = ? AND a.source_record_id = ?
                """,
                (PASSMARK_SOURCE, record_id),
            ).fetchone()
            if row is None or row["passmark_score"] != source["passmark_score"]:
                raise RuntimeError(f"PassMark score verification failed for ID {record_id}")

        duplicate_keys = conn.execute(
            "SELECT name_key FROM cpus GROUP BY name_key HAVING COUNT(*) > 1"
        ).fetchone()
        if duplicate_keys:
            raise RuntimeError(f"Duplicate CPU name_key after update: {duplicate_keys['name_key']}")
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()

    valid, message = database.verify_database()
    if not valid:
        raise RuntimeError(
            f"Post-commit application schema verification failed: {message}. "
            f"Do not run further updates. Backup is available at: {backup_path}"
        )
    return backup_path


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Safely migrate the production CPU database to v3 and apply the verified PassMark snapshot."
    )
    parser.add_argument("--staging-db", type=Path, default=DEFAULT_STAGING_DB)
    parser.add_argument("--production-db", type=Path, default=Path(database.DB_PATH))
    parser.add_argument(
        "--apply", action="store_true",
        help="Create a verified backup, migrate v2 to v3, and apply PassMark data. Without this flag, only preflight runs.",
    )
    args = parser.parse_args(argv)

    production_path = args.production_db.expanduser().resolve()
    staging_path = args.staging_db.expanduser().resolve()
    if production_path == staging_path:
        parser.error("Production and staging database paths must be different")

    try:
        with closing(_connect_readonly(production_path)) as conn:
            production = _production_snapshot(conn)
        with closing(_connect_readonly(staging_path)) as conn:
            staging = _staging_snapshot(conn)
        plan = _build_plan(production, staging)
        report = {
            "status": "preflight_passed",
            "mode": "apply_requested" if args.apply else "read_only_plan",
            "production_db": str(production_path),
            "staging_db": str(staging_path),
            **plan,
        }
        print(json.dumps(report, ensure_ascii=False, indent=2))

        if not args.apply:
            print("\nRead-only preflight completed. No database files were modified.")
            print("Review the report, then rerun with --apply to perform the migration.")
            return 0

        print(
            "\nWARNING: This will modify the production database after creating "
            "and verifying a SQLite online backup."
        )
        confirmation = input("Type UPDATE PRODUCTION DATABASE to continue: ").strip()
        if confirmation != "UPDATE PRODUCTION DATABASE":
            print("Cancelled. No production changes were made.")
            return 2

        backup = _apply(production_path, staging_path, production, staging, plan)
        print(f"\nMigration and PassMark update completed. Verified backup: {backup}")
        return 0
    except Exception as error:  # noqa: BLE001 - top-level migration safety boundary
        print(f"\nPassMark production migration stopped: {error}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
