"""Wellness Leave reservations are not deductions or automatic grants."""
import json
import sqlite3
from datetime import date
from unittest.mock import patch

import pytest
from fastapi import HTTPException

from app.leave_credits import (
    latest, post_verified_utilization, validate_wellness, wellness_context,
    wellness_consecutive_limit,
)


@pytest.fixture
def con():
    db=sqlite3.connect(":memory:")
    db.row_factory=sqlite3.Row
    db.executescript("""
        CREATE TABLE leave_credit_entries(id INTEGER PRIMARY KEY,employee_code TEXT,bucket TEXT,
            credit_year INT,balance_units INT,as_of TEXT,reference TEXT,recorded_by INT,
            recorded_at TEXT DEFAULT CURRENT_TIMESTAMP);
        CREATE TABLE leave_credit_reversals(entry_id INT);
        CREATE TABLE leave_applications(reference TEXT,employee_code TEXT,leave_type TEXT,
            start_date TEXT,end_date TEXT,status TEXT,session TEXT,details TEXT,updated_at TEXT);
        CREATE TABLE leave_application_events(reference TEXT,action TEXT);
        CREATE TABLE leave_computations(reference TEXT PRIMARY KEY,calculation_json TEXT);
    """)
    yield db
    db.close()


def certify(db,units=5000):
    db.execute("""INSERT INTO leave_credit_entries(employee_code,bucket,credit_year,balance_units,
        as_of,reference,recorded_by) VALUES('E','wellness',2026,?,'2026-07-31','Authorized balance',1)""",(units,))


def calculation(*days):
    return {"version":"test","mode":"working","working_days":len(days),
            "working_days_provisional":False,"chargeable_dates":list(days)}


def filing(db,reference,days,status="pending",kind="Wellness Leave",details=""):
    db.execute("INSERT INTO leave_applications VALUES(?,?,?,?,?,?,?,?,?)",
        (reference,"E",kind,days[0],days[-1],status,"full",details,"2026-12-01 00:00:00"))
    db.execute("INSERT INTO leave_computations VALUES(?,?)",
        (reference,json.dumps(calculation(*days))))


def test_authorized_balance_not_automatically_granted(con):
    with pytest.raises(HTTPException,match="verify the authorized"):
        validate_wellness(con,"E",date(2026,12,7),date(2026,12,7),calculation("2026-12-07"))
    certify(con,2500)
    ctx=wellness_context(con,"E",2026)
    assert ctx["balance"]==2.5 and ctx["used"]==0 and ctx["remaining"]==2.5


def test_reserved_pending_approved_and_deferred(con):
    certify(con)
    filing(con,"W1",["2026-12-07","2026-12-08","2026-12-09"])
    assert wellness_context(con,"E",2026)["remaining"]==2
    con.execute("UPDATE leave_applications SET status='approval_recorded' WHERE reference='W1'")
    assert wellness_context(con,"E",2026)["reserved"]==3
    assert latest(con,"E","wellness",2026)["balance"]==5
    with pytest.raises(HTTPException,match="Only 2 working days"):
        validate_wellness(con,"E",date(2026,12,14),date(2026,12,16),
            calculation("2026-12-14","2026-12-15","2026-12-16"))
    con.execute("UPDATE leave_applications SET status='deferred' WHERE reference='W1'")
    assert wellness_context(con,"E",2026)["remaining"]==5
    assert latest(con,"E","wellness",2026)["balance"]==5


def test_adjacent_filing_limit_and_exclusion(con):
    certify(con)
    filing(con,"W1",["2026-12-07","2026-12-08","2026-12-09"])
    with pytest.raises(HTTPException,match="three consecutive"):
        validate_wellness(con,"E",date(2026,12,10),date(2026,12,10),calculation("2026-12-10"))
    assert validate_wellness(con,"E",date(2026,12,11),date(2026,12,11),calculation("2026-12-11"))["projected"]==1
    assert validate_wellness(con,"E",date(2026,12,7),date(2026,12,9),calculation("2026-12-07","2026-12-08","2026-12-09"),"W1")["projected"]==2
    assert not wellness_consecutive_limit(["2026-12-29","2026-12-30","2026-12-31"],["2027-01-01"])


def test_partial_posting_uses_verified_days_not_original_period(con):
    certify(con)
    dates=["2026-12-07","2026-12-08","2026-12-09"]
    filing(con,"W1",dates,"approval_recorded")
    row=con.execute("SELECT * FROM leave_applications WHERE reference='W1'").fetchone()
    calc=dict(calculation(*dates),verified_utilization_dates=dates[:2],verified_utilization_days=2)
    with patch("app.leave_credits.today",return_value=date(2026,12,10)):
        post_verified_utilization(con,row,"Wellness Leave",calc,1)
    con.execute("UPDATE leave_computations SET calculation_json=? WHERE reference='W1'",(json.dumps(calc),))
    con.execute("INSERT INTO leave_application_events VALUES('W1','utilization_confirmed')")
    ctx=wellness_context(con,"E",2026)
    assert ctx["balance"]==3 and ctx["reserved"]==0 and ctx["used"]==2 and ctx["remaining"]==3


def test_legacy_wellness_reservation_and_cutoff(con):
    certify(con)
    filing(con,"W1",["2026-12-07"],kind="Others",details="Wellness Leave")
    assert wellness_context(con,"E",2026)["reserved"]==1
    con.execute("UPDATE leave_credit_entries SET as_of='2026-12-07'")
    assert wellness_context(con,"E",2026)["cutoff_overlap"]
    with pytest.raises(HTTPException,match="reconciliation"):
        validate_wellness(con,"E",date(2026,12,10),date(2026,12,10),calculation("2026-12-10"))

