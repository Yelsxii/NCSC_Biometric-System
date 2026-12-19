"""Study Leave: isolated policy, contract, lifecycle and DTR regression."""
from contextlib import closing
from datetime import date,timedelta
import pytest

from app.db import connect
from app.security import hash_password
from app.leave_computation import validate_study_period
from app.leave_credits import case_benefits
from app.dtr_sources import maternity_filing_days

MASTER="Completion of Master's Degree"
BOARD="BAR/Board Examination Review"

@pytest.mark.parametrize("purpose,limit",[(MASTER,120),(BOARD,180)])
def test_study_duration_boundary(purpose,limit):
    start=date(2026,11,1)
    assert validate_study_period(start,start+timedelta(days=limit-1),"full",purpose)==limit
    with pytest.raises(ValueError):
        validate_study_period(start,start+timedelta(days=limit),"full",purpose)
    with pytest.raises(ValueError):
        validate_study_period(start,start,"am",purpose)

def test_study_contract_lifecycle(admin):
    client,hr=admin
    code="study-test"
    with closing(connect()) as con,con:
        con.execute("INSERT INTO employees(employee_code,display_name,department) VALUES(?,?,?)",(code,"Fictional Study Tester","Test Division"))
        con.execute("INSERT INTO employee_profiles(employee_code,first_name,last_name,employment_type,position,registered_by) VALUES(?,?,?,?,?,(SELECT id FROM users ORDER BY id LIMIT 1))",(code,"Fictional","Tester","Permanent","Officer"))
        con.execute("INSERT INTO employee_portal_accounts(employee_code,username,password_hash) VALUES(?,?,?)",(code,code,hash_password("local-study-test-password")))
    login=client.post("/api/employee-portal/login",json={"username":code,"password":"local-study-test-password"})
    assert login.status_code==200,login.text
    eh={"X-CSRF-Token":login.json()["csrf"]}
    endpoint="/api/employee-portal/leave/applications"
    base={"leave_type":"Study Leave","detail_option":MASTER,"start_date":"2026-12-01","end_date":"2026-12-03","session":"full","commutation":"not_requested"}
    assert client.post(endpoint,headers=eh,json=dict(base,commutation="requested")).status_code==422
    quote=client.get("/api/employee-portal/leave/computation",params=base)
    assert quote.status_code==200,quote.text
    assert quote.json()["summary_label"]=="Calendar duration"
    assert quote.json()["study_max_calendar_days"]==120
    filed=client.post(endpoint,headers=eh,json=base)
    assert filed.status_code==201,filed.text
    ref=filed.json()["reference"]
    review="/api/leave/applications/"+ref+"/review"
    decision={"action":"record_approved","signed_decision_verified":True,"utilization_verified":True}
    assert client.post(review,headers=hr,json=decision).status_code==422
    decision["supporting_documents_verified"]=True
    result=client.post(review,headers=hr,json=decision)
    assert result.status_code==200,result.text
    completed=result.json()
    assert completed["utilization_confirmed"]
    assert completed["retrospective_study"]
    assert not completed["can_cancel"] and not completed["can_defer"]
    assert completed["calculation"]["verified_study_calendar_days"]==3
    assert completed["calculation"]["verified_utilization_dates"]==["2026-12-01","2026-12-02","2026-12-03"]
    def check_state(status,covered):
        with closing(connect()) as con:
            group=next(g for g in case_benefits(con,code,2026) if g["key"]=="study")
            assert group["status"]==status
            records=maternity_filing_days(con,code,"2026-12-01","2026-12-04","2026-12-10")
            assert sorted(records)==covered
            assert con.execute("SELECT COUNT(*) FROM leave_credit_entries WHERE employee_code=?",(code,)).fetchone()[0]==0
    check_state("utilization_confirmed",["2026-12-01","2026-12-02","2026-12-03"])
    from app.leave_credits import prior_study_obligations
    with closing(connect()) as con:
        prior=prior_study_obligations(con,code,"2027-01-01")
        assert [g["reference"] for g in prior]==[ref]
        group=next(g for g in case_benefits(con,code,2028,through=date(2028,1,1)) if g["key"]=="study")
        assert group["lifetime"]
        assert group["service_obligation"]["reference"]==ref
        assert group["service_obligation"]["state"]=="contract_review"
        assert group["service_obligation"]["expected_end"] is None

    assert client.post(review,headers=hr,json=decision).status_code==409
    result=client.post(review,headers=hr,json={"action":"void_completed_leave","signed_decision_verified":True,"utilization_verified":True,"note":"Fictional authorized correction"})
    assert result.status_code==200,result.text
    assert result.json()["utilization_voided"]
    check_state("voided",[])
    filed=client.post(endpoint,headers=eh,json=base)
    assert filed.status_code==201,filed.text
    ref=filed.json()["reference"]
    review="/api/leave/applications/"+ref+"/review"
    result=client.post(review,headers=hr,json=dict(decision,utilization_verified=False))
    assert result.status_code==200,result.text
    assert result.json()["can_confirm_utilization"]
    result=client.post(review,headers=hr,json={"action":"defer_leave","utilization_verified":True})
    assert result.status_code==200,result.text
    assert result.json()["status"]=="deferred"
    check_state("deferred",[])
    # A later grant can record the review of an actual previous grant in the
    # existing approval, including when the previous filing is archived.
    filed=client.post(endpoint,headers=eh,json=base)
    assert filed.status_code==201,filed.text
    prior_ref=filed.json()["reference"]
    prior_review="/api/leave/applications/"+prior_ref+"/review"
    result=client.post(prior_review,headers=hr,json=decision)
    assert result.status_code==200,result.text
    result=client.post("/api/leave/applications/"+prior_ref+"/archive",headers=hr,json={"archived":True})
    assert result.status_code==200,result.text
    with closing(connect()) as con:
        group=next(g for g in case_benefits(con,code,2028) if g["key"]=="study")
        assert group["service_obligation"]["reference"]==prior_ref
    later=client.post(endpoint,headers=eh,json=dict(base,start_date="2026-12-07",end_date="2026-12-09"))
    assert later.status_code==201,later.text
    later_ref=later.json()["reference"]
    detail=client.get("/api/leave/applications/"+later_ref,headers=hr)
    assert [g["reference"] for g in detail.json()["study_prior_grants"]]==[prior_ref]
    result=client.post("/api/leave/applications/"+later_ref+"/review",headers=hr,json=decision)
    assert result.status_code==200,result.text
    assert result.json()["calculation"]["study_prior_service_verified"]==[prior_ref]
    with closing(connect()) as con:
        group=next(g for g in case_benefits(con,code,2028) if g["key"]=="study")
        prior=next(g for g in group["filings"] if g["reference"]==prior_ref)
        assert prior["service_obligation"]["state"]=="verified_on_subsequent_approval"



