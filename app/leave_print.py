"""CS Form No. 6: fill the office's native Excel-exported two-page Folio PDF.

The original pages are never reconstructed. Strong vector ticks use positions
calibrated from the native checked Excel export. No signature, salary, credit
balance or approved-day allocation is inferred from a weekday estimate.
"""
from datetime import date, datetime, timedelta, timezone
from io import BytesIO
from functools import lru_cache
from threading import RLock
from pathlib import Path
import json
import os
import sys

from fastapi import HTTPException
from app.leave_computation import form_working_dates
 
TEMPLATE = Path(__file__).resolve().parent.parent / "data" / "leave-print-template"
TYPE_BOX = {
    "Vacation Leave": 3, "Mandatory/Forced Leave": 1, "Sick Leave": 2,
    "Maternity Leave": 4, "Paternity Leave": 5, "Special Privilege Leave": 6,
    "Solo Parent Leave": 7, "Study Leave": 8, "10-Day VAWC Leave": 9,
    "Rehabilitation Privilege": 10, "Special Leave Benefits for Women": 11,
    "Special Emergency (Calamity) Leave": 12, "Adoption Leave": 13,
}
DETAIL_BOX = {"Within the Philippines": 14, "Abroad": 15, "In Hospital": 16,
              "Out Patient": 17, "Completion of Master's Degree": 18,
              "BAR/Board Examination Review": 19}
DETAIL_SLOT = {"Within the Philippines": "33", "Abroad": "34", "In Hospital": "35", "Out Patient": "36"}


def read_folio(path, pages):
    from pypdf import PdfReader
    reader = PdfReader(str(path))
    if len(reader.pages) != pages:
        raise ValueError(f"Expected {pages} Folio page(s), got {len(reader.pages)} in {path.name}.")
    for p in reader.pages:
        if (abs(float(p.mediabox.width)-612)>1 or abs(float(p.mediabox.height)-936)>1
                or abs(float(p.cropbox.width)-612)>1 or abs(float(p.cropbox.height)-936)>1
                or p.rotation or float(p.user_unit)!=1):
            raise ValueError("Use Folio portrait (8.5 x 13 inches), not Legal or A4.")
    return reader


def position_slot(page, filed):
    """E7 contains separate rich-text runs for POSITION and SALARY.

    The PDF may expose the underlined blank as underscores, vector lines,
    or just whitespace. Use the two printed labels to bound the actual
    position field, never the neighboring salary field.
    """
    def same_row(a, b):
        return abs((a["top"]+a["bottom"])/2-(b["top"]+b["bottom"])/2)<=4
    # Underscore is a regex word character; Excel can omit the spaces.
    # Actual Excel export has separate glyph runs: P O S I T I O N.
    positions=page.search(r"(?<![A-Za-z])P\s*O\s*S\s*I\s*T\s*I\s*O\s*N(?![A-Za-z])",regex=True,case=False,return_chars=True)
    salaries=page.search(r"(?:5\s*\.\s*)?SALARY(?![A-Za-z])",regex=True,case=False,return_chars=True)
    pairs=[(a,b) for a in positions for b in salaries
           if same_row(a,b) and 0 < b["x0"]-a["x1"] < 300
           and abs((a["top"]+a["bottom"])/2-(filed[1]+filed[3])/2)<25]
    if len(pairs)!=1:
        raise ValueError(
            f"Cannot uniquely locate Position/Salary on the filing row: "
            f"{len(positions)} Position labels, {len(salaries)} Salary labels, "
            f"{len(pairs)} matching row pairs. Inspect blank.pdf."
        )
    a,b=pairs[0]
    left,right=a["x1"],b["x0"]
    # Some Excel exports separate the section number from SALARY.
    # Bound the gap by the first non-underscore character after POSITION
    # (except punctuation belonging to the label itself).
    chars=sorted((c for c in page.chars
                  if c["x0"]>=left-.2 and c["x1"]<=right+.2
                  and same_row(c,a) and c["text"].strip()),key=lambda c:c["x0"])
    blanks=[]
    for c in chars:
        if c["text"]=="_" or set(c["text"])=={"_"}:
            blanks.append(c)
        elif c["text"] in (":","：") and not blanks:
            left=max(left,c["x1"])
        else:
            right=min(right,c["x0"])
            break
    blanks=[c for c in blanks if c["x1"]<=right+.2 and c["x0"]>=left-.2]
    # Leave a small clearance before the next printed field, including
    # letter-spaced labels whose underline can nearly touch the section number.
    def bounded(x0,y0,x1,y1):
        x1=min(x1,right-4)
        if x1-x0<20:
            raise ValueError("Position field has insufficient safe printable width.")
        return [x0,y0,x1,y1]
    if len(blanks)>=3:
        return bounded(min(c["x0"] for c in blanks),min(c["top"] for c in blanks)-1,
                       max(c["x1"] for c in blanks),max(c["bottom"] for c in blanks))
    # Use an actual printed horizontal underline if Excel emitted it
    # as a vector path instead of text.
    lines=[e for e in page.edges if e.get("orientation")=="h"
           and e["x0"]>=left-.5 and e["x1"]<=right+.5
           and e["x1"]-e["x0"]>=20
           and a["top"]<=e["top"]<=a["bottom"]+4]
    if lines:
        line=max(lines,key=lambda e:e["x1"]-e["x0"])
        return bounded(line["x0"],a["top"]-1,line["x1"],a["bottom"])
    # If the rich-text blank has no extractable ink, its clear gap between
    # verified labels is still a safe bounded text region.
    if right-left>=30 and not any(c["text"].strip() not in ("_",":","：")
                                  for c in chars if c["x0"]<right-.2):
        return bounded(left+2,a["top"]-1,right-2,a["bottom"])
    raise ValueError("Position field has no safely bounded blank space. Inspect blank.pdf.")


