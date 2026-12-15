"""Read-only HR report of finalized leave corrections."""
from contextlib import closing
from datetime import date, timedelta
from functools import lru_cache
from io import BytesIO
from pathlib import Path
from threading import RLock
from xml.sax.saxutils import escape
import json
import os

from fastapi import HTTPException
from app.db import connect
from app.leave_print import TEMPLATE, read_folio

def period_label(start,end,session="full"):
    a,b=date.fromisoformat(start),date.fromisoformat(end)
    def label(d): return f"{d:%b} {d.day}, {d.year}"
    if a==b: value=label(a)
    elif a.year==b.year and a.month==b.month: value=f"{a:%b} {a.day}-{b.day}, {a.year}"
    elif a.year==b.year: value=f"{a:%b} {a.day}-{b:%b} {b.day}, {a.year}"
    else: value=label(a)+" - "+label(b)
    return value+(" ("+session.upper()+")" if session in ("am","pm") else "")

def date_ranges(days,session="full"):
    runs=[]
    for day in sorted(set(days)):
        if runs and date.fromisoformat(day)-date.fromisoformat(runs[-1][1])==timedelta(days=1):
            runs[-1][1]=day
        else: runs.append([day,day])
    return "; ".join(period_label(a,b,session) for a,b in runs)

def affected_dates(row,calc,action):
    start,end,session=row["start_date"],row["end_date"],row["session"]
    if row["leave_type"] in ("Rehabilitation Privilege","Special Leave Benefits for Women","Adoption Leave"):
        dates=calc.get("chargeable_dates")
        if (not calc.get("women_verified" if row["leave_type"]=="Special Leave Benefits for Women" else "adoption_verified" if row["leave_type"]=="Adoption Leave" else "rehabilitation_verified") or not isinstance(dates,list) or not dates
            or any(not isinstance(d,str) or not start<=d<=end for d in dates)
            or len(set(dates))!=len(dates)):
            return None
    elif calc.get("mode")=="calendar" and session=="full":
        first,last=date.fromisoformat(start),date.fromisoformat(end)
        dates=[(first+timedelta(days=i)).isoformat() for i in range((last-first).days+1)]
    elif (calc.get("mode")=="working" and calc.get("working_days_provisional") is False
          and not calc.get("requires_correction") and isinstance(calc.get("chargeable_dates"),list)
          and not (row["leave_type"] in ("Vacation Leave","Mandatory/Forced Leave") and calc.get("fl_schedule_uncertain") is not False)):
        dates=calc["chargeable_dates"]
        if any(not isinstance(d,str) or not start<=d<=end for d in dates): return None
        if len(set(dates))!=len(dates) or len(dates)*(1 if session=="full" else .5)!=calc.get("working_days"): return None
    else: return None
    if action=="utilization_confirmed":
        actual=calc.get("verified_utilization_dates")
        if not isinstance(actual,list) or not set(actual)<=set(dates): return None
        dates=sorted(set(dates)-set(actual))
    return dates

