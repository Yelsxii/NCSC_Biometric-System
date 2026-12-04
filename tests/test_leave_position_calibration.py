from io import BytesIO

import pdfplumber
import pytest
from reportlab.pdfgen import canvas

from app.leave_print import position_slot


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
