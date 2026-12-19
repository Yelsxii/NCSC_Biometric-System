"""Fictional records only. Exercise both workbook and independent evidence paths."""
import hashlib
import io
import json
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from app.payroll_history import import_preview
from app.payroll_slip import hold_reason

from openpyxl import load_workbook
from app.payroll_evidence import parse_slip, receipt
from app.payroll_preview import preview_payroll
try:
    from .test_payroll_preview import workbook, review_workbook
except ImportError:
    from test_payroll_preview import workbook, review_workbook


def edited(changes, tabs=()):
    wb = load_workbook(io.BytesIO(workbook()))
    for addr, value in changes.items():
        wb.active[addr] = value
    for code, period in tabs:
        sheet = wb.create_sheet()
        for addr, value in {"E11": "PAY PERIOD:", "G11": period, "G8": code,
                            "I16": 31705, "I21": 33705, "I38": 3750, "I41": 29955,
                            "I42": 14977.5, "I43": 14977.5}.items():
            sheet[addr] = value
    stream = io.BytesIO()
    wb.save(stream)
    wb.close()
    return stream.getvalue()


SLIP = """EMPLOYEE NO: QA-001
PAY PERIOD: DECEMBER 1-31, 2026
Basic Salary: ₱31,705.00
GROSS COMPENSATIONS: ₱33,705.00
TOTAL DEDUCTIONS ₱3,750.00
NET SALARY
Fictional salary ₱29,955.00
1st Half Pay: 14,977.50
2nd Half Pay: 14,977.50
"""


