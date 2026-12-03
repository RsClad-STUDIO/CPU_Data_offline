from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from cpu_data.infrastructure import database
from cpu_data.infrastructure.importers.csv_mapper import preview_csv

from tools.csv_passmark_batch import _write_report, match_passmark_scores, run_batch


class CSVPassMarkBatchTests(unittest.TestCase):
    def test_exact_normalized_match_replaces_csv_score(self):
        preview = preview_csv(
            b"CPU Name,CPU Mark\nIntel Core i7-13700K,15000\n"
        )
        records, details = match_passmark_scores(preview, [
            {"name": "  INTEL  Core i7-13700K ", "passmark_score": 32000},
        ])

        self.assertEqual(len(records), 1)
        self.assertEqual(records[0].passmark_score, 32000)
        self.assertEqual(details["matched"][0]["csv_score"], 15000)
        self.assertEqual(details["matched"][0]["passmark_score"], 32000)

    def test_unmatched_cpu_retains_csv_score(self):
        preview = preview_csv(b"CPU Name,CPU Mark\nIntel Core i5-12400,12000\n")
        records, details = match_passmark_scores(preview, [
            {"name": "Intel Core i5-12600", "passmark_score": 18000},
        ])

        self.assertEqual(records[0].passmark_score, 12000)
        self.assertEqual(len(details["unmatched"]), 1)

    def test_invalid_passmark_score_retains_csv_score(self):
        preview = preview_csv(b"CPU Name,CPU Mark\nIntel Core i5-12400,12000\n")
        records, details = match_passmark_scores(preview, [
            {"name": "Intel Core i5-12400", "passmark_score": None},
        ])

        self.assertEqual(records[0].passmark_score, 12000)
        self.assertEqual(details["unmatched"][0]["reason"], "PassMark row has no valid integer score")

    def test_multiple_passmark_exact_keys_are_not_auto_matched(self):
        preview = preview_csv(b"CPU Name,CPU Mark\nIntel Core i5-12400,12000\n")
        records, details = match_passmark_scores(preview, [
            {"name": "Intel Core i5-12400", "passmark_score": 15000},
            {"name": " INTEL CORE I5-12400 ", "passmark_score": 16000},
        ])

        self.assertEqual(records[0].passmark_score, 12000)
        self.assertEqual(len(details["passmark_ambiguous"]), 1)

    def test_duplicate_csv_names_are_not_imported(self):
        preview = preview_csv(
            b"CPU Name,CPU Mark\nIntel Core i5-12400,12000\nintel core i5-12400,12100\n"
        )
        records, details = match_passmark_scores(preview, [
            {"name": "Intel Core i5-12400", "passmark_score": 15000},
        ])

        self.assertEqual(records, [])
        self.assertEqual(len(details["csv_ambiguous"]), 2)

    def test_run_batch_uses_and_cleans_its_own_temporary_database(self):
        csv_bytes = b"CPU Name,CPU Mark\nIntel Core i7-13700K,15000\n"
        with tempfile.TemporaryDirectory() as root:
            protected_db = Path(root) / "configured-cpu.db"
            protected_db.write_bytes(b"do-not-touch")
            with patch.object(database, "DB_PATH", str(protected_db)):
                report = run_batch(
                    csv_bytes,
                    fetch_rows=lambda: [
                        {"name": "Intel Core i7-13700K", "passmark_score": 32000},
                    ],
                    temp_parent=root,
                )
                self.assertEqual(database.DB_PATH, str(protected_db))
            self.assertEqual(protected_db.read_bytes(), b"do-not-touch")
            self.assertEqual(list(Path(root).iterdir()), [protected_db])
            self.assertEqual(report["temporary_database"]["cpu_count"], 1)
            self.assertTrue(report["temporary_database"]["verified"])
            self.assertFalse(report["temporary_database"]["retained"])
            self.assertEqual(report["passmark"]["matched"], 1)

    def test_report_writer_refuses_to_overwrite(self):
        with tempfile.TemporaryDirectory() as directory:
            destination = Path(directory) / "report.json"
            _write_report(destination, {"first": True})
            with self.assertRaises(FileExistsError):
                _write_report(destination, {"second": True})
            self.assertEqual(json.loads(destination.read_text(encoding="utf-8")), {"first": True})


if __name__ == "__main__":
    unittest.main()