@pytest.mark.parametrize("session",["am","pm"])
def test_new_wellness_filing_requires_full_day(session):
    from app.leave_management import LeaveInput
    from app.leave_computation import validate_new_request
    from pydantic import ValidationError
    day=date(2026,12,1)
    with pytest.raises(ValidationError,match="full working days in this pilot"):
        LeaveInput(leave_type="Wellness Leave",start_date=day,end_date=day,session=session)
    calc=dict(calculation(day.isoformat()),working_days=.5,working_days_estimate=.5)
    with pytest.raises(ValueError,match="full working days in this pilot"):
        validate_new_request("Wellness Leave",day,day,session,calc)


def test_wellness_lifecycle_and_dtr_integration(admin,monkeypatch):
    """Real API, real isolated ledger and DTR coverage, fictional employee only."""
    from contextlib import closing
    from app.db import connect
    from app.security import hash_password
    from app.dtr_sources import maternity_filing_days,apply_maternity_filing

    client,hr=admin
    code="wellness-lifecycle-test"
    with closing(connect()) as db,db:
        actor=db.execute("SELECT id FROM users WHERE username='workspace-test'").fetchone()[0]
        db.execute("INSERT INTO employees(employee_code,display_name,department) VALUES(?,?,?)",
                   (code,"Fictional Wellness Tester","Test Division"))
        db.execute("""INSERT INTO employee_profiles(employee_code,first_name,last_name,employment_type,position,registered_by)
            VALUES(?,?,?,?,?,?)""",(code,"Fictional","Tester","Permanent","Officer",actor))
        db.execute("INSERT INTO employee_portal_accounts(employee_code,username,password_hash) VALUES(?,?,?)",
                   (code,code,hash_password("local-wellness-test-password")))
        db.execute("""INSERT INTO leave_credit_entries(employee_code,bucket,credit_year,balance_units,as_of,reference,recorded_by)
            VALUES(?, 'wellness',2026,5000,'2026-07-31','Fictional baseline',?)""",(code,actor))
        before=list(map(tuple,db.execute("SELECT * FROM punches")))
    monkeypatch.setattr("app.leave_credits.today",lambda:date(2026,12,10))
    login=client.post("/api/employee-portal/login",json={"username":code,"password":"local-wellness-test-password"})
    assert login.status_code==200,login.text
    employee={"X-CSRF-Token":login.json()["csrf"]}
    base="/api/employee-portal/leave/applications"
    def file():
        response=client.post(base,json={"leave_type":"Wellness Leave","start_date":"2026-12-01",
            "end_date":"2026-12-03","session":"full","commutation":"not_requested"},headers=employee)
        assert response.status_code==201,response.text
        return response.json()["reference"]
    def review(ref,action,**extra):
        response=client.post("/api/leave/applications/"+ref+"/review",headers=hr,
            json=dict(action=action,**extra))
        assert response.status_code==200,response.text
        return response.json()
    def state():
        with closing(connect()) as db:
            ctx=wellness_context(db,code,2026)
            return ctx["balance"],ctx["reserved"],ctx["used"]
    def coverage(today="2026-12-10"):
        with closing(connect()) as db:
            return maternity_filing_days(db,code,"2026-12-01","2026-12-07",today)
    ref=file()
    assert state()==(5,3,0)
    assert coverage()=={}
    review(ref,"record_approved",signed_decision_verified=True)
    assert state()==(5,3,0)
    assert set(coverage("2026-12-01"))=={"2026-12-01","2026-12-02","2026-12-03"}
    assert coverage()=={}
    review(ref,"confirm_utilization",utilization_verified=True,actual_dates=["2026-12-01","2026-12-03"])
    assert state()==(3,0,2)
    records=coverage()
    assert set(records)=={"2026-12-01","2026-12-03"}
    assert all(r[0]["status"]=="confirmed" and r[0]["label"]=="Wellness Leave" for r in records.values())
    day={"monitoring":{}}
    apply_maternity_filing(day,{"required_minutes":480},records["2026-12-01"])
    assert day["leave_status"]=="WELLNESS LEAVE"
    assert day["monitoring"]["undertime_seconds"] is None
    attended={"has_attendance_entries":True,"monitoring":{"total_seconds":28800}}
    apply_maternity_filing(attended,{"required_minutes":480},records["2026-12-01"])
    assert attended["monitoring"]["total_seconds"]==28800
    assert "leave_status" not in attended
    duplicate=client.post("/api/leave/applications/"+ref+"/review",headers=hr,
        json={"action":"confirm_utilization","utilization_verified":True})
    assert duplicate.status_code==409
    assert state()==(3,0,2)
    review(ref,"void_completed_leave",utilization_verified=True,signed_decision_verified=True,note="Fictional correction")
    assert state()==(5,0,0)
    assert coverage()=={}
    deferred=file()
    review(deferred,"record_approved",signed_decision_verified=True)
    review(deferred,"defer_leave",utilization_verified=True)
    assert state()==(5,0,0)
    assert coverage()=={}
    with closing(connect()) as db:
        assert list(map(tuple,db.execute("SELECT * FROM punches")))==before
        assert db.execute("SELECT COUNT(*) FROM leave_credit_reversals").fetchone()[0]==1
