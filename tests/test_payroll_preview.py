import io
import unittest
from openpyxl import Workbook, load_workbook
from app.payroll_preview import preview_payroll

def workbook(*, wrong_net=False, missing_sg=False, duplicate=False, uncached=False, invalid_amount=False, invalid_total=False):
    wb=Workbook()
    ws=wb.active
    ws.title="Payroll_ROI"
    ws["D4"]="For the Period: OCTOBER 1-31, 2026"
    headers=["Serial No.","NAME","Position","Employee No.","STEP"]
    if not missing_sg:
        headers+=["SG"]
    headers+=["BASIC PAY-EMPLOYEES","LWOP","TOTAL SALARIES AND WAGE AFTER DEDUCTION","RA","TA","PERA","GROSS AMOUNT EARNED","BIR Tax","GSIS-RLIP","GSIS LOAN (MPL)","GSIS (CPL)","GSIS MPL LITE","GSIS (Policy)","GSIS (GFAL)","GSIS (GFAL)","PhilHealth","PagIBIG","PagIBIG (MP2)","PagIBIG Loan (MPL)","PagIBIG Loan (Calamity)","PagIBIG Loan (Housing)","TOTAL DEDUCTIONS","REFUND","Net Salary","FIRST CUT OFF","SECOND CUT OFF","NET AMOUNT DUE"]
    for c,value in enumerate(headers,4):ws.cell(15,c,value)
    values=[1,"QA EMPLOYEE","QA Position","QA-001",1]+([] if missing_sg else [11])
    values += [31705,None,None,None,None,2000,33705,100,2700,None,None,None,None,None,None,750,200,None,None,None,None,3750,None,29955 if not wrong_net else 29956,14977.50,14977.50,29955]
    if uncached:values[headers.index("BIR Tax")]="=50+50"
    if invalid_amount:values[headers.index("BIR Tax")]="N/A"
    for c,value in enumerate(values,4):ws.cell(16,c,value)
    if duplicate:
        for c,value in enumerate(values,4):ws.cell(17,c,value)
    last=18 if duplicate else 17
    ws.cell(last,5,"T O T A L")
    for label in ("GROSS AMOUNT EARNED","TOTAL DEDUCTIONS","Net Salary","FIRST CUT OFF","SECOND CUT OFF","NET AMOUNT DUE"):
        ws.cell(last,headers.index(label)+4,values[headers.index(label)])
    if invalid_total:ws.cell(last,headers.index("Net Salary")+4,"N/A")
    stream=io.BytesIO();wb.save(stream);wb.close();return stream.getvalue()

def workbook_with_new_deduction(*, duplicate_heading=False, wrong_total=False):
    wb = load_workbook(io.BytesIO(workbook()))
    ws = wb.active
    headers = {cell.value: cell.column for cell in ws[15] if cell.value is not None}
    insertion = headers["GSIS (Policy)"]
    ws.insert_cols(insertion, 2 if duplicate_heading else 1)
    ws.cell(15, insertion, "Cooperative Loan")
    ws.cell(16, insertion, 500)
    if duplicate_heading:
        ws.cell(15, insertion+1, "Cooperative Loan")
        ws.cell(16, insertion+1, 0)
    headers = {cell.value: cell.column for cell in ws[15] if cell.value is not None}
    for label, amount in (("TOTAL DEDUCTIONS", 3750 if wrong_total else 4250),
                          ("Net Salary", 29455), ("FIRST CUT OFF", 14727.50),
                          ("SECOND CUT OFF", 14727.50), ("NET AMOUNT DUE", 29455)):
        ws.cell(16, headers[label], amount)
        ws.cell(17, headers[label], amount)
    output = io.BytesIO()
    wb.save(output)
    wb.close()
    return output.getvalue()