def report_rows(con,start,end):
    if end<start or (end-start).days>366:
        raise HTTPException(422,"Select a reporting period of up to 367 days.")
    records=con.execute("""SELECT a.*, c.calculation_json, e.action AS correction_action,
        (SELECT date(u.created_at,'+8 hours') FROM leave_application_events u WHERE u.reference=a.reference AND u.action='utilization_confirmed' AND u.id<e.id ORDER BY u.id DESC LIMIT 1) AS prior_utilization_day
        FROM leave_applications a JOIN leave_application_events e ON e.reference=a.reference
        LEFT JOIN leave_computations c ON c.reference=a.reference
        WHERE e.id=(SELECT MAX(x.id) FROM leave_application_events x WHERE x.reference=a.reference
          AND x.action IN ('cancelled','deferred','utilization_voided','utilization_confirmed')
          AND (a.leave_type NOT IN ('10-Day VAWC Leave','Rehabilitation Privilege','Special Leave Benefits for Women','Adoption Leave') OR date(x.created_at,'+8 hours')<=?))
        AND EXISTS (SELECT 1 FROM leave_application_events p WHERE p.reference=a.reference
          AND p.action='record_approved' AND p.id<e.id)
        AND date(e.created_at,'+8 hours') BETWEEN ? AND ?
        ORDER BY a.employee_name COLLATE NOCASE,a.start_date,a.id""",(end.isoformat(),start.isoformat(),end.isoformat())).fetchall()
    output=[]
    for r in records:
        action=r["correction_action"]
        try: calc=json.loads(r["calculation_json"] or "{}")
        except (ValueError,TypeError): calc={}
        if not isinstance(calc,dict): calc={}
        if action=="utilization_confirmed":
            if r["leave_type"] not in ("Sick Leave","10-Day VAWC Leave","Rehabilitation Privilege","Special Leave Benefits for Women","Adoption Leave") or not isinstance(calc.get("verified_utilization_dates"),list): continue
            original=calc.get("chargeable_dates")
            if not isinstance(original,list) or set(original)==set(calc["verified_utilization_dates"]): continue
        # A maternity correction is not evidence of refundable VL/SL or unused
        # statutory days. Historical cases and allocation require Central Office review.
        maternity=r["leave_type"] in ("Maternity Leave","Allocated Maternity Leave") or (r["leave_type"]=="Others" and " ".join((r["details"] or "").split()).casefold()=="allocated maternity leave")
        vawc=r["leave_type"]=="10-Day VAWC Leave"
        dates=None if maternity else affected_dates(r,calc,action)
        women=r["leave_type"]=="Special Leave Benefits for Women"
        adoption=r["leave_type"]=="Adoption Leave"
        if vawc or women or adoption or r["leave_type"]=="Rehabilitation Privilege":
            # Shared correction reports must not identify the confidential
            # statutory benefit. The authorized individual Form 6 is separate.
            if not calc.get("vawc_entitlement_verified" if vawc else "women_verified" if women else "adoption_verified" if adoption else "rehabilitation_verified"):
                dates=None
            elif action=="utilization_voided":
                actual=calc.get("verified_utilization_dates")
                if dates is None or not isinstance(actual,list) or not actual or len(set(actual))!=len(actual) or not set(actual)<=set(dates):
                    dates=None
                elif not (r["prior_utilization_day"] and start.isoformat()<=r["prior_utilization_day"]<=end.isoformat()):
                    dates=sorted(actual)
                # If partial completion and subsequent void both occurred in
                # this report window, their disjoint corrections cover all
                # original approved days. Keep one row, without double count.
        if dates==[]: continue
        output.append({"employee":r["employee_name"],"type":"Leave" if vawc or women or adoption else r["leave_type"],
                       "approved":date_ranges(calc["adoption_selected_dates"],r["session"]) if adoption and calc.get("adoption_selected_dates") else period_label(r["start_date"],r["end_date"],r["session"]),
                       "dates":date_ranges(dates,r["session"]) if dates is not None else "For verification",
                       "days":len(dates)*(1 if r["session"]=="full" else .5) if dates is not None else None})
    return output

_LOCK=RLock()
@lru_cache(maxsize=4)
def original_header(path,stamp):
    import pdfplumber
    read_folio(Path(path),2)
    with pdfplumber.open(path) as document:
        page=document.pages[0]
        words=page.extract_words()
        title=[w for w in words if w["text"].strip().casefold()=="application" and w["top"]<page.height/2]
        republic=[w for w in words if "republic" in w["text"].casefold()]
        if not title or not republic: raise HTTPException(503,"The original Leave header could not be located. Verify the installed template.")
        bottom=min(w["top"] for w in title)-3
        top=max(0,min(w["top"] for w in republic)-8)
        if not 25<bottom-top<150: raise HTTPException(503,"The installed Leave header requires verification.")
        image=page.crop((14,top,page.width-14,bottom)).to_image(resolution=250).original
        out=BytesIO(); image.save(out,format="PNG")
        return out.getvalue(),image.width,image.height

def _asset_stamp(path):
    stat=path.stat()
    return str(path.resolve()),stat.st_mtime_ns,stat.st_size

def build_report(start,end,folder=TEMPLATE):
    # Always read current, authorized report rows. Only cache the expensive
    # PDF build for an identical snapshot and identical installed assets.
    with closing(connect()) as con:
        rows=report_rows(con,start,end)
    template=Path(folder)/"blank.pdf"
    font_dir=Path(os.environ.get("WINDIR",r"C:\Windows"))/"Fonts"
    regular=Path(os.environ.get("LEAVE_REPORT_GOTHIC_FONT",str(font_dir/"GOTHIC.TTF")))
    bold=Path(os.environ.get("LEAVE_REPORT_GOTHIC_BOLD_FONT",str(font_dir/"GOTHICB.TTF")))
    if not template.is_file() or not regular.is_file() or not bold.is_file():
        raise HTTPException(503,"Install the original Leave template and Century Gothic regular/bold on the website host.")
    snapshot=json.dumps(rows,ensure_ascii=False,sort_keys=True,separators=(",",":"))
    assets=tuple(_asset_stamp(path) for path in (template,regular,bold))
    with _LOCK:
        return _cached_report(start,end,snapshot,assets)

