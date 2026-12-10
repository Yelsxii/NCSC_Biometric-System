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
