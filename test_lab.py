"""Failure controls for the report's independent catalog and pixel comparisons."""
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest

from PIL import Image

from build_evidence import verify_pixels
from run_lab import Store, load, verify_catalog


class CatalogTest(unittest.TestCase):
    def setUp(self):
        self.expected = load("expected")
        self.snapshot = {
            "product_id": 901,
            "variation_rows": [
                dict(zip(self.expected["variation_fields"], row), id=index, parent_id=901)
                for index, row in enumerate(self.expected["after"], 1)
            ],
            "control": dict(self.expected["control"], id=812),
            "tax_region": "US:OR",
            "tax_bp": 825,
        }

    def test_valid_catalog(self):
        verify_catalog(self.snapshot, self.expected, "after")

    def test_equal_total_wrong_sku_assignment(self):
        rows = self.snapshot["variation_rows"]
        rows[0]["stock"], rows[1]["stock"] = rows[1]["stock"], rows[0]["stock"]
        with self.assertRaisesRegex(RuntimeError, "identity, price, tax or stock mismatch"):
            verify_catalog(self.snapshot, self.expected, "after")

    def test_changed_control_variation_id_and_rate(self):
        changes = [
            ("control product changed", lambda item: item["control"].update(stock=8)),
            ("Duplicate variation IDs", lambda item: item["variation_rows"][1].update(id=1)),
            ("Variation parent mismatch", lambda item: item["variation_rows"][1].update(parent_id=900)),
            ("tax rate mismatch", lambda item: item.update(tax_bp=850)),
        ]
        for message, alter in changes:
            with self.subTest(message=message):
                broken = deepcopy(self.snapshot)
                alter(broken)
                with self.assertRaisesRegex(RuntimeError, message):
                    verify_catalog(broken, self.expected, "after")

    def test_resource_name_must_be_scoped(self):
        with self.assertRaisesRegex(RuntimeError, "Invalid owned fixture name"):
            Store("production")


class PixelTest(unittest.TestCase):
    def test_pixel_check_requires_real_change_and_exact_rollback(self):
        with TemporaryDirectory() as folder:
            location = Path(folder)
            for phase in ("before", "after", "restored"):
                Image.new("RGB", (2, 3), "black").save(location / f"{phase}.png")
            with self.assertRaisesRegex(ValueError, "0/0"):
                verify_pixels(location)
            Image.new("RGB", (2, 3), "blue").save(location / "after.png")
            self.assertEqual(verify_pixels(location), {
                "changed_pixels_after_batch": 6, "different_pixels_after_restore": 0,
            })
            Image.new("RGB", (2, 3), "blue").save(location / "restored.png")
            with self.assertRaisesRegex(ValueError, "6/6"):
                verify_pixels(location)
