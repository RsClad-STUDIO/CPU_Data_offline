import tempfile
import unittest
from contextlib import closing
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

    def test_imports_all_13_passmark_columns_and_replaces_populated_values(self):
        name = "Intel Core i7-7700 @ 3.60GHz"
        self._add_cpu(name=name, cores="4", tdp="45", socket="Unknown", score=8635)
        csv_data = (
            b"CPU Name,Number of Sockets,Cores,Price,CPU Mark,CPU Value,Thread Mark,Thread Value,TDP (W),Power Perf.,Test Date,Socket,Category\n"
            b'Intel Core i7-7700 @ 3.60GHz,Single,8,"$100","9,999",12.5,737,0.92,65,150,Nov 2026,LGA1151,Desktop\n'
            b"Unmatched CPU,Single,8,,1234,,500,,95,,Nov 2026,AM4,Desktop\n"
        )

        preview = preview_passmark_csv_enrichment(csv_data)
        self.assertEqual(preview.counts, {
            "new": 1, "update": 1, "ambiguous": 0, "error": 0
        })
        record = preview.rows[0].record
        self.assertEqual(record.number_of_sockets, "Single")
        self.assertEqual(record.cores, "8")
        self.assertEqual(record.price, "$100")
        self.assertEqual(record.passmark_score, 9999)
        self.assertEqual(record.cpu_value, "12.5")
        self.assertEqual(record.thread_mark, 737)
        self.assertEqual(record.thread_value, "0.92")
        self.assertEqual(record.tdp, "65")
        self.assertEqual(record.power_perf, "150")
        self.assertEqual(record.test_date, "Nov 2026")
        self.assertEqual(record.socket, "LGA1151")
        self.assertEqual(record.category, "Desktop")

        result = apply_passmark_csv_enrichment(preview)
        row = self._read_cpu(name)
        self.assertEqual(result.matched_rows, 1)
        self.assertEqual(result.unmatched_rows, 1)
        self.assertEqual(result.updated_rows, 1)
        self.assertEqual(result.cpu_count, 1)
        self.assertTrue(Path(result.backup_path).is_file())
        self.assertEqual(row["cores"], "8")
        self.assertEqual(row["tdp"], "65")
        self.assertEqual(row["socket"], "LGA1151")
        self.assertEqual(row["passmark_score"], 9999)
        self.assertEqual(row["thread_mark"], 737)
        self.assertEqual(row["price"], "$100")
        self.assertEqual(row["category"], "Desktop")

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

    def test_nonempty_csv_values_replace_existing_values(self):
        name = "AMD Ryzen 7 7800X3D"
        self._add_cpu(name=name, cores="8", tdp="120", socket="AM5", score=35000)
        preview = preview_passmark_csv_enrichment(
            b"CPU Name,Cores,TDP (W),Socket\n"
            b"AMD Ryzen 7 7800X3D,16,170,AM4\n"
        )

        result = apply_passmark_csv_enrichment(preview)
        row = self._read_cpu(name)

        self.assertEqual(result.updated_rows, 1)
        self.assertEqual(result.unchanged_rows, 0)
        self.assertTrue(Path(result.backup_path).is_file())
        self.assertEqual(row["cores"], "16")
        self.assertEqual(row["tdp"], "170")
        self.assertEqual(row["socket"], "AM4")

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
