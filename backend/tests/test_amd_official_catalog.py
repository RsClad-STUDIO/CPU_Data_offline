import unittest

from tools.fetch_amd_official_catalog import parse_amd_catalog_html


class AMDOfficialCatalogTests(unittest.TestCase):
    def test_parses_official_table_and_product_link(self):
        html = """
        <html><body><table>
          <thead><tr>
            <th>Name</th><th>Former Codename</th><th># of CPU Cores</th>
            <th># of Threads</th><th>Max. Boost Clock</th><th>Base Clock</th>
            <th>Default TDP</th><th>Processor Technology for CPU Cores</th>
            <th>CPU Socket</th><th>System Memory Type</th><th>Graphics Model</th>
            <th>Form Factor</th><th>Product ID Boxed</th>
          </tr></thead>
          <tbody><tr>
            <td><a href="/en/products/processors/desktops/ryzen/7000-series/amd-ryzen-7-7700x.html">AMD Ryzen 7 7700X</a></td>
            <td>Raphael</td><td>8</td><td>16</td><td>Up to 5.4 GHz</td>
            <td>4.5 GHz</td><td>105W</td><td>TSMC 5nm FinFET</td>
            <td>AM5</td><td>DDR5</td><td>AMD Radeon Graphics</td>
            <td>Desktop</td><td>100-000000591</td>
          </tr></tbody>
        </table></body></html>
        """
        rows = parse_amd_catalog_html(html, "https://www.amd.com/en/products/specifications/processors.html")
        self.assertEqual(len(rows), 1)
        self.assertEqual(rows[0]["name"], "AMD Ryzen 7 7700X")
        self.assertEqual(rows[0]["brand"], "AMD")
        self.assertEqual(rows[0]["cores"], "8")
        self.assertEqual(rows[0]["threads"], "16")
        self.assertEqual(rows[0]["socket"], "AM5")
        self.assertEqual(rows[0]["source_record_id"], "100-000000591")
        self.assertEqual(
            rows[0]["source_url"],
            "https://www.amd.com/en/products/processors/desktops/ryzen/7000-series/amd-ryzen-7-7700x.html",
        )

    def test_rejects_page_without_recognized_catalogue(self):
        with self.assertRaises(ValueError):
            parse_amd_catalog_html("<html><table><tr><th>Other</th></tr></table></html>",
                                   "https://www.amd.com/")


if __name__ == "__main__":
    unittest.main()
