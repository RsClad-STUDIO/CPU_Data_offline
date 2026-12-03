import hashlib
import os
import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from cpu_data.application.csv_import import preview_csv_import
from cpu_data.infrastructure import database
from support.csv_apply_harness import apply_csv_import


class CSVImportApplicationTests(unittest.TestCase):
    def _create_database(self, path, names):
        connection = sqlite3.connect(path)
        try:
            connection.execute(
                "CREATE TABLE cpus (id INTEGER PRIMARY KEY, name TEXT NOT NULL)"
            )
            connection.executemany(
                "INSERT INTO cpus(name) VALUES (?)",
                [(name,) for name in names],
            )
            connection.commit()
        finally:
            connection.close()

    def test_preview_uses_existing_database_read_only_and_records_provenance(self):
        with tempfile.TemporaryDirectory() as directory:
            db_path = Path(directory) / "cpus.db"
            self._create_database(db_path, ["Intel Core i7-13700K"])
            before = hashlib.sha256(db_path.read_bytes()).hexdigest()

            with patch.object(database, "DB_PATH", db_path):
                preview = preview_csv_import(
                    b"CPU Name,Brand\n"
                    b"Intel Core i7-13700K,Intel\n"
                    b"AMD Ryzen 7 7800X3D,AMD\n",
                    source_name="vendor-catalog",
                    retrieved_at="2026-11-24",
                    profile="vendor-csv-v1",
                )

            after = hashlib.sha256(db_path.read_bytes()).hexdigest()
            self.assertEqual(before, after)
            self.assertEqual(
                [row.status for row in preview.rows],
                ["update", "new"],
            )
            self.assertEqual(preview.source_name, "vendor-catalog")
            self.assertEqual(preview.retrieved_at, "2026-11-24")
            self.assertEqual(preview.profile, "vendor-csv-v1")
            self.assertEqual(
                preview.sha256,
                hashlib.sha256(
                    b"CPU Name,Brand\n"
                    b"Intel Core i7-13700K,Intel\n"
                    b"AMD Ryzen 7 7800X3D,AMD\n"
                ).hexdigest(),
            )


    def test_source_alias_preview_resolves_only_in_requested_namespace(self):
        with tempfile.TemporaryDirectory() as directory:
            db_path = Path(directory) / "cpu.db"
            with patch.object(database, "DB_PATH", db_path):
                database.init_db()
                database.upsert_cpu({"name": "Canonical CPU", "processor_type": "soc"})
                cpu_id = database.get_cpu_by_name("Canonical CPU")["id"]
                database.add_source_alias(cpu_id, "vendor-a", "Vendor CPU Model")
                before = hashlib.sha256(db_path.read_bytes()).hexdigest()

                preview = preview_csv_import(
                    b"CPU Name,Brand\nVendor CPU Model,Vendor\n",
                    source_name="Vendor-A",
                )
                wrong_source = preview_csv_import(
                    b"CPU Name,Brand\nVendor CPU Model,Vendor\n",
                    source_name="vendor-b",
                )

                after = hashlib.sha256(db_path.read_bytes()).hexdigest()
            self.assertEqual(before, after)
            self.assertEqual(preview.rows[0].status, "update")
            self.assertEqual(preview.rows[0].record.name, "Canonical CPU")
            self.assertEqual(preview.rows[0].matched_by, "source_alias")
            self.assertEqual(preview.rows[0].source_alias, "Vendor CPU Model")
            self.assertEqual(wrong_source.rows[0].status, "new")

    def test_missing_database_is_not_created(self):
        with tempfile.TemporaryDirectory() as directory:
            missing = Path(directory) / "missing.db"
            with (
                patch.object(database, "DB_PATH", missing),
                self.assertRaises(FileNotFoundError),
            ):
                preview_csv_import(b"CPU Name\nIntel Core i7\n")
            self.assertFalse(missing.exists())

    def test_existing_database_without_cpu_table_fails_without_migration(self):
        with tempfile.TemporaryDirectory() as directory:
            db_path = Path(directory) / "empty.db"
            sqlite3.connect(db_path).close()
            before = db_path.read_bytes()
            with (
                patch.object(database, "DB_PATH", db_path),
                self.assertRaises(sqlite3.OperationalError),
            ):
                preview_csv_import(b"CPU Name\nIntel Core i7\n")
            self.assertEqual(db_path.read_bytes(), before)

    def _initialize_database(self, path, records=()):
        with patch.object(database, "DB_PATH", str(path)):
            database.init_db()
            if records:
                database.upsert_many(list(records))

    def _preview(self, path, csv_bytes):
        with patch.object(database, "DB_PATH", path):
            return preview_csv_import(csv_bytes)

    def test_apply_adds_new_cpu_updates_existing_and_explicitly_clears_fields(self):
        with tempfile.TemporaryDirectory() as directory:
            db_path = Path(directory) / "cpus.db"
            self._initialize_database(db_path, [{
                "name": "Intel Core i7-13700K",
                "brand": "Intel",
                "cores": "16",
                "threads": "24",
                "passmark_score": 40000,
            }])
            preview = self._preview(
                db_path,
                b"CPU Name,Brand,Cores,Threads,PassMark Score\n"
                b"Intel Core i7-13700K,,__CLEAR__,32,45000\n"
                b"AMD Ryzen 7 7800X3D,AMD,8,16,30000\n",
            )

            result = apply_csv_import(preview, database_path=db_path)

            self.assertEqual((result.inserted, result.updated, result.unchanged), (1, 1, 0))
            with closing(sqlite3.connect(db_path)) as connection, connection:
                rows = {
                    row[0]: row[1:]
                    for row in connection.execute(
                        "SELECT name, brand, cores, threads, passmark_score FROM cpus"
                    )
                }
            self.assertEqual(
                rows["Intel Core i7-13700K"],
                ("Intel", None, "32", 45000),
            )
            self.assertEqual(
                rows["AMD Ryzen 7 7800X3D"],
                ("AMD", "8", "16", 30000),
            )

    def test_escaped_clear_marker_is_applied_as_literal_text(self):
        with tempfile.TemporaryDirectory() as directory:
            db_path = Path(directory) / "cpus.db"
            self._initialize_database(db_path, [{
                "name": "CPU A",
                "brand": "Original",
            }])
            preview = self._preview(
                db_path,
                b"CPU Name,Brand\nCPU A,\\__CLEAR__\n",
            )

            result = apply_csv_import(preview, database_path=db_path)

            self.assertEqual((result.inserted, result.updated, result.unchanged), (0, 1, 0))
            with closing(sqlite3.connect(db_path)) as connection, connection:
                brand = connection.execute(
                    "SELECT brand FROM cpus WHERE name = 'CPU A'"
                ).fetchone()[0]
            self.assertEqual(brand, "__CLEAR__")

    def test_batch_failure_rolls_back_prior_updates(self):
        with tempfile.TemporaryDirectory() as directory:
            db_path = Path(directory) / "cpus.db"
            self._initialize_database(db_path, [{
                "name": "CPU A",
                "brand": "Original A",
            }])
            preview = self._preview(
                db_path,
                b"CPU Name,Brand\nCPU A,Changed A\nCPU B,Vendor B\n",
            )
            with closing(sqlite3.connect(db_path)) as connection, connection:
                connection.execute("""
                    CREATE TRIGGER reject_cpu_b BEFORE INSERT ON cpus
                    WHEN NEW.name = 'CPU B'
                    BEGIN SELECT RAISE(ABORT, 'simulated insert failure'); END
                """)

            with self.assertRaisesRegex(sqlite3.IntegrityError, "simulated insert failure"):
                apply_csv_import(preview, database_path=db_path)

            with closing(sqlite3.connect(db_path)) as connection, connection:
                rows = connection.execute(
                    "SELECT name, brand FROM cpus ORDER BY name"
                ).fetchall()
                self.assertEqual([tuple(row) for row in rows], [("CPU A", "Original A")])

    def test_reimporting_same_csv_is_idempotent_after_a_fresh_preview(self):
        with tempfile.TemporaryDirectory() as directory:
            db_path = Path(directory) / "cpus.db"
            self._initialize_database(db_path)
            csv_bytes = b"CPU Name,Brand,Cores\nCPU A,Vendor A,8\n"

            first_preview = self._preview(db_path, csv_bytes)
            first_result = apply_csv_import(first_preview, database_path=db_path)
            with closing(sqlite3.connect(db_path)) as connection, connection:
                first_updated_at = connection.execute(
                    "SELECT updated_at FROM cpus WHERE name = 'CPU A'"
                ).fetchone()[0]

            second_preview = self._preview(db_path, csv_bytes)
            self.assertEqual(second_preview.rows[0].status, "update")
            second_result = apply_csv_import(second_preview, database_path=db_path)

            self.assertEqual((first_result.inserted, first_result.updated), (1, 0))
            self.assertEqual(
                (second_result.inserted, second_result.updated, second_result.unchanged),
                (0, 0, 1),
            )
            with closing(sqlite3.connect(db_path)) as connection, connection:
                self.assertEqual(
                    connection.execute("SELECT COUNT(*) FROM cpus").fetchone()[0],
                    1,
                )
                self.assertEqual(
                    connection.execute(
                        "SELECT updated_at FROM cpus WHERE name = 'CPU A'"
                    ).fetchone()[0],
                    first_updated_at,
                )

    def test_invalid_preview_is_rejected_without_database_changes(self):
        with tempfile.TemporaryDirectory() as directory:
            db_path = Path(directory) / "cpus.db"
            self._initialize_database(db_path)
            preview = self._preview(
                db_path,
                b"CPU Name,Brand\nCPU A,Vendor A\nCPU A,Vendor B\n",
            )
            before = hashlib.sha256(db_path.read_bytes()).hexdigest()

            with self.assertRaisesRegex(ValueError, "ambiguous or invalid"):
                apply_csv_import(preview, database_path=db_path)

            self.assertEqual(
                hashlib.sha256(db_path.read_bytes()).hexdigest(),
                before,
            )

    def test_stale_update_preview_rejects_existing_record_changes(self):
        with tempfile.TemporaryDirectory() as directory:
            db_path = Path(directory) / "cpus.db"
            self._initialize_database(db_path, [{
                "name": "CPU A",
                "brand": "Original",
            }])
            preview = self._preview(
                db_path,
                b"CPU Name,Brand\nCPU A,From CSV\n",
            )
            with closing(sqlite3.connect(db_path)) as connection, connection:
                connection.execute(
                    "UPDATE cpus SET brand = ? WHERE name = ?",
                    ("Changed elsewhere", "CPU A"),
                )

            with self.assertRaisesRegex(ValueError, "existing CPU changed after preview"):
                apply_csv_import(preview, database_path=db_path)

            with closing(sqlite3.connect(db_path)) as connection, connection:
                self.assertEqual(
                    connection.execute(
                        "SELECT brand FROM cpus WHERE name = ?", ("CPU A",)
                    ).fetchone()[0],
                    "Changed elsewhere",
                )

    def test_stale_preview_rolls_back_rows_inserted_earlier_in_batch(self):
        with tempfile.TemporaryDirectory() as directory:
            db_path = Path(directory) / "cpus.db"
            self._initialize_database(db_path)
            preview = self._preview(
                db_path,
                b"CPU Name,Brand\nCPU A,Vendor A\nCPU B,Vendor B\n",
            )
            with closing(sqlite3.connect(db_path)) as connection, connection:
                connection.execute(
                    "INSERT INTO cpus(name, name_key) VALUES(?, ?)",
                    ("CPU B", "cpu b"),
                )

            with self.assertRaisesRegex(ValueError, "preview is stale"):
                apply_csv_import(preview, database_path=db_path)

            with closing(sqlite3.connect(db_path)) as connection, connection:
                names = [
                    row[0]
                    for row in connection.execute("SELECT name FROM cpus ORDER BY name")
                ]
            self.assertEqual(names, ["CPU B"])

    def test_apply_rejects_incompatible_primary_key_schema(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            configured_db = root / "configured.db"
            target = root / "target.db"
            connection = sqlite3.connect(target)
            try:
                connection.execute("""
                    CREATE TABLE cpus (
                        id INTEGER, name TEXT NOT NULL, name_key TEXT,
                        brand TEXT, family TEXT, cores TEXT, threads TEXT,
                        base_clock TEXT, boost_clock TEXT, tdp TEXT, socket TEXT,
                        process TEXT, memory_support TEXT, igpu TEXT,
                        passmark_score INTEGER, source_url TEXT,
                        processor_type TEXT NOT NULL DEFAULT 'unknown',
                        number_of_sockets TEXT, price TEXT, cpu_value TEXT,
                        thread_mark INTEGER, thread_value TEXT, power_perf TEXT,
                        test_date TEXT, category TEXT, updated_at TEXT
                    )
                """)
                connection.execute(
                    "CREATE UNIQUE INDEX ux_cpus_name_key ON cpus(name_key)"
                )
                connection.execute(
                    "CREATE TABLE meta (key TEXT PRIMARY KEY, value TEXT)"
                )
                connection.execute(
                    "INSERT INTO meta(key, value) VALUES('schema_version', ?)",
                    (str(database.SCHEMA_VERSION),),
                )
                connection.commit()
            finally:
                connection.close()

            from cpu_data.infrastructure.importers.csv_mapper import preview_csv
            preview = preview_csv(b"CPU Name,Brand\nCPU A,Vendor A\n")

            with (
                patch.object(database, "DB_PATH", configured_db),
                self.assertRaisesRegex(
                    sqlite3.DatabaseError, "incompatible key constraints"
                ),
            ):
                apply_csv_import(preview, database_path=target)

            with closing(sqlite3.connect(target)) as connection:
                self.assertEqual(
                    connection.execute("SELECT COUNT(*) FROM cpus").fetchone()[0],
                    0,
                )

    def test_missing_write_target_is_not_created(self):
        with tempfile.TemporaryDirectory() as directory:
            missing = Path(directory) / "missing.db"
            from cpu_data.infrastructure.importers.csv_mapper import preview_csv
            preview = preview_csv(b"CPU Name\nCPU A\n")

            with self.assertRaises(FileNotFoundError):
                apply_csv_import(preview, database_path=missing)
            self.assertFalse(missing.exists())

    def test_configured_application_database_is_never_a_write_target(self):
        with tempfile.TemporaryDirectory() as directory:
            db_path = Path(directory) / "cpus.db"
            self._initialize_database(db_path)
            from cpu_data.infrastructure.importers.csv_mapper import preview_csv
            preview = preview_csv(b"CPU Name,Brand\nCPU A,Vendor A\n")
            before = hashlib.sha256(db_path.read_bytes()).hexdigest()

            with (
                patch.object(database, "DB_PATH", str(db_path)),
                self.assertRaisesRegex(ValueError, "configured application database"),
            ):
                apply_csv_import(preview, database_path=db_path)

            self.assertEqual(
                hashlib.sha256(db_path.read_bytes()).hexdigest(),
                before,
            )

    def test_hardlink_to_configured_application_database_is_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            application_db = Path(directory) / "application.db"
            linked_db = Path(directory) / "temporary-alias.db"
            self._initialize_database(application_db, [{
                "name": "CPU A",
                "brand": "Original",
            }])
            try:
                os.link(application_db, linked_db)
            except (OSError, NotImplementedError) as error:
                self.skipTest(f"Hard links are unavailable in this environment: {error}")

            from cpu_data.infrastructure.importers.csv_mapper import preview_csv
            preview = preview_csv(b"CPU Name,Brand\nCPU A,Changed\n")
            before = hashlib.sha256(application_db.read_bytes()).hexdigest()

            with (
                patch.object(database, "DB_PATH", str(application_db)),
                self.assertRaisesRegex(ValueError, "configured application database"),
            ):
                apply_csv_import(preview, database_path=linked_db)

            self.assertEqual(
                hashlib.sha256(application_db.read_bytes()).hexdigest(),
                before,
            )

    def test_hardlink_to_nonconfigured_database_outside_temp_root_is_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            temporary_root = root / "allowed-temp"
            temporary_root.mkdir()
            external_db = root / "external.db"
            linked_db = temporary_root / "external-alias.db"
            configured_db = root / "configured.db"
            self._initialize_database(external_db, [{
                "name": "CPU A",
                "brand": "Original",
            }])
            try:
                os.link(external_db, linked_db)
            except (OSError, NotImplementedError) as error:
                self.skipTest(f"Hard links are unavailable in this environment: {error}")

            from cpu_data.infrastructure.importers.csv_mapper import preview_csv
            preview = preview_csv(b"CPU Name,Brand\nCPU B,Vendor B\n")
            before = hashlib.sha256(external_db.read_bytes()).hexdigest()

            with (
                patch.object(database, "DB_PATH", configured_db),
                patch(
                    "support.csv_apply_harness.tempfile.gettempdir",
                    return_value=str(temporary_root),
                ),
                self.assertRaisesRegex(ValueError, "unlinked temporary"),
            ):
                apply_csv_import(preview, database_path=linked_db)

            self.assertEqual(
                hashlib.sha256(external_db.read_bytes()).hexdigest(),
                before,
            )

    def test_symlink_to_database_outside_temporary_root_is_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            temporary_root = root / "allowed-temp"
            temporary_root.mkdir()
            external_db = root / "external.db"
            symlink_db = temporary_root / "external-alias.db"
            configured_db = root / "configured.db"
            self._initialize_database(external_db, [{
                "name": "CPU A",
                "brand": "Original",
            }])
            try:
                symlink_db.symlink_to(external_db)
            except (OSError, NotImplementedError) as error:
                self.skipTest(f"Symlinks are unavailable in this environment: {error}")

            from cpu_data.infrastructure.importers.csv_mapper import preview_csv
            preview = preview_csv(b"CPU Name,Brand\nCPU B,Vendor B\n")
            before = hashlib.sha256(external_db.read_bytes()).hexdigest()

            with (
                patch.object(database, "DB_PATH", configured_db),
                patch(
                    "support.csv_apply_harness.tempfile.gettempdir",
                    return_value=str(temporary_root),
                ),
                self.assertRaisesRegex(
                    ValueError, "restricted to temporary SQLite databases"
                ),
            ):
                apply_csv_import(preview, database_path=symlink_db)

            self.assertEqual(
                hashlib.sha256(external_db.read_bytes()).hexdigest(),
                before,
            )


    def test_symlink_inside_temporary_root_is_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            temporary_root = root / "allowed-temp"
            temporary_root.mkdir()
            real_db = temporary_root / "real.db"
            symlink_db = temporary_root / "alias.db"
            self._initialize_database(real_db, [{"name": "CPU A"}])
            try:
                symlink_db.symlink_to(real_db)
            except (OSError, NotImplementedError) as error:
                self.skipTest(f"Symlinks are unavailable in this environment: {error}")

            from cpu_data.infrastructure.importers.csv_mapper import preview_csv
            preview = preview_csv(b"CPU Name\nCPU B\n")
            configured_db = root / "configured.db"
            with (
                patch.object(database, "DB_PATH", configured_db),
                patch(
                    "support.csv_apply_harness.tempfile.gettempdir",
                    return_value=str(temporary_root),
                ),
                self.assertRaisesRegex(
                    ValueError, "symbolic links and reparse points"
                ),
            ):
                apply_csv_import(preview, database_path=symlink_db)

    def test_symlinked_parent_inside_temporary_root_is_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            temporary_root = root / "allowed-temp"
            temporary_root.mkdir()
            real_directory = temporary_root / "real"
            real_directory.mkdir()
            target_db = real_directory / "cpus.db"
            self._initialize_database(target_db, [{"name": "CPU A"}])
            alias_directory = temporary_root / "alias"
            try:
                alias_directory.symlink_to(real_directory, target_is_directory=True)
            except (OSError, NotImplementedError) as error:
                self.skipTest(f"Directory symlinks are unavailable in this environment: {error}")

            from cpu_data.infrastructure.importers.csv_mapper import preview_csv
            preview = preview_csv(b"CPU Name\nCPU B\n")
            configured_db = root / "configured.db"
            with (
                patch.object(database, "DB_PATH", configured_db),
                patch(
                    "support.csv_apply_harness.tempfile.gettempdir",
                    return_value=str(temporary_root),
                ),
                self.assertRaisesRegex(
                    ValueError, "symbolic links and reparse points"
                ),
            ):
                apply_csv_import(
                    preview,
                    database_path=alias_directory / "cpus.db",
                )

    def test_database_replaced_during_sqlite_open_is_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            temporary_root = root / "allowed-temp"
            temporary_root.mkdir()
            target_db = temporary_root / "target.db"
            replacement_db = temporary_root / "replacement.db"
            self._initialize_database(target_db, [{"name": "CPU A", "brand": "Original"}])
            self._initialize_database(
                replacement_db, [{"name": "CPU B", "brand": "Replacement"}]
            )
            preview = self._preview(
                target_db,
                b"CPU Name,Brand\nCPU A,Changed\n",
            )
            configured_db = root / "configured.db"
            real_connect = sqlite3.connect
            replacement_done = False

            def replace_before_open(*args, **kwargs):
                nonlocal replacement_done
                if not replacement_done:
                    os.replace(replacement_db, target_db)
                    replacement_done = True
                return real_connect(*args, **kwargs)

            with (
                patch.object(database, "DB_PATH", configured_db),
                patch(
                    "support.csv_apply_harness.tempfile.gettempdir",
                    return_value=str(temporary_root),
                ),
                patch(
                    "support.csv_apply_harness.sqlite3.connect",
                    side_effect=replace_before_open,
                ),
                self.assertRaisesRegex(ValueError, "changed while opening"),
            ):
                apply_csv_import(preview, database_path=target_db)

            self.assertTrue(replacement_done)
            with closing(real_connect(target_db)) as connection:
                self.assertEqual(
                    connection.execute("SELECT name FROM cpus").fetchone()[0],
                    "CPU B",
                )

    def test_database_connection_is_read_only(self):
        with tempfile.TemporaryDirectory() as directory:
            db_path = Path(directory) / "cpus.db"
            self._create_database(db_path, ["Intel Core i7-13700K"])
            with patch.object(database, "DB_PATH", db_path):
                connection = database.get_readonly_connection()
                try:
                    with self.assertRaises(sqlite3.OperationalError):
                        connection.execute(
                            "INSERT INTO cpus(name) VALUES ('AMD Ryzen 7')"
                        )
                finally:
                    connection.close()


if __name__ == "__main__":
    unittest.main()
