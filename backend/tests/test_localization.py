import json
import tempfile
import unittest
from pathlib import Path

from cpu_data.localization import (
    LocalizationError,
    available_languages,
    load_translations,
)


class LocalizationTests(unittest.TestCase):
    def test_japanese_default(self):
        self.assertEqual(load_translations("ja").gettext("processor_types.unknown"), "未分類")
    def test_english_locale(self):
        self.assertEqual(load_translations("en").gettext("processor_types.unknown"), "Unclassified")
    def test_new_language_and_japanese_fallback(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d)
            (p/"ja.json").write_text(json.dumps({"g":{"a":"日本語","b":"予備"}}),encoding="utf-8")
            (p/"fr.json").write_text(json.dumps({"g":{"a":"Bonjour"}}),encoding="utf-8")
            self.assertEqual(available_languages(p),("fr","ja"))
            t=load_translations("fr",p)
            self.assertEqual(t.gettext("g.a"),"Bonjour")
            self.assertEqual(t.gettext("g.b"),"予備")
    def test_invalid_json_and_values_are_rejected(self):
        with tempfile.TemporaryDirectory() as d:
            p=Path(d); (p/"ja.json").write_text("{bad",encoding="utf-8")
            with self.assertRaises(LocalizationError): load_translations("ja",p)
            (p/"ja.json").write_text(json.dumps({"x":2}),encoding="utf-8")
            with self.assertRaises(LocalizationError): load_translations("ja",p)
if __name__ == "__main__":
    unittest.main()
