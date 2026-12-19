"""Archive cache regression checks use only fabricated workbooks."""
import os
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
from threading import Event
from unittest.mock import patch

from app import payroll_history as archive
from app.payroll_preview import preview_payroll
from tests.test_payroll_preview import workbook, workbook_with_new_deduction


class ArchiveCacheTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.raw = workbook()
        self.month = "2026-10"

    def preview(self, raw=None):
        return archive.preview_archive(raw if raw is not None else self.raw, self.month, self.root)

    def test_cache_reuses_content_but_returns_independent_snapshots(self):
        with patch.object(archive, "preview_payroll", wraps=preview_payroll) as parse:
            first = self.preview()
            first["rows"][0]["salary_history"] = [{"sg": 99}]
            first["rows"][0]["new_deductions_confirmed"] = True
            second = self.preview()
            self.assertEqual(parse.call_count, 1)
            self.assertNotIn("salary_history", second["rows"][0])
            self.assertNotIn("new_deductions_confirmed", second["rows"][0])
            changed = self.preview(workbook_with_new_deduction())
            self.assertEqual(parse.call_count, 2)
            self.assertEqual(changed["rows"][0]["net"], "29455.00")

    def test_repeated_imports_never_replace_archived_workbook(self):
        path = self.root / (self.month + ".xlsx")
        path.write_bytes(self.raw)
        qa = workbook_with_new_deduction()
        with patch.dict(os.environ, PAYROLL_ARCHIVE_DIR=str(self.root)):
            for _ in range(2):
                result = archive.import_preview(qa, self.month)
                self.assertFalse(result["stored"])
                self.assertEqual(result["rows"][0]["net"], "29455.00")
            self.assertEqual(path.read_bytes(), self.raw)
            self.assertEqual(list(self.root.iterdir()), [path])
            self.assertEqual(self.preview()["rows"][0]["net"], "29955.00")

    def test_import_cache_uses_exact_digest_month_and_independent_snapshots(self):
        from app import payroll_history as module
        with patch.dict(os.environ, PAYROLL_ARCHIVE_DIR=str(self.root)), patch.object(module, "_cache", module.OrderedDict()), patch.object(module, "preview_payroll", wraps=preview_payroll) as parse:
            first = module.import_preview(self.raw, self.month)
            first["rows"][0]["new_deductions_confirmed"] = True
            second = module.import_preview(self.raw, self.month)
            self.assertEqual(parse.call_count, 1)
            self.assertNotIn("new_deductions_confirmed", second["rows"][0])
            changed = module.import_preview(workbook_with_new_deduction(), self.month)
            self.assertEqual(parse.call_count, 2)
            self.assertEqual(changed["rows"][0]["net"], "29455.00")
            module.import_preview(self.raw, "2026-12")
            self.assertEqual(parse.call_count, 3)

    def test_evidence_content_change_invalidates_even_with_same_mtime_and_size(self):
        evidence = self.root / (self.month + ".payslips.json")
        evidence.write_text('{"version":0}', encoding="utf-8")
        stamp = evidence.stat()
        with patch.object(archive, "preview_payroll", wraps=preview_payroll) as parse:
            self.preview()
            evidence.write_text('{"version":1}', encoding="utf-8")
            os.utime(evidence, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))
            self.preview()
            self.assertEqual(parse.call_count, 2)
            directory = self.root / (self.month + "-payslips")
            directory.mkdir()
            pdf = directory / "QA.pdf"
            pdf.write_bytes(b"test")
            self.preview()
            self.assertEqual(parse.call_count, 3)
            stamp = pdf.stat()
            pdf.write_bytes(b"next")
            os.utime(pdf, ns=(stamp.st_atime_ns, stamp.st_mtime_ns))
            self.preview()
            self.assertEqual(parse.call_count, 4)

    def test_warm_and_on_demand_requests_share_validation(self):
        started, release = Event(), Event()
        def slow_parse(*args, **kwargs):
            started.set()
            release.wait(3)
            return preview_payroll(*args, **kwargs)
        with patch.object(archive, "preview_payroll", side_effect=slow_parse) as parse:
            with ThreadPoolExecutor(max_workers=2) as pool:
                first = pool.submit(self.preview)
                self.assertTrue(started.wait(2))
                second = pool.submit(self.preview)
                release.set()
                self.assertEqual(first.result(timeout=4), second.result(timeout=4))
                self.assertEqual(parse.call_count, 1)

    def test_evidence_change_during_validation_is_not_cached(self):
        evidence = self.root / (self.month + ".payslips.json")
        def edit_during_parse(*args, **kwargs):
            result = preview_payroll(*args, **kwargs)
            evidence.write_text("{}", encoding="utf-8")
            return result
        with patch.object(archive, "preview_payroll", side_effect=edit_during_parse):
            with self.assertRaisesRegex(ValueError, "evidence changed"):
                self.preview()
        with patch.object(archive, "preview_payroll", wraps=preview_payroll) as parse:
            self.preview()
            self.assertEqual(parse.call_count, 1)
