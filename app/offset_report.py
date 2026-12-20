"""Assessment report in the supplied NCSC report layout, with dynamic criteria."""
import datetime as dt
import os
from io import BytesIO
from hashlib import sha256
from pathlib import Path
from xml.sax.saxutils import escape

from app.attendance_insights import minutes_label

SEAL = Path(__file__).resolve().parent / "static/images/ncsc-seal.jpg"
TITLE = "OVERTIME AND OFFSET ASSESSMENT REPORT"
HEADER = ("REPUBLIC OF THE PHILIPPINES", "NATIONAL COMMISSION OF SENIOR CITIZENS", "REGIONAL OFFICE I")
# The supplied report uses A4, 0.75-inch side margins, and these column proportions.
COLUMN_INCHES = ((2, 4.75), (1.07, 1.12, 1.12, 1.12, 1.05, 1.27), (4.5, 2.25))
FONT_NAME = "Century Gothic"


def duration(value):
    return "—" if value is None else minutes_label(value)


def duration_words(value):
    """Spell out durations in formal findings, keeping table values compact."""
    hours, minutes = divmod(value, 60)
    parts = []
    if hours:
        parts.append(f"{hours} hour" + ("s" if hours != 1 else ""))
    if minutes or not hours:
        parts.append(f"{minutes} minute" + ("s" if minutes != 1 else ""))
    return " and ".join(parts)


def date_label(value, short=False):
    value = dt.date.fromisoformat(str(value))
    return f"{value.day} {value.strftime('%b' if short else '%B')} {value.year}"


def time_label(value):
    value = dt.time.fromisoformat(value)
    return f"{value.hour % 12 or 12}:{value.minute:02d} {'AM' if value.hour < 12 else 'PM'}"


def report_content(data):
    person, policy = data["employee"], data["policy"]
    identity = [
        ("Name", person["display_name"]),
        ("Position / Division", " / ".join(x for x in (person["position"], person["department"]) if x)),
        ("Period covered", f'{date_label(policy["start_date"])} to {date_label(policy["end_date"])}'),
        ("Proposed offset date", date_label(policy["offset_date"])),
    ]
    rows = [["Date", "AM In / Out", "PM In / Out", "Total rendered", "DTR OT", "OT after scheduled logout"]]
    for r in data["records"]:
        t = r["times"]
        rows.append([date_label(r["date"], short=True),
            f'{time_label(t["am_in"])}\n{time_label(t["am_out"])}',
            f'{time_label(t["pm_in"])}\n{time_label(t["pm_out"])}',
            duration(r["rendered_minutes"]), duration(r["dtr_overtime_minutes"]), duration(r["after_minutes"])])
    rows.append(["Total", "", "", duration(sum(r["rendered_minutes"] for r in data["records"])),
        duration(sum(r["dtr_overtime_minutes"] for r in data["records"])) if all(r["dtr_overtime_minutes"] is not None for r in data["records"]) else "—",
        duration(data["recorded_minutes"])])
    remaining = data["remaining_assessment_minutes"]
    balance = [["Particulars", "Hours / Minutes"],
        ["Total qualifying overtime", duration(data["recorded_minutes"])],
        [f'Less: Proposed offset on {date_label(policy["offset_date"])}', duration(policy["requested_minutes"])],
        ["Remaining overtime" if remaining >= 0 else "Overtime shortage", duration(abs(remaining))]]
    count = len(data["records"])
    days = f'{count} workday' + ('s' if count != 1 else '') if count else "no workdays"
    rendered = duration_words(policy["min_rendered_minutes"])
    overtime = duration_words(policy["min_after_minutes"])
    first = (f'Based on the available complete attendance records, {days} met the selected criteria '
             f'of at least {rendered} of rendered work and {overtime} of overtime after the scheduled time-out.')
    recorded = duration_words(data["recorded_minutes"])
    requested = duration_words(policy["requested_minutes"])
    offset_day = date_label(policy["offset_date"])
    if remaining >= 0:
        second = (f'The recorded qualifying overtime of {recorded} is sufficient to cover the proposed offset '
                  f'of {requested} on {offset_day}, subject to HR approval.')
        second += (f' A balance of {duration_words(remaining)} remains.' if remaining else ' No qualifying overtime remains after the proposed offset.')
    else:
        second = (f'The recorded qualifying overtime of {recorded} is insufficient to cover the proposed offset '
                  f'of {requested} on {offset_day}. An additional {duration_words(-remaining)} of qualifying overtime is required.')
    findings = [first, second]
    return identity, rows, balance, findings


def pdf_fonts():
    """Use the same installed/licensed Century Gothic fonts as the leave report."""
    from fastapi import HTTPException
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    font_dir = Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts"
    regular = Path(os.environ.get("LEAVE_REPORT_GOTHIC_FONT", str(font_dir / "GOTHIC.TTF")))
    bold = Path(os.environ.get("LEAVE_REPORT_GOTHIC_BOLD_FONT", str(font_dir / "GOTHICB.TTF")))
    if not regular.is_file() or not bold.is_file():
        raise HTTPException(503, "Install Century Gothic regular and bold on the website host before previewing the offset report.")
    for name, path in (("OffsetGothic", regular), ("OffsetGothicBold", bold)):
        if name not in pdfmetrics.getRegisteredFontNames():
            pdfmetrics.registerFont(TTFont(name, str(path)))
    return "OffsetGothic", "OffsetGothicBold"


