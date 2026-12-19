"""Rehabilitation is a paid medical privilege, not an annual credit bucket."""
from datetime import date
import pytest
from pydantic import ValidationError
from fastapi import HTTPException
from app import leave_management as lm
from app.leave_credits import TYPE_BUCKET

def test_rehabilitation_date_sanity_and_outer_duration_bound():
    incident=date(2026,11,1)
    lm.validate_rehabilitation_dates(incident,date(2027,4,30),"full",incident,today=date(2026,12,14))
    lm.validate_rehabilitation_dates(incident,incident,"am",incident,today=date(2026,12,14))
    lm.validate_rehabilitation_dates(incident,date(2026,11,6),"am",incident,today=date(2026,12,14))
    lm.validate_rehabilitation_dates(incident,date(2026,11,6),"pm",incident,today=date(2026,12,14),selected=[incident,date(2026,11,6)])
    for first,last,session,accident in [
        (incident,incident,"full",None),
        (incident,incident,"full",date(2026,11,2)),
        (date(2027,1,1),date(2027,1,2),"full",date(2027,1,1)),
        (incident,date(2027,7,1),"full",incident),
    ]:
        with pytest.raises(ValueError):
            lm.validate_rehabilitation_dates(first,last,session,accident,today=date(2026,12,14))

def test_rehabilitation_input_isolation_and_commutation():
    base=dict(leave_type="Rehabilitation Privilege",start_date="2025-11-03",
              end_date="2025-11-04",rehabilitation_accident_date="2025-11-01")
    assert lm.LeaveInput(**base).rehabilitation_accident_date==date(2025,11,1)
    for values in [dict(base,commutation="requested"),dict(base,rehabilitation_accident_date=None),
                   dict(base,leave_type="Sick Leave",detail_option="Out Patient",details="Synthetic")]:
        with pytest.raises(ValidationError):
            lm.LeaveInput(**values)
    assert "Rehabilitation Privilege" in lm.allowed_leave_types("Permanent")
    for category in ("COS","GIP","OJT"):
        assert "Rehabilitation Privilege" not in lm.allowed_leave_types(category)
    assert "Rehabilitation Privilege" not in TYPE_BUCKET

def test_rehabilitation_late_filing_advisory_not_automatic_rejection(monkeypatch):
    monkeypatch.setattr(lm,"compute_from_calendar",lambda *a,**k:{"chargeable_dates":["2025-11-10"],"warnings":[]})
    accident=date(2025,11,1)
    calc=lm.rehabilitation_calculation(None,"synthetic",date(2025,11,10),date(2025,11,10),"full",accident,filed_on=date(2025,11,10))
    assert calc["rehabilitation_late_filing"]
    assert not calc["rehabilitation_verified"]
    assert calc["rehabilitation_no_credit_accrual"]
    assert any("justified delay" in w for w in calc["warnings"])

def test_rehabilitation_supporting_requirements():
    row={"leave_type":"Rehabilitation Privilege","start_date":"2025-11-01","end_date":"2025-11-29"}
    requirements=" ".join(lm.sick_requirements_for_row(row)).lower()
    for term in ("agency-head","government physician","six-month","justified delay","monthly medical monitoring","non-accrual"):
        assert term in requirements
    assert "clearance from money" not in requirements
    long_period=dict(row,end_date="2025-11-30")
    assert "clearance from money" in " ".join(lm.sick_requirements_for_row(long_period)).lower()

