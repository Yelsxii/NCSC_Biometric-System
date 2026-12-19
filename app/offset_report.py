"""Official-layout assessment draft; approved ledger totals remain distinct."""
from io import BytesIO
from pathlib import Path
from xml.sax.saxutils import escape

from app.attendance_insights import minutes_label

SEAL = Path(__file__).resolve().parent / "static/images/ncsc-seal.jpg"
TITLE = "OVERTIME AND OFFSET ASSESSMENT REPORT"


def duration(value):
    return "—" if value is None else minutes_label(value)


def report_content(data):
    person, policy = data["employee"], data["policy"]
    identity = [
        ("Name",person["display_name"]),("Position / Division", " / ".join(x for x in (person["position"],person["department"]) if x)),
        ("Period covered",f'{policy["start_date"]} to {policy["end_date"]}'),
        ("Proposed offset date",policy["offset_date"]),
    ]
    rows=[["Date","AM In / Out","PM In / Out","Total rendered","DTR OT","OT after scheduled logout"]]
    for r in data["records"]:
        t=r["times"]
        rows.append([r["date"],t["am_in"]+" / "+t["am_out"],t["pm_in"]+" / "+t["pm_out"],
            duration(r["rendered_minutes"]),duration(r["dtr_overtime_minutes"]),duration(r["after_minutes"])])
    rows.append(["Total","","",duration(sum(r["rendered_minutes"] for r in data["records"])),
        duration(sum(r["dtr_overtime_minutes"] for r in data["records"])) if all(r["dtr_overtime_minutes"] is not None for r in data["records"]) else "—",
        duration(data["recorded_minutes"])])
    remaining=data["remaining_assessment_minutes"]
    balance=[["Particulars","Hours / Minutes"],
        ["Total qualifying overtime",duration(data["recorded_minutes"])],
        ["Less: Proposed offset",duration(policy["requested_minutes"])],
        ["Remaining overtime" if remaining>=0 else "Overtime shortage",duration(abs(remaining))],
        ["Approved, unreserved balance (current evidence)",duration(data["available_minutes"])]]
    findings=[
        f'{len(data["records"])} day(s) meet the selected assessment criteria: at least {duration(policy["min_rendered_minutes"])} rendered and at least {duration(policy["min_after_minutes"])} after scheduled logout.',
        f'Recorded qualifying overtime is {"sufficient" if data["sufficient_assessment"] else "insufficient"} for the proposed offset. Approved available balance is {"sufficient" if data["sufficient_approved"] else "insufficient"}.',
        f'{len(data["held_dates"])} day(s) with attendance evidence were held from calculation because reliable regular-hour evidence was incomplete or unavailable.',
        "Assessment only. Criteria are editable and do not establish official eligibility. Written HR approval and ledger reservation are required; this report does not authorize an offset.",
    ]
    if data["stale_minutes"]:
        findings.append(f'{duration(data["stale_minutes"])} of previously approved credit is held from new reservations because current evidence or assessment criteria differ.')
    return identity,rows,balance,findings


