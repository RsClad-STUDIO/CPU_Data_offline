import csv
import json
import tempfile
import unittest
from pathlib import Path

from tools.fetch_compute_specs_db import (
    SOURCE_CSV_URL,
    fetch_catalog,
    normalize_csv,
)


class FakeResponse:
    def __init__(self, content, url=SOURCE_CSV_URL):
        self.content = content
        self.url = url


class ComputeSpecsDBFetcherTests(unittest.TestCase):
    def setUp(self):
        self.headers = [
            "CPU Model Name", "Family", "CPU Model", "Codename", "Cores",
            "Threads", "Max Turbo Frequency (GHz)", "L3 Cache (MB)",
            "TDP (W)", "Launch Year", "Max Memory (TB)", "Validated",
        ]
        self.rows = [
            {
                "CPU Model Name": "AMD EPYC 4564P 16-Core Processor",
                "Family": "AMD EPYC", "CPU Model": "EPYC 4564P",
                "Codename": "Raphael", "Cores": "16", "Threads": "32",
                "Max Turbo Frequency (GHz)": "5.7", "L3 Cache (MB)": "64",
                "TDP (W)": "170", "Launch Year": "2024",
                "Max Memory (TB)": "0.192", "Validated": "True",
            },
            {
                "CPU Model Name": "Intel Xeon Example",
                "Family": "Intel Xeon", "CPU Model": "Xeon Example",
                "Codename": "Example", "Cores": "8", "Threads": "16",
                "Max Turbo Frequency (GHz)": "3.8", "L3 Cache (MB)": "24",
                "TDP (W)": "95", "Launch Year": "2020",
                "Max Memory (TB)": "2", "Validated": "False",
            },
        ]

    def _csv_bytes(self):
        from io import StringIO

        buffer = StringIO(newline="")
        writer = csv.DictWriter(buffer, fieldnames=self.headers)
        writer.writeheader()
        writer.writerows(self.rows)
        return buffer.getvalue().encode("utf-8-sig")

    def test_only_validated_rows_are_normalized_and_raw_columns_are_retained(self):
        headers, rows, summary = normalize_csv(self._csv_bytes())
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["name"], "AMD EPYC 4564P")
        self.assertEqual(
            rows[0]["compute_specs_cpu_model_name"],
            "AMD EPYC 4564P 16-Core Processor",
        )
        self.assertEqual(rows[0]["brand"], "AMD")
        self.assertEqual(rows[0]["processor_type"], "cpu")
        self.assertEqual(rows[0]["cores"], "16")
        self.assertEqual(rows[0]["threads"], "32")
        self.assertEqual(rows[0]["boost_clock"], "5.7 GHz")
        self.assertEqual(rows[0]["tdp"], "170 W")
        self.assertEqual(rows[0]["category"], "Server")
        self.assertEqual(rows[0]["compute_specs_codename"], "Raphael")
        self.assertEqual(rows[0]["compute_specs_validated"], "True")
        self.assertEqual(len(headers), len(set(headers)))
        self.assertEqual(summary["validated_rows_written"], 1)
        self.assertEqual(summary["unvalidated_rows_skipped"], 1)
        self.assertEqual(summary["database_changes"], "none")

    def test_normalizes_vendor_display_decorations_without_losing_model_tokens(self):
        from tools.fetch_compute_specs_db import _canonical_cpu_name

        cases = {
            "AMD Opteron(TM) Processor 6212": "AMD Opteron 6212",
            "AMD Opteron(tm) Processor 6378": "AMD Opteron 6378",
            "Intel(R) Core(TM) i7-5960X CPU @ 3.00": "Intel Core i7-5960X",
            "Intel(R) Xeon(R) CPU E5-2620 v2 @ 2.10": "Intel Xeon E5-2620 v2",
            "Intel(R) Xeon(R) CPU W-2125 CPU @ 4.00": "Intel Xeon W-2125",
            "Intel(R) Xeon(R) CPU E3-1270 v6 @ 3.80": "Intel Xeon E3-1270 v6",
            "Intel(R) Xeon(R) CPU E5-1650 v2 @ 3.50": "Intel Xeon E5-1650 v2",
            "AMD EPYC 7773X 64-Core Processor": "AMD EPYC 7773X",
        }
        for source_name, expected in cases.items():
            with self.subTest(source_name=source_name):
                self.assertEqual(_canonical_cpu_name(source_name), expected)

    def test_required_headers_are_enforced(self):
        raw = b"CPU Model Name,Validated\nCPU,True\n"
        with self.assertRaisesRegex(ValueError, "missing required columns"):
            normalize_csv(raw)

    def test_fetch_writes_csv_and_summary_and_refuses_overwrite(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            output = root / "normalized.csv"
            summary_path = root / "summary.json"
            calls = []

            def fake_get(url):
                calls.append(url)
                return FakeResponse(self._csv_bytes())

            summary = fetch_catalog(output, summary_path, get=fake_get)
            self.assertEqual(calls, [SOURCE_CSV_URL])
            self.assertEqual(summary["validated_rows_written"], 1)
            self.assertTrue(output.is_file())
            self.assertTrue(summary_path.is_file())
            with summary_path.open("r", encoding="utf-8") as handle:
                saved = json.load(handle)
            self.assertEqual(saved["source_name"], "compute_specs_db")
            with self.assertRaises(FileExistsError):
                fetch_catalog(output, summary_path, get=fake_get)

    def test_rejects_unexpected_redirect_host(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            with self.assertRaisesRegex(ValueError, "Unexpected redirect host"):
                fetch_catalog(
                    root / "normalized.csv",
                    root / "summary.json",
                    get=lambda _url: FakeResponse(
                        self._csv_bytes(), "https://example.invalid/data.csv"
                    ),
                )


if __name__ == "__main__":
    unittest.main()
