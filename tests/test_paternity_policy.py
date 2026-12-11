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


def test_cancelled_case_preserves_verified_outside_usage(con):
    value=calc("2026-12-21")
    value["paternity_verified"]={"delivery":2,"window_start":"2026-12-19","window_end":"2027-02-01","prior_days":3,"dates":value["chargeable_dates"]}
    store(con,"C","cancelled",value)
    ctx=case_context(con,"E",2)
    assert ctx["reserved"]==0 and ctx["prior_days"]==3 and ctx["remaining"]==4


def test_paternity_employee_hr_dtr_workflow(admin):
    from contextlib import closing
    from app.db import connect
    from app.security import hash_password
    from app.dtr_sources import maternity_filing_days
    from app.leave_credits import case_benefits
    client,hr_headers=admin
    code="paternity-workflow-test"
    with closing(connect()) as db, db:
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
    payload={"leave_type":"Paternity Leave","start_date":selected[0],"end_date":selected[-1],
        "paternity_delivery":2,"paternity_date":"2025-11-03","paternity_dates":selected}
    assert client.post(employee,json=payload,headers=headers).status_code==422
    response=client.post(employee,json=dict(payload,details="Unexpected delivery. Historical synthetic test."),headers=headers)
    assert response.status_code==201,response.text
    record=response.json()
    ref=record["reference"]
    assert record["calculation"]["paternity_selected_dates"]==selected
    listed=client.get(employee).json()["applications"]
    assert len(listed)==1
    assert listed[0]["paternity_selected_dates"]==selected
    assert listed[0]["retrospective_paternity"]
    assert "details" not in listed[0]
    with closing(connect()) as db:
        assert not maternity_filing_days(db,code,selected[0],"2025-11-11","2026-12-10")
        assert case_context(db,code,2)["reserved"]==5
    # A gap in the selected dates is not reserved; an actual selected date is.
    extra=dict(payload,paternity_dates=None,start_date="2025-11-05",end_date="2025-11-05",details="Historical test")
    gap=client.post(employee,json=extra,headers=headers)
    assert gap.status_code==201,gap.text
    gap_ref=gap.json()["reference"]
    overlap=client.post(employee,json=dict(extra,start_date=selected[0],end_date=selected[0]),headers=headers)
    assert overlap.status_code==409,overlap.text
    decision={"action":"record_approved","signed_decision_verified":True,"supporting_documents_verified":True}
    for item in (ref,gap_ref):
        r=client.post(hr+"/"+item+"/review",json=decision,headers=hr_headers)
        assert r.status_code==200,r.text
    r=client.post(employee+"/"+gap_ref+"/cancel",json={"expected_status":"approval_recorded"},headers=headers)
    assert r.status_code==200,r.text
    with closing(connect()) as db:
        assert set(maternity_filing_days(db,code,selected[0],"2025-11-11","2026-12-10"))==set(selected)|{"2025-11-05"}
    r=client.post(hr+"/"+gap_ref+"/review",json={"action":"approve_cancellation","utilization_verified":True},headers=hr_headers)
    assert r.status_code==200,r.text
    r=client.post(hr+"/"+ref+"/review",json={"action":"confirm_utilization","utilization_verified":True,"actual_dates":[selected[0]]},headers=hr_headers)
    assert r.status_code==200,r.text
    another=client.post(employee,json=dict(extra,start_date="2025-11-11",end_date="2025-11-11"),headers=headers)
    assert another.status_code==201,another.text
    other_ref=another.json()["reference"]
    assert client.post(hr+"/"+other_ref+"/review",json=decision,headers=hr_headers).status_code==200
    r=client.post(hr+"/"+other_ref+"/review",json={"action":"defer_leave","utilization_verified":True,"note":"Unused test dates"},headers=hr_headers)
    assert r.status_code==200,r.text
    with closing(connect()) as db:
        assert set(maternity_filing_days(db,code,selected[0],"2025-11-12","2026-12-10"))=={selected[0]}
        ctx=case_context(db,code,2)
        assert ctx["used"]==1 and ctx["reserved"]==0
        for year in (2025,2026):
            group=next(g for g in case_benefits(db,code,year) if g["key"]=="paternity")
            assert group["lifetime"] and len(group["filings"])==3
            assert group["delivery_cases"][1]["used"]==1
        assert db.execute("SELECT COUNT(*) FROM leave_credit_entries WHERE employee_code=?",(code,)).fetchone()[0]==credits
        assert list(map(tuple,db.execute("SELECT * FROM punches")))==punches

    # An ended filing may be approved and completed with one verified decision.
    more=client.post(employee,json=dict(extra,start_date="2025-11-12",end_date="2025-11-13"),headers=headers)
    assert more.status_code==201,more.text
    more_ref=more.json()["reference"]
    assert more.json()["can_approve_and_complete"]
    combined=dict(decision,utilization_verified=True)
    result=client.post(hr+"/"+more_ref+"/review",json=combined,headers=hr_headers)
    assert result.status_code==200,result.text
    assert result.json()["utilization_confirmed"]
    assert result.json()["calculation"]["verified_utilization_days"]==2
    assert client.post(hr+"/"+more_ref+"/review",json=combined,headers=hr_headers).status_code==409
    with closing(connect()) as db:
        ctx=case_context(db,code,2)
        assert ctx["used"]==3 and ctx["reserved"]==0 and ctx["remaining"]==4
        # DTR retrieval uses [start, end), just like _monitor_days.
        assert set(maternity_filing_days(db,code,"2025-11-12","2025-11-14","2026-12-10"))=={"2025-11-12","2025-11-13"}
        assert set(maternity_filing_days(db,code,"2025-11-13","2025-11-14","2026-12-10"))=={"2025-11-13"}
        assert not maternity_filing_days(db,code,"2025-11-14","2025-11-15","2026-12-10")
        assert db.execute("SELECT COUNT(*) FROM leave_credit_entries WHERE employee_code=?",(code,)).fetchone()[0]==credits


