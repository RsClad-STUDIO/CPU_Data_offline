import csv
import tempfile
import unittest
from pathlib import Path

from tools.normalize_amd_official_csv import SOURCE_URL, normalize_file, normalize_rows


class AMDOfficialCSVNormalizationTests(unittest.TestCase):
    def setUp(self):
        self.headers = [
            "Name", "Family", "Series", "Form Factor", "Former Codename",
            "# of CPU Cores", "# of Threads", "Max. Boost Clock", "Base Clock",
            "L2 Cache", "L3 Cache", "Default TDP", "L1 Cache",
            "AMD Configurable TDP (cTDP)", "Processor Technology for CPU Cores",
            "CPU Socket", "Launch Date", "System Memory Type", "Memory Channels",
            "System Memory Specification", "Graphics Model", "Graphics Core Count",
            "Product ID Boxed", "Product ID Tray", "Product ID MPK",
            "Supported Technologies",
        ]
        self.source_row = {
            "Name": "AMD Ryzen™ 7 7700X",
            "Family": "Ryzen",
            "Series": "Ryzen 7000 Series",
            "Form Factor": "Desktops, Boxed Processor",
            "Former Codename": "Raphael",
            "# of CPU Cores": "8",
            "# of Threads": "16",
            "Max. Boost Clock": "Up to 5.4 GHz",
            "Base Clock": "4.5 GHz",
            "L2 Cache": "8 MB",
            "L3 Cache": "32 MB",
            "Default TDP": "105W",
            "L1 Cache": "512 KB",
            "AMD Configurable TDP (cTDP)": "",
            "Processor Technology for CPU Cores": "TSMC 5nm FinFET",
            "CPU Socket": "AM5",
            "Launch Date": "9/27/2022",
            "System Memory Type": "DDR5",
            "Memory Channels": "2",
            "System Memory Specification": "Up to 5200 MT/s",
            "Graphics Model": "AMD Radeon Graphics",
            "Graphics Core Count": "2",
            "Product ID Boxed": "100-000000591",
            "Product ID Tray": "",
            "Product ID MPK": "",
            "Supported Technologies": "AMD EXPO™, Precision Boost 2",
        }

    def test_maps_canonical_fields_and_preserves_all_source_columns(self):
        headers, rows = normalize_rows(self.headers, [self.source_row])
        row = rows[0]
        self.assertEqual(row["name"], "AMD Ryzen™ 7 7700X")
        self.assertEqual(row["brand"], "AMD")
        self.assertEqual(row["family"], "Ryzen")
        self.assertEqual(row["cores"], "8")
        self.assertEqual(row["threads"], "16")
        self.assertEqual(row["boost_clock"], "Up to 5.4 GHz")
        self.assertEqual(row["tdp"], "105W")
        self.assertEqual(row["source_record_id"], "100-000000591")
        self.assertEqual(row["source_url"], SOURCE_URL)
        self.assertEqual(row["amd_former_codename"], "Raphael")
        self.assertEqual(row["amd_supported_technologies"], "AMD EXPO™, Precision Boost 2")
        self.assertEqual(len(headers), len(set(headers)))
        self.assertEqual(len([key for key in row if key.startswith("amd_")]), len(self.headers))

    def test_requires_core_identity_columns(self):
        with self.assertRaisesRegex(ValueError, "missing required columns"):
            normalize_rows(["Name", "Family"], [{"Name": "CPU", "Family": "Ryzen"}])

    def test_file_conversion_writes_summary_and_refuses_overwrite(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            source = root / "source.csv"
            output = root / "normalized.csv"
            summary = root / "summary.json"
            with source.open("w", encoding="utf-8-sig", newline="") as handle:
                writer = csv.DictWriter(handle, fieldnames=self.headers)
                writer.writeheader()
                writer.writerow(self.source_row)
            result = normalize_file(source, output, summary)
            self.assertEqual(result["rows_read"], 1)
            self.assertEqual(result["rows_written"], 1)
            self.assertTrue(output.is_file())
            self.assertTrue(summary.is_file())
            with self.assertRaises(FileExistsError):
                normalize_file(source, output, summary)


if __name__ == "__main__":
    unittest.main()