def test_rehabilitation_completion_tracks_only_verified_absence(monkeypatch):
    row={"leave_type":"Rehabilitation Privilege","employee_code":"synthetic","session":"full"}
    saved={"rehabilitation_verified":True,"chargeable_dates":["2025-11-03","2025-11-04"],"working_days":2}
    monkeypatch.setattr(lm,"verify_rehabilitation",lambda *a:saved)
    monkeypatch.setattr(lm,"sick_attendance_conflicts",lambda *a:{})
    payload=lm.LeaveReview(action="confirm_utilization",utilization_verified=True,actual_dates=["2025-11-04"])
    actual=lm.complete_rehabilitation(None,row,saved,payload)
    assert actual["verified_utilization_dates"]==["2025-11-04"]
    assert actual["verified_utilization_days"]==1
    assert actual["rehabilitation_nonaccrual_dates"]==["2025-11-04"]
    for dates in ([],["2025-11-05"],["2025-11-03","2025-11-03"]):
        with pytest.raises(HTTPException):
            lm.complete_rehabilitation(None,row,saved,lm.LeaveReview(action="confirm_utilization",utilization_verified=True,actual_dates=dates))
    with pytest.raises(HTTPException):
        lm.complete_rehabilitation(None,row,dict(saved,rehabilitation_verified=False),payload)
    with pytest.raises(HTTPException):
        lm.complete_rehabilitation(None,row,saved,lm.LeaveReview(action="confirm_utilization",utilization_verified=True,authorized_unpaid_days=1))


def test_rehabilitation_prior_history_is_employee_scoped_and_cross_year():
    import sqlite3,json
    con=sqlite3.connect(":memory:")
    con.row_factory=sqlite3.Row
    con.executescript("""
        CREATE TABLE leave_applications(reference TEXT,employee_code TEXT,leave_type TEXT,start_date TEXT,end_date TEXT,session TEXT,status TEXT);
        CREATE TABLE leave_computations(reference TEXT,calculation_json TEXT);
        CREATE TABLE leave_application_events(reference TEXT,action TEXT);
    """)
    for ref,code,status,accident in [
        ("old","E","approval_recorded","2025-12-01"),
        ("next","E","pending","2025-12-01"),
        ("legacy","E","approval_recorded",None),
        ("other","E","approval_recorded","2025-11-01"),
        ("cancelled","E","cancelled","2025-12-01"),
        ("unrelated","X","approval_recorded","2025-12-01"),
    ]:
        con.execute("INSERT INTO leave_applications VALUES(?,?,'Rehabilitation Privilege','2025-12-02','2025-12-03','full',?)",(ref,code,status))
        con.execute("INSERT INTO leave_computations VALUES(?,?)",(ref,json.dumps(dict(rehabilitation_accident_date=accident,rehabilitation_verified=ref=="old",chargeable_dates=["2025-12-02","2025-12-03"],verified_utilization_dates=["2025-12-02"]))))
    con.execute("INSERT INTO leave_application_events VALUES('old','utilization_confirmed')")
    records=lm.rehabilitation_prior_filings(con,{"employee_code":"E","reference":"new"},"2025-12-01")
    by_ref={r["reference"]:r for r in records}
    assert set(by_ref)=={"old","next","legacy","other"}
    assert by_ref["old"]["status"]=="utilization_confirmed"
    assert by_ref["old"]["working_days"]==1
    assert by_ref["next"]["relation"]=="same_accident_date"
    assert by_ref["legacy"]["relation"]=="unverified"
    assert by_ref["other"]["relation"]=="different_accident_date"
    con.close()


def test_recurring_half_day_uses_shared_calendar():
    from app.leave_computation import compute_period
    start,end=date(2026,11,3),date(2026,11,5)
    for session in ("am","pm"):
        payload=lm.LeaveInput(leave_type="Rehabilitation Privilege",start_date=start,end_date=end,
            session=session,rehabilitation_accident_date=date(2026,11,1))
        assert payload.end_date==end
        calc=compute_period("Rehabilitation Privilege",start,end,session,
                            overrides={d:"" for d in ("2026-11-03","2026-11-04","2026-11-05")})
        assert calc["working_days"]==1.5
        assert len(calc["chargeable_dates"])==3
    with pytest.raises(ValidationError):
        lm.LeaveInput(leave_type="Vacation Leave",start_date=start,end_date=end,session="am",
                      detail_option="Within the Philippines",details="Test")