def calibrate(folder):
    """Measure each field directly in a disposable native Excel PDF export."""
    import pdfplumber
    folder = Path(folder)
    read_folio(folder/"blank.pdf", 2)
    read_folio(folder/"checked.pdf", 2)
    read_folio(folder/"probe.pdf", 2)
    raw = json.loads((folder/"geometry.json").read_text(encoding="utf-8-sig"))
    layout={"slots":{}, "checks":{}, "scale":.81}
    with pdfplumber.open(folder/"probe.pdf") as pdf:
        p = pdf.pages[0]
        for group in ("slots","checks"):
            for key, spec in raw[group].items():
                color=[v/255 for v in spec["rgb"]]
                candidates=[]
                for obj in p.rects+p.curves:
                    c=obj.get("non_stroking_color")
                    if (isinstance(c,(tuple,list)) and len(c)==3
                            and max(abs(a-b) for a,b in zip(c,color))<.008
                            and obj["width"]>0.5 and obj["height"]>0.5):
                        candidates.append(obj)
                if len(candidates)!=1:
                    raise ValueError(f"Could not uniquely locate native marker {group}/{key}: {len(candidates)} matches.")
                obj=candidates[0]
                box=[obj["x0"],obj["top"],obj["x1"],obj["bottom"]]
                if not (0<=box[0]<box[2]<=612.1 and 0<=box[1]<box[3]<=936.1):
                    raise ValueError(f"Native marker {group}/{key} is outside the Folio page.")
                layout[group][key]=box
        # Probe is exported with exactly the same workbook-level operation as
        # checked.pdf. Verify that the printed worksheet did not move.
        with pdfplumber.open(folder/"checked.pdf") as original:
            def anchors(page):
                return [(c["text"],round(c["x0"],2),round(c["top"],2))
                        for c in page.chars if c["text"].strip()]
            if anchors(p)!=anchors(original.pages[0]):
                raise ValueError("The probe changed the original printed text geometry; no template installed.")
    print(f"Measured {len(layout['slots'])} text fields and {len(layout['checks'])} checkbox areas directly in the native PDF.")
    with pdfplumber.open(folder/"blank.pdf") as pdf:
        p=pdf.pages[0]
        fonts={str(c.get("fontname","")).lower() for c in p.chars}
        if any(any(alias in f for alias in ("liberationsans","carlito","notosans","notoserif")) for f in fonts):
            raise ValueError("Excel exported substituted fonts; use the original Windows fonts.")
        # Locate the actual printed underscore runs, not arbitrary coordinates.
        for key,pattern in {
            "department":r"RO\s*1\s*/\s*_{3,}",
            "filed":r"DATE\s+OF\s+FILING\s*_{3,}",
        }.items():
            hits=p.search(pattern,regex=True,case=False,return_chars=True)
            if len(hits)!=1:
                raise ValueError(f"Could not locate the original {key} blank line in the exported PDF.")
            chars=[c for c in hits[0]["chars"] if c["text"]=="_"]
            if not chars:
                raise ValueError(f"Missing underscore field: {key}.")
            layout["slots"][key]=[min(c["x0"] for c in chars),min(c["top"] for c in chars)-1,
                                   max(c["x1"] for c in chars),max(c["bottom"] for c in chars)]
        layout["slots"]["position"]=position_slot(p,layout["slots"]["filed"])
        print("Position field located within the original Position/Salary row.")
        # The Excel dates marker covers the entire merged cell, whereas the
        # printed date underline occupies only part of that cell. Center the
        # values over the actual line, not over the entire marker.
        x0,y0,x1,y1=layout["slots"]["dates"]
        layout["slots"]["dates_cell"]=[x0,y0,x1,y1]
        lines=[e for e in p.edges if e.get("orientation")=="h"
               and e["x0"]>=x0 and e["x1"]<=x1
               and e["x1"]-e["x0"]>=40 and y1-3<=e["top"]<=y1+1]
        spans={(round(e["x0"],2),round(e["x1"],2)) for e in lines}
        if len(spans)!=1:
            raise ValueError("Cannot uniquely locate the original inclusive dates underline.")
        line=min(lines,key=lambda e:e["top"])
        layout["slots"]["dates"]=[line["x0"],y0,line["x1"],line["top"]]
    # Confirm the original native checks actually printed inside their mapped
    # clips, and that checking boxes did not alter the reverse page.
    from PIL import ImageChops
    import pypdfium2 as pdfium
    docs=[pdfium.PdfDocument(str(folder/name)) for name in ("blank.pdf","checked.pdf","probe.pdf")]
    try:
        def raster(doc,index):
            page=doc[index]
            try:
                bitmap=page.render(scale=2)
                try:
                    return bitmap.to_pil().convert("RGB").copy()
                finally:
                    bitmap.close()
            finally:
                page.close()
        # The probe contains calibration artwork and is used only for the
        # separate reverse-page check below. Compare the two native fronts.
        front_a=raster(docs[0],0)
        front_b=raster(docs[1],0)
        delta=ImageChops.difference(front_a,front_b)
        from PIL import ImageDraw
        mask=delta.copy()
        draw=ImageDraw.Draw(mask)
        for key,box in layout["checks"].items():
            # Tighten to the actual changed native glyph pixels rather than
            # clipping the entire control row. Keep one pixel of clearance.
            pixels=tuple(round(x*2) for x in box)
            bounds=delta.crop(pixels).getbbox()
            if not bounds:
                raise ValueError(f"Native Excel checkbox {key} did not print in its mapped field.")
            x0,y0,x1,y1=pixels
            l,t,r,b=bounds
            if l==0 or t==0 or r==x1-x0 or b==y1-y0:
                raise ValueError(f"Native Excel checkbox {key} touches its calibration boundary.")
            clip=(x0+l-1,y0+t-1,x0+r+1,y0+b+1)
            layout["checks"][key]=[v/2 for v in clip]
            draw.rectangle((clip[0],clip[1],clip[2]-1,clip[3]-1),fill=(0,0,0))
        if mask.getbbox():
            raise ValueError("Unexpected artwork changes outside the 25 native checkbox glyphs.")
        back=raster(docs[0],1)
        if any(ImageChops.difference(back,raster(d,1)).getbbox() for d in docs[1:]):
            raise ValueError("The reverse instruction page changed between exports.")
    finally:
        for doc in docs: doc.close()
    (folder/"layout.json").write_text(json.dumps(layout,indent=2),encoding="utf-8")
    print("Validated all 25 native checkbox glyphs and unchanged reverse page.")


