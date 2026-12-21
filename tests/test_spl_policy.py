"""Special Privilege Leave regression coverage using synthetic records only."""
from contextlib import closing
from unittest.mock import patch
from app.leave_credits import spl_context, latest
from app.leave_management import get_leave
from app.dtr_sources import maternity_filing_days
from app.db import connect
from app.security import hash_password


def test_spl_annual_reservation_and_completion(admin):
    client,hr_headers=admin
    code="spl-workflow-test"
    with closing(connect()) as db,db:
        db.execute("INSERT INTO employees(employee_code,display_name,department) VALUES(?,?,?)",(code,"Synthetic Employee","Test Division"))
        db.execute("""INSERT INTO employee_profiles(employee_code,first_name,last_name,employment_type,position,registered_by)
            VALUES(?,?,?,?,?,(SELECT id FROM users ORDER BY id LIMIT 1))""",(code,"Synthetic","Employee","Permanent","Officer"))
        db.execute("INSERT INTO employee_portal_accounts(employee_code,username,password_hash) VALUES(?,?,?)",(code,code,hash_password("local-test-password")))
        db.execute("""INSERT INTO leave_credit_entries(employee_code,bucket,credit_year,balance_units,as_of,reference,recorded_by)
            VALUES(?, 'special_privilege',2025,3000,'2025-11-01','Test opening balance',(SELECT id FROM users ORDER BY id LIMIT 1))""",(code,))
        punches=list(map(tuple,db.execute("SELECT * FROM punches")))
    login=client.post("/api/employee-portal/login",json={"username":code,"password":"local-test-password"})
    assert login.status_code==200,login.text
    headers={"X-CSRF-Token":login.json()["csrf"]}
    employee="/api/employee-portal/leave/applications"
    hr="/api/leave/applications"
    def submit(start,end,**extra):
        payload={"leave_type":"Special Privilege Leave","start_date":start,"end_date":end,
                 "detail_option":"Within the Philippines","details":"Test location"}
        return client.post(employee,json=dict(payload,**extra),headers=headers)
    def review(ref,action,**extra):
        return client.post(hr+"/"+ref+"/review",json=dict(action=action,**extra),headers=hr_headers)
    assert submit("2025-11-03","2025-11-03",session="am").status_code==422
    assert submit("2025-11-03","2025-11-03",commutation="requested").status_code==422
    assert submit("2025-12-31","2026-01-02").status_code==422
    first=submit("2025-11-03","2025-11-04")
    assert first.status_code==201,first.text
    ref=first.json()["reference"]
    with closing(connect()) as db:
        ctx=spl_context(db,code,2025)
        assert (ctx["used"],ctx["reserved"],ctx["remaining"])==(0,2,1)
        assert latest(db,code,"special_privilege",2025)["balance"]==3
    over=submit("2025-11-05","2025-11-06")
    assert over.status_code==422 and "Only 1" in over.text and "reserved" in over.text,over.text
    assert review(ref,"record_disapproved",signed_decision_verified=True).status_code==200
    pending=submit("2025-11-05","2025-11-06")
    assert pending.status_code==201,pending.text
    assert client.post(employee+"/"+pending.json()["reference"]+"/cancel",json={"expected_status":"pending"},headers=headers).status_code==200
    second=submit("2025-11-17","2025-11-19")
    assert second.status_code==201,second.text
    ref=second.json()["reference"]
    assert second.json()["can_approve_and_complete"]
    preflight=get_leave(ref)["spl_review_context"]
    assert preflight["completion"] and preflight["error"] is None
    assert preflight["available"]==3 and preflight["balance"]==3
    with patch("app.leave_management.sick_attendance_conflicts",return_value={"2025-11-18":["Recorded activity"]}):
        assert "2025-11-18" in get_leave(ref)["approval_attendance_conflicts"]
        blocked=review(ref,"record_approved",signed_decision_verified=True,utilization_verified=True)
        assert blocked.status_code==409,blocked.text
    assert review(ref,"record_approved",signed_decision_verified=True).status_code==200
    with closing(connect()) as db:
        assert latest(db,code,"special_privilege",2025)["balance"]==3
        assert not maternity_filing_days(db,code,"2025-11-17","2025-11-20","2026-12-10")
    detail=get_leave(ref)
    assert detail["spl_context"]["remaining"]==0
    assert detail["spl_review_context"]["available"]==3
    assert detail["spl_review_context"]["error"] is None
    with patch("app.leave_management.sick_attendance_conflicts",return_value={"2025-11-18":["Recorded activity"]}):
        assert "2025-11-18" in get_leave(ref)["spl_attendance_conflicts"]
        assert review(ref,"confirm_utilization",utilization_verified=True,actual_dates=["2025-11-17","2025-11-18"]).status_code==409
    result=review(ref,"confirm_utilization",utilization_verified=True,actual_dates=["2025-11-17","2025-11-19"])
    assert result.status_code==200,result.text
    assert result.json()["calculation"]["verified_utilization_days"]==2
    with closing(connect()) as db:
        ctx=spl_context(db,code,2025)
        assert (ctx["used"],ctx["reserved"],ctx["remaining"])==(2,0,1)
        assert latest(db,code,"special_privilege",2025)["balance"]==1
        days=maternity_filing_days(db,code,"2025-11-17","2025-11-20","2026-12-10")
        assert set(days)=={"2025-11-17","2025-11-19"}
        assert all(v[0]["label"]=="Special Privilege Leave" for v in days.values())
    result=review(ref,"void_completed_leave",signed_decision_verified=True,utilization_verified=True,note="Synthetic correction")
    assert result.status_code==200,result.text
    with closing(connect()) as db:
        assert spl_context(db,code,2025)["remaining"]==3
        assert latest(db,code,"special_privilege",2025)["balance"]==3
        assert not maternity_filing_days(db,code,"2025-11-17","2025-11-20","2026-12-10")
    third=submit("2025-11-17","2025-11-19")
    assert third.status_code==201,third.text
    ref=third.json()["reference"]
    result=review(ref,"record_approved",signed_decision_verified=True,utilization_verified=True)
    assert result.status_code==200,result.text
    assert result.json()["utilization_confirmed"]
    assert review(ref,"record_approved",signed_decision_verified=True,utilization_verified=True).status_code==409
    with closing(connect()) as db:
        assert spl_context(db,code,2025)["remaining"]==0
        assert spl_context(db,code,2026)["remaining"]==3
        assert latest(db,code,"special_privilege",2025)["balance"]==0
        assert set(maternity_filing_days(db,code,"2025-11-17","2025-11-20","2026-12-10"))=={"2025-11-17","2025-11-18","2025-11-19"}
        assert not maternity_filing_days(db,code,"2025-11-20","2025-11-21","2026-12-10")
        assert list(map(tuple,db.execute("SELECT * FROM punches")))==punches
