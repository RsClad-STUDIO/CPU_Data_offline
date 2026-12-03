import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

from cpu_data.domain.cpu import CPURecord
from cpu_data.domain.missing_values import normalize_optional_text
from cpu_data.infrastructure import database


class MissingValueNormalizationTests(unittest.TestCase):
    def test_normalizes_all_missing_text_sentinels(self):
        for value in (None, "", "   ", "Unknown", " UNKNOWN ", "N/A", "na",
                      "None", "NULL", "-", "—", "Not Specified"):
            with self.subTest(value=value):
                self.assertIsNone(normalize_optional_text(value))

    def test_preserves_valid_text_and_trim_whitespace(self):
        self.assertEqual(normalize_optional_text("  LGA1700  "), "LGA1700")
        self.assertEqual(normalize_optional_text("Intel"), "Intel")

    def test_cpu_record_normalizes_optional_fields_but_not_identity_or_enum(self):
        record = CPURecord.from_mapping({
            "name": "Unknown CPU Model",
            "brand": "Unknown",
            "family": "N/A",
            "cores": " 8 ",
            "threads": "-",
            "socket": "LGA1700",
            "processor_type": "Unknown",
        })
        self.assertEqual(record.name, "Unknown CPU Model")
        self.assertIsNone(record.brand)
        self.assertIsNone(record.family)
        self.assertEqual(record.cores, "8")
        self.assertIsNone(record.threads)
        self.assertEqual(record.socket, "LGA1700")
        self.assertEqual(record.processor_type, "unknown")

    def test_database_write_boundary_stores_missing_values_as_sql_null(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "cpu.db"
            with patch.object(database, "DB_PATH", path):
                database.init_db()
                database.upsert_cpu({
                    "name": "CPU with incomplete details",
                    "brand": "Unknown",
                    "family": "N/A",
                    "cores": " 8 ",
                    "threads": "-",
                    "tdp": "Not Specified",
                    "socket": "LGA1700",
                    "processor_type": "unknown",
                })
                row = database.get_cpu_by_name("CPU with incomplete details")
                self.assertIsNone(row["brand"])
                self.assertIsNone(row["family"])
                self.assertEqual(row["cores"], "8")
                self.assertIsNone(row["threads"])
                self.assertIsNone(row["tdp"])
                self.assertEqual(row["socket"], "LGA1700")
                self.assertEqual(row["processor_type"], "unknown")

    def test_schema_v3_migration_converts_legacy_sentinels_and_keeps_backup(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "cpu.db"
            with patch.object(database, "DB_PATH", path):
                with patch.object(database, "SCHEMA_VERSION", 3):
                    database.init_db()
                    with database._connection() as connection:
                        connection.execute(
                            "INSERT INTO cpus(name, brand, family, cores, socket, processor_type) "
                            "VALUES (?, ?, ?, ?, ?, ?)",
                            ("Legacy CPU", "Unknown", "N/A", "-", "LGA1700", "unknown"),
                        )
                        connection.execute(
                            "INSERT INTO cpus_duplicate_archive("
                            "original_id, archived_at, name, brand, family, cores, socket"
                            ") VALUES (?, ?, ?, ?, ?, ?, ?)",
                            (99, "2026-01-01T00:00:00Z", "Archived CPU",
                             "Not Specified", "Family A", "None", "—"),
                        )

                with patch.object(database, "SCHEMA_VERSION", 4):
                    database.init_db()
                    self.assertEqual(database.get_meta("schema_version"), "4")
                    row = database.get_cpu_by_name("Legacy CPU")
                    self.assertIsNone(row["brand"])
                    self.assertIsNone(row["family"])
                    self.assertIsNone(row["cores"])
                    self.assertEqual(row["socket"], "LGA1700")
                    self.assertEqual(row["processor_type"], "unknown")
                    with closing(database.get_readonly_connection()) as connection:
                        archived = connection.execute(
                            "SELECT brand, family, cores, socket "
                            "FROM cpus_duplicate_archive WHERE original_id = 99"
                        ).fetchone()
                    self.assertEqual(tuple(archived), (None, "Family A", None, None))
                    backups = list(path.parent.glob("cpu.db.pre-v4-*.bak"))
                    self.assertEqual(len(backups), 1)
                    with closing(sqlite3.connect(backups[0])) as backup:
                        self.assertEqual(
                            backup.execute(
                                "SELECT brand FROM cpus WHERE name = 'Legacy CPU'"
                            ).fetchone()[0],
                            "Unknown",
                        )


if __name__ == "__main__":
    unittest.main()
