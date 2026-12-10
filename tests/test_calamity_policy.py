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
    with pytest.raises(HTTPException,match="Insufficient"):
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
