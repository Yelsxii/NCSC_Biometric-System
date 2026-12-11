"""Solo Parent Leave tests using synthetic data only."""
from datetime import date
from contextlib import closing
import json
import sqlite3
import pytest
from fastapi import HTTPException
from app.solo_parent_policy import annual_context, validate_request, verify_approval, complete


@pytest.fixture
def db():
    con=sqlite3.connect(":memory:")
    con.row_factory=sqlite3.Row
    con.executescript("""
    CREATE TABLE leave_applications(reference TEXT,employee_code TEXT,leave_type TEXT,status TEXT,start_date TEXT,end_date TEXT,session TEXT);
    CREATE TABLE leave_computations(reference TEXT,calculation_json TEXT);
    CREATE TABLE leave_application_events(reference TEXT,action TEXT);
    """)
    yield con
    con.close()


def calc(*dates):
    return {"chargeable_dates":list(dates)}


def store(db, ref, status, value, session="full"):
    dates=value["chargeable_dates"]
    db.execute("INSERT INTO leave_applications VALUES(?,?,?,?,?,?,?)",(ref,"E","Solo Parent Leave",status,min(dates),max(dates),session))
    db.execute("INSERT INTO leave_computations VALUES(?,?)",(ref,json.dumps(value)))


def test_annual_cap_and_year_reset(db):
    store(db,"A","pending",calc("2026-12-21","2026-12-22","2026-12-23"))
    ctx=annual_context(db,"E",2026)
    assert ctx["remaining"]==4 and ctx["reserved"]==3 and not ctx["verified"]
    assert annual_context(db,"E",2027)["remaining"]==7
    with pytest.raises(HTTPException,match="Only 4"):
        validate_request(db,"E",date(2026,12,24),date(2026,12,31),"full",calc("2026-12-24","2026-12-25","2026-12-28","2026-12-29","2026-12-31"))
    with pytest.raises(HTTPException,match="calendar year"):
        validate_request(db,"E",date(2026,12,31),date(2027,1,4),"full",calc("2026-12-31","2027-01-04"))


def test_partial_utilization_and_cancel(db):
    value=calc("2026-12-21","2026-12-23")
    row={"employee_code":"E","reference":"A","session":"full","start_date":"2026-12-21","end_date":"2026-12-23"}
    value["solo_parent_verified"]=verify_approval(db,row,value,value)
    store(db,"A","approval_recorded",value)
    assert annual_context(db,"E",2026)["verified"]
    db.execute("INSERT INTO leave_application_events VALUES('A','cancellation_requested')")
    assert annual_context(db,"E",2026)["reserved"]==2
    value["verified_utilization_dates"]=complete(value,value,"full",[date(2026,12,21)])
    db.execute("UPDATE leave_computations SET calculation_json=? WHERE reference='A'",(json.dumps(value),))
    db.execute("INSERT INTO leave_application_events VALUES('A','utilization_confirmed')")
    ctx=annual_context(db,"E",2026)
    assert ctx["used"]==1 and ctx["remaining"]==6 and ctx["reserved"]==0
    db.execute("INSERT INTO leave_application_events VALUES('A','utilization_voided')")
    assert annual_context(db,"E",2026)["remaining"]==7


def test_certified_balance_preserves_prior_usage(db):
    snap={"balance":5,"as_of":"2026-06-30"}
    historical=calc("2026-06-01","2026-06-02")
    store(db,"OLD","approval_recorded",historical)
    db.execute("INSERT INTO leave_application_events VALUES('OLD','utilization_confirmed')")
    value=calc("2026-07-01")
    value["solo_parent_verified"]={"dates":["2026-07-01"]}
    value["verified_utilization_dates"]=["2026-07-01"]
    store(db,"NEW","approval_recorded",value)
    db.execute("INSERT INTO leave_application_events VALUES('NEW','utilization_confirmed')")
    ctx=annual_context(db,"E",2026,snap)
    assert ctx["balance"]==4 and ctx["used"]==3
    with pytest.raises(HTTPException,match="cutoff"):
        validate_request(db,"E",date(2026,6,3),date(2026,6,3),"full",calc("2026-06-03"),snap)


