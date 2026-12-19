"""Vector document export, using only synthetic payroll records."""
import base64
import copy
import hashlib
import io
import os
from pathlib import Path
import unittest
from unittest.mock import patch
import xml.etree.ElementTree as ET

from fastapi import FastAPI, HTTPException, Request
from fastapi.testclient import TestClient
from pypdf import PdfReader

from app.payroll_slip import PAPERS, money_words, pay_period, render_slip, payroll_slip_router
from app.payroll_preview import preview_payroll
try:
    from .test_payroll_preview import workbook, workbook_with_new_deduction
except ImportError:
    from test_payroll_preview import workbook, workbook_with_new_deduction


def setUpModule():
    # CI may not ship Carlito. Test vector structure with existing fonts there;
    # the Windows deployment uses its installed Calibri and Arial.
    from app.payroll_slip import _fonts
    try:
        _fonts()
    except ValueError:
        for root in (Path("/usr/share/fonts/truetype/liberation2"), Path("/usr/share/fonts/truetype/liberation")):
            regular, bold = root / "LiberationSans-Regular.ttf", root / "LiberationSans-Bold.ttf"
            if regular.is_file() and bold.is_file():
                from unittest.mock import patch
                env = patch.dict(os.environ, PAYROLL_CALIBRI_FONT=str(regular), PAYROLL_CALIBRI_BOLD_FONT=str(bold))
                env.start()
                unittest.addModuleCleanup(env.stop)
                _fonts()
                break
        else:
            raise


class PayrollSlipTests(unittest.TestCase):
    def setUp(self):
        self.data = preview_payroll(workbook(), "2026-10")
        self.row = self.data["rows"][0]

    def test_real_text_logo_and_paper_sizes(self):
        original = copy.deepcopy(self.data)
        for paper in PAPERS:
            with self.subTest(paper=paper):
                preview = render_slip(self.row, self.data, paper)
                self.assertFalse(preview["hold"])
                pdf = PdfReader(io.BytesIO(base64.b64decode(preview["pdf"])))
                self.assertEqual(len(pdf.pages), 1)
                page = pdf.pages[0]
                self.assertAlmostEqual(float(page.mediabox.width), PAPERS[paper][0], places=2)
                self.assertAlmostEqual(float(page.mediabox.height), PAPERS[paper][1], places=2)
                text = page.extract_text()
                for value in ("QA EMPLOYEE", "QA-001", "OCTOBER 1-31, 2026", "31,705.00",
                              "33,705.00", "3,750.00", "29,955.00", "14,977.50", "₱"):
                    self.assertIn(value, text)
                resources = page["/Resources"]
                images = [v.get_object() for v in resources["/XObject"].values() if v.get_object()["/Subtype"] == "/Image"]
                self.assertEqual(len(images), 1)
                self.assertEqual((images[0]["/Width"], images[0]["/Height"]), (1995, 1995))
                fonts = [v.get_object() for v in resources["/Font"].values()]
                self.assertTrue(any("/FontFile2" in f.get("/FontDescriptor", {}) for f in fonts))
                svg = ET.fromstring(preview["svg"])
                ns = {"s": "http://www.w3.org/2000/svg"}
                self.assertGreater(len(svg.findall("s:text", ns)), 20)
                self.assertEqual(len(svg.findall("s:image", ns)), 1)
                self.assertIn("29,955.00", "".join(svg.itertext()))
        self.assertEqual(original, self.data)

    def test_workbook_amount_cells_are_vector_boxes(self):
        for paper in PAPERS:
            with self.subTest(paper=paper):
                preview = render_slip(self.row, self.data, paper)
                svg = ET.fromstring(preview["svg"])
                ns = {"s": "http://www.w3.org/2000/svg"}
                boxes = [r for r in svg.findall("s:rect", ns) if r.get("stroke") == "#b7b7b7"]
                # Four earnings cells (including blanks), four deduction cells,
                # and two separate total cells; unchanged net/cutoffs below.
                self.assertEqual(len(boxes), 4)
                self.assertEqual([float(r.get("height")) for r in boxes], [63, 15.75, 63, 15.75])
                self.assertTrue(all(float(r.get("width")) == 77.25 and r.get("stroke-width") == "0.75" for r in boxes))
                separators = [r for r in svg.findall("s:line", ns) if r.get("stroke") == "#b7b7b7"]
                self.assertEqual(len(separators), 6)
                self.assertTrue(all(r.get("y1") == r.get("y2") for r in separators))
                self.assertGreater(float(boxes[1].get("y")), float(boxes[0].get("y")) + 63)
                self.assertGreater(float(boxes[3].get("y")), float(boxes[2].get("y")) + 63)
                page = PdfReader(io.BytesIO(base64.b64decode(preview["pdf"]))).pages[0]
                rects = [operands for operands, operator in page.get_contents().operations
                         if operator == b"re" and float(operands[2]) == 77.25]
                self.assertEqual([float(r[3]) for r in rects], [63, 15.75, 63, 15.75])

    def test_review_preserves_source_labels_placeholders_and_values(self):
        row = copy.deepcopy(self.row)
        row["name"] = "QA <Test & Sample>"
        row["deduction_items"][0].update({"placeholder": "-", "amount": None})
        row["deduction_items"].append({"label": "GSIS (Policy)", "template_label": "GSIS Loan (EML)",
                                       "classification_pending": True, "amount": "125.00"})
        row.update(refund="35.00", due=None, first="14977.51", second="14977.49")
        result = render_slip(row, self.data, "a4")
        self.assertIsNone(result["pdf"])
        self.assertTrue(result["hold"])
        text = "".join(ET.fromstring(result["svg"]).itertext())
        for value in ("QA <Test & Sample>", "BIR Tax:-", "GSIS (Policy)", "125.00", "Refund", "35.00",
                      "Net amount due", "For verification", "14,977.51", "14,977.49"):
            self.assertIn(value, text)
        self.assertNotIn("GSIS Loan (EML)", text)

    def test_period_and_words(self):
        self.assertEqual(pay_period("2028-02"), "FEBRUARY 1-29, 2028")
        self.assertEqual(money_words("1.01"), "One Philippine peso and one centavo")
        self.assertEqual(money_words(None), "For verification")

    def test_new_column_is_previewable_but_print_needs_confirmation(self):
        data = preview_payroll(workbook_with_new_deduction(), "2026-10")
        row = data["rows"][0]
        pending = render_slip(row, data, "folio")
        self.assertIn("new deductions", pending["hold"])
        self.assertIsNone(pending["pdf"])
        self.assertIn("Cooperative Loan", "".join(ET.fromstring(pending["svg"]).itertext()))
        confirmed = render_slip(row, data, "folio", new_deductions_confirmed=True)
        self.assertEqual(confirmed["hold"], "")
        self.assertIn("Cooperative Loan", PdfReader(io.BytesIO(base64.b64decode(confirmed["pdf"]))).pages[0].extract_text())


