"""One measured layout for the vector payslip preview and searchable PDF.

Only the authenticated workbook reader supplies employee amounts. All geometry
is measured in PDF points from the original December 2026 payslip.
"""
from __future__ import annotations

import base64
import calendar
import hashlib
import io
import os
import threading
from decimal import Decimal, InvalidOperation
from pathlib import Path
from typing import Literal
from xml.sax.saxutils import escape, quoteattr

from fastapi import APIRouter, Depends, File, Form, HTTPException, Request, UploadFile
from fastapi.responses import JSONResponse
from reportlab.lib import colors
from reportlab.lib.utils import ImageReader
from reportlab.pdfbase import pdfmetrics
from reportlab.pdfbase.ttfonts import TTFont
from reportlab.pdfgen import canvas
from starlette.concurrency import run_in_threadpool

from app.payroll_history import archive_file, import_preview, preview_archive
from app.payroll_preview import MAX_PAYROLL_BYTES, norm

PAPERS = {"a4": (210 / 25.4 * 72, 297 / 25.4 * 72), "folio": (8.5 * 72, 13 * 72)}
SEAL = Path(__file__).parent / "static" / "images" / "payroll-slip-seal.webp"
SEAL_URL = "/static/images/payroll-slip-seal.webp?v=2"
BLUE, NAVY, BLACK, GRAY, WHITE = "#2f5496", "#1d3795", "#000000", "#b7b7b7", "#ffffff"
_FONT_LOCK = threading.Lock()
_FONTS = None


def _find_font(paths):
    return next((p for p in map(Path, paths) if p.is_file()), None)


def _fonts():
    global _FONTS
    with _FONT_LOCK:
        if _FONTS is not None:
            return _FONTS
        win = Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts"
        fonts = (
            ("Slip-Regular", (os.getenv("PAYROLL_CALIBRI_FONT") or win / "calibri.ttf",
                "/usr/share/fonts/truetype/crosextra/Carlito-Regular.ttf",
                "/usr/share/fonts/truetype/artifacts/carlito/Carlito_400Regular.ttf")),
            ("Slip-Bold", (os.getenv("PAYROLL_CALIBRI_BOLD_FONT") or win / "calibrib.ttf",
                "/usr/share/fonts/truetype/crosextra/Carlito-Bold.ttf",
                "/usr/share/fonts/truetype/artifacts/carlito/Carlito_700Bold.ttf")),
            ("Slip-Peso", (win / "arial.ttf", "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
                "/usr/share/fonts/truetype/liberation2/LiberationSans-Regular.ttf")),
            ("Slip-PesoBold", (win / "arialbd.ttf", "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
                "/usr/share/fonts/truetype/liberation2/LiberationSans-Bold.ttf")),
        )
        paths = [(name, _find_font(candidates)) for name, candidates in fonts]
        if any(p is None for _, p in paths):
            raise ValueError("Original payroll fonts are unavailable. Install Calibri and Arial or their metric-compatible equivalents.")
        for name, path in paths:
            pdfmetrics.registerFont(TTFont(name, str(path)))
        _FONTS = {
            name: ("Carlito" if "carlito" in path.name.lower() else "Liberation Sans" if "liberation" in path.name.lower()
                else "Arial" if "Peso" in name else "Calibri")
            for name, path in paths
        }
        return _FONTS


def cents(value):
    try:
        if value is None or isinstance(value, bool):
            return None
        amount = Decimal(str(value))
        if not amount.is_finite() or abs(amount) > Decimal("1000000000"):
            return None
        return int(amount * 100) if amount == amount.quantize(Decimal(".01")) else None
    except (InvalidOperation, ValueError, OverflowError):
        return None


def money(value, *, blank=False, placeholder=None, currency=True):
    if placeholder:
        return str(placeholder)
    if blank:
        return ""
    amount = cents(value)
    if amount is None:
        return "For verification"
    whole, fractional = divmod(abs(amount), 100)
    return ("-" if amount < 0 else "") + ("₱" if currency else "") + f"{whole:,}.{fractional:02d}"


