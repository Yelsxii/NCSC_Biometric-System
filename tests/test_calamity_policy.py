"""Special Emergency Leave standard annual entitlement and utilization."""
from datetime import date
import pytest
from fastapi import HTTPException
from app.leave_credits import emergency_context, validate_emergency
from app.leave_management import LeaveInput
from pydantic import ValidationError
from test_wellness_policy import con, calculation, filing

TYPE="Special Emergency (Calamity) Leave"

def certify(db):
    db.execute("""INSERT INTO leave_credit_entries(employee_code,bucket,credit_year,balance_units,
        as_of,reference,recorded_by) VALUES('E','emergency',2026,5000,'2026-07-31','Authorized balance',1)""")

def quote(db,days,occurrence="2026-11-30"):
    return validate_emergency(db,"E",date.fromisoformat(days[0]),date.fromisoformat(days[-1]),
        dict(calculation(*days),calamity_date=occurrence))

def test_five_consecutive_working_days_are_allowed(con,monkeypatch):
    monkeypatch.setattr("app.leave_credits.today",lambda:date(2026,12,10))
    certify(con)
    assert quote(con,["2026-11-30","2026-12-01","2026-12-02","2026-12-03","2026-12-04"])["projected"]==0

def test_annual_reservations_and_cancellation(con,monkeypatch):
    import json
    monkeypatch.setattr("app.leave_credits.today",lambda:date(2026,12,10))
    certify(con)
    days=["2026-12-01","2026-12-02","2026-12-03"]
    filing(con,"SEL",days,kind=TYPE)
    con.execute("UPDATE leave_computations SET calculation_json=? WHERE reference='SEL'",
        (json.dumps(dict(calculation(*days),calamity_date="2026-11-30")),))
    assert emergency_context(con,"E",2026)["remaining"]==2
    with pytest.raises(HTTPException,match="Only 2 working days"):
        quote(con,["2026-12-07","2026-12-09","2026-12-10"])
    con.execute("UPDATE leave_applications SET status='cancelled'")
    assert emergency_context(con,"E",2026)["remaining"]==5
    with pytest.raises(HTTPException,match="thirty"):
        quote(con,["2026-12-10"],"2026-10-01")

def test_full_days_noncommutable_required_purpose():
    common=dict(leave_type=TYPE,start_date="2026-12-01",end_date="2026-12-01",calamity_date="2026-11-30",details="Fictional storm clean-up")
    assert LeaveInput(**common).session=="full"
    with pytest.raises(ValidationError):
        LeaveInput(**common,session="am")
    with pytest.raises(ValidationError):
        LeaveInput(**common,commutation="requested")
    with pytest.raises(ValidationError):
        LeaveInput(**(common|{"details":""}))

def test_calamity_lifecycle_and_dtr_integration(admin,monkeypatch):
    """Real API, real isolated ledger and DTR coverage, fictional employee only."""
    from contextlib import closing
    from app.db import connect
    from app.security import hash_password
    from app.dtr_sources import maternity_filing_days,apply_maternity_filing

    client,hr=admin
    code="calamity-lifecycle-test"
    with closing(connect()) as db,db:
        actor=db.execute("SELECT id FROM users WHERE username='workspace-test'").fetchone()[0]
        db.execute("INSERT INTO employees(employee_code,display_name,department) VALUES(?,?,?)",
                   (code,"Fictional Calamity Tester","Test Division"))
        db.execute("""INSERT INTO employee_profiles(employee_code,first_name,last_name,employment_type,position,registered_by)
            VALUES(?,?,?,?,?,?)""",(code,"Fictional","Tester","Permanent","Officer",actor))
        db.execute("INSERT INTO employee_portal_accounts(employee_code,username,password_hash) VALUES(?,?,?)",
                   (code,code,hash_password("local-wellness-test-password")))
        db.execute("""INSERT INTO leave_credit_entries(employee_code,bucket,credit_year,balance_units,as_of,reference,recorded_by)
            VALUES(?, 'emergency',2026,5000,'2026-07-31','Fictional baseline',?)""",(code,actor))
        before=list(map(tuple,db.execute("SELECT * FROM punches")))
    monkeypatch.setattr("app.leave_credits.today",lambda:date(2026,12,10))
    login=client.post("/api/employee-portal/login",json={"username":code,"password":"local-wellness-test-password"})
    assert login.status_code==200,login.text
    employee={"X-CSRF-Token":login.json()["csrf"]}
    base="/api/employee-portal/leave/applications"
    def file():
        response=client.post(base,json={"leave_type":TYPE,"start_date":"2026-12-01",
            "end_date":"2026-12-03","session":"full","commutation":"not_requested",
            "calamity_date":"2026-11-30","details":"Fictional typhoon clean-up in Test Town"},headers=employee)
        assert response.status_code==201,response.text
        return response.json()["reference"]
    def review(ref,action,**extra):
        response=client.post("/api/leave/applications/"+ref+"/review",headers=hr,
            json=dict(action=action,**extra))
        assert response.status_code==200,response.text
        return response.json()
    def state():
        with closing(connect()) as db:
            ctx=emergency_context(db,code,2026)
            return ctx["balance"],ctx["reserved"],ctx["used"]
    def coverage(today="2026-12-10"):
        with closing(connect()) as db:
            return maternity_filing_days(db,code,"2026-12-01","2026-12-07",today)
    ref=file()
    assert state()==(5,3,0)
    assert coverage()=={}
    review(ref,"record_approved",signed_decision_verified=True,supporting_documents_verified=True)
    assert state()==(5,3,0)
    assert set(coverage("2026-12-01"))=={"2026-12-01","2026-12-02","2026-12-03"}
    assert coverage()=={}
    review(ref,"confirm_utilization",utilization_verified=True,actual_dates=["2026-12-01","2026-12-03"])
    assert state()==(3,0,2)
    records=coverage()
    assert set(records)=={"2026-12-01","2026-12-03"}
    assert all(r[0]["status"]=="confirmed" and r[0]["label"]==TYPE for r in records.values())
    day={"monitoring":{}}
    apply_maternity_filing(day,{"required_minutes":480},records["2026-12-01"])
    assert day["leave_status"]==TYPE.upper()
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
    review(deferred,"record_approved",signed_decision_verified=True,supporting_documents_verified=True)
    review(deferred,"defer_leave",utilization_verified=True)
    assert state()==(5,0,0)
    assert coverage()=={}
    with closing(connect()) as db:
        assert list(map(tuple,db.execute("SELECT * FROM punches")))==before
        assert db.execute("SELECT COUNT(*) FROM leave_credit_reversals").fetchone()[0]==1