@lru_cache(maxsize=8)
def _working_days_slot(path, dates, template_stamp):
    """Find the existing Section 6.C answer line without reinstalling the template."""
    import pdfplumber
    with pdfplumber.open(path) as pdf:
        page=pdf.pages[0]
        labels=page.search(r'NUMBER\s+OF\s+WORKING\s+DAYS\s+APPLIED\s+FOR',regex=True,case=False)
        inclusive=page.search(r'INCLUSIVE\s+DATES',regex=True,case=False)
        pairs=[(a,b) for a in labels for b in inclusive if 0<b['top']-a['bottom']<40 and abs(b['x0']-dates[0])<15 and abs(b['bottom']-dates[1])<5]
        if len(pairs)!=1:
            raise ValueError('Could not locate the original Section 6.C labels.')
        a,b=pairs[0]
        lines=[e for e in page.edges if e.get('orientation')=='h' and abs(e['x0']-b['x0'])<5 and e['x1']<=dates[2]+5 and e['x1']-e['x0']>=35 and a['bottom']+3<=e['top']<=b['top']-2]
        spans={(round(e['x0'],2),round(e['x1'],2)) for e in lines}
        if len(spans)!=1:
            raise ValueError('Could not uniquely locate the working-days underline in Section 6.C.')
        line=min(lines,key=lambda e:e['top'])
        return [line['x0'],max(a['bottom']+1,line['top']-13),line['x1'],line['top']-1]