def money_words(value):
    amount = cents(value)
    if amount is None:
        return "For verification"
    small = "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen".split()
    tens = ["", "", "twenty", "thirty", "forty", "fifty", "sixty", "seventy", "eighty", "ninety"]

    def words(n):
        if n < 20:
            return small[n]
        if n < 100:
            return tens[n // 10] + ("-" + words(n % 10) if n % 10 else "")
        if n < 1000:
            return words(n // 100) + " hundred" + (" " + words(n % 100) if n % 100 else "")
        for size, label in ((10**9, "billion"), (10**6, "million"), (1000, "thousand")):
            if n >= size:
                return words(n // size) + " " + label + (" " + words(n % size) if n % size else "")

    pesos, coins = divmod(abs(amount), 100)
    phrase = ("minus " if amount < 0 else "") + words(pesos) + " Philippine " + ("peso" if pesos == 1 else "pesos")
    if coins:
        phrase += " and " + words(coins) + (" centavo" if coins == 1 else " centavos")
    return phrase[0].upper() + phrase[1:]


def pay_period(month):
    year, mon = map(int, month.split("-"))
    return f"{calendar.month_name[mon].upper()} 1-{calendar.monthrange(year, mon)[1]}, {year}"


def earnings(row):
    fields = [("Basic Salary:", 0), ("LWOP", 1), ("Adjusted salary", 2), ("P.E.R.A.:", 5),
              ("Representation Allowance:", 3), ("Travel Allowance:", 4)]
    result = []
    source = row.get("workbook_items", [])
    for label, index in fields:
        value = row["basic"] if index == 0 else row["earnings"][index]
        if index in (1, 2) and cents(value) == 0:
            continue
        item = source[index] if index < len(source) else {}
        result.append((label, money(value, blank=index != 0 and item.get("blank", False),
                                    placeholder=item.get("placeholder"))))
    return result


def deductions(row):
    labels = {
        "birtax": "BIR Tax:", "gsisrlip": "GSIS-RLIP", "gsisloanmpl": "GSIS Loan (MPL)",
        "gsiscpl": "GSIS Loan (CPL)", "gsisloancpl": "GSIS Loan (CPL)",
        "gsismpllite": "GSIS MPL LITE", "philhealth": "PhilHealth", "pagibig": "PagIBIG",
        "pagibigmp2": "PagIBIG MP2", "pagibigloanmpl": "PagIBIG Loan (MPL)",
        "pagibigloancalamity": "PagIBIG Loan (Calamity)",
    }
    required = {"birtax", "gsisrlip", "philhealth", "pagibig"}
    result = []
    for item in row["deduction_items"]:
        key = norm(item["label"])
        if key not in required and (item.get("blank") or (not item.get("placeholder") and cents(item["amount"]) == 0)):
            continue
        label = item["label"] if item.get("classification_pending") else item.get("template_label") or labels.get(key, item["label"])
        result.append((label, money(item["amount"], blank=item.get("blank", False), placeholder=item.get("placeholder"))))
    return result


def hold_reason(row, data, new_deductions_confirmed=False):
    if data.get("unresolved_amounts") or data.get("warnings"):
        return "Check the payroll register before printing or downloading."
    if row.get("issues") or any(item.get("classification_pending") for item in row["deduction_items"]):
        return "Resolve the employee's review items before printing or downloading."
    if row.get("new_deduction_columns") and not new_deductions_confirmed:
        return "Confirm the new deductions against Accounting's workbook before printing or downloading."
    if any(cents(row.get(key)) is None for key in ("basic", "gross", "deductions", "net", "first", "second")):
        return "Verify the saved payroll amounts before printing or downloading."
    return ""


def _pieces(text, bold):
    basic, peso = ("Slip-Bold", "Slip-PesoBold") if bold else ("Slip-Regular", "Slip-Peso")
    parts = str(text).split("₱")
    result = []
    for i, part in enumerate(parts):
        if i:
            result.append(("₱", peso))
        if part:
            result.append((part, basic))
    return result


def text_width(text, size, bold=False):
    return sum(pdfmetrics.stringWidth(part, font, size) for part, font in _pieces(text, bold))


def wrap(text, width, size, bold=False):
    text = str(text or "")
    lines, current = [], ""
    for word in text.split():
        if text_width(word, size, bold) > width:
            if current:
                lines.append(current)
                current = ""
            fragment = ""
            for ch in word:
                if fragment and text_width(fragment + ch, size, bold) > width:
                    lines.append(fragment)
                    fragment = ""
                fragment += ch
            current = fragment
            continue
        candidate = (current + " " + word).strip()
        if current and text_width(candidate, size, bold) > width:
            lines.append(current)
            current = word
        else:
            current = candidate
    return lines + [current] if current or not lines else lines


class Layout:
    def __init__(self, paper):
        self.width, self.height = PAPERS[paper]
        self.commands = []

    def rect(self, x, y, w, h, fill=None, stroke=None, thickness=0):
        self.commands.append(("rect", x, y, w, h, fill, stroke, thickness))

    def line(self, x1, y1, x2, y2, color, thickness=.75):
        self.commands.append(("line", x1, y1, x2, y2, color, thickness))

    def text(self, x, y, text, size=9.75, bold=False, align="left", color=BLACK):
        width = text_width(text, size, bold)
        x -= width / 2 if align == "center" else width if align == "right" else 0
        for part, font in _pieces(text, bold):
            length = pdfmetrics.stringWidth(part, font, size)
            self.commands.append(("text", x, y, part, font, size, color, length))
            x += length

    def logo(self, x, y):
        self.commands.append(("logo", x, y, 65.25))

    def pdf(self):
        stream = io.BytesIO()
        c = canvas.Canvas(stream, pagesize=(self.width, self.height), pageCompression=1)
        c.setTitle("Payroll slip")
        c.setAuthor("National Commission of Senior Citizens")
        for command in self.commands:
            kind, *v = command
            if kind == "rect":
                x, y, w, h, fill, stroke, thick = v
                if fill:
                    c.setFillColor(colors.HexColor(fill))
                if stroke:
                    c.setStrokeColor(colors.HexColor(stroke))
                    c.setLineWidth(thick)
                c.rect(x, self.height-y-h, w, h, fill=int(bool(fill)), stroke=int(bool(stroke)))
            elif kind == "line":
                x1, y1, x2, y2, color, thick = v
                c.setStrokeColor(colors.HexColor(color))
                c.setLineWidth(thick)
                c.line(x1, self.height-y1, x2, self.height-y2)
            elif kind == "text":
                x, y, part, font, size, color, _ = v
                c.setFont(font, size)
                c.setFillColor(colors.HexColor(color))
                c.drawString(x, self.height-y, part)
            else:
                x, y, size = v
                c.drawImage(ImageReader(str(SEAL)), x, self.height-y-size, size, size, mask="auto")
        c.showPage()
        c.save()
        return stream.getvalue()

    def svg(self):
        families = _fonts()
        chunks = [f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {self.width:.5f} {self.height:.5f}" role="img" aria-label="Payroll slip" xml:space="preserve">']
        for command in self.commands:
            kind, *v = command
            if kind == "rect":
                x, y, w, h, fill, stroke, thick = v
                chunks.append(f'<rect x="{x:.4f}" y="{y:.4f}" width="{w:.4f}" height="{h:.4f}" fill="{fill or "none"}" stroke="{stroke or "none"}" stroke-width="{thick}"/>')
            elif kind == "line":
                x1, y1, x2, y2, color, thick = v
                chunks.append(f'<line x1="{x1:.4f}" y1="{y1:.4f}" x2="{x2:.4f}" y2="{y2:.4f}" stroke="{color}" stroke-width="{thick}"/>')
            elif kind == "text":
                x, y, part, font, size, color, length = v
                family = quoteattr(families[font] + ", sans-serif")
                weight = 700 if "Bold" in font else 400
                # One measured advance per run, so the same coordinates are used in print and download.
                chunks.append(f'<text x="{x:.4f}" y="{y:.4f}" fill="{color}" font-family={family} font-size="{size}" font-weight="{weight}" textLength="{length:.4f}" lengthAdjust="spacingAndGlyphs">{escape(part)}</text>')
            else:
                x, y, size = v
                chunks.append(f'<image x="{x:.4f}" y="{y:.4f}" width="{size}" height="{size}" href="{SEAL_URL}"/>')
        return "".join(chunks) + "</svg>"


def slip_layout(row, month, paper):
    _fonts()
    layout = Layout(paper)
    shift = (layout.width - PAPERS["a4"][0]) / 2
    left, right = 122.7 + shift, 445.9 + shift
    label_x, value_x, amount_x, split_x = left + 2.99, left + 109.5, right - 8.3, left + 240.4
    middle = (left + right) / 2
    layout.rect(0, 0, layout.width, layout.height, WHITE)
    layout.rect(left, 47.1, right-left, 80.2, BLUE)
    layout.logo(134.69 + shift, 56.85)
    for text, y, size, center in (
        ("Republic of the Philippines", 62.00, 10.72, 322.9),
        ("NATIONAL COMMISSION OF SENIOR CITIZENS", 79.81, 9.75, 322.9),
        ("REGION I", 91.71, 9.75, 323.25),
        ("2nd Floor Shania Tower, City of San Fernando, La Union", 106.81, 9.75, 323.05),
        ("PAYROLL SLIP", 123.43, 12.67, 325.55),
    ):
        layout.text(center+shift, y, text, size, True, "center", WHITE)
    fields = [
        ("NAME OF EMPLOYEE:", row["name"], 149.66),
        ("EMPLOYEE NO:", row["employee_no"], 162.41),
        ("POSITION:", row["position"], 175.06),
        ("PAY PERIOD:", pay_period(month), 193.91),
        ("Salary Grade:", row.get("sg") if row.get("sg") is not None else "For verification", 209.66),
        ("Step:", row.get("step") if row.get("step") is not None else "For verification", 222.41),
    ]
    extra = 0
    for label, value, baseline in fields:
        y = baseline+extra
        layout.text(label_x, y, label)
        lines = wrap(value, right-value_x-4, 9.75, True)
        for j, line in enumerate(lines):
            layout.text(value_x, y+j*11.0, line, bold=True)
        extra += (len(lines)-1)*11.0

    def band(text, top, height=16.5):
        layout.rect(left, top, right-left, height, NAVY)
        layout.text(middle, top+13.35, text, bold=True, align="center", color=WHITE)

    # The workbook PDF has 77.25 pt amount cells, with 0.75 pt gray
    # outlines. Use the same vector geometry for preview and download.
    cell_width, cell_ascent, cell_height = 77.25, 12.94, 15.75

    def amount_box(top, height):
        layout.rect(split_x, top, cell_width, height, stroke=GRAY, thickness=.75)

    def values(items, first):
        y = first
        boundaries = []
        for label, amount in items:
            labels = wrap(label, split_x-label_x-3, 9.75)
            for i, text in enumerate(labels):
                layout.text(label_x, y+i*11, text)
            amt_size = 9.75 if text_width(amount, 9.75) <= amount_x-split_x-3 else 8
            layout.text(amount_x, y, amount, amt_size, align="right")
            y += cell_height + max(0, len(labels)-1)*11
            boundaries.append(y-cell_ascent)
        if boundaries:
            top = first-cell_ascent
            amount_box(top, boundaries[-1]-top)
            for boundary in boundaries[:-1]:
                layout.line(split_x, boundary, split_x+cell_width, boundary, GRAY)
        return y - cell_height

    band("EARNINGS", 224.81+extra)
    start_earn = 262.16+extra
    last_earn = values(earnings(row), start_earn)
    gross_y = last_earn+23.25
    layout.text(label_x, gross_y, "GROSS COMPENSATIONS:", bold=True)
    layout.text(amount_x, gross_y, money(row["gross"]), bold=True, align="right")
    amount_box(gross_y-cell_ascent, cell_height)
    ded_top = gross_y+9.94
    band("DEDUCTIONS", ded_top, 15)
    start_ded = ded_top+30.56
    last_ded = values(deductions(row), start_ded)
    ded_y = last_ded+24.75
    layout.text(label_x, ded_y, "TOTAL DEDUCTIONS", bold=True)
    layout.text(amount_x, ded_y, money(row["deductions"]), bold=True, align="right")
    amount_box(ded_y-cell_ascent, cell_height)
    net_top = ded_y+8.4
    band("NET SALARY", net_top)
    net_y = net_top+31.9
    text_lines = wrap(money_words(row["net"]), split_x-label_x-5, 6.82)
    for i, text in enumerate(text_lines):
        layout.text((label_x+split_x)/2, net_top+23.9+i*8.32, text, 6.82, align="center")
    net_y = max(net_y, net_top+23.9+(len(text_lines)-1)*8.32)
    net_amount = money(row["net"])
    net_size = min(13.65, 13.65*(amount_x-split_x-3)/max(text_width(net_amount, 13.65, True), 1))
    layout.text(amount_x, net_y, net_amount, net_size, True, "right")
    y = net_y+15.75
    if cents(row.get("refund")) != 0:
        layout.text(label_x, y, "Refund")
        layout.text(amount_x, y, money(row.get("refund")), align="right")
        y += 15
    if "due" in row and cents(row["due"]) != cents(row["net"]):
        layout.text(label_x, y, "Net amount due")
        layout.text(amount_x, y, money(row["due"]), align="right")
        y += 15
    for label, key in (("1st Half Pay:", "first"), ("2nd Half Pay:", "second")):
        layout.text(label_x, y, label, 10.72)
        layout.text(amount_x, y, money(row[key], currency=False), 10.72, align="right")
        y += 15
    bottom = y-7
    layout.rect(left, 47.1, right-left, bottom-47.1, stroke=BLACK, thickness=1.5)
    return layout, bottom <= layout.height-28.35


def render_slip(row, data, paper, *, new_deductions_confirmed=False, include_pdf=True):
    layout, fits = slip_layout(row, data["month"], paper)
    hold = hold_reason(row, data, new_deductions_confirmed)
    if not fits:
        hold = "This payslip exceeds the selected paper size. Select Folio or review the source layout."
        # Extend only the review surface so no amount is clipped.
        layout.height = max(layout.height, layout.commands[-1][2]+layout.commands[-1][4]+28.35)
        layout.commands[0] = ("rect", 0, 0, layout.width, layout.height, WHITE, None, 0)
    pdf = None if hold or not include_pdf else base64.b64encode(layout.pdf()).decode("ascii")
    return {"svg": layout.svg(), "width": layout.width, "height": layout.height,
            "paper_width": PAPERS[paper][0], "paper_height": PAPERS[paper][1],
            "hold": hold, "pdf": pdf}


def payroll_slip_router(require_payroll, require_csrf, attach_history):
    router = APIRouter()

    @router.post("/api/payroll/slip")
    async def payroll_slip(
        request: Request, month: str = Form(...), employee_no: str = Form(..., min_length=1, max_length=100),
        sha256: str = Form(..., pattern=r"^[0-9a-f]{64}$"), paper: Literal["a4", "folio"] = Form("a4"),
        source_id: str | None = Form(None), file: UploadFile | None = File(None),
        new_deductions_confirmed: bool = Form(False), preview_only: bool = Form(False),
        user: dict = Depends(require_payroll),
    ):
        require_csrf(request)
        try:
            if bool(source_id) == bool(file):
                raise HTTPException(400, "Select exactly one payroll workbook.")
            if source_id:
                path = archive_file(source_id)
                if path is None or "-special" in source_id or source_id[:7] != month:
                    raise HTTPException(404, "Archived payroll workbook not found.")
                def read_archive():
                    with path.open("rb") as stream:
                        return stream.read(MAX_PAYROLL_BYTES+1)
                raw = await run_in_threadpool(read_archive)
            else:
                if not (file.filename or "").lower().endswith((".xlsx", ".xlsm")):
                    raise HTTPException(400, "Choose an XLSX or XLSM payroll workbook.")
                raw = await file.read(MAX_PAYROLL_BYTES+1)
            if hashlib.sha256(raw).hexdigest() != sha256:
                raise HTTPException(409, "Payroll workbook changed. Reopen the monthly register.")
            def build():
                data = attach_history(preview_archive(raw, month, path.parent) if source_id else import_preview(raw, month))
                row = next((r for r in data["rows"] if r["employee_no"] == employee_no), None)
                if row is None:
                    raise HTTPException(404, "Employee not found in the selected payroll workbook.")
                if preview_only:
                    if row.get("new_deduction_columns") and not new_deductions_confirmed:
                        raise HTTPException(409, "Verify the new deductions before viewing the payslip.")
                    # One authenticated source snapshot supplies both vector previews.
                    # The expensive searchable PDF is generated only when requested.
                    preview = render_slip(row, data, paper, new_deductions_confirmed=new_deductions_confirmed, include_pdf=False)
                    alternate = "folio" if paper == "a4" else "a4"
                    other = render_slip(row, data, alternate, new_deductions_confirmed=new_deductions_confirmed, include_pdf=False)
                    return {**preview, "previews": {paper: preview, alternate: other}}
                return render_slip(row, data, paper, new_deductions_confirmed=new_deductions_confirmed)
            result = await run_in_threadpool(build)
            return JSONResponse(result, headers={"Cache-Control": "no-store", "Pragma": "no-cache"})
        except HTTPException:
            raise
        except ValueError as exc:
            raise HTTPException(400, str(exc)) from exc
        except Exception as exc:
            raise HTTPException(400, "Cannot safely generate this payroll slip.") from exc
        finally:
            if file is not None:
                await file.close()

    return router
