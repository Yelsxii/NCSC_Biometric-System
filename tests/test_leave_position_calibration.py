from io import BytesIO

import pdfplumber
import pytest
from reportlab.pdfgen import canvas

from app.leave_print import position_slot, fit_position_text


@pytest.mark.parametrize("mode", ["text", "separated", "vector", "gap", "joined", "original", "letterspaced"])
def test_position_slot_preserves_salary_boundary(mode):
    buf=BytesIO()
    c=canvas.Canvas(buf,pagesize=(612,936))
    c.setFont("Helvetica",8)
    c.drawString(30,800,"DATE OF FILING")
    if mode == "joined":
        c.drawString(250,800,"4. POSITION________________________ 5. SALARY___________________")
    elif mode == "original":
        c.drawString(250,800,"4.   POSITION  ________________________    5.  SALARY  ___________________")
    elif mode == "letterspaced":
        c.drawString(250,800,"4. P O S I T I O N ________________________ 5. SALARY")
    else:
        c.drawString(250,800,"4. POSITION")
        c.drawString(420,800,"5. SALARY")
        c.drawString(480,800,"___________")
    if mode=="text":
        c.drawString(305,800,"____________________")
    elif mode=="separated":
        for i in range(14):
            c.drawString(305+i*7,800,"_")
    elif mode=="vector":
        c.line(305,799,405,799)
    c.showPage()
    c.save()
    buf.seek(0)
    with pdfplumber.open(buf) as pdf:
        slot=position_slot(pdf.pages[0],[130,128,200,140])
        assert 295<=slot[0]<slot[2]<=420
        assert slot[2]-slot[0]>=30
        salary=pdf.pages[0].search(r"5\s*\.\s*SALARY",regex=True,case=False)[0]
        assert slot[2]<=salary["x0"]-4+1e-6



@pytest.mark.parametrize("width", [90, 110, 140])
def test_long_position_fits_without_losing_designation(width):
    from reportlab.pdfbase import pdfmetrics
    value="Administrative Assistant III (Secretary III)"
    result=fit_position_text(value,"Helvetica-Bold",8.5,width,10)
    assert result is not None
    text,size,scale=result
    assert "III (Secretary III)" in text
    assert pdfmetrics.stringWidth(text,"Helvetica-Bold",size)*scale/100 <= width + 1e-6
    assert size>=7 and scale>=65


def test_installed_position_slot_uses_pdf_geometry(tmp_path):
    from app.leave_print import _installed_position_slot
    path=tmp_path/"blank.pdf"
    c=canvas.Canvas(str(path),pagesize=(612,936))
    c.setFont("Helvetica",8)
    c.drawString(250,800,"4. P O S I T I O N ________________________ 5. SALARY")
    c.save()
    stamp=path.stat()
    slot=_installed_position_slot(str(path),stamp.st_mtime_ns,stamp.st_size,(130,128,200,140))
    assert 295<=slot[0]<slot[2]<=420
    assert _installed_position_slot(str(path),stamp.st_mtime_ns,stamp.st_size,(130,128,200,140))==slot