def working_days_slot(path, dates):
    path = Path(path)
    info = path.stat()
    # The blank form geometry never changes between employee filings.
    return list(_working_days_slot(str(path), tuple(dates), (info.st_mtime_ns, info.st_size)))


def draw_tick(c,box):
    x0,y0,x1,y1=box
    w,h=x1-x0,y1-y0
    c.setLineWidth(1.45);c.setLineCap(1);c.setLineJoin(1)
    tick=c.beginPath()
    tick.moveTo(x0-w*.12,936-(y0+h*.43))
    tick.lineTo(x0+w*.34,936-(y0+h*.94))
    tick.lineTo(x0+w*1.12,936-(y0-h*.15))
    c.drawPath(tick,stroke=1,fill=0)


def fit_position_text(value, font, preferred, width, height):
    """Preserve rank and parenthetical designation inside the original line."""
    import re
    from reportlab.pdfbase import pdfmetrics
    actual=min(preferred,height*.95)
    floor=min(actual,7.0)
    while actual>floor and pdfmetrics.stringWidth(value,font,actual)>width:
        actual=max(floor,actual-.25)
    measured=pdfmetrics.stringWidth(value,font,actual)
    if measured<=width:
        return value,actual,100.0
    # Prefer the full designation with modest horizontal compression.
    if width/measured>=.78:
        return value,actual,100*width/measured
    # Use recognizable word abbreviations only; retain rank, numerals,
    # parenthetical assignment, and the full title in the filing record.
    short=re.sub(r"\bAdministrative\b","Admin.",value,flags=re.I)
    short=re.sub(r"\bAssistant\b","Asst.",short,flags=re.I)
    short=re.sub(r"\bOfficer\b","Off.",short,flags=re.I)
    measured_short=pdfmetrics.stringWidth(short,font,actual)
    if measured_short and width/measured_short>=.72:
        return short,actual,min(100.0,100*width/measured_short)
    if width/measured>=.65:
        return value,actual,100*width/measured
    return None

def intermittent_date_text(dates, leave_type="Paternity Leave"):
    """Compact, explicit Form 6 dates grouped by month and year.

    Formatting is not entitlement accounting. Preserve the original
    seven-date validation for short working-date leave types, but use the
    existing filing bounds for rehabilitation and VAWC selections.
    """
    from app.paternity_policy import group_dates
    try:
        days=sorted(date.fromisoformat(d) for d in dates)
    except (TypeError,ValueError) as exc:
        raise HTTPException(422,"The original selected dates require verification.") from exc
    if leave_type in ("Rehabilitation Privilege","10-Day VAWC Leave","Adoption Leave"):
        limit=184 if leave_type=="Rehabilitation Privilege" else 366
        if not days or len(days)>limit or len(set(days))!=len(days) or (days[-1]-days[0]).days>365:
            raise HTTPException(422,"The original selected dates require verification.")
    else:
        group_dates(days)
    months={}
    for day in days:
        months.setdefault((day.year,day.month),[]).append(day)
    chunks=[]
    for (year,month),values in months.items():
        ranges=[]
        for day in values:
            if ranges and day==ranges[-1][1]+timedelta(days=1):
                ranges[-1]=(ranges[-1][0],day)
            else:
                ranges.append((day,day))
        numbers=", ".join(str(a.day) if a==b else f"{a.day}-{b.day}" for a,b in ranges)
        chunks.append(f"{values[0]:%b} {numbers}, {year}")
    return " / ".join(chunks)


