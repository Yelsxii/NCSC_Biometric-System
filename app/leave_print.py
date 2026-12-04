"""CS Form No. 6: fill the office's native Excel-exported two-page Folio PDF.

The original pages are never reconstructed. Native checkbox artwork is clipped
from a second Excel export of the same workbook. No signature, salary, credit
balance or approved-day allocation is inferred from a weekday estimate.
"""
from copy import copy
from datetime import date, datetime, timedelta, timezone
from io import BytesIO
from pathlib import Path
import json
import os
import sys

from fastapi import HTTPException
from app.aja_print import folio_print_pdf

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


def calibrate(folder):
    """Find the physical Excel-to-PDF transform using two native vector marks."""
    import pdfplumber
    folder = Path(folder)
    read_folio(folder/"blank.pdf", 2)
    read_folio(folder/"checked.pdf", 2)
    read_folio(folder/"probe.pdf", 1)
    raw = json.loads((folder/"geometry.json").read_text(encoding="utf-8-sig"))
    with pdfplumber.open(folder/"probe.pdf") as pdf:
        p = pdf.pages[0]
        def locate(color):
            candidates = []
            for obj in p.rects + p.curves:
                c = obj.get("non_stroking_color")
                if (isinstance(c,(tuple,list)) and len(c)==3
                        and max(abs(a-b) for a,b in zip(c,color))<.03
                        and 4 < obj["width"] < 10 and 4 < obj["height"] < 10):
                    candidates.append(obj)
            if len(candidates)!=1:
                raise ValueError("Excel calibration mark not found uniquely. Do not install a misaligned template.")
            return candidates[0]
        a,b=locate((1,0,1)),locate((0,1,1))
        x1,y1=raw["marks"][0];x2,y2=raw["marks"][1]
        sx=(b["x0"]-a["x0"])/(x2-x1)
        sy=(b["top"]-a["top"])/(y2-y1)
        if not (.795<sx<.825 and .795<sy<.825 and abs(sx-sy)<.006):
            raise ValueError(f"Unexpected Excel front-page scale: {sx:.4f}, {sy:.4f}; expected 81%.")
        ox=a["x0"]-sx*x1;oy=a["top"]-sy*y1
    def transform(box):
        x,y,w,h=box
        result=[ox+sx*x,oy+sy*y,ox+sx*(x+w),oy+sy*(y+h)]
        if not (0<=result[0]<result[2]<=612.1 and 0<=result[1]<result[3]<=936.1):
            raise ValueError("A mapped field is outside the Folio page.")
        return result
    layout={"slots":{k:transform(v) for k,v in raw["slots"].items()},
            "checks":{k:transform(v) for k,v in raw["checks"].items()},
            "scale":(sx+sy)/2}
    with pdfplumber.open(folder/"blank.pdf") as pdf:
        p=pdf.pages[0]
        fonts={str(c.get("fontname","")).lower() for c in p.chars}
        if any(any(alias in f for alias in ("liberationsans","carlito","notosans","notoserif")) for f in fonts):
            raise ValueError("Excel exported substituted fonts; use the original Windows fonts.")
        # Locate the actual printed underscore runs, not arbitrary coordinates.
        for key,pattern in {
            "department":r"RO\s*1\s*/\s*_{3,}",
            "filed":r"DATE\s+OF\s+FILING\s*_{3,}",
            "position":r"POSITION\s*_{3,}",
        }.items():
            hits=p.search(pattern,regex=True,case=False,return_chars=True)
            if len(hits)!=1:
                raise ValueError(f"Could not locate the original {key} blank line in the exported PDF.")
            chars=[c for c in hits[0]["chars"] if c["text"]=="_"]
            if not chars:
                raise ValueError(f"Missing underscore field: {key}.")
            layout["slots"][key]=[min(c["x0"] for c in chars),min(c["top"] for c in chars)-1,
                                   max(c["x1"] for c in chars),max(c["bottom"] for c in chars)]
    # Confirm the original native checks actually printed inside their mapped
    # clips, and that checking boxes did not alter the reverse page.
    from PIL import ImageChops
    import pypdfium2 as pdfium
    docs=[pdfium.PdfDocument(str(folder/name)) for name in ("blank.pdf","checked.pdf")]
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
        front_a,front_b=(raster(doc,0) for doc in docs)
        delta=ImageChops.difference(front_a,front_b)
        for key,box in layout["checks"].items():
            pixels=tuple(round(x*2) for x in box)
            if not delta.crop(pixels).getbbox():
                raise ValueError(f"Native Excel checkbox {key} did not print in its mapped field.")
        if ImageChops.difference(raster(docs[0],1),raster(docs[1],1)).getbbox():
            raise ValueError("The reverse instruction page changed between exports.")
    finally:
        for doc in docs: doc.close()
    (folder/"layout.json").write_text(json.dumps(layout,indent=2),encoding="utf-8")


