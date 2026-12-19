from io import BytesIO

import pytest
from pypdf import PdfReader, PdfWriter
from reportlab.pdfgen import canvas
from app.aja_print import folio_print_pdf


def sample_pdf(size=(612, 936), pages=2):
    output = BytesIO()
    doc = canvas.Canvas(output, pagesize=size)
    for i in range(pages):
        doc.drawString(72, size[1] - 72, f"Test form {i + 1}")
        doc.showPage()
    doc.save()
    return output.getvalue()


def test_print_copy_preserves_folio_pages_and_vector_text():
    original = sample_pdf()
    reader = PdfReader(BytesIO(folio_print_pdf(original)))
    assert len(reader.pages) == 2
    assert all((float(page.mediabox.width), float(page.mediabox.height)) == (612, 936)
               for page in reader.pages)
    assert "Test form 1" in reader.pages[0].extract_text()
    assert "Test form 2" in reader.pages[1].extract_text()
    prefs = reader.trailer["/Root"]["/ViewerPreferences"]
    assert prefs["/PrintScaling"] == "/None"
    assert prefs["/PickTrayByPDFSize"].value is True
    assert "/ViewerPreferences" not in PdfReader(BytesIO(original)).trailer["/Root"]


@pytest.mark.parametrize("size", [(595, 842), (612, 1008), (612, 792)])
def test_reject_non_folio_pages(size):
    with pytest.raises(ValueError, match="Folio"):
        folio_print_pdf(sample_pdf(size))