def pdf_report(data, prepared="", reviewed="", *, prepared_position="", reviewed_position=""):
    from reportlab.lib import colors
    from reportlab.lib.enums import TA_CENTER
    from reportlab.lib.pagesizes import A4
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.lib.units import inch
    from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle, Image, KeepTogether

    font, bold = pdf_fonts()
    out = BytesIO()
    style = ParagraphStyle("offsetbody", fontName=font, fontSize=10, leading=12)
    heading = ParagraphStyle("offsethead", parent=style, fontName=bold, fontSize=10, leading=12)
    center = ParagraphStyle("offsetcenter", parent=heading, alignment=TA_CENTER)
    letterhead = ParagraphStyle("offsetletterhead", parent=center, fontName="Helvetica-Bold", fontSize=10, leading=13)
    title = ParagraphStyle("offsettitle", parent=center, fontSize=12, leading=15)

    def para(text, st=style):
        return Paragraph(escape(str(text or "")).replace("\n", "<br/>"), st)

    def table(rows, index):
        cells = []
        for i, row in enumerate(rows):
            line = []
            for j, value in enumerate(row):
                strong = (j == 0 if index == 0 else i == 0 or (index == 1 and i == len(rows)-1) or (index == 2 and i == 3))
                centered = index == 1 or (index == 2 and (i == 0 or j == 1))
                st = ParagraphStyle("cell", parent=heading if strong else style, alignment=TA_CENTER if centered else 0)
                line.append(para(value, st))
            cells.append(line)
        t = Table(cells, colWidths=[x*inch for x in COLUMN_INCHES[index]], repeatRows=1 if index else 0, hAlign="CENTER")
        t.setStyle(TableStyle([("GRID", (0,0),(-1,-1), .5, colors.black),
            ("VALIGN",(0,0),(-1,-1),"MIDDLE"), ("TOPPADDING",(0,0),(-1,-1),3),
            ("BOTTOMPADDING",(0,0),(-1,-1),3), ("LEFTPADDING",(0,0),(-1,-1),5),
            ("RIGHTPADDING",(0,0),(-1,-1),5)]))
        return t

    identity, rows, balance, findings = report_content(data)
    story = []
    if SEAL.is_file():
        story.append(Image(str(SEAL), width=48, height=48, hAlign="CENTER"))
    story.extend(para(x,letterhead) for x in HEADER)
    story.extend([Spacer(1,10),para(TITLE,title),Spacer(1,9),table(identity,0),Spacer(1,10),
        para("Table 1. Qualifying overtime records",heading),Spacer(1,4),table(rows,1),
        Spacer(1,10),KeepTogether([para("Table 2. Proposed offset computation",heading),Spacer(1,4),table(balance,2)]),
        Spacer(1,10),para("FINDINGS",heading)])
    for i, line in enumerate(findings,1):
        story.extend([para(f"{i}. {line}"),Spacer(1,4)])
    # Three normal body-line spaces before each signatory, with the name in bold.
    def signature(label, value, position):
        # Align each regular-weight designation under the bold signatory name.
        from reportlab.pdfbase.pdfmetrics import stringWidth
        lines = [Paragraph(escape(label)+ ' <font name="'+bold+'">'+escape(value or "________________________")+'</font>', style)]
        if position:
            designation = ParagraphStyle("offsetdesignation", parent=style, leftIndent=stringWidth(label+" ",font,style.fontSize))
            lines.append(para(position, designation))
        return lines
    story.append(KeepTogether([Spacer(1,36),*signature("Prepared by:",prepared,prepared_position),
        Spacer(1,36),*signature("Reviewed by:",reviewed,reviewed_position)]))
    SimpleDocTemplate(out, pagesize=A4, leftMargin=.75*inch, rightMargin=.75*inch,
        topMargin=.55*inch, bottomMargin=.75*inch, title=TITLE, invariant=1).build(story)
    return out.getvalue()


def report_preview(data, prepared="", reviewed="", *, prepared_position="", reviewed_position="", print_ready=False, version=""):
    """Use the same PDFium renderer as Leave Management, retaining the exact PDF."""
    from fastapi import HTTPException
    from app.employee_portal import render_saved_pdf
    pdf = pdf_report(data, prepared, reviewed, prepared_position=prepared_position, reviewed_position=reviewed_position)
    digest = sha256(pdf).hexdigest()
    if print_ready and version != digest:
        raise HTTPException(409, "The report changed. Update the preview before printing.")
    return {**render_saved_pdf(pdf, include_pdf=not print_ready, scale=300/72 if print_ready else 2.0),
            "version": digest, "filename": "Overtime-and-Offset-Assessment.pdf"}