def date_cell_bounds(page, underline, calibrated=None):
    """Recover the safe right edge of the original Section 6.C answer row.

    Older installed layouts retain only the underline. Locate the first
    native vertical border or neighboring printed text in the same row.
    Never extend past a measured cell boundary or assume page-wide space.
    """
    x0,y0,x1,y1=underline
    # When the adjoining Section 6.D heading is extractable, exclude outer
    # page borders beyond it. A heading is not itself a calibrated border.
    neighbor=page.search(r"6\s*\.\s*D\s*\.?\s*COMMUTATION",regex=True,case=False)
    neighbor_x=[hit["x0"] for hit in neighbor if hit["x0"]>=x1-.5
                and y0-70<=hit["top"]<=y1+10]
    max_edge=min(neighbor_x)+3 if neighbor_x else float("inf")
    right_edges=[]
    for edge in page.edges:
        if edge.get("orientation")=="v" and x1-.5<=edge["x0"]<=max_edge and edge["top"]<=y0+2 and edge["bottom"]>=y1-2:
            right_edges.append(edge["x0"]-3)
    text_edges=[c["x0"]-3 for c in page.chars
                if c["x0"]>=x1-.5 and c["top"]<y1-.5 and c["bottom"]>y0+.5
                and c["text"].strip() and c["text"].strip("_").strip()]
    if calibrated and calibrated[2]>=x1 and calibrated[0]<=x0+.5:
        right_edges.append(calibrated[2]-3)
    if right_edges:
        right=min(right_edges+text_edges)
    else:
        # Without a verified border or probe, keep the original field.
        right=x1
    return [x0,y0,max(x1,right),y1]


@lru_cache(maxsize=16)
def _installed_date_cell(path, underline, calibrated, stamp):
    import pdfplumber
    with pdfplumber.open(path) as pdf:
        return tuple(date_cell_bounds(pdf.pages[0],underline,calibrated))


def fit_selected_date_lines(text, suffix, font, preferred, slot):
    """Fit explicit grouped dates in the calibrated field without clipping."""
    from reportlab.pdfbase import pdfmetrics
    x0,y0,x1,y1=slot
    width,height=x1-x0-3,y1-y0
    compact=text.replace(", ",",")
    # Retain full years first. An apostrophe marks a conventional two-digit
    # year in the 2000s; do not abbreviate 2100.
    import re
    short=re.sub(r", (20)([0-9]{2})(?= / |$)",r" '\2",text).replace(", ",",")
    # Keep month names and explicit date groups. Compact separators and
    # year notation before reducing font size or horizontal scale.
    tight=short.replace(" / ","/").replace(" '","'")
    candidates=list(dict.fromkeys((text,compact,short,tight)))
    sizes=[]
    size=min(preferred,height*.95)
    while size>=7:
        sizes.append(size)
        size-=.25
    if height>=7.4 and 7 not in sizes:
        sizes.append(7)
    for value in candidates:
        for size in sizes:
            measured=pdfmetrics.stringWidth(value+suffix,font,size)
            if measured<=width:
                return [value+suffix],size,100
    # Use separate month groups only where the actual native field has room.
    for value in candidates:
        chunks=value.split(" / ")
        if len(chunks)==2 and height>=17:
            lines=[chunks[0],chunks[1]+suffix]
            size=min(preferred,(height-2)/2.25)
            while size>=7:
                if max(pdfmetrics.stringWidth(line,font,size) for line in lines)<=width:
                    return lines,size,100
                size-=.25
    # A modest horizontal fit preserves legibility and native line geometry.
    if height>=7.4:
        for value in candidates:
            measured=pdfmetrics.stringWidth(value+suffix,font,7)
            scale=100*width/measured if measured else 100
            if scale>=80:
                return [value+suffix],7,min(100,scale)
    return None


@lru_cache(maxsize=8)
def _installed_position_slot(path, mtime_ns, file_size, filed):
    # Reuse the original installed PDF, even when layout.json predates the
    # clearance fix. Cache geometry only; never cache employee data here.
    import pdfplumber
    with pdfplumber.open(path) as pdf:
        return tuple(position_slot(pdf.pages[0],filed))