def test_half_day_rehabilitation_remark_and_remaining_work():
    from app.dtr_sources import apply_maternity_filing
    import copy
    plan={"required_minutes":480,"required":[(480,720),(780,1020)],"scheduled":[(480,720),(780,1020)]}
    day={"date":"2025-11-03","calendar":{},"has_attendance_entries":True,
         "display_slots":{"pm_in":{"happened_at":"2025-11-03 13:00:00"},"pm_out":{"happened_at":"2025-11-03 17:00:00"}},
         "monitoring":{"total_seconds":14400,"undertime_seconds":14400},"review":{}}
    records=[{"label":"Rehabilitation Privilege","session":"am","status":"confirmed"}]
    late=copy.deepcopy(day);late["display_slots"]["pm_in"]["happened_at"]="2025-11-03 13:30:00"
    missing=copy.deepcopy(day);del missing["display_slots"]["pm_out"]
    conflict=copy.deepcopy(day);conflict["display_slots"].update(am_in={"happened_at":"2025-11-03 08:00:00"},am_out={"happened_at":"2025-11-03 12:00:00"})
    apply_maternity_filing(day,plan,records)
    assert day["rehabilitation_leave_partial"]
    assert day["display_remark"]=="Confirmed Rehabilitation Privilege (AM)"
    assert day["monitoring"]["total_seconds"]==14400
    assert day["monitoring"]["undertime_seconds"]==0
    assert day["rehabilitation_authorized_minutes"]==240
    assert "leave_status" not in day
    apply_maternity_filing(late,plan,records)
    assert late["monitoring"]["undertime_seconds"]==1800
    apply_maternity_filing(missing,plan,records)
    assert missing["monitoring"]["undertime_seconds"] is None
    assert missing["missing_entries"]==["PM Out"]
    apply_maternity_filing(conflict,plan,records)
    assert conflict["monitoring"]["undertime_seconds"] is None
    assert conflict["remark_issues"]
    pm=copy.deepcopy(day);pm["display_slots"]={"am_in":{"happened_at":"2025-11-03 08:00:00"},"am_out":{"happened_at":"2025-11-03 11:45:00"}}
    apply_maternity_filing(pm,plan,[{"label":"Rehabilitation Privilege","session":"pm","status":"confirmed"}])
    assert pm["monitoring"]["undertime_seconds"]==900

def test_rehabilitation_report_uses_verified_actual_dates_not_full_period():
    from app.leave_adjustment_report import affected_dates
    row={"leave_type":"Rehabilitation Privilege","start_date":"2026-12-01","end_date":"2026-12-10","session":"full"}
    calc={"mode":"review","rehabilitation_verified":True,"chargeable_dates":["2026-12-01","2026-12-10"],"verified_utilization_dates":["2026-12-01"]}
    assert affected_dates(row,calc,"utilization_confirmed")==["2026-12-10"]
    assert affected_dates(row,dict(calc,rehabilitation_verified=False),"deferred") is None
    assert affected_dates(row,calc,"deferred")==["2026-12-01","2026-12-10"]


def test_form6_rehabilitation_nine_dates_across_years():
    from app.leave_print import intermittent_date_text
    dates=["2026-12-16","2026-12-17","2026-12-22","2026-12-28","2026-12-29",
           "2027-01-13","2027-01-21","2027-01-26","2027-01-28"]
    expected="Dec 16-17, 22, 28-29, 2026 / Jan 13, 21, 26, 28, 2027"
    assert intermittent_date_text(dates,"Rehabilitation Privilege")==expected
    assert intermittent_date_text(dates,"10-Day VAWC Leave")==expected
    with pytest.raises(HTTPException):
        intermittent_date_text(dates,"Paternity Leave")
    with pytest.raises(HTTPException):
        intermittent_date_text(dates+[dates[0]],"Rehabilitation Privilege")
    with pytest.raises(HTTPException):
        intermittent_date_text(["invalid"],"Rehabilitation Privilege")