@lru_cache(maxsize=16)
def _cached_report(start,end,snapshot,assets):
    from hashlib import sha256
    from reportlab.lib import colors
    from reportlab.lib.styles import ParagraphStyle
    from reportlab.lib.utils import ImageReader
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    from reportlab.platypus import SimpleDocTemplate, Table, TableStyle, Paragraph, Spacer
    rows=json.loads(snapshot)
    template,regular,bold=assets
    header,w,h=original_header(template[0],template[1:])
    # Include asset identity in registered font names to handle a font
    # replacement without returning a stale glyph set.
    suffix=sha256(repr((regular,bold)).encode()).hexdigest()[:16]
    regular_name="LeaveReportGothic"+suffix
    bold_name="LeaveReportGothicBold"+suffix
    for name,asset in ((regular_name,regular),(bold_name,bold)):
        if name not in pdfmetrics.getRegisteredFontNames():
            pdfmetrics.registerFont(TTFont(name,asset[0]))
    out=BytesIO()
    doc=SimpleDocTemplate(out,pagesize=(612,936),leftMargin=28,rightMargin=28,topMargin=132,bottomMargin=38,
                          title="Leave Adjustment Report",author="NCSC Regional Office I")
    body=ParagraphStyle("body",fontName=regular_name,fontSize=9,leading=12)
    head=ParagraphStyle("head",parent=body,fontName=bold_name)
    center=ParagraphStyle("center",parent=body,alignment=1)
    def para(value,style=body): return Paragraph(escape(str(value)),style)
    grid=[[para(x,head) for x in ["No.","Employee name","Type of leave","Approved dates","Dates for adjustment","No. of days"]]]
    for i,row in enumerate(rows,1):
        grid.append([para(i,center),para(row["employee"]),para(row["type"]),para(row["approved"]),
                     para(row["dates"]),para("Verify" if row["days"] is None else f'{row["days"]:g}',center)])
    if not rows: grid.append([para("No finalized leave corrections for this reporting period.")]+[""]*5)
    table=Table(grid,colWidths=[28,126,98,104,136,52],repeatRows=1,hAlign="CENTER",splitInRow=1)
    commands=[("BACKGROUND",(0,0),(-1,0),colors.HexColor("#E9EDF2")),("VALIGN",(0,0),(-1,-1),"TOP"),
              ("GRID",(0,0),(-1,-1),.4,colors.HexColor("#A7ADB5")),
              ("LEFTPADDING",(0,0),(-1,-1),6),("RIGHTPADDING",(0,0),(-1,-1),6),
              ("TOPPADDING",(0,0),(-1,-1),8),("BOTTOMPADDING",(0,0),(-1,-1),8)]
    if not rows: commands.append(("SPAN",(0,1),(-1,1)))
    table.setStyle(TableStyle(commands))
    note=ParagraphStyle("note",parent=body,fontSize=8,leading=11,textColor=colors.HexColor("#444444"))
    story=[table,Spacer(1,10),para("For internal reference. Compare with Central Office records before making adjustments. Days shown are affected leave days, not automatic credit restorations.",note)]
    def page_header(canvas,document):
        canvas.saveState()
        iw=min(doc.width,78*w/h); ih=iw*h/w
        canvas.drawImage(ImageReader(BytesIO(header)),(612-iw)/2,936-20-ih,width=iw,height=ih,mask="auto")
        canvas.setFont(bold_name,14);canvas.drawCentredString(306,830,"LEAVE ADJUSTMENT REPORT")
        canvas.setFont(regular_name,9);canvas.drawCentredString(306,813,"Reporting period: "+period_label(start.isoformat(),end.isoformat()))
        canvas.setFont(regular_name,8);canvas.drawRightString(584,21,"Page "+str(document.page))
        canvas.restoreState()
    # Identical report content must produce identical bytes for print verification.
    from functools import partial
    from reportlab.pdfgen.canvas import Canvas
    doc.build(story,onFirstPage=page_header,onLaterPages=page_header,canvasmaker=partial(Canvas,invariant=1))
    return out.getvalue()