def pdf_report(data,prepared="",reviewed=""):
    from reportlab.lib import colors
    from reportlab.lib.enums import TA_CENTER
    from reportlab.lib.styles import getSampleStyleSheet, ParagraphStyle
    from reportlab.lib.units import inch
    from reportlab.platypus import SimpleDocTemplate, Paragraph, Spacer, Table, TableStyle, Image
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    # Standard fonts match the reference structure; embedded DejaVu if installed.
    font="Helvetica"; bold="Helvetica-Bold"
    for paths in ((Path("C:/Windows/Fonts/arial.ttf"),Path("C:/Windows/Fonts/arialbd.ttf")),
                  (Path("/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf"),Path("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"))):
        if all(p.is_file() for p in paths):
            pdfmetrics.registerFont(TTFont("OffsetRegular",str(paths[0])));pdfmetrics.registerFont(TTFont("OffsetBold",str(paths[1])))
            font,bold="OffsetRegular","OffsetBold";break
    out=BytesIO(); style=ParagraphStyle("offsetbody",fontName=font,fontSize=9,leading=12)
    heading=ParagraphStyle("offsethead",parent=style,fontName=bold,fontSize=10,leading=14)
    center=ParagraphStyle("offsetcenter",parent=heading,alignment=TA_CENTER)
    tiny=ParagraphStyle("offsettiny",parent=style,fontSize=8,leading=10)
    def para(x,st=style):return Paragraph(escape(str(x or "")),st)
    def table(rows,widths,header=True):
        t=Table([[para(v,heading if header and i==0 else tiny) for v in row] for i,row in enumerate(rows)],colWidths=widths,repeatRows=1 if header else 0,hAlign="CENTER")
        commands=[("GRID",(0,0),(-1,-1),.45,colors.HexColor("#777777")),("VALIGN",(0,0),(-1,-1),"MIDDLE"),
          ("TOPPADDING",(0,0),(-1,-1),6),("BOTTOMPADDING",(0,0),(-1,-1),6)]
        if header:commands.append(("BACKGROUND",(0,0),(-1,0),colors.HexColor("#edf2fa")))
        t.setStyle(TableStyle(commands));return t
    identity,rows,balance,findings=report_content(data)
    story=[]
    if SEAL.is_file():story.append(Image(str(SEAL),width=48,height=48,hAlign="CENTER"))
    for x in ("REPUBLIC OF THE PHILIPPINES","NATIONAL COMMISSION OF SENIOR CITIZENS","REGIONAL OFFICE I"):
        story.append(para(x,center))
    story.extend([Spacer(1,13),para(TITLE,center),Spacer(1,10),table(identity,[130,370],False),Spacer(1,15),
      para("Table 1. Qualifying overtime records",heading),Spacer(1,6),table(rows,[78,86,86,78,70,102]),
      Spacer(1,14),para("Table 2. Proposed offset computation",heading),Spacer(1,6),table(balance,[340,160]),
      Spacer(1,14),para("FINDINGS",heading)])
    for i,line in enumerate(findings,1):story.extend([para(f"{i}. {line}"),Spacer(1,5)])
    story.extend([Spacer(1,16),para("Prepared by: "+(prepared or "________________________")),Spacer(1,20),
                  para("Reviewed by: "+(reviewed or "________________________"))])
    SimpleDocTemplate(out,pagesize=(8.5*inch,13*inch),leftMargin=56,rightMargin=56,topMargin=40,bottomMargin=44,title=TITLE).build(story)
    return out.getvalue()


def docx_report(data,prepared="",reviewed=""):
    from docx import Document
    from docx.shared import Inches,Pt
    from docx.enum.text import WD_ALIGN_PARAGRAPH
    doc=Document()
    section=doc.sections[0];section.page_width=Inches(8.5);section.page_height=Inches(13)
    section.top_margin=section.bottom_margin=Inches(.65);section.left_margin=section.right_margin=Inches(.75)
    normal=doc.styles["Normal"];normal.font.name="Arial";normal.font.size=Pt(10)
    if SEAL.is_file():
        p=doc.add_paragraph();p.alignment=WD_ALIGN_PARAGRAPH.CENTER;p.add_run().add_picture(str(SEAL),width=Inches(.66))
    for line in ("REPUBLIC OF THE PHILIPPINES","NATIONAL COMMISSION OF SENIOR CITIZENS","REGIONAL OFFICE I","",TITLE):
        p=doc.add_paragraph();p.alignment=WD_ALIGN_PARAGRAPH.CENTER;p.add_run(line).bold=True
        p.paragraph_format.space_after=Pt(2)
    identity,rows,balance,findings=report_content(data)
    def table(items):
        t=doc.add_table(rows=0,cols=len(items[0]));t.style="Table Grid"
        for i,row in enumerate(items):
            cells=t.add_row().cells
            for j,value in enumerate(row):cells[j].text=str(value or "")
    table(identity)
    doc.add_paragraph("Table 1. Qualifying overtime records").runs[0].bold=True;table(rows)
    doc.add_paragraph("Table 2. Proposed offset computation").runs[0].bold=True;table(balance)
    doc.add_paragraph("FINDINGS").runs[0].bold=True
    for i,line in enumerate(findings,1):doc.add_paragraph(f"{i}. {line}")
    doc.add_paragraph("Prepared by: "+(prepared or "________________________"))
    doc.add_paragraph("Reviewed by: "+(reviewed or "________________________"))
    out=BytesIO();doc.save(out);return out.getvalue()