def test_form6_fifteen_dates_use_original_cell_without_extra_pages(tmp_path,monkeypatch):
    import json
    import re
    from datetime import timedelta
    from pathlib import Path
    from io import BytesIO
    import reportlab
    import pdfplumber
    from reportlab.pdfgen import canvas
    from pypdf import PdfReader
    from app import leave_print as lp

    # Synthetic native geometry: short underline inside a wider cell, with
    # an adjacent printed field. No office template is reconstructed.
    for filename in ("blank.pdf","checked.pdf"):
        c=canvas.Canvas(str(tmp_path/filename),pagesize=(612,936))
        c.drawString(40,900,"Original front")
        c.line(40,724,135,724)
        c.line(320,710,320,755)
        c.drawString(325,727,"Adjacent field")
        c.showPage()
        c.drawString(40,900,"Original back")
        c.showPage()
        c.save()
    slots={"filed":[300,50,500,65],"department":[40,50,200,65],
           "name":[40,90,300,107],"position":[320,90,500,107],
           "dates":[40,200,135,212]}
    layout={"scale":.81,"slots":slots,"checks":{"10":[40,130,48,138],"22":[40,270,48,278]}}
    (tmp_path/"layout.json").write_text(json.dumps(layout),encoding="utf-8")
    monkeypatch.setenv("LEAVE_ARIAL_BOLD_FONT",str(Path(reportlab.__file__).parent/"fonts"/"VeraBd.ttf"))
    monkeypatch.setattr(lp,"_installed_position_slot",lambda *a:slots["position"])
    monkeypatch.setattr(lp,"working_days_slot",lambda *a:[40,180,90,194])
    dates=["2026-12-15","2026-12-16","2026-12-17","2026-12-22","2026-12-23","2026-12-29",
           "2027-01-04","2027-01-05","2027-01-13","2027-01-15","2027-01-20","2027-01-21",
           "2027-01-26","2027-01-28","2027-01-29"]
    row={"reference":"LV-FICTIONAL","filed_at":"2026-12-14T00:00:00Z",
         "department":"AFS","employee_name":"Fictional Tester","position":"Officer",
         "start_date":dates[0],"end_date":dates[-1],"session":"full",
         "leave_type":"Rehabilitation Privilege","commutation":"not_requested",
         "calculation":{"working_days":15,"rehabilitation_selected_dates":dates}}
    with pdfplumber.open(tmp_path/"blank.pdf") as original:
        bounds=lp.date_cell_bounds(original.pages[0],slots["dates"])
        assert bounds==[40,200,317,212]
    pdf,warnings=lp.build_leave_pdf(row,tmp_path)
    pages=PdfReader(BytesIO(pdf)).pages
    assert len(pages)==2
    assert "Original front" in pages[0].extract_text()
    assert "Original back" in pages[1].extract_text()
    text=pages[0].extract_text()
    normalize=lambda value:re.sub(r"\s+","",value).replace("'","").replace("2026","26").replace("2027","27")
    expected=lp.intermittent_date_text(dates,"Rehabilitation Privilege")
    assert normalize(expected).replace(",26","26").replace(",27","27") in normalize(text).replace(",26","26").replace(",27","27")
    assert "Adjacent field" in text
    assert not any("supplemental" in w.lower() for w in warnings)
    with pdfplumber.open(BytesIO(pdf)) as rendered:
        chars=[c for c in rendered.pages[0].chars if c["x0"]<320 and c["top"]>=198 and c["bottom"]<=214 and c["text"].strip()]
        assert chars
        assert 40 <= min(c["x0"] for c in chars) <= 42.5
        assert max(c["x1"] for c in chars)>135
        assert max(c["x1"] for c in chars)<317
    # One date still sits centered on the original underline, not at its left.
    short=dict(row,end_date=dates[0],calculation={"working_days":1,"rehabilitation_selected_dates":[dates[0]]})
    short_pdf,_=lp.build_leave_pdf(short,tmp_path)
    with pdfplumber.open(BytesIO(short_pdf)) as rendered:
        chars=[c for c in rendered.pages[0].chars if c["x0"]<320 and c["top"]>=198 and c["bottom"]<=214 and c["text"].strip()]
        assert chars
        midpoint=(min(c["x0"] for c in chars)+max(c["x1"] for c in chars))/2
        assert abs(midpoint-(40+135)/2)<2
    # A genuinely impossible list must not truncate or invent extra pages.
    many=[(date(2026,1,1)+timedelta(days=2*i)).isoformat() for i in range(170)]
    huge=dict(row,start_date=many[0],end_date=many[-1],calculation={"working_days":170,"rehabilitation_selected_dates":many})
    with pytest.raises(HTTPException,match="safe printable space"):
        lp.build_leave_pdf(huge,tmp_path)
