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