def build_leave_pdf(row, folder=TEMPLATE):
    from pypdf import PdfReader, PdfWriter
    from pypdf.generic import RectangleObject, NameObject, DictionaryObject
    from reportlab.pdfgen import canvas
    from reportlab.pdfbase import pdfmetrics
    from reportlab.pdfbase.ttfonts import TTFont
    folder=Path(folder)
    if not all((folder/name).is_file() for name in ("blank.pdf","checked.pdf","layout.json")):
        raise HTTPException(503,"Install the original Excel leave print template using scripts/install_leave_template.ps1 first.")
    try:
        blank=read_folio(folder/"blank.pdf",2)
        checked=read_folio(folder/"checked.pdf",2)
        layout=json.loads((folder/"layout.json").read_text(encoding="utf-8"))
    except (OSError,ValueError,KeyError) as exc:
        raise HTTPException(503,"The installed leave template is invalid. Reinstall from the original Excel file.") from exc
    font_path=Path(os.environ.get("LEAVE_ARIAL_FONT",str(Path(os.environ.get("WINDIR",r"C:\Windows"))/"Fonts"/"arial.ttf")))
    if not font_path.is_file():
        raise HTTPException(503,"Arial must be installed on the Windows website host.")
    font="Leave-Arial"
    if font not in pdfmetrics.getRegisteredFontNames():
        pdfmetrics.registerFont(TTFont(font,str(font_path)))
    size=10*layout["scale"]
    out=BytesIO(); c=canvas.Canvas(out,pagesize=(612,936))
    warnings=[]
    slots=layout["slots"]
    def put(key,value,label,center=False):
        value=" ".join(str(value or "").split())
        if not value:
            return
        x0,y0,x1,y1=slots[key]
        w=x1-x0-3
        actual=size
        # Keep the original body font; shrink only enough to avoid overflowing.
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
    put("department",dept,"Department")
    put("name",row["employee_name"],"Employee name",True)
    put("position",row["position"],"Position")
    dates=fmt(row["start_date"])
    if row["end_date"]!=row["start_date"]:
        dates+=" - "+fmt(row["end_date"])
    if row["session"]!="full":
        dates+=" ("+row["session"].upper()+")"
    put("dates",dates,"Inclusive dates",True)
    marks=[]
    leave=row["leave_type"]
    if leave=="Others":
        put("40",row.get("details"),"Other leave type")
    elif leave in TYPE_BOX:
        marks.append(TYPE_BOX[leave])
    else:
        raise HTTPException(422,"Leave type not mapped to the original Form No. 6.")
    detail=row.get("detail_option","")
    if detail in DETAIL_BOX:
        marks.append(DETAIL_BOX[detail])
    if leave!="Others" and row.get("details"):
        slot=DETAIL_SLOT.get(detail)
        if leave=="Special Leave Benefits for Women":
            slot="38"
        if slot:
            put(slot,row["details"],"Leave details")
        else:
            warnings.append("Additional details remain in the application record; this leave type has no matching text field on the original form.")
    marks.append(23 if row["commutation"]=="requested" else 22)
    recommendation=row.get("recommendation")
    if recommendation=="recommend":
        marks.append(24)
    elif recommendation=="recommend_disapproval":
        marks.append(25)
        put("44",row.get("recommendation_note"),"Recommendation reason")
    if row["status"]=="disapproval_recorded":
        put("53",row.get("review_note"),"Disapproval reason")
    # The form has no verified salary, certification figures, actual requested
    # working-day count, paid/unpaid split, or authentic electronic signatures.
    # Leave these original blanks intact for the authorized officers.
    c.showPage();c.save();out.seek(0)
    front=blank.pages[0]
    for n in marks:
        x0,y0,x1,y1=layout["checks"][str(n)]
        native=copy(checked.pages[0])
        rect=RectangleObject((x0,936-y1,x1,936-y0))
        native.cropbox=rect
        native.trimbox=rect
        front.merge_page(native)
    front.merge_page(PdfReader(out).pages[0])
    writer=PdfWriter()
    writer.add_page(front)
    writer.add_page(blank.pages[1])  # untouched original back page
    writer.root_object[NameObject("/ViewerPreferences")]=DictionaryObject({
        NameObject("/Duplex"):NameObject("/DuplexFlipLongEdge")})
    buf=BytesIO();writer.write(buf)
    return folio_print_pdf(buf.getvalue()),warnings


if __name__=="__main__":
    if len(sys.argv)!=3 or sys.argv[1]!="--calibrate":
        raise SystemExit("Usage: python -m app.leave_print --calibrate TEMPLATE_FOLDER")
    calibrate(Path(sys.argv[2]))
    print("Validated: two Folio pages and native Excel front-page coordinates.")
