from contextlib import closing
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from cpu_data.application.csv_enrichment import (
    apply_passmark_csv_enrichment,
    preview_passmark_csv_enrichment,
)
from cpu_data.infrastructure import database


class PassMarkCSVEnrichmentTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory()
        self.addCleanup(self.temporary.cleanup)
        self.db_path = Path(self.temporary.name) / "cpu.db"
        self.db_patch = patch.object(database, "DB_PATH", self.db_path)
        self.db_patch.start()
        self.addCleanup(self.db_patch.stop)
        database.init_db()

    def _add_cpu(self, *, name, cores=None, tdp=None, socket=None, score=8635):
        database.upsert_cpu({
            "name": name,
            "cores": cores,
            "tdp": tdp,
            "socket": socket,
            "passmark_score": score,
            "processor_type": "cpu",
        })
        return int(database.get_cpu_by_name(name)["id"])

    def _read_cpu(self, name):
        with closing(database.get_readonly_connection()) as connection:
            return connection.execute(
                "SELECT * FROM cpus WHERE name = ?", (name,)
            ).fetchone()

    def test_fills_only_missing_fields_and_never_changes_passmark_or_cpu_count(self):
        name = "Intel Core i7-7700 @ 3.60GHz"
        self._add_cpu(name=name, cores="4", tdp=None, socket="Unknown", score=8635)
        csv_data = (
            b"CPU Name,Number of Sockets,Cores,CPU Mark,Thread Mark,TDP (W),Socket\n"
            b'Intel Core i7-7700 @ 3.60GHz,1,8,"9,999",737,65,LGA1151\n'
            b"Unmatched CPU,1,8,1234,500,95,AM4\n"
        )

        preview = preview_passmark_csv_enrichment(csv_data)
        self.assertEqual(preview.counts, {
            "new": 1, "update": 1, "ambiguous": 0, "error": 0
        })
        self.assertEqual(preview.rows[0].record.tdp, "65")
        self.assertEqual(preview.rows[0].record.passmark_score, 9999)

        result = apply_passmark_csv_enrichment(preview)
        row = self._read_cpu(name)

        self.assertEqual(result.matched_rows, 1)
        self.assertEqual(result.unmatched_rows, 1)
        self.assertEqual(result.updated_rows, 1)
        self.assertEqual(result.filled_fields, {
            "cores": 0, "tdp": 1, "socket": 1
        })
        self.assertEqual(result.cpu_count, 1)
        self.assertTrue(Path(result.backup_path).is_file())
        self.assertEqual(row["cores"], "4")
        self.assertEqual(row["tdp"], "65")
        self.assertEqual(row["socket"], "LGA1151")
        self.assertEqual(row["passmark_score"], 8635)

    def test_passmark_source_alias_matches_canonical_cpu_without_inserting(self):
        canonical = "Intel Core i7-7700 @ 3.60GHz"
        cpu_id = self._add_cpu(name=canonical, cores=None, tdp=None, socket=None)
        database.add_source_alias(cpu_id, "passmark", "Intel Core i7-7700 Legacy Name")

        preview = preview_passmark_csv_enrichment(
            b"CPU Name,Cores,TDP (W),Socket\n"
            b"Intel Core i7-7700 Legacy Name,4,65,LGA1151\n"
        )
        self.assertEqual(preview.rows[0].status, "update")
        self.assertEqual(preview.rows[0].matched_by, "source_alias")
        self.assertEqual(preview.rows[0].record.name, canonical)

        result = apply_passmark_csv_enrichment(preview)
        self.assertEqual(result.updated_rows, 1)
        with closing(database.get_readonly_connection()) as connection:
            self.assertEqual(connection.execute("SELECT COUNT(*) FROM cpus").fetchone()[0], 1)

    def test_existing_nonempty_values_are_never_overwritten(self):
        name = "AMD Ryzen 7 7800X3D"
        self._add_cpu(name=name, cores="8", tdp="120", socket="AM5", score=35000)
        preview = preview_passmark_csv_enrichment(
            b"CPU Name,Cores,TDP (W),Socket\n"
            b"AMD Ryzen 7 7800X3D,16,170,AM4\n"
        )

        result = apply_passmark_csv_enrichment(preview)
        row = self._read_cpu(name)

        self.assertEqual(result.updated_rows, 0)
        self.assertEqual(result.unchanged_rows, 1)
        self.assertIsNone(result.backup_path)
        self.assertEqual(row["cores"], "8")
        self.assertEqual(row["tdp"], "120")
        self.assertEqual(row["socket"], "AM5")

    def test_unknown_values_are_not_imported(self):
        name = "CPU with unknown data"
        self._add_cpu(name=name)
        preview = preview_passmark_csv_enrichment(
            b"CPU Name,Cores,TDP (W),Socket\n"
            b"CPU with unknown data,NA,NA,Unknown\n"
        )
        result = apply_passmark_csv_enrichment(preview)
        row = self._read_cpu(name)

        self.assertEqual(result.updated_rows, 0)
        self.assertEqual(row["cores"], None)
        self.assertEqual(row["tdp"], None)
        self.assertEqual(row["socket"], None)

    def test_duplicate_normalized_csv_names_block_apply(self):
        self._add_cpu(name="CPU A")
        preview = preview_passmark_csv_enrichment(
            b"CPU Name,Cores\nCPU A,4\ncpu a,8\n"
        )
        self.assertEqual(preview.counts["ambiguous"], 2)
        with self.assertRaisesRegex(ValueError, "ambiguous or invalid"):
            apply_passmark_csv_enrichment(preview)
        self.assertEqual(list(Path(self.temporary.name).glob("*.bak")), [])

    def test_stale_preview_is_rejected_without_modification(self):
        name = "CPU A"
        self._add_cpu(name=name, cores=None)
        preview = preview_passmark_csv_enrichment(
            b"CPU Name,Cores\nCPU A,4\n"
        )
        database.upsert_cpu({
            "name": name,
            "brand": "Changed after preview",
            "cores": None,
            "passmark_score": 8635,
            "processor_type": "cpu",
        })
        before = self._read_cpu(name)["cores"]
        with self.assertRaisesRegex(ValueError, "stale"):
            apply_passmark_csv_enrichment(preview)
        self.assertEqual(self._read_cpu(name)["cores"], before)
        self.assertEqual(list(Path(self.temporary.name).glob("*.bak")), [])

    def test_invalid_core_or_tdp_values_block_the_entire_apply(self):
        self._add_cpu(name="CPU A")
        preview = preview_passmark_csv_enrichment(
            b"CPU Name,Cores,TDP (W)\nCPU A,4.5,65\n"
        )
        with self.assertRaisesRegex(ValueError, "Cores must be"):
            apply_passmark_csv_enrichment(preview)
        self.assertEqual(self._read_cpu("CPU A")["cores"], None)


if __name__ == "__main__":
    unittest.main()
