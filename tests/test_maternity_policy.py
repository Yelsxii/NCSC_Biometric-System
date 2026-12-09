"""Synthetic policy tests; no actual employee or medical records."""
from datetime import date,timedelta
import json
import sqlite3
import pytest
from fastapi import HTTPException
from app.maternity_policy import MaternityDecision,validate_decision,require_no_dependent_case
from app.leave_management import LeaveInput
from app.dtr_sources import maternity_filing_days,apply_maternity_filing

@pytest.fixture
def con():
    db=sqlite3.connect(":memory:")
    db.row_factory=sqlite3.Row
    db.executescript("""
    CREATE TABLE leave_applications(reference TEXT PRIMARY KEY,employee_code TEXT,leave_type TEXT,details TEXT,
        start_date TEXT,end_date TEXT,session TEXT,commutation TEXT,status TEXT);
    CREATE TABLE leave_computations(reference TEXT PRIMARY KEY,calculation_json TEXT);
    CREATE TABLE leave_application_events(id INTEGER PRIMARY KEY,reference TEXT,action TEXT);
    """)
    yield db
    db.close()

def filing(ref="M",code="1",start=date(2026,1,1),days=105,kind="Maternity Leave"):
    return {"reference":ref,"employee_code":code,"leave_type":kind,"details":"","start_date":start.isoformat(),
        "end_date":(start+timedelta(days=days-1)).isoformat(),"session":"full","commutation":"not_requested",
        "status":"approval_recorded"}

def decision(kind="live",**kw):
    return MaternityDecision(**({"kind":kind,"verified":True}|kw))

def store(con,row,info,**calc):
    con.execute("INSERT INTO leave_applications VALUES(:reference,:employee_code,:leave_type,:details,:start_date,:end_date,:session,:commutation,:status)",row)
    con.execute("INSERT INTO leave_computations VALUES(?,?)",(row["reference"],json.dumps({"maternity_verified":info}|calc)))

@pytest.mark.parametrize("kind,days,allocated",[("live",105,0),("live",98,7),("solo",120,0),("solo",113,7),("loss",60,0)])
def test_basic_entitlement(con,kind,days,allocated):
    info=validate_decision(con,filing(days=days),{},decision(kind,allocated_days=allocated))
    assert info["calendar_days"]==days
    assert info["pay"]=="full"
    assert info["case_key"]=="MLM"
    assert not info["authority"]

@pytest.mark.parametrize("kind,days,allocated",[("live",3,0),("live",104,0),("solo",121,0),("loss",59,1),("loss",60,1)])
def test_wrong_entitlement_blocked(con,kind,days,allocated):
    with pytest.raises(HTTPException):
        validate_decision(con,filing(days=days),{},decision(kind,allocated_days=allocated))

def test_required_verification_and_noncommutation(con):
    with pytest.raises(HTTPException):
        validate_decision(con,filing(),{},None)
    with pytest.raises(HTTPException):
        validate_decision(con,filing()|{"commutation":"requested"},{},decision())
    with pytest.raises(ValueError):
        LeaveInput(leave_type="Maternity Leave",start_date="2026-01-01",end_date="2026-04-15",commutation="requested")

def test_extension_notice_duration_and_duplicate(con):
    base=filing()
    store(con,base,validate_decision(con,base,{},decision()))
    start=date.fromisoformat(base["end_date"])+timedelta(days=1)
    ext=filing("E",start=start,days=20)
    d=decision("extension",linked_filing=base["reference"],pay="credits",extension_notice=start-timedelta(days=60))
    info=validate_decision(con,ext,{},d)
    assert info["calendar_days"]==20
    with pytest.raises(HTTPException):
        validate_decision(con,ext,{},decision("extension",linked_filing=base["reference"],pay="credits"))
    with pytest.raises(HTTPException):
        validate_decision(con,filing("E2",start=start,days=31),{},d)
    store(con,ext,info)
    with pytest.raises(HTTPException):
        validate_decision(con,filing("E2",start=start,days=20),{},d)
    with pytest.raises(HTTPException):
        require_no_dependent_case(con,base,{"maternity_verified":{"kind":"live","case_key":"MLM"}})

def test_allocation_aggregate_and_identity(con):
    base=filing(days=98)
    store(con,base,validate_decision(con,base,{},decision(allocated_days=7)))
    d=decision("allocation",linked_filing=base["reference"],allocation_limit=7,window_start=base["start_date"],window_end=base["end_date"])
    first=filing("A1","2",date(2026,1,10),4,"Allocated Maternity Leave")
    store(con,first,validate_decision(con,first,{},d))
    second=filing("A2","2",date(2026,1,20),3,"Allocated Maternity Leave")
    assert validate_decision(con,second,{},d)["claim_days"]==3
    with pytest.raises(HTTPException):
        validate_decision(con,filing("A3","2",date(2026,1,20),4,"Allocated Maternity Leave"),{},d)
    with pytest.raises(HTTPException):
        validate_decision(con,filing("A4","3",date(2026,1,20),3,"Allocated Maternity Leave"),{},d)

def test_maternity_dtr_approved_without_overwriting_evidence(con):
    row=filing()
    info=validate_decision(con,row,{},decision())
    store(con,row,info)
    records=maternity_filing_days(con,"1","2026-01-02","2026-01-04","2026-01-02")
    assert records["2026-01-02"][0]["status"]=="approved"
    assert records["2026-01-03"][0]["status"]=="scheduled"
    day={"monitoring":{"undertime_seconds":28800},"calendar":{}}
    apply_maternity_filing(day,{"required_minutes":480},records["2026-01-02"])
    assert day["monitoring"]["undertime_seconds"] is None
    assert day["display_remark"]=="Approved Maternity Leave"
    conflict={"monitoring":{"undertime_seconds":1800},"has_attendance_entries":True,"calendar":{}}
    apply_maternity_filing(conflict,{"required_minutes":480},records["2026-01-02"])
    assert conflict["monitoring"]["undertime_seconds"]==1800
    assert "conflict" in conflict["display_remark"]
    con.execute("INSERT INTO leave_application_events(reference,action) VALUES('M','cancellation_requested')")
    assert not maternity_filing_days(con,"1","2026-01-02","2026-01-04","2026-01-02")


def test_form6a_required_only_for_allocation(con):
    from app.leave_management import sick_requirements_for_row
    row=filing()
    info=validate_decision(con,row,{},decision())
    store(con,row,info)
    assert not any("6a" in item for item in sick_requirements_for_row(row,con))
    row2=filing("ALLOC-M",days=98)
    info2=validate_decision(con,row2,{},decision(allocated_days=7))
    store(con,row2,info2)
    assert any("6a" in item for item in sick_requirements_for_row(row2,con))
