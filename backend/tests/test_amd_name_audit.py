from __future__ import annotations

import sys
import unittest
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from tools.analyze_amd_name_matches import normalize_identity


class AMDNameAuditNormalizationTests(unittest.TestCase):
    def test_ignores_trademark_and_vendor_prefix(self):
        self.assertEqual(
            normalize_identity("AMD Ryzen™ 7 449", "AMD"),
            normalize_identity("Ryzen 7 449", "AMD"),
        )

    def test_normalizes_hyphen_variants_as_spacing(self):
        self.assertEqual(
            normalize_identity("AMD FX-6100", "AMD"),
            normalize_identity("FX 6100", "AMD"),
        )

    def test_preserves_model_suffixes(self):
        variants = [
            normalize_identity("Ryzen 7 7800X3D", "AMD"),
            normalize_identity("Ryzen 7 7800X", "AMD"),
            normalize_identity("Ryzen 7 PRO 7800X3D", "AMD"),
            normalize_identity("Ryzen 7 7800X3D GE", "AMD"),
        ]
        self.assertEqual(len(set(variants)), len(variants))

    def test_preserves_ai_and_plus_tokens(self):
        self.assertNotEqual(
            normalize_identity("Ryzen AI Z2 Extreme", "AMD"),
            normalize_identity("Ryzen Z2 Extreme", "AMD"),
        )
        self.assertNotEqual(
            normalize_identity("Ryzen AI Max+ PRO 495", "AMD"),
            normalize_identity("Ryzen AI Max PRO 495", "AMD"),
        )


if __name__ == "__main__":
    unittest.main()