def test_half_day_preserved_and_calendar_changes_blocked(db):
    store(db,"H","pending",calc("2026-12-21"),"am")
    assert annual_context(db,"E",2026)["remaining"]==6.5
    row={"employee_code":"E","reference":"A","session":"full","start_date":"2026-12-22","end_date":"2026-12-23"}
    with pytest.raises(HTTPException,match="calendar changed"):
        verify_approval(db,row,calc("2026-12-22","2026-12-23"),calc("2026-12-22"))


def test_solo_parent_filing_workflow(admin):
    from app.db import connect
    from app.security import hash_password
    from app.dtr_sources import maternity_filing_days
    from app.leave_credits import balances
    client,hr_headers=admin
    code="solo-parent-workflow-test"
    with closing(connect()) as db,db:
        db.execute("INSERT INTO employees(employee_code,display_name,department) VALUES(?,?,?)",(code,"Synthetic Employee","Test Division"))
        db.execute("""INSERT INTO employee_profiles(employee_code,first_name,last_name,employment_type,position,registered_by)
            VALUES(?,?,?,?,?,(SELECT id FROM users ORDER BY id LIMIT 1))""",(code,"Synthetic","Employee","Permanent","Officer"))
        db.execute("INSERT INTO employee_portal_accounts(employee_code,username,password_hash) VALUES(?,?,?)",(code,code,hash_password("local-test-password")))
        punches=list(map(tuple,db.execute("SELECT * FROM punches")))
        credits=db.execute("SELECT COUNT(*) FROM leave_credit_entries WHERE employee_code=?",(code,)).fetchone()[0]
    login=client.post("/api/employee-portal/login",json={"username":code,"password":"local-test-password"})
    assert login.status_code==200,login.text
    headers={"X-CSRF-Token":login.json()["csrf"]}
    employee="/api/employee-portal/leave/applications"
    hr="/api/leave/applications"
    selected=["2025-11-03","2025-11-04","2025-11-06","2025-11-07","2025-11-10"]
    payload={"leave_type":"Solo Parent Leave","start_date":selected[0],"end_date":selected[-1],"solo_parent_dates":selected}
    missing_reason=client.post(employee,json=payload,headers=headers)
    assert missing_reason.status_code==422 and "retrospective filing" in missing_reason.text
    payload["details"]="Emergency parental responsibility; delayed filing."
    response=client.post(employee,json=payload,headers=headers)
    assert response.status_code==201,response.text
    ref=response.json()["reference"]
    assert response.json()["calculation"]["solo_parent_selected_dates"]==selected
    applications=client.get(employee).json()["applications"]
    assert len(applications)==1 and applications[0]["retrospective_solo_parent"]
    with closing(connect()) as db:
        ctx=annual_context(db,code,2025)
        assert ctx["reserved"]==5 and ctx["used"]==0 and ctx["remaining"]==2
    gap=client.post(employee,json={"leave_type":"Solo Parent Leave","start_date":"2025-11-05","end_date":"2025-11-05","details":"Delayed emergency filing."},headers=headers)
    assert gap.status_code==201,gap.text
    gap_ref=gap.json()["reference"]
    over=client.post(employee,json={"leave_type":"Solo Parent Leave","start_date":"2025-11-12","end_date":"2025-11-13","details":"Delayed emergency filing."},headers=headers)
    assert over.status_code==422 and "Only 1" in over.text,over.text
    decision={"action":"record_approved","signed_decision_verified":True,"supporting_documents_verified":True}
    rejected=client.post(hr+"/"+ref+"/review",json={"action":"record_approved","signed_decision_verified":True},headers=hr_headers)
    assert rejected.status_code==422,rejected.text
    for item in (ref,gap_ref):
        r=client.post(hr+"/"+item+"/review",json=decision,headers=hr_headers)
        assert r.status_code==200,r.text
    with closing(connect()) as db:
        days=maternity_filing_days(db,code,selected[0],"2025-11-11","2026-12-10")
        assert set(days)==set(selected)|{"2025-11-05"}
    r=client.post(employee+"/"+gap_ref+"/cancel",json={"expected_status":"approval_recorded"},headers=headers)
    assert r.status_code==200,r.text
    with closing(connect()) as db:
        assert annual_context(db,code,2025)["reserved"]==6
    r=client.post(hr+"/"+gap_ref+"/review",json={"action":"approve_cancellation","utilization_verified":True},headers=hr_headers)
    assert r.status_code==200,r.text
    r=client.post(hr+"/"+ref+"/review",json={"action":"confirm_utilization","utilization_verified":True,"actual_dates":[selected[0],selected[2]]},headers=hr_headers)
    assert r.status_code==200,r.text
    detail=client.get(hr+"/"+ref,headers=hr_headers)
    assert detail.status_code==200,detail.text
    assert detail.json()["solo_parent_context"]["remaining"]==5
    with closing(connect()) as db:
        days=maternity_filing_days(db,code,selected[0],"2025-11-11","2026-12-10")
        assert set(days)=={selected[0],selected[2]}
        assert all(v[0]["label"]=="Solo Parent Leave" for v in days.values())
        ctx=annual_context(db,code,2025)
        assert ctx["used"]==2 and ctx["reserved"]==0 and ctx["remaining"]==5
        row=next(x for x in balances(db,code,2025) if x["bucket"]=="solo_parent")
        assert row["solo_parent"]["remaining"]==5
        assert annual_context(db,code,2026)["remaining"]==7
        assert db.execute("SELECT COUNT(*) FROM leave_credit_entries WHERE employee_code=?",(code,)).fetchone()[0]==credits
        assert list(map(tuple,db.execute("SELECT * FROM punches")))==punches

    # Complete a second, fully retrospective filing in the same HR action.
    more=client.post(employee,json={"leave_type":"Solo Parent Leave","start_date":"2025-11-17","end_date":"2025-11-19","details":"Delayed emergency filing."},headers=headers)
    assert more.status_code==201,more.text
    more_ref=more.json()["reference"]
    assert more.json()["can_approve_and_complete"]
    combined=dict(decision,utilization_verified=True)
    result=client.post(hr+"/"+more_ref+"/review",json=combined,headers=hr_headers)
    assert result.status_code==200,result.text
    assert result.json()["utilization_confirmed"]
    assert result.json()["solo_parent_context"]["remaining"]==2
    assert result.json()["calculation"]["verified_utilization_days"]==3
    assert client.post(hr+"/"+more_ref+"/review",json=combined,headers=hr_headers).status_code==409
    with closing(connect()) as db:
        ctx=annual_context(db,code,2025)
        assert (ctx["used"],ctx["reserved"],ctx["remaining"])==(5,0,2)
        # DTR retrieval uses [start, end), just like _monitor_days.
        assert set(maternity_filing_days(db,code,"2025-11-17","2025-11-20","2026-12-10"))=={"2025-11-17","2025-11-18","2025-11-19"}
        assert set(maternity_filing_days(db,code,"2025-11-19","2025-11-20","2026-12-10"))=={"2025-11-19"}
        assert not maternity_filing_days(db,code,"2025-11-20","2025-11-21","2026-12-10")
        assert db.execute("SELECT COUNT(*) FROM leave_credit_entries WHERE employee_code=?",(code,)).fetchone()[0]==credits


