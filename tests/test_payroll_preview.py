import io
import unittest
from openpyxl import Workbook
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
    values += [30000,None,None,None,None,2000,32000,100,2700,None,None,None,None,None,None,750,200,None,None,None,None,3750,None,28250 if not wrong_net else 28251,14125,14125,28250]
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

class PayrollPreviewTests(unittest.TestCase):
    def test_reconciled_preview(self):
        result=preview_payroll(workbook(),"2026-10")
        self.assertEqual(result["review_count"],0)
        self.assertEqual(result["warnings"],[])
        self.assertEqual(result["rows"][0]["net"],"28250.00")
        self.assertFalse(result["stored"])
        self.assertEqual(result["statutory_validation"],"not_performed")
    def test_period_and_net_discrepancies(self):
        result=preview_payroll(workbook(wrong_net=True),"2026-12")
        self.assertTrue(result["warnings"])
        self.assertEqual(result["review_count"],1)
    def test_missing_sg_and_shifted_columns(self):
        row=preview_payroll(workbook(missing_sg=True),"2026-10")["rows"][0]
        self.assertIsNone(row["sg"])
        self.assertEqual(row["net"],"28250.00")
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
        self.assertEqual(row["net"],"28250.00")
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
