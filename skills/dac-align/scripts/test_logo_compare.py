#!/usr/bin/env python3
"""Behavioral regression checks for logo_compare.py; requires Pillow."""

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

from PIL import Image


SCRIPT = Path(__file__).with_name("logo_compare.py")


class LogoCompareTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name)
        image = Image.new("RGBA", (100, 80), (50, 40, 90, 255))
        image.save(self.root / "before.png")
        image.save(self.root / "clean.png")
        for y in range(20, 25):
            for x in range(10, 14):
                image.putpixel((x, y), (240, 230, 255, 255))
        # Alpha-only change outside the expected logo area must be counted.
        image.putpixel((99, 79), (50, 40, 90, 254))
        image.save(self.root / "after.png")
        (self.root / "regions.json").write_text(json.dumps({"regions": [
            {"id": "sample", "box": [10, 20, 14, 25]}
        ]}), encoding="utf-8")
        self.base = [sys.executable, str(SCRIPT), "--before", str(self.root / "before.png"),
                     "--after", str(self.root / "after.png"), "--regions", str(self.root / "regions.json"),
                     "--out", str(self.root / "out"), "--padding", "2"]

    def run_compare(self, args):
        return subprocess.run(args, capture_output=True, text=True, check=False)

    def test_pixel_scope_clean_intermediate_and_no_visual_verdict(self):
        result = self.run_compare(self.base + ["--clean", str(self.root / "clean.png")])
        self.assertEqual(result.returncode, 0, result.stderr)
        data = json.loads((self.root / "out" / "summary.json").read_text())
        self.assertEqual(data["changed_pixels"], 21)
        self.assertEqual(data["changed_pixels_outside_all_contexts"], 1)
        self.assertEqual(data["regions"][0]["changed_pixels_in_context"], 20)
        self.assertEqual(data["regions"][0]["visual_status"], "not_assessed")
        with Image.open(self.root / "out" / "region_001.png") as img:
            img.verify()

    def test_rejects_dimension_mismatch(self):
        Image.new("RGB", (99, 80)).save(self.root / "bad.png")
        args = self.base.copy()
        args[args.index("--after") + 1] = str(self.root / "bad.png")
        result = self.run_compare(args)
        self.assertEqual(result.returncode, 2)
        self.assertIn("dimensions differ", result.stderr)
        self.assertFalse((self.root / "out" / "summary.json").exists())

    def test_rejects_outside_coordinates(self):
        (self.root / "regions.json").write_text(json.dumps({"regions": [
            {"id": "x", "box": [1, 1, 101, 10]}
        ]}), encoding="utf-8")
        result = self.run_compare(self.base)
        self.assertEqual(result.returncode, 2)
        self.assertIn("outside image", result.stderr)

    def test_does_not_overwrite_existing_output(self):
        self.assertEqual(self.run_compare(self.base).returncode, 0)
        summary = self.root / "out" / "summary.json"
        before = summary.read_bytes()
        result = self.run_compare(self.base)
        self.assertEqual(result.returncode, 2)
        self.assertIn("already exist", result.stderr)
        self.assertEqual(summary.read_bytes(), before)


if __name__ == "__main__":
    unittest.main()