class PayrollPreviewTests(unittest.TestCase):
    def test_new_deduction_between_existing_columns_preserves_source_and_math(self):
        result = preview_payroll(workbook_with_new_deduction(), "2026-10")
        row = result["rows"][0]
        new = next(item for item in row["deduction_items"] if item["new_column"])
        self.assertEqual(new["label"], "Cooperative Loan")
        self.assertEqual(new["amount"], "500.00")
        self.assertEqual(new["cell"], row["new_deduction_columns"][0]["cell"])
        self.assertEqual(row["deductions"], "4250.00")
        self.assertEqual(row["net"], "29455.00")
        self.assertFalse(row["issues"])
        self.assertFalse(result["calculation_differences"])

    def test_new_deduction_requires_distinct_heading_and_balanced_total(self):
        with self.assertRaisesRegex(ValueError, "Duplicate new deduction"):
            preview_payroll(workbook_with_new_deduction(duplicate_heading=True), "2026-10")
        row = preview_payroll(workbook_with_new_deduction(wrong_total=True), "2026-10")["rows"][0]
        self.assertIn("Deductions differs from workbook arithmetic.", row["issues"])
    def test_reconciled_preview(self):
        result=preview_payroll(workbook(),"2026-10")
        self.assertEqual(result["review_count"],0)
        self.assertEqual(result["warnings"],[])
        self.assertEqual(result["rows"][0]["net"],"29955.00")
        self.assertFalse(result["stored"])
        self.assertEqual(result["statutory_validation"],"not_performed")
    def test_period_and_net_discrepancies(self):
        result=preview_payroll(workbook(wrong_net=True),"2026-12")
        self.assertTrue(result["warnings"])
        self.assertEqual(result["review_count"],1)
    def test_missing_sg_and_shifted_columns(self):
        row=preview_payroll(workbook(missing_sg=True),"2026-10")["rows"][0]
        self.assertIsNone(row["sg"])
        self.assertEqual(row["net"],"29955.00")
        self.assertTrue(row["issues"])
    def test_duplicate_employee_rejected(self):
        with self.assertRaisesRegex(ValueError,"duplicate"):
            preview_payroll(workbook(duplicate=True),"2026-10")
    def test_formula_without_cache_rejected(self):
        with self.assertRaisesRegex(ValueError,"cached formula"):
            preview_payroll(workbook(uncached=True),"2026-10")
    def test_invalid_file_rejected(self):
        with self.assertRaises(ValueError):
            preview_payroll(b"not excel","2026-10")

    def test_archive_invalid_deduction_is_unknown_not_zero(self):
        raw=workbook(invalid_amount=True)
        with self.assertRaisesRegex(ValueError,"Invalid numeric"):
            preview_payroll(raw,"2026-10")
        result=preview_payroll(raw,"2026-10",archive_review=True)
        row=result["rows"][0]
        self.assertIsNone(row["deduction_items"][0]["amount"])
        self.assertEqual(row["net"],"29955.00")
        self.assertEqual(result["unresolved_amounts"],1)
        self.assertEqual(result["review_count"],1)
        self.assertTrue(any("BIR Tax" in issue for issue in row["issues"]))
        self.assertFalse(result["stored"])

    def test_archive_missing_formula_cache_is_unknown(self):
        result=preview_payroll(workbook(uncached=True),"2026-10",archive_review=True)
        self.assertIsNone(result["rows"][0]["deduction_items"][0]["amount"])
        self.assertEqual(result["unresolved_amounts"],1)

    def test_archive_invalid_total_is_reported(self):
        raw=workbook(invalid_total=True)
        with self.assertRaisesRegex(ValueError,"Invalid numeric"):
            preview_payroll(raw,"2026-10")
        result=preview_payroll(raw,"2026-10",archive_review=True)
        self.assertEqual(result["unresolved_amounts"],1)
        self.assertTrue(any("Register net total is missing" in warning for warning in result["warnings"]))

    def test_archive_still_rejects_duplicate_employees(self):
        with self.assertRaisesRegex(ValueError,"duplicate"):
            preview_payroll(workbook(duplicate=True),"2026-10",archive_review=True)


def review_workbook(*, dash="-", other_tax_offset=100, missing_other=False):
    """Fictional register covering conflicting grades, two loans and a BIR dash."""
    wb = load_workbook(io.BytesIO(workbook()))
    ws = wb.active
    ws["G8"] = "We acknowledge receipt for the period covered."
    ws["B15"] = "SG"
    ws.insert_rows(17, 5)
    for r in range(17, 22):
        for c in range(4, 37):
            ws.cell(r, c).value = ws.cell(16, c).value
        ws.cell(r, 4).value = r - 15
        ws.cell(r, 7).value = f"QA-{r}"
    ws["B17"] = 12
    ws["V19"], ws["X19"], ws["R19"] = 150, 200, 2350
    ws["Q21"] = dash
    ws["R21"] = "N/A" if missing_other else 2700 + other_tax_offset
    for c in (16, 31, 33, 34, 35, 36):
        ws.cell(22, c).value = sum(ws.cell(r, c).value for r in range(16, 22))
    stream = io.BytesIO()
    wb.save(stream)
    wb.close()
    return stream.getvalue()