def test_intermittent_form6_exact_date_text():
    from app.leave_print import intermittent_date_text
    assert intermittent_date_text(["2027-01-11","2027-01-12","2027-01-15","2027-01-18","2027-01-20","2027-01-21","2027-01-22"])=="Jan 11-12, 15, 18, 20-22, 2027"
    assert intermittent_date_text(["2026-12-29","2027-01-04"])=="Dec 29, 2026 / Jan 4, 2027"


def test_verified_paternity_case_reuses_cutoff_and_prior_usage(con):
    first=calc("2026-12-21","2026-12-22")
    row={"employee_code":"E","reference":"A"}
    first["paternity_verified"]=verify_approval(con,row,first,first,
        PaternityDecision(window_end=date(2027,2,1),prior_days=1))
    assert first["paternity_verified"]["window_start"] is None
    store(con,"A","approval_recorded",first)
    later=calc("2026-12-18","2027-01-04")
    info=verify_approval(con,{"employee_code":"E","reference":"B"},later,later,None)
    assert info["window_start"] is None and info["window_end"]=="2027-02-01" and info["prior_days"]==1
    with pytest.raises(HTTPException):
        verify_approval(con,{"employee_code":"E","reference":"B"},later,later,
            PaternityDecision(window_end=date(2027,3,1),prior_days=0))
    outside=calc("2027-02-02")
    with pytest.raises(HTTPException):
        verify_approval(con,{"employee_code":"E","reference":"B"},outside,outside,None)


def test_normal_paternity_verification_without_guessed_cutoff(con):
    value=calc("2026-12-21")
    value["paternity_verified"]=verify_approval(con,{"employee_code":"E","reference":"A"},value,value,None)
    assert value["paternity_verified"]["window_end"] is None
    assert value["paternity_verified"]["verification_basis"]=="signed_requested_dates"
    store(con,"A","approval_recorded",value)
    assert case_context(con,"E",2)["verified"]
    later=calc("2027-01-04")
    later["paternity_declared"]["maternity_end"]="2027-02-01"
    later["paternity_verified"]=verify_approval(con,{"employee_code":"E","reference":"B"},later,later,None)
    assert later["paternity_verified"]["window_end"]=="2027-02-01"
    store(con,"B","approval_recorded",later)
    assert case_context(con,"E",2)["window_end"]=="2027-02-01"
    with pytest.raises(HTTPException):
        validate_request(con,"E",2,date(2026,12,20),calc("2027-02-02"))


def test_legacy_usage_requires_explicit_reconciliation(con):
    store(con,"OLD","approval_recorded",{"chargeable_dates":["2026-12-18"]})
    value=calc("2026-12-21")
    row={"employee_code":"E","reference":"A"}
    with pytest.raises(HTTPException,match="prior unrecorded usage"):
        verify_approval(con,row,value,value,None)
    info=verify_approval(con,row,value,value,PaternityDecision(prior_days=1))
    assert info["prior_days"]==1 and info["window_end"] is None
