"""Synthetic tests for delivery-based paternity entitlement."""
from datetime import date
import json
import sqlite3
import pytest
from fastapi import HTTPException
from app.paternity_policy import validate_request, verify_approval, PaternityDecision, complete, case_context

@pytest.fixture
def con():
    db=sqlite3.connect(":memory:")
    db.row_factory=sqlite3.Row
    db.executescript("""
    CREATE TABLE leave_applications(reference TEXT,employee_code TEXT,leave_type TEXT,status TEXT);
    CREATE TABLE leave_computations(reference TEXT,calculation_json TEXT);
    CREATE TABLE leave_application_events(reference TEXT,action TEXT);
    """)
    yield db
    db.close()

def calc(*dates):
    return {"chargeable_dates":list(dates),"paternity_declared":{"delivery":2,"delivery_date":"2026-12-20"}}

def store(db,ref,status,value):
    db.execute("INSERT INTO leave_applications VALUES(?,?,?,?)",(ref,"E","Paternity Leave",status))
    db.execute("INSERT INTO leave_computations VALUES(?,?)",(ref,json.dumps(value)))

def test_intermitttent_and_cross_year_cap(con):
    first=calc("2026-12-21","2026-12-22","2026-12-23")
    store(con,"A","pending",first)
    assert validate_request(con,"E",2,date(2026,12,20),calc("2027-01-04","2027-01-05","2027-01-06","2027-01-07"))["remaining"]==4
    with pytest.raises(HTTPException):
        validate_request(con,"E",2,date(2026,12,20),calc("2027-01-04","2027-01-05","2027-01-06","2027-01-07","2027-01-08"))
    with pytest.raises(HTTPException):
        validate_request(con,"E",3,date(2026,12,20),calc("2027-01-04"))

def test_verified_window_and_outside_usage(con):
    value=calc("2026-12-21","2026-12-22")
    row={"employee_code":"E","reference":"A"}
    info=verify_approval(con,row,value,value,PaternityDecision(window_start=date(2026,12,19),window_end=date(2027,2,1),prior_days=2))
    value["paternity_verified"]=info
    store(con,"A","approval_recorded",value)
    assert case_context(con,"E",2)["remaining"]==3
    with pytest.raises(HTTPException):
        validate_request(con,"E",2,date(2026,12,20),calc("2027-02-02"))

def test_pending_cancel_and_partial_completion(con):
    value=calc("2026-12-21","2026-12-22","2026-12-23")
    value["paternity_verified"]={"delivery":2,"window_start":"2026-12-19","window_end":"2027-02-01","prior_days":0,"dates":value["chargeable_dates"]}
    store(con,"A","approval_recorded",value)
    con.execute("INSERT INTO leave_application_events VALUES('A','cancellation_requested')")
    assert case_context(con,"E",2)["remaining"]==4
    value["verified_utilization_dates"]=complete(value,value,[date(2026,12,21)])
    con.execute("UPDATE leave_computations SET calculation_json=? WHERE reference='A'",(json.dumps(value),))
    con.execute("INSERT INTO leave_application_events VALUES('A','utilization_confirmed')")
    assert case_context(con,"E",2)["used"]==1
    assert case_context(con,"E",2)["remaining"]==6
    con.execute("UPDATE leave_applications SET status='deferred' WHERE reference='A'")
    assert case_context(con,"E",2)["remaining"]==7


def test_group_intermitttent_dates():
    from app.paternity_policy import group_dates
    assert group_dates([date(2027,1,11),date(2027,1,12),date(2027,1,15)])==[(date(2027,1,11),date(2027,1,12)),(date(2027,1,15),date(2027,1,15))]
    with pytest.raises(HTTPException):
        group_dates([date(2027,1,11)]*2)

def test_fifth_and_inconsistent_delivery(con):
    value=calc("2026-12-21")
    store(con,"A","pending",value)
    with pytest.raises(HTTPException):
        validate_request(con,"E",5,date(2027,1,1),calc("2027-01-04"))
    assert validate_request(con,"E",2,date(2027,1,1),calc("2027-01-04"))["delivery_date_review"] is True
    with pytest.raises(HTTPException):
        validate_request(con,"E",1,date(2027,1,1),calc("2027-01-04"))


def test_declared_maternity_end_bounds_paternity(con):
    delivery=date(2026,12,20)
    cutoff=date(2027,2,1)
    assert validate_request(con,"E",2,delivery,calc("2027-02-01"),maternity_end=cutoff)["remaining"]==7
    with pytest.raises(HTTPException,match="beyond"):
        validate_request(con,"E",2,delivery,calc("2027-02-02"),maternity_end=cutoff)
    with pytest.raises(HTTPException,match="precede"):
        validate_request(con,"E",2,delivery,calc("2026-12-21"),maternity_end=date(2026,12,19))


def test_paternity_without_spouse_maternity_leave(con):
    from app.leave_management import LeaveInput
    payload=LeaveInput(leave_type="Paternity Leave",start_date=date(2027,1,4),
        end_date=date(2027,1,4),paternity_delivery=2,paternity_date=date(2026,12,20))
    assert payload.paternity_maternity_end is None
    value=calc("2027-01-04")
    assert validate_request(con,"E",2,payload.paternity_date,value)["remaining"]==7
    info=verify_approval(con,{"employee_code":"E","reference":"A"},value,value,
        PaternityDecision(window_start=date(2026,12,22),window_end=date(2027,1,31),prior_days=0))
    assert info["dates"]==["2027-01-04"]

def test_corrected_delivery_date_keeps_same_balance(con):
    store(con,"A","pending",calc("2026-12-21","2026-12-22","2026-12-23"))
    context=validate_request(con,"E",2,date(2026,12,22),calc("2027-01-04"))
    assert context["delivery_date_review"] and context["remaining"]==4
    with pytest.raises(HTTPException):
        validate_request(con,"E",2,date(2026,12,22),calc("2027-01-04","2027-01-05","2027-01-06","2027-01-07","2027-01-08"))


def test_nonworking_message_uses_friendly_dates():
    from app.leave_management import paternity_nonworking_message
    message=paternity_nonworking_message(["2027-01-01","2026-12-31"])
    assert "Dec 31, 2026" in message and "Jan 1, 2027" in message
    assert "seven working days" in message


def test_paternity_calendar_is_read_only_and_employee_scoped(monkeypatch):
    from app import leave_management as lm
    db=sqlite3.connect(":memory:")
    monkeypatch.setattr(lm,"connect",lambda:db)
    monkeypatch.setattr(lm,"check_filing_eligibility",lambda con,code,kind:None)
    calls=[]
    def compute(con,kind,start,end,session,code):
        calls.append((kind,start,end,session,code))
        return {"chargeable_dates":["2026-12-29"],"working_days_provisional":False}
    monkeypatch.setattr(lm,"compute_from_calendar",compute)
    result=lm.paternity_working_month("E",date(2026,12,1))
    assert calls==[("Paternity Leave",date(2026,12,1),date(2026,12,31),"full","E")]
    assert result=={"working_dates":["2026-12-29"],"provisional":False}


def test_retrospective_uses_workdays():
    from app.paternity_policy import retrospective_dates
    assert retrospective_dates(calc("2026-12-21","2026-12-23"),date(2026,12,22))
    assert not retrospective_dates(calc("2026-12-22","2026-12-23"),date(2026,12,22))