def test_five_day_late_filing_full_completion_keeps_two_days(db):
    dates=["2026-11-23","2026-11-24","2026-11-25","2026-11-26","2026-11-27"]
    value=calc(*dates)
    row={"employee_code":"E","reference":"FIVE","session":"full","start_date":dates[0],"end_date":dates[-1]}
    store(db,"FIVE","pending",value)
    ctx=annual_context(db,"E",2026)
    assert (ctx["used"],ctx["reserved"],ctx["remaining"])==(0,5,2)
    value["solo_parent_verified"]=verify_approval(db,row,value,value)
    db.execute("UPDATE leave_applications SET status='approval_recorded' WHERE reference='FIVE'")
    value["verified_utilization_dates"]=complete(value,value,"full",None)
    db.execute("UPDATE leave_computations SET calculation_json=? WHERE reference='FIVE'",(json.dumps(value),))
    db.execute("INSERT INTO leave_application_events VALUES('FIVE','utilization_confirmed')")
    ctx=annual_context(db,"E",2026)
    assert (ctx["used"],ctx["reserved"],ctx["remaining"])==(5,0,2)
    assert validate_request(db,"E",date(2026,12,1),date(2026,12,2),"full",calc("2026-12-01","2026-12-02"))["projected"]==0
    with pytest.raises(HTTPException,match="Only 2"):
        validate_request(db,"E",date(2026,12,1),date(2026,12,3),"full",calc("2026-12-01","2026-12-02","2026-12-03"))