class PayrollReviewDetailsTests(unittest.TestCase):
    def test_legacy_grade_does_not_override_current_grade(self):
        result = preview_payroll(review_workbook(), "2026-12", archive_review=True)
        self.assertEqual(result["period_heading_count"], 1)
        self.assertTrue(any("D4" in text and "December" in text for text in result["warnings"]))
        self.assertFalse(any("G8" in text for text in result["warnings"]))
        self.assertEqual(result["review_count"], 0)
        self.assertEqual(result["unresolved_amounts"], 0)
        loans, tax = result["rows"][3], result["rows"][5]
        self.assertFalse(tax["issues"])
        self.assertEqual(tax["deduction_items"][0]["placeholder"], "-")
        self.assertFalse(any("hold" in message for message in result["warnings"]))
        sg = result["rows"][1]
        self.assertEqual(sg["sg"], 11)
        self.assertEqual(sg["sg_cell"], "I17")
        self.assertEqual(sg["legacy_sg"], [{"cell": "B17", "sg": 12}])
        self.assertEqual(sg["salary_check"]["status"], "match")
        self.assertFalse(sg["issues"])
        self.assertFalse(loans["review_details"])
        policy, first_gfal, second_gfal = loans["deduction_items"][5:8]
        self.assertEqual((policy["label"], policy["template_label"], policy["amount"]),
                         ("GSIS (Policy)", "GSIS Loan (EML)", "150.00"))
        self.assertTrue(policy["classification_pending"])
        self.assertIsNone(first_gfal["template_label"])
        self.assertEqual((second_gfal["template_label"], second_gfal["amount"]), ("GSIS Loan (GFAL)", "200.00"))
        self.assertEqual(result["calculation_differences"], 0)
        self.assertEqual(loans["deduction_items"][7]["cell"], "X19")
        self.assertIsNone(tax["deduction_items"][0]["amount"])
        self.assertIn("Q21", tax["notes"][0])
        self.assertIn("match the saved total", tax["notes"][0])
        self.assertEqual(tax["net"], "29955.00")
        self.assertEqual(result["status"], "preview_only")

    def test_dash_is_never_inferred_from_total(self):
        raw = review_workbook(dash=" \u2014 ", other_tax_offset=0)
        for archive_review in (False, True):
            with self.subTest(archive_review=archive_review):
                result = preview_payroll(raw, "2026-12", archive_review=archive_review)
                tax = result["rows"][-1]
                self.assertIn("differ from the saved total", tax["review_details"][0])
                self.assertIsNone(tax["deduction_items"][0]["amount"])
                self.assertEqual(result["unresolved_amounts"], 1)
                self.assertTrue(any("hold" in message for message in result["warnings"]))
                self.assertFalse(result["stored"])

    def test_fresh_import_preserves_reconciled_dash(self):
        result = preview_payroll(review_workbook(), "2026-12")
        tax = result["rows"][-1]
        self.assertEqual(result["unresolved_amounts"], 0)
        self.assertEqual(tax["deduction_items"][0]["placeholder"], "-")
        self.assertIsNone(tax["deduction_items"][0]["amount"])
        self.assertFalse(tax["issues"])
        self.assertEqual(tax["net"], "29955.00")
        self.assertFalse(result["stored"])
        self.assertTrue(any("D4" in message for message in result["warnings"]))
        self.assertTrue(result["rows"][3]["issues"])  # No historical loan-label evidence.
        self.assertIsNone(result["period_evidence"])

    def test_fresh_import_other_invalid_amounts_remain_strict(self):
        for raw in (review_workbook(dash="N/A"), review_workbook(dash="--"),
                    review_workbook(missing_other=True)):
            with self.subTest():
                with self.assertRaisesRegex(ValueError, "Invalid numeric"):
                    preview_payroll(raw, "2026-12")

    def test_incomplete_deductions_skip_comparison(self):
        result = preview_payroll(review_workbook(missing_other=True), "2026-12", archive_review=True)
        self.assertEqual(result["unresolved_amounts"], 2)
        tax = result["rows"][-1]
        self.assertNotIn("saved total", " ".join(tax["review_details"]))
        self.assertIn("R21", " ".join(tax["review_details"]))

    def test_shifted_deduction_address(self):
        row = preview_payroll(workbook(missing_sg=True), "2026-10")["rows"][0]
        self.assertEqual(row["deduction_items"][0]["cell"], "P16")
        self.assertIsNone(row["sg_cell"])

    def test_current_grade_takes_precedence_and_rate_difference_keeps_value(self):
        wb = load_workbook(io.BytesIO(review_workbook()))
        ws = wb.active
        ws["B17"] = 11
        ws["I17"] = 15
        stream = io.BytesIO()
        wb.save(stream)
        wb.close()
        result = preview_payroll(stream.getvalue(), "2026-12", archive_review=True)
        row = result["rows"][1]
        self.assertEqual(row["sg"], 15)
        self.assertEqual(row["salary_check"]["status"], "difference")
        self.assertEqual(row["salary_check"]["expected"], "42178.00")
        self.assertEqual(row["basic"], "31705.00")
        self.assertIn("J17", row["review_details"][0])

    def test_missing_current_grade_never_falls_back_to_legacy(self):
        wb = load_workbook(io.BytesIO(review_workbook()))
        wb.active["I17"] = None
        stream = io.BytesIO()
        wb.save(stream)
        wb.close()
        row = preview_payroll(stream.getvalue(), "2026-12", archive_review=True)["rows"][1]
        self.assertIsNone(row["sg"])
        self.assertEqual(row["salary_check"]["status"], "incomplete")
        self.assertTrue(row["issues"])