def _build_leave_pdf(row, folder=TEMPLATE):
    from pypdf import PdfReader, PdfWriter
    from pypdf.generic import NameObject, DictionaryObject, BooleanObject
    from reportlab.pdfgen import canvas
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    folder=Path(folder)
    if not all((folder/name).is_file() for name in ("blank.pdf","checked.pdf","layout.json")):
        raise HTTPException(503,"Install the original Excel leave print template using scripts/install_leave_template.ps1 first.")
    try:
        blank=read_folio(folder/"blank.pdf",2)
        read_folio(folder/"checked.pdf",2)
        layout=json.loads((folder/"layout.json").read_text(encoding="utf-8"))
    except (OSError,ValueError,KeyError) as exc:
        raise HTTPException(503,"The installed leave template is invalid. Reinstall from the original Excel file.") from exc
    font_path=Path(os.environ.get("LEAVE_ARIAL_BOLD_FONT",str(Path(os.environ.get("WINDIR",r"C:\Windows"))/"Fonts"/"arialbd.ttf")))
    if not font_path.is_file():
        raise HTTPException(503,"Arial Bold must be installed on the Windows website host.")
    font="Leave-Arial-Bold"
    if font not in pdfmetrics.getRegisteredFontNames():
        pdfmetrics.registerFont(TTFont(font,str(font_path)))
    size=10.5*layout["scale"]
    out=BytesIO(); c=canvas.Canvas(out,pagesize=(612,936))
    warnings=[]
    slots=layout["slots"]
    try:
        source=folder/"blank.pdf"
        stamp=source.stat()
        slots["position"]=_installed_position_slot(str(source.resolve()),stamp.st_mtime_ns,stamp.st_size,tuple(slots["filed"]))
    except (OSError,ValueError,KeyError):
        # Preserve the native form rather than printing over a neighboring field.
        slots.pop("position",None)
        warnings.append("Position could not be positioned safely; complete it on the original form.")
    def put(key,value,label,center=False,preferred_size=None):
        value=" ".join(str(value or "").split())
        if not value:
            return
        x0,y0,x1,y1=slots[key]
        w=x1-x0-3
        actual=preferred_size if preferred_size is not None else size
        # Position has its own bounded fitting strategy because official
        # designations can be longer than the original single-line field.
        if key=="position":
            fitted=fit_position_text(value,font,actual,w,y1-y0)
            if fitted is None:
                warnings.append("Position requires a shorter HR-approved designation for the original field.")
                return
            value,actual,scale=fitted
            c.setFillColorRGB(0,0,0)
            t=c.beginText(x0+1.5,936-((y0+y1)/2+actual*.32))
            t.setFont(font,actual);t.setHorizScale(scale);t.textOut(value)
            c.drawText(t)
            return
        # Only inserted answers are bold; keep the original artwork intact.
        actual=min(actual,(y1-y0)*.95)
        # Shrink only enough to fit the original field.
        while actual>7 and pdfmetrics.stringWidth(value,font,actual)>w:
            actual-=.25
        if pdfmetrics.stringWidth(value,font,actual)>w:
            warnings.append(label+" is too long for its original field; complete it on the printed form.")
            return
        c.setFont(font,actual);c.setFillColorRGB(0,0,0)
        baseline=(y0+y1)/2+actual*.32
        if center:
            c.drawCentredString((x0+x1)/2,936-baseline,value)
        else:
            c.drawString(x0+1.5,936-baseline,value)
    def fmt(value):
        d=date.fromisoformat(value)
        return f"{d:%b} {d.day}, {d.year}"
    filed=datetime.fromisoformat(row["filed_at"].replace("Z","+00:00"))
    if filed.tzinfo is None:
        filed=filed.replace(tzinfo=timezone.utc)
    put("filed",fmt(filed.astimezone(timezone(timedelta(hours=8))).date().isoformat()),"Date filed")
    dept=row["department"]
    if dept.upper().startswith("RO1/"):
        dept=dept[4:].strip()
    # The original RO1/ field is short. Use the existing explicit department
    # code where available, rather than inventing an abbreviation.
    import re
    code=re.search(r"\(([A-Z][A-Z0-9-]{1,9})\)\s*$",dept)
    put("department",code.group(1) if code else dept,"Department")
    put("name",row["employee_name"],"Employee name",True,preferred_size=13*layout["scale"])
    if "position" in slots:
        put("position",row["position"],"Position")
    calculation=row.get("calculation")
    selected=(calculation or {}).get("paternity_selected_dates") if row["leave_type"]=="Paternity Leave" else (calculation or {}).get("solo_parent_selected_dates") if row["leave_type"]=="Solo Parent Leave" else (calculation or {}).get("calamity_selected_dates") if row["leave_type"]=="Special Emergency (Calamity) Leave" else (calculation or {}).get("vawc_selected_dates") if row["leave_type"]=="10-Day VAWC Leave" else (calculation or {}).get("rehabilitation_selected_dates") if row["leave_type"]=="Rehabilitation Privilege" else (calculation or {}).get("adoption_selected_dates") if row["leave_type"]=="Adoption Leave" else None
    kind=row["leave_type"]
    if kind=="Others" and " ".join((row.get("details") or "").split()).casefold()=="wellness leave":
        kind="Wellness Leave"
    selected=selected or form_working_dates(kind,row["start_date"],row["end_date"],row["session"],calculation)
    dates=intermittent_date_text(selected,kind) if selected else fmt(row["start_date"])
    if not selected and row["end_date"]!=row["start_date"]:
        dates+=" - "+fmt(row["end_date"])
    suffix=" ("+row["session"].upper()+")" if row["session"]!="full" else ""
    if selected:
        underline=slots["dates"]
        # Preserve existing typography and placement for short selections.
        # Use the full original cell only if the underline is too narrow.
        fitted=fit_selected_date_lines(dates,suffix,font,size,underline)
        date_slot=underline
        if not fitted:
            source=folder/"blank.pdf"
            stamp=source.stat()
            measured=_installed_date_cell(str(source.resolve()),tuple(underline),
                tuple(slots["dates_cell"]) if slots.get("dates_cell") else None,
                (stamp.st_mtime_ns,stamp.st_size))
            date_slot=measured
            fitted=fit_selected_date_lines(dates,suffix,font,size,date_slot)
        if fitted:
            lines,actual,scale=fitted
            x0,y0,x1,y1=date_slot
            c.setFillColorRGB(0,0,0)
            for index,line in enumerate(lines):
                baseline=(y0+y1)/2+actual*.32+(index-(len(lines)-1)/2)*actual*1.12
                width=pdfmetrics.stringWidth(line,font,actual)*scale/100
                # Longer lists extend rightward from the original answer
                # line, not from the center of the wider Section 6.C cell.
                # Short selections retain the original centered alignment.
                expanded=x1>underline[2]+.5
                left=underline[0]+1.5 if expanded else (x0+x1-width)/2
                t=c.beginText(left,936-baseline)
                t.setFont(font,actual);t.setHorizScale(scale);t.textOut(line)
                c.drawText(t)
        else:
            raise HTTPException(422,"The selected dates exceed the safe printable space in Section 6.C. Coordinate the original Form 6 arrangement with HR. No dates have been omitted.")
    else:
        put("dates",dates+suffix,"Inclusive dates",True)
    # The original form explicitly asks for working days, not calendar entitlement.
    calculation=row.get("calculation")
    working=calculation.get("working_days") if calculation is not None else row.get("estimated_weekdays")
    if calculation:
        warnings.extend(calculation.get("warnings",[]))
    if working is not None:
        try:
            slots["days"]=working_days_slot(folder/"blank.pdf",slots["dates"])
        except ValueError:
            warnings.append("Number of working days could not be positioned safely; complete Section 6.C on the original form.")
        else:
            put("days",format(float(working),"g"),"Number of working days applied for",True,preferred_size=11.5*layout["scale"])
    marks=[]
    leave=row["leave_type"]
    if leave=="Wellness Leave":
        put("40","Wellness Leave","Other leave type")
    elif leave=="Allocated Maternity Leave":
        put("40","Allocated Maternity Leave","Other leave type")
    elif leave=="Others":
        put("40",row.get("details"),"Other leave type")
    elif leave in TYPE_BOX:
        marks.append(TYPE_BOX[leave])
    else:
        raise HTTPException(422,"Leave type not mapped to the original Form No. 6.")
    detail=row.get("detail_option","")
    applicable_options={
        "Vacation Leave": ("Within the Philippines", "Abroad"),
        "Special Privilege Leave": ("Within the Philippines", "Abroad"),
        "Sick Leave": ("In Hospital", "Out Patient"),
        "Study Leave": ("Completion of Master's Degree", "BAR/Board Examination Review"),
    }
    allowed=applicable_options.get(leave, ())
    slot=None
    if detail in allowed:
        marks.append(DETAIL_BOX[detail])
        slot=DETAIL_SLOT.get(detail)
    elif allowed:
        warnings.append("Section 6.B: select the applicable leave details on the original form.")
    if leave=="Special Leave Benefits for Women":
        slot="38"
    if slot:
        if str(row.get("details") or "").strip():
            put(slot,row["details"],"Leave details")
        else:
            warnings.append("Section 6.B: complete the required location or illness on the original form.")
    # Other notes and mismatched legacy choices must never populate unrelated
    # official checkboxes or text slots.
    marks.append(23 if row["commutation"]=="requested" else 22)
    # Regional filing automation ends at Section 6.D. Keep all Section 7
    # certification, recommendation and final-action fields on the original
    # physical form blank, even after an internal outcome is recorded.
    # No salary or signature is inferred or printed by the system.
    # Larger black ticks extend slightly beyond the old native glyph,
    # without moving the original checkbox or its label.
    c.setStrokeColorRGB(0,0,0)
    for n in marks:
        draw_tick(c,layout["checks"][str(n)])
    c.showPage();c.save();out.seek(0)
    front=blank.pages[0]
    front.merge_page(PdfReader(out).pages[0])
    writer=PdfWriter()
    writer.add_page(front)
    writer.add_page(blank.pages[1])  # untouched original back page
    # read_folio already verified both physical pages. Set the same print
    # preferences on the first write instead of parsing and cloning the PDF again.
    writer.root_object[NameObject("/ViewerPreferences")]=DictionaryObject({
        NameObject("/Duplex"):NameObject("/DuplexFlipLongEdge"),
        NameObject("/PrintScaling"):NameObject("/None"),
        NameObject("/PickTrayByPDFSize"):BooleanObject(True)})
    buf=BytesIO();writer.write(buf)
    return buf.getvalue(),warnings