def docx_report(data, prepared="", reviewed="", *, prepared_position="", reviewed_position=""):
    from docx import Document
    from docx.shared import Inches, Pt, Mm
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    from docx.enum.table import WD_TABLE_ALIGNMENT, WD_CELL_VERTICAL_ALIGNMENT
    from docx.oxml import OxmlElement
    from docx.oxml.ns import qn

    doc = Document()
    section = doc.sections[0]
    section.page_width, section.page_height = Mm(210), Mm(297)
    section.top_margin = Inches(.55)
    section.bottom_margin = section.left_margin = section.right_margin = Inches(.75)
    normal = doc.styles["Normal"]
    normal.font.name, normal.font.size = FONT_NAME, Pt(10)
    normal.paragraph_format.space_after = Pt(5)
    normal.paragraph_format.line_spacing = 1.1
    if SEAL.is_file():
        p = doc.add_paragraph(); p.alignment = WD_ALIGN_PARAGRAPH.CENTER
        p.add_run().add_picture(str(SEAL), width=Inches(.66))
        p.paragraph_format.space_after = Pt(2)
    for line in HEADER:
        p = doc.add_paragraph(); p.alignment = WD_ALIGN_PARAGRAPH.CENTER
        run = p.add_run(line); run.bold = True; run.font.name = "Arial"
        p.paragraph_format.space_after = Pt(2)
    p = doc.add_paragraph(); p.alignment = WD_ALIGN_PARAGRAPH.CENTER
    p.paragraph_format.space_before = Pt(8)
    run = p.add_run(TITLE); run.bold = True; run.font.size = Pt(12)

    def table(items, index):
        t = doc.add_table(rows=0, cols=len(items[0]))
        t.style = "Table Grid"; t.alignment = WD_TABLE_ALIGNMENT.CENTER; t.autofit = False
        for col, width in zip(t.columns, COLUMN_INCHES[index]):
            col.width = Inches(width)
        borders = OxmlElement("w:tblBorders")
        for edge in ("top", "left", "bottom", "right", "insideH", "insideV"):
            border = OxmlElement("w:"+edge)
            for attr,value in (("val","single"),("sz","4"),("color","000000")):
                border.set(qn("w:"+attr), value)
            borders.append(border)
        t._tbl.tblPr.append(borders)
        for i, row in enumerate(items):
            tr = t.add_row()
            tr._tr.get_or_add_trPr().append(OxmlElement("w:cantSplit"))
            if i == 0 and index:
                tr._tr.get_or_add_trPr().append(OxmlElement("w:tblHeader"))
            for j, (cell, value) in enumerate(zip(tr.cells, row)):
                cell.width = Inches(COLUMN_INCHES[index][j])
                cell.vertical_alignment = WD_CELL_VERTICAL_ALIGNMENT.CENTER
                p = cell.paragraphs[0]; p.paragraph_format.space_before = Pt(2); p.paragraph_format.space_after = Pt(2)
                if index == 2 and i < len(items)-1:
                    p.paragraph_format.keep_with_next = True
                if index == 1 or (index == 2 and (i == 0 or j == 1)):
                    p.alignment = WD_ALIGN_PARAGRAPH.CENTER
                run = p.add_run(str(value or "")); run.font.name = FONT_NAME; run.font.size = Pt(10)
                run.bold = (j == 0 if index == 0 else i == 0 or (index == 1 and i == len(items)-1) or (index == 2 and i == 3))

    def heading(line):
        p = doc.add_paragraph()
        p.paragraph_format.space_before = Pt(8); p.paragraph_format.keep_with_next = True
        p.add_run(line).bold = True

    identity, rows, balance, findings = report_content(data)
    table(identity, 0)
    heading("Table 1. Qualifying overtime records"); table(rows, 1)
    heading("Table 2. Proposed offset computation"); table(balance, 2)
    heading("FINDINGS")
    for i, line in enumerate(findings,1):
        doc.add_paragraph(f"{i}. {line}")
    for index, (label, value, position) in enumerate((("Prepared by:", prepared, prepared_position), ("Reviewed by:", reviewed, reviewed_position))):
        p = doc.add_paragraph()
        p.paragraph_format.space_before = Pt(36)
        p.paragraph_format.space_after = Pt(0)
        p.paragraph_format.keep_with_next = index == 0 or bool(position)
        if position:
            p.paragraph_format.tab_stops.add_tab_stop(Inches(1))
            p.paragraph_format.left_indent = Inches(1)
            p.paragraph_format.first_line_indent = Inches(-1)
        p.add_run(label+("\t" if position else " "))
        p.add_run(value or "________________________").bold = True
        if position:
            designation = doc.add_paragraph()
            designation.paragraph_format.left_indent = Inches(1)
            designation.paragraph_format.space_after = Pt(0)
            designation.paragraph_format.keep_with_next = index == 0
            designation.add_run(position)
    out = BytesIO(); doc.save(out); return out.getvalue()
