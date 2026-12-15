"""Calendar recovery, annual reservations and verified utilization for RA 9710."""
from datetime import date
import sqlite3
import json
import pytest
from fastapi import HTTPException
from pydantic import ValidationError
from app import leave_management as lm
from app.leave_computation import compute_period,validate_new_request
from app.leave_credits import TYPE_BUCKET

KIND="Special Leave Benefits for Women"

def test_full_day_calendar_limit_and_surgery_date():
    base=dict(leave_type=KIND,start_date="2026-01-01",end_date="2026-03-01",
              women_surgery_date="2026-01-01",details="Synthetic medical certification")
    request=lm.LeaveInput(**base)
    assert request.session=="full"
    calc=compute_period(KIND,request.start_date,request.end_date)
    assert validate_new_request(KIND,request.start_date,request.end_date,"full",calc)["summary_days"]==60
    for change in ({"end_date":"2026-03-02"},{"session":"am","end_date":"2026-01-01"},
                   {"women_surgery_date":None},{"women_surgery_date":"2026-01-02"},{"commutation":"requested"}):
        with pytest.raises(ValidationError):
            lm.LeaveInput(**(base|change))
    assert KIND not in TYPE_BUCKET
    for category in ("COS","GIP","OJT"):
        assert KIND not in lm.allowed_leave_types(category)

def test_annual_reservations_and_cross_year_record_scope():
    con=sqlite3.connect(":memory:")
    con.row_factory=sqlite3.Row
    con.executescript("""
        CREATE TABLE leave_applications(reference TEXT,employee_code TEXT,leave_type TEXT,start_date TEXT,end_date TEXT,status TEXT);
        CREATE TABLE leave_computations(reference TEXT,calculation_json TEXT);
    """)
    for ref,code,start,end,status in [
        ("prior","E","2026-12-10","2027-01-08","approval_recorded"),
        ("pending","E","2027-02-01","2027-02-15","pending"),
        ("cancel","E","2027-03-01","2027-03-30","cancelled"),
        ("other","X","2027-03-01","2027-03-30","approval_recorded")]:
        con.execute("INSERT INTO leave_applications VALUES(?,?,?,?,?,?)",(ref,code,KIND,start,end,status))
        con.execute("INSERT INTO leave_computations VALUES(?,?)",(ref,json.dumps({"women_verified":True})))
    assert lm.women_annual_context(con,"E",2026)["approved"]==22
    ctx=lm.women_annual_context(con,"E",2027)
    assert (ctx["approved"],ctx["reserved"],ctx["remaining"])==(8,15,37)
    assert lm.women_annual_context(con,"E",2027,"pending")["remaining"]==52
    con.close()

def test_actual_continuous_recovery_and_early_return_do_not_post_ordinary_credits(monkeypatch):
    row={"session":"full","leave_type":KIND}
    saved={"women_verified":True,"chargeable_dates":["2026-01-05","2026-01-06","2026-01-07"],"working_days":3}
    monkeypatch.setattr(lm,"verify_women",lambda *a:saved)
    monkeypatch.setattr(lm,"sick_attendance_conflicts",lambda *a:{})
    p=lm.LeaveReview(action="confirm_utilization",utilization_verified=True,actual_dates=["2026-01-05","2026-01-06"])
    actual=lm.complete_women(None,row,saved,p)
    assert actual["women_early_return"]
    assert actual["verified_utilization_days"]==2
    for dates in (["2026-01-06"],["2026-01-05","2026-01-07"]):
        with pytest.raises(HTTPException):
            lm.complete_women(None,row,saved,lm.LeaveReview(action="confirm_utilization",utilization_verified=True,actual_dates=dates))
    with pytest.raises(HTTPException):
        lm.complete_women(None,row,saved,lm.LeaveReview(action="confirm_utilization",utilization_verified=True,authorized_unpaid_days=1))


def test_slbw_form6_renders_original_dates_and_working_days(tmp_path, monkeypatch):
    """Exercise the actual PDF writer against synthetic native-sized geometry."""
    from io import BytesIO
    from pathlib import Path
    import reportlab
    from reportlab.pdfgen import canvas
    from pypdf import PdfReader
    from app import leave_print as lp

    for filename in ("blank.pdf", "checked.pdf"):
        c = canvas.Canvas(str(tmp_path / filename), pagesize=(612, 936))
        c.drawString(40, 900, "Original front")
        c.showPage()
        c.drawString(40, 900, "Original back")
        c.showPage()
        c.save()
    slots = {"filed":[300,50,500,65], "department":[40,50,200,65],
             "name":[40,90,300,107], "position":[320,90,500,107],
             "dates":[40,200,310,214], "38":[320,150,550,165]}
    layout = {"scale":.81, "slots":slots,
              "checks":{"11":[40,130,48,138], "22":[40,270,48,278]}}
    (tmp_path / "layout.json").write_text(json.dumps(layout), encoding="utf-8")
    monkeypatch.setenv("LEAVE_ARIAL_BOLD_FONT", str(Path(reportlab.__file__).parent / "fonts" / "VeraBd.ttf"))
    monkeypatch.setattr(lp, "_installed_position_slot", lambda *a: slots["position"])
    monkeypatch.setattr(lp, "working_days_slot", lambda *a: [40,180,90,194])
    row = {"reference":"LV-FICTIONAL", "filed_at":"2026-11-01T00:00:00Z",
           "department":"AFS", "employee_name":"Fictional Tester", "position":"Officer",
           "leave_type":KIND, "start_date":"2026-11-13", "end_date":"2026-11-16",
           "session":"full", "commutation":"not_requested", "details":"Synthetic certification",
           "calculation":{"summary_days":4,"working_days":2,"chargeable_dates":["2026-11-13","2026-11-16"]}}
    pdf, warnings = lp.build_leave_pdf(row, tmp_path)
    pages = PdfReader(BytesIO(pdf)).pages
    assert len(pages) == 2
    front = pages[0].extract_text()
    assert "Original front" in front
    assert "Original back" in pages[1].extract_text()
    assert "Nov 13, 2026 - Nov 16, 2026" in front
    assert "Synthetic certification" in front
    assert "2" in front.splitlines()
    assert not warnings
    # A later utilization outcome must not rewrite original Section 6.C.
    changed = dict(row, calculation=dict(row["calculation"], verified_utilization_days=1,
                   verified_utilization_dates=["2026-11-13"], women_early_return=True))
    revised, _ = lp.build_leave_pdf(changed, tmp_path)
    assert PdfReader(BytesIO(revised)).pages[0].extract_text() == front