# Cache only in server memory, after the caller has authorized and fetched the
# current record. A changed application, calendar result or template gets a new
# key. Stable PDF bytes also let the existing raster cache hit on repeat views.
_LEAVE_BUILD_LOCK = RLock()

@lru_cache(maxsize=32)
def _cached_leave_pdf(row_json, folder, template_stamp):
    pdf, warnings = _build_leave_pdf(json.loads(row_json), Path(folder))
    return pdf, tuple(warnings)


def build_leave_pdf(row, folder=TEMPLATE):
    folder = Path(folder).resolve()
    font = Path(os.environ.get("LEAVE_ARIAL_BOLD_FONT", str(Path(os.environ.get("WINDIR", r"C:\Windows")) / "Fonts" / "arialbd.ttf")))
    with _LEAVE_BUILD_LOCK:
        try:
            stamp = tuple((str(p), p.stat().st_mtime_ns, p.stat().st_size)
                          for p in (folder / "blank.pdf", folder / "checked.pdf", folder / "layout.json", font))
            # Section 7 and review state are never printed. Cache only fields
            # that change the PDF artwork. Live policy warnings are returned
            # independently so status and compliance changes cannot churn this cache.
            printable = {key: row[key] for key in (
                "filed_at", "department", "employee_name", "position",
                "start_date", "end_date", "session", "leave_type", "commutation"
            )}
            for key in ("details", "detail_option", "estimated_weekdays"):
                if key in row:
                    printable[key] = row[key]
            calculation = row.get("calculation")
            current_warnings = list(calculation.get("warnings", [])) if calculation else []
            if calculation is not None:
                printable["calculation"] = {"working_days": calculation.get("working_days"), "paternity_selected_dates": calculation.get("paternity_selected_dates"), "solo_parent_selected_dates": calculation.get("solo_parent_selected_dates"), "calamity_selected_dates": calculation.get("calamity_selected_dates"), "vawc_selected_dates": calculation.get("vawc_selected_dates"), "rehabilitation_selected_dates": calculation.get("rehabilitation_selected_dates"), "adoption_selected_dates": calculation.get("adoption_selected_dates"),
                                            **{key: calculation.get(key) for key in ("mode","chargeable_dates","working_days_provisional","requires_correction")}}
            row_json = json.dumps(printable, sort_keys=True, ensure_ascii=False, allow_nan=False)
        except (OSError, TypeError, ValueError):
            # Preserve the original validation/error handling for unusual input.
            return _build_leave_pdf(row, folder)
        pdf, warnings = _cached_leave_pdf(row_json, str(folder), stamp)
        return pdf, list(warnings) + current_warnings


if __name__=="__main__":
    if len(sys.argv)!=3 or sys.argv[1]!="--calibrate":
        raise SystemExit("Usage: python -m app.leave_print --calibrate TEMPLATE_FOLDER")
    calibrate(Path(sys.argv[2]))
    print("Validated: two Folio pages and native Excel front-page coordinates.")
