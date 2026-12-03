import importlib.util
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path


SCRIPT = Path(__file__).resolve().parents[1] / "logo_ledger.py"
spec = importlib.util.spec_from_file_location("logo_ledger", SCRIPT)
ledger = importlib.util.module_from_spec(spec)
spec.loader.exec_module(ledger)


class LedgerTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.root = Path(self.temp.name)
        for name in ("方案.pptx", "原图.png", "底图.png", "成品.png", "封底.png", "原稿.svg"):
            (self.root / name).write_bytes(b"fixture")
        self.item = {
            "id": "p1-logo1", "file": "方案.pptx", "page": 1,
            "location": "主背景板", "bbox": [10, 20, 100, 30],
            "logo_master": "原稿.svg", "scene": "复杂纹理", "status": "passed",
            "evidence": {"before": "原图.png", "cleaned": "底图.png", "final": "成品.png"},
            "checks": {k: True for k in ledger.CHECKS},
        }

    def tearDown(self):
        self.temp.cleanup()

    def validate(self):
        return ledger.validate({"items": [self.item]}, self.root)

    def test_passed_requires_real_evidence_and_explicit_checks(self):
        self.assertEqual(self.validate(), [self.item])
        del self.item["evidence"]["final"]
        with self.assertRaisesRegex(ledger.LedgerError, "evidence.final"):
            self.validate()
        self.item["evidence"]["final"] = "成品.png"
        self.item["checks"]["zoom"] = False
        with self.assertRaisesRegex(ledger.LedgerError, "checks.zoom"):
            self.validate()
        self.item["checks"]["zoom"] = True
        (self.root / "成品.png").unlink()
        with self.assertRaisesRegex(ledger.LedgerError, "不存在"):
            self.validate()

    def test_cleaned_stage_or_explanation_required(self):
        del self.item["evidence"]["cleaned"]
        with self.assertRaisesRegex(ledger.LedgerError, "cleaning_not_needed_reason"):
            self.validate()
        self.item["cleaning_not_needed_reason"] = "替换独立矢量对象，无需去字底图"
        self.validate()

    def test_shared_use_requires_its_own_final_evidence_and_checks(self):
        self.item["uses"] = [{"file": "方案.pptx", "page": 25, "location": "封底"}]
        with self.assertRaisesRegex(ledger.LedgerError, "final_view"):
            self.validate()
        self.item["uses"][0]["final_view"] = "封底.png"
        self.item["uses"][0]["checks"] = {k: True for k in ledger.USE_CHECKS}
        self.validate()
        self.item["uses"][0]["checks"]["final_file"] = False
        with self.assertRaisesRegex(ledger.LedgerError, "final_file"):
            self.validate()

    def test_pending_reason_and_page_validation(self):
        self.item["status"] = "needs_review"
        self.item.pop("logo_master")
        self.item.pop("evidence")
        self.item.pop("checks")
        with self.assertRaisesRegex(ledger.LedgerError, "reason"):
            self.validate()
        self.item["reason"] = "字标太小，无法可靠判断"
        self.validate()
        self.item["page"] = True
        with self.assertRaisesRegex(ledger.LedgerError, "page"):
            self.validate()

    def test_invalid_coordinates_and_status_are_reported(self):
        self.item["bbox"] = [10, 20, float("nan"), 20]
        with self.assertRaisesRegex(ledger.LedgerError, "bbox"):
            self.validate()
        self.item["bbox"] = [10, 20, 100, 20]
        self.item["status"] = []
        with self.assertRaisesRegex(ledger.LedgerError, "status"):
            self.validate()

    def test_real_cli_report_and_invalid_return_code(self):
        path = self.root / "台账.json"
        out = self.root / "报告.md"
        path.write_text(json.dumps({"title": "标识检查", "items": [self.item]}, ensure_ascii=False), encoding="utf-8")
        result = subprocess.run([sys.executable, str(SCRIPT), str(path), "-o", str(out)], capture_output=True, text=True)
        self.assertEqual(result.returncode, 0, result.stderr)
        report = out.read_text(encoding="utf-8")
        self.assertIn("已修正并检查", report)
        self.assertIn("底图.png", report)
        self.assertIn("不等于自动证明", report)
        result = subprocess.run([sys.executable, str(SCRIPT), str(path), "-o", str(out)], capture_output=True, text=True)
        self.assertEqual(result.returncode, 2)
        self.assertEqual(out.read_text(encoding="utf-8"), report)
        self.item["status"] = "passed"
        self.item["checks"]["context"] = False
        path.write_text(json.dumps({"items": [self.item]}, ensure_ascii=False), encoding="utf-8")
        result = subprocess.run([sys.executable, str(SCRIPT), str(path)], capture_output=True, text=True)
        self.assertEqual(result.returncode, 2)
        self.assertIn("checks.context", result.stderr)
        self.item["checks"]["context"] = True
        contents = json.dumps({"items": [self.item]}, ensure_ascii=False)
        path.write_text(contents, encoding="utf-8")
        result = subprocess.run([sys.executable, str(SCRIPT), str(path), "-o", str(path)], capture_output=True, text=True)
        self.assertEqual(result.returncode, 2)
        self.assertEqual(path.read_text(encoding="utf-8"), contents)


if __name__ == "__main__":
    unittest.main()