@pytest.mark.parametrize("days,months",[(1,None),(29,None),(30,6),(45,None),(60,12),(90,12),(91,24),(120,24),(180,24)])
def test_study_obligation_estimate_never_certifies_fulfillment(days,months):
    from app.leave_credits import study_service_obligation
    calc={"verified_study_calendar_days":days,"study_contract_verified":True}
    current=study_service_obligation(calc,"2026-04-30",date(2026,5,1))
    later=study_service_obligation(calc,"2026-04-30",date(2030,1,1))
    assert current["service_months"]==months
    assert current["state"]==("pending_fulfillment" if months else "contract_review")
    assert later["state"]==("for_verification" if months else "contract_review")
    if months==24:
        assert later["expected_end"]=="2028-04-30"
    assert study_service_obligation(dict(calc,study_contract_verified=False),"2026-04-30",date(2030,1,1))["service_months"] is None


def test_study_announced_provisional_year_dtr_and_completion(admin,monkeypatch):
    from datetime import datetime,timezone
    import app.leave_management as management
    from app.dtr_sources import apply_maternity_filing
    client,hr=admin
    code="study-future-test"
    with closing(connect()) as con,con:
        con.execute("INSERT INTO employees(employee_code,display_name,department) VALUES(?,?,?)",(code,"Fictional Future Study Tester","Test Division"))
        con.execute("INSERT INTO employee_profiles(employee_code,first_name,last_name,employment_type,position,registered_by) VALUES(?,?,?,?,?,(SELECT id FROM users ORDER BY id LIMIT 1))",(code,"Fictional","Tester","Permanent","Officer"))
        con.execute("INSERT INTO employee_portal_accounts(employee_code,username,password_hash) VALUES(?,?,?)",(code,code,hash_password("local-study-future-password")))
    login=client.post("/api/employee-portal/login",json={"username":code,"password":"local-study-future-password"})
    assert login.status_code==200,login.text
    eh={"X-CSRF-Token":login.json()["csrf"]}
    payload={"leave_type":"Study Leave","detail_option":MASTER,"start_date":"2027-01-31","end_date":"2027-05-30","session":"full","commutation":"not_requested"}
    filed=client.post("/api/employee-portal/leave/applications",headers=eh,json=payload)
    assert filed.status_code==201,filed.text
    ref=filed.json()["reference"]
    review="/api/leave/applications/"+ref+"/review"
    decision={"action":"record_approved","signed_decision_verified":True,"supporting_documents_verified":True}
    approved=client.post(review,headers=hr,json=decision)
    assert approved.status_code==200,approved.text
    saved=approved.json()["calculation"]
    assert saved["calendar_days"]==120
    assert saved["working_days_estimate"]==82
    assert saved["working_days_provisional"]
    assert not approved.json()["utilization_confirmed"]
    confirm={"action":"confirm_utilization","utilization_verified":True}
    assert client.post(review,headers=hr,json=confirm).status_code==409
    with closing(connect()) as con,con:
        def coverage(as_of):
            return maternity_filing_days(con,code,"2027-01-31","2027-05-31",as_of)
        scheduled=coverage("2026-12-10")
        assert len(scheduled)==82
        assert scheduled["2027-02-01"][0]["status"]=="scheduled"
        assert "2027-01-31" not in scheduled and "2027-03-25" not in scheduled
        assert coverage("2027-02-01")["2027-02-01"][0]["status"]=="approved"
        con.execute("INSERT INTO attendance_calendar(attendance_date,holiday_name,updated_by) VALUES(?,?,(SELECT id FROM users ORDER BY id LIMIT 1))",("2027-02-02","Fictional supplementary holiday"))
        assert len(coverage("2027-02-01"))==81
        assert "2027-02-02" not in coverage("2027-02-01")
    class AfterLeave(datetime):
        @classmethod
        def now(cls,tz=None):
            value=datetime(2027,6,1,12,tzinfo=timezone.utc)
            return value.astimezone(tz) if tz else value.replace(tzinfo=None)
    monkeypatch.setattr(management,"datetime",AfterLeave)
    completed=client.post(review,headers=hr,json=confirm)
    assert completed.status_code==200,completed.text
    result=completed.json()
    assert result["utilization_confirmed"] and not result["can_confirm_utilization"]
    calc=result["calculation"]
    assert calc["verified_study_calendar_days"]==120
    assert calc["verified_utilization_days"]==81
    assert calc["study_utilization_calendar_provisional"]
    assert calc["working_days_estimate"]==82, "Do not rewrite the original filed count"
    with closing(connect()) as con:
        records=maternity_filing_days(con,code,"2027-01-31","2027-05-31","2027-06-01")
        assert len(records)==81 and records["2027-02-01"][0]["status"]=="confirmed"
        assert "2027-02-02" not in records
        assert con.execute("SELECT COUNT(*) FROM leave_credit_entries WHERE employee_code=?",(code,)).fetchone()[0]==0
    assert client.post(review,headers=hr,json=confirm).status_code==409