class ReconciliationTests(unittest.TestCase):
    def test_archive_label_does_not_change_import_checks(self):
        raw = edited({"V16":100, "R16":2600})
        strict = preview_payroll(raw, "2026-10")
        self.assertEqual(strict["review_count"], 1)
        self.assertIsNone(strict["rows"][0]["deduction_items"][5]["template_label"])
        archive = preview_payroll(raw, "2026-10", archive_review=True)
        self.assertEqual(archive["review_count"], 0)
        self.assertEqual(archive["rows"][0]["deductions"], "3750.00")
        self.assertTrue(archive["rows"][0]["deduction_items"][5]["classification_pending"])

    def test_gfal_columns_remain_separate(self):
        raw = edited({"W16":100, "X16":200, "R16":2400})
        row = preview_payroll(raw, "2026-10", archive_review=True)["rows"][0]
        self.assertIn("W16", row["review_details"][0])
        self.assertEqual([d["amount"] for d in row["deduction_items"][6:8]], ["100.00", "200.00"])

    def test_loan_cell_does_not_hide_math_or_total_errors(self):
        raw = edited({"V16":100,"AH17":10})
        d = preview_payroll(raw, "2026-10", archive_review=True)
        self.assertEqual(d["calculation_differences"], 2)
        self.assertEqual(d["review_count"], 1)
        self.assertIn("Deductions differs", d["rows"][0]["issues"][0])
        self.assertTrue(d["warnings"])

    def test_conflicting_payslip_line_keeps_source_label(self):
        raw = edited({"V16":100, "R16":2600}, [("QA-001","October 1-31, 2026")])
        for title, value, expected in [("GSIS Loan (EML)",100,0),("GSIS Loan (EML)",99,1),("Policy",100,1)]:
            wb = load_workbook(io.BytesIO(raw))
            sheet = wb.worksheets[-1]
            sheet["E30"], sheet["I30"] = title, value
            stream = io.BytesIO()
            wb.save(stream)
            wb.close()
            d = preview_payroll(stream.getvalue(), "2026-10", archive_review=True)
            self.assertEqual(d["review_count"], expected)
            item = d["rows"][0]["deduction_items"][5]
            self.assertEqual(item["amount"], "100.00")
            self.assertEqual(item["template_label"], None if expected else "GSIS Loan (EML)")

    def test_workbook_values_keep_source_cells_separate_from_checks(self):
        raw = edited({"K16": 0, "Q16": "-", "R16": 2700, "V16": 100,
                      "AH16": 14977.49, "AI16": 14977.50})
        row = preview_payroll(raw, "2026-10", archive_review=True)["rows"][0]
        cells = {v["cell"]: v for v in row["workbook_items"]}
        self.assertEqual(len(cells), 27)
        self.assertEqual(cells["K16"]["amount"], "0.00")
        self.assertFalse(cells["K16"]["blank"])
        for addr in ("L16", "W16", "AF16"):
            self.assertTrue(cells[addr]["blank"])
            self.assertIsNone(cells[addr]["amount"])
        self.assertEqual(cells["Q16"]["placeholder"], "-")
        self.assertIsNone(cells["Q16"]["amount"])
        self.assertEqual(cells["V16"]["label"], "GSIS (Policy)")
        self.assertEqual(cells["V16"]["amount"], "100.00")
        self.assertEqual(cells["AH16"]["amount"], "14977.49")
        self.assertEqual(cells["AI16"]["amount"], "14977.50")
        self.assertEqual(cells["AJ16"]["amount"], "29955.00")
        self.assertEqual(row["cutoff_check"]["combined"], "29954.99")
        self.assertEqual(row["cutoff_check"]["status"], "difference")

    def test_uncached_or_invalid_workbook_value_never_becomes_blank(self):
        for value in ("=1+2", "N/A"):
            row = preview_payroll(edited({"K16": value}), "2026-10", archive_review=True)["rows"][0]
            item = row["workbook_items"][1]
            self.assertEqual(item["cell"], "K16")
            self.assertFalse(item["blank"])
            self.assertIsNone(item["amount"])
            self.assertTrue(row["issues"])

    def test_balanced_dash_preserves_source(self):
        for dash in ("-", "–", "—"):
            raw = review_workbook(dash=dash)
            d = preview_payroll(raw, "2026-12", archive_review=True)
            row = d["rows"][-1]
            self.assertEqual(row["deduction_items"][0]["placeholder"], dash)
            self.assertIsNone(row["deduction_items"][0]["amount"])
            self.assertEqual(row["deduction_items"][1]["amount"], "2800.00")
            self.assertEqual(row["deductions"], "3750.00")
            self.assertFalse(row["issues"])
            fresh = preview_payroll(raw, "2026-12")
            self.assertEqual(fresh["rows"][-1]["deduction_items"], row["deduction_items"])
            self.assertEqual(fresh["unresolved_amounts"], 0)
            self.assertFalse(fresh["rows"][-1]["issues"])
            self.assertFalse(fresh["stored"])

    def test_dash_with_gap_or_incomplete_stays_for_review(self):
        for raw in (review_workbook(other_tax_offset=0), review_workbook(missing_other=True),
                    review_workbook(dash="N/A"), review_workbook(dash="--"), edited({"J16": "-"})):
            d = preview_payroll(raw, "2026-10", archive_review=True)
            self.assertGreater(d["unresolved_amounts"], 0)
            self.assertTrue(any("hold" in w for w in d["warnings"]))

    def test_blank_zero_and_dash_are_distinct(self):
        d = preview_payroll(edited({"Q16":"-", "R16":2800, "S16":0}), "2026-10", archive_review=True)
        tax, _, zero, blank = d["rows"][0]["deduction_items"][:4]
        self.assertEqual(tax["placeholder"], "-")
        self.assertTrue(blank["blank"])
        self.assertFalse(zero["blank"])
        self.assertEqual(zero["amount"], "0.00")

    def test_uneven_valid_cutoffs_are_not_recomputed(self):
        d = preview_payroll(edited({"AH16":14977.51, "AI16":14977.49, "AH17":14977.51, "AI17":14977.49}),
                            "2026-10", archive_review=True)
        row = d["rows"][0]
        self.assertEqual((row["first"], row["second"]), ("14977.51", "14977.49"))
        self.assertEqual(row["cutoff_check"]["status"], "match")
        self.assertEqual(row["cutoff_check"]["combined"], row["net"])
        self.assertFalse(row["issues"])
        self.assertFalse(d["warnings"])

    def test_cent_gap_is_detected_even_if_due_matches_net(self):
        row = preview_payroll(edited({"AH16":14977.49}), "2026-10", archive_review=True)["rows"][0]
        self.assertEqual(row["cutoff_check"]["difference"], "-0.01")
        self.assertTrue(any("AH16 + AI16" in issue for issue in row["issues"]))

    def test_unknown_cutoff_never_passes(self):
        row = preview_payroll(edited({"AI16":"-"}), "2026-10", archive_review=True)["rows"][0]
        self.assertEqual(row["cutoff_check"]["status"], "unknown")
        self.assertIsNone(row["cutoff_check"]["combined"])

    def test_prior_heading_only_demoted_with_matching_full_period(self):
        good = ("QA-001", "December 1-31, 2026")
        data = preview_payroll(edited({}, [good]), "2026-12", archive_review=True)
        self.assertEqual(data["period_evidence"]["count"], 1)
        self.assertIn("OCTOBER", data["source_period"])
        self.assertFalse(data["warnings"])
        self.assertIn("D4", data["notes"][0])
        strict = preview_payroll(edited({}, [good]), "2026-12")
        self.assertTrue(strict["warnings"])
        for tabs in [[], [good, good], [("other", good[1])], [(good[0], "December 1-15, 2026")],
                     [(good[0], "November 1-30, 2026")]]:
            d = preview_payroll(edited({}, tabs), "2026-12", archive_review=True)
            self.assertTrue(any("D4" in w for w in d["warnings"]))
        for header in ("For the Period: January 1-31, 2027", None, "For the Period: unknown"):
            self.assertTrue(preview_payroll(edited({"D4": header}, [good]), "2026-12", archive_review=True)["warnings"])

    def test_receipt_bound_to_period_employee_and_totals(self):
        slip = parse_slip(SLIP)
        with tempfile.TemporaryDirectory() as loc:
            path = Path(loc)/"2026-12.payslips.json"
            def check():
                return preview_payroll(workbook(), "2026-12", archive_review=True, archive_dir=loc)
            for value in ({"month":"2026-11"}, {"employee_no":"QA-002"}, {"net":"29954.99"}):
                path.write_text(json.dumps(receipt([{**slip, **value}])))
                self.assertTrue(check()["warnings"])
            path.write_text(json.dumps(receipt([{**slip, "first":"14977.49"}])))
            result = check()
            self.assertFalse(result["warnings"])
            self.assertEqual(result["period_evidence"]["cutoff_gaps"], 1)
            self.assertEqual(result["rows"][0]["first"], "14977.50")
            (Path(loc)/"2026-12-payslips").mkdir()
            self.assertTrue(check()["warnings"])

    def test_reimport_same_register_uses_existing_verified_template(self):
        raw = edited({"V16":100, "X16":200, "R16":2400})
        wb = load_workbook(io.BytesIO(edited({"V16":100, "X16":200, "R16":2400},
                                            [("QA-001", "December 1-31, 2026")])))
        sheet = wb.worksheets[-1]
        sheet["E30"], sheet["I30"] = "GSIS Loan (EML)", 100
        sheet["E31"], sheet["I31"] = "GSIS Loan (GFAL)", 200
        stream = io.BytesIO()
        wb.save(stream)
        wb.close()
        with tempfile.TemporaryDirectory() as loc, patch.dict("os.environ", PAYROLL_ARCHIVE_DIR=loc):
            reference = Path(loc)/"2026-12.xlsx"
            reference.write_bytes(stream.getvalue())
            result = import_preview(raw, "2026-12")
            row = result["rows"][0]
            policy = row["deduction_items"][5]
            self.assertFalse(result["warnings"])
            self.assertFalse(row["issues"])
            self.assertFalse(policy["classification_pending"])
            self.assertTrue(policy["template_label_verified"])
            self.assertEqual((policy["label"], policy["amount"], policy["template_label"]),
                             ("GSIS (Policy)", "100.00", "GSIS Loan (EML)"))
            self.assertFalse(hold_reason(row, result))
            self.assertFalse(result["stored"])
            self.assertEqual(result["sha256"], hashlib.sha256(raw).hexdigest())
            # A changed breakdown with the same gross, deductions and net is not
            # the reconciled register. Both loan and period checks stay active.
            changed = import_preview(edited({"V16":110,"X16":200,"R16":2390}), "2026-12")
            self.assertTrue(changed["warnings"])
            self.assertTrue(changed["rows"][0]["issues"])
            self.assertTrue(hold_reason(changed["rows"][0], changed))
            self.assertTrue(import_preview(raw, "2026-11")["warnings"])
            (Path(loc)/"2026-12.xlsm").write_bytes(raw)
            self.assertTrue(import_preview(raw, "2026-12")["warnings"])
            with self.assertRaises(ValueError):
                import_preview(edited({"Q16":"N/A"}), "2026-12")

    def test_verified_tab_label_requires_complete_matching_period(self):
        for name, label, value in (("QA-001","GSIS Loan (EML)",100),
                                   ("QA-001","GSIS Loan (EML)",99),
                                   ("QA-OTHER","GSIS Loan (EML)",100)):
            wb = load_workbook(io.BytesIO(edited({"V16":100,"R16":2600},
                                                [(name,"December 1-31, 2026")])))
            wb.worksheets[-1]["E30"], wb.worksheets[-1]["I30"] = label, value
            stream = io.BytesIO()
            wb.save(stream)
            wb.close()
            result = preview_payroll(stream.getvalue(), "2026-12", archive_review=True)
            item = result["rows"][0]["deduction_items"][5]
            self.assertEqual(item.get("template_label_verified", False), name == "QA-001" and value == 100)

    def test_mixed_duplicate_or_malformed_slips_rejected(self):
        slip = parse_slip(SLIP)
        with self.assertRaises(ValueError):
            receipt([slip, slip])
        with self.assertRaises(ValueError):
            receipt([slip, {**slip, "month": "2025-12", "employee_no":"QA-002"}])
        with self.assertRaises(ValueError):
            parse_slip(SLIP.replace("TOTAL DEDUCTIONS", "unrecognized"))