class PayrollSlipRouteTests(unittest.TestCase):
    def test_new_deduction_route_requires_explicit_confirmation(self):
        app = FastAPI()
        def admin(request: Request):
            return {"role": "admin"}
        def csrf(request: Request):
            return None
        app.include_router(payroll_slip_router(admin, csrf, lambda data: data))
        client = TestClient(app)
        raw = workbook_with_new_deduction()
        fields = {"month": "2026-10", "employee_no": "QA-001", "paper": "folio",
                  "sha256": hashlib.sha256(raw).hexdigest()}
        def request(extra=None):
            return client.post("/api/payroll/slip", data={**fields, **(extra or {})},
                               files={"file": ("payroll.xlsx", raw)})
        pending = request()
        self.assertEqual(pending.status_code, 200, pending.text)
        self.assertIsNone(pending.json()["pdf"])
        self.assertEqual(request({"preview_only": "true"}).status_code, 409)
        # Both vector sizes are available without rasterizing/generating a PDF.
        with patch("app.payroll_slip.Layout.pdf", side_effect=AssertionError("preview must not create PDF")):
            preview_response = request({"preview_only": "true", "new_deductions_confirmed": "true"})
        self.assertEqual(preview_response.status_code, 200, preview_response.text)
        self.assertEqual(preview_response.headers["Cache-Control"], "no-store")
        previews = preview_response.json()["previews"]
        self.assertEqual(set(previews), {"a4", "folio"})
        for paper, preview in previews.items():
            self.assertEqual(preview["hold"], "")
            self.assertIsNone(preview["pdf"])
            self.assertEqual((preview["paper_width"], preview["paper_height"]), PAPERS[paper])
            self.assertIn("Cooperative Loan", "".join(ET.fromstring(preview["svg"]).itertext()))
        result = request({"new_deductions_confirmed": "true"}).json()
        self.assertEqual(result["hold"], "")
        self.assertTrue(result["pdf"])
    def test_authorization_and_source_integrity(self):
        app = FastAPI()
        def auth(request: Request):
            if request.headers.get("x-role") != "admin":
                raise HTTPException(403)
            return {"role": "admin"}
        def csrf(request):
            if request.headers.get("x-csrf-token") != "qa":
                raise HTTPException(403)
        app.include_router(payroll_slip_router(auth, csrf, lambda r: r))
        client = TestClient(app)
        raw = workbook()
        data = {"month": "2026-10", "employee_no": "QA-001", "sha256": hashlib.sha256(raw).hexdigest(), "paper": "folio"}
        headers = {"x-role": "admin", "x-csrf-token": "qa"}
        def post(extra=None, h=headers):
            return client.post("/api/payroll/slip", data={**data, **(extra or {})},
                               files={"file": ("test.xlsx", raw)}, headers=h)
        self.assertEqual(post(h={}).status_code, 403)
        self.assertEqual(post(h={"x-role": "admin"}).status_code, 403)
        self.assertEqual(post({"sha256": "0"*64}).status_code, 409)
        self.assertEqual(post({"employee_no": "UNKNOWN"}).status_code, 404)
        self.assertEqual(post({"paper": "invalid"}).status_code, 422)
        self.assertEqual(post({"source_id": "2026-10.xlsx"}).status_code, 400)
        response = post()
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.headers["cache-control"], "no-store")
        self.assertTrue(response.json()["pdf"])


if __name__ == "__main__":
    unittest.main()
