"""Case-based Adoption Leave pilot. No inferred annual or statutory cap."""
from contextlib import closing
from datetime import date
import pytest
from pydantic import ValidationError
from app.db import connect
from app.security import hash_password
from app import leave_management as lm
from app.leave_computation import compute_period,validate_new_request
from app.leave_credits import TYPE_BUCKET,case_benefits

KIND="Adoption Leave"

def test_adoption_full_days_and_no_ordinary_credit_bucket():
    base=dict(leave_type=KIND,start_date="2026-11-09",end_date="2026-11-13")
    assert lm.LeaveInput(**base).session=="full"
    for other in (dict(session="am",end_date="2026-11-09"),dict(commutation="requested"),dict(details="Private case information")):
        with pytest.raises(ValidationError):
            lm.LeaveInput(**(base|other))
    calc=validate_new_request(KIND,date(2026,11,9),date(2026,11,13),"full",compute_period(KIND,date(2026,11,9),date(2026,11,13)))
    assert calc["calendar_days"]==5 and calc["adoption_verified"] is False
    assert KIND not in TYPE_BUCKET
    for category in ("COS","GIP","OJT"):
        assert KIND not in lm.allowed_leave_types(category)

def test_adoption_real_api_review_completion_history_and_void(admin):
    client,hr=admin
    code="adoption-fictional"
    with closing(connect()) as con, con:
        con.execute("INSERT INTO employees(employee_code,display_name,department) VALUES(?,?,?)",(code,"Fictional Tester","Test"))
        con.execute("""INSERT INTO employee_profiles(employee_code,first_name,last_name,employment_type,position,registered_by)
            VALUES(?,?,?,?,?,(SELECT id FROM users ORDER BY id LIMIT 1))""",(code,"Fictional","Tester","Permanent","Officer"))
        con.execute("INSERT INTO employee_portal_accounts(employee_code,username,password_hash) VALUES(?,?,?)",(code,code,hash_password("local-test-password")))
    login=client.post("/api/employee-portal/login",json={"username":code,"password":"local-test-password"})
    assert login.status_code==200,login.text
    emp={"X-CSRF-Token":login.json()["csrf"]}
    ep="/api/employee-portal/leave/applications"
    def submit(start,end):
        r=client.post(ep,json={"leave_type":KIND,"start_date":start,"end_date":end},headers=emp)
        assert r.status_code==201,r.text
        return r.json()
    def review(ref,action,**extra):
        return client.post("/api/leave/applications/"+ref+"/review",json={"action":action,**extra},headers=hr)
    def own(ref):
        r=client.get(ep+"/"+ref)
        assert r.status_code==200,r.text
        return r.json()
    first=submit("2026-11-09","2026-11-13")
    ref=first["reference"]
    assert first["calculation"]["adoption_verified"] is False
    assert review(ref,"record_approved",signed_decision_verified=True).status_code==422
    assert own(ref)["status"]=="pending"
    authorization=dict(case_code="TEST-CASE-A",claimant="primary",unit="calendar",arrangement="continuous",authorized_days=5,prior_days=0,window_start="2026-11-09",window_end="2026-11-30")
    assert review(ref,"record_approved",signed_decision_verified=True,supporting_documents_verified=True).status_code==422
    assert review(ref,"record_approved",signed_decision_verified=True,supporting_documents_verified=True,adoption=dict(authorization,window_start="2026-11-10")).status_code==422
    approved=review(ref,"record_approved",signed_decision_verified=True,supporting_documents_verified=True,adoption=authorization)
    assert approved.status_code==200,approved.text
    assert own(ref)["calculation"]["adoption_verified"] is True
    assert own(ref)["calculation"]["adoption_authorized_calendar_days"]==5
    assert own(ref)["adoption_context"]["reserved"]==5 and own(ref)["adoption_context"]["remaining"]==0
    assert not own(ref)["can_defer"]
    assert review(ref,"defer_leave",utilization_verified=True).status_code==409
    assert review(ref,"confirm_utilization",utilization_verified=True,actual_dates=["2026-11-09"]).status_code==422
    done=review(ref,"confirm_utilization",utilization_verified=True)
    assert done.status_code==200,done.text
    assert own(ref)["utilization_confirmed"] is True
    assert own(ref)["calculation"]["verified_utilization_days"]==5
    assert own(ref)["adoption_context"]["used"]==5
    assert review(ref,"confirm_utilization",utilization_verified=True).status_code==409
    dtr=client.get("/api/dtr/monitor",params={"employee_code":code,"month":"2026-11"})
    assert dtr.status_code==200,dtr.text
    day=next(d for d in dtr.json()["days"] if d["date"]=="2026-11-09")
    assert "leave" in day["display_remark"].casefold() and KIND.casefold() not in str(day).casefold()
    with closing(connect()) as con:
        group=next(g for g in case_benefits(con,code,2027) if g["key"]=="adoption")
        assert group["lifetime"] and group["filings"][0]["working_days"]==5
        assert con.execute("SELECT COUNT(*) FROM leave_credit_entries WHERE employee_code=?",(code,)).fetchone()[0]==0
    request=client.post("/api/employee-portal/filings/leave/"+ref+"/request-void",json={"reason":"Fictional authorized correction"},headers=emp)
    assert request.status_code==200,request.text
    pending=own(ref)
    assert pending["void_requested"]
    result=review(ref,"void_completed_leave",utilization_verified=True,signed_decision_verified=True,void_request_id=pending["void_request"]["id"],note="Fictional authorized correction")
    assert result.status_code==200,result.text
    assert own(ref)["utilization_voided"]
    assert own(ref)["adoption_context"]["remaining"]==5
    second=submit("2026-11-16","2026-11-20")
    combined=review(second["reference"],"record_approved",signed_decision_verified=True,supporting_documents_verified=True,utilization_verified=True,adoption=authorization)
    assert combined.status_code==200,combined.text
    assert own(second["reference"])["utilization_confirmed"]

    spouse=dict(case_code="TEST-CASE-B",claimant="spouse",unit="calendar",arrangement="intermittent",authorized_days=7,prior_days=0,window_start="2026-11-23",window_end="2026-12-31")
    anchor=submit("2026-11-23","2026-11-24")["reference"]
    r=review(anchor,"record_approved",signed_decision_verified=True,supporting_documents_verified=True,adoption=spouse,utilization_verified=True)
    assert r.status_code==200,r.text
    cases=client.get(ep).json()["adoption_cases"]
    assert cases[0]["reference"]==anchor and cases[0]["remaining"]==5
    linked={"leave_type":KIND,"start_date":"2026-11-25","end_date":"2026-11-27","adoption_case_ref":anchor}
    q=client.get("/api/employee-portal/leave/computation",params=linked)
    assert q.status_code==200,q.text
    assert q.json()["adoption_context"]["estimated_remaining"]==2
    r=client.post(ep,json=linked,headers=emp)
    assert r.status_code==201,r.text
    pending_ref=r.json()["reference"]
    assert own(anchor)["adoption_context"]["pending"]==3
    assert own(anchor)["adoption_context"]["remaining"]==2
    over=client.post(ep,json=linked|{"start_date":"2026-12-01","end_date":"2026-12-03"},headers=emp)
    assert over.status_code==409,over.text
    late=client.post(ep,json=linked|{"start_date":"2027-01-04","end_date":"2027-01-05"},headers=emp)
    assert late.status_code==422,late.text
    assert review(pending_ref,"record_approved",signed_decision_verified=True,supporting_documents_verified=True,adoption=spouse|{"authorized_days":8}).status_code==409
    cancel=client.post(ep+"/"+pending_ref+"/cancel",json={"expected_status":"pending"},headers=emp)
    assert cancel.status_code==200,cancel.text
    assert own(anchor)["adoption_context"]["remaining"]==5
    linked_result=client.post(ep,json=linked,headers=emp)
    assert linked_result.status_code==201,linked_result.text
    r=review(linked_result.json()["reference"],"record_approved",signed_decision_verified=True,supporting_documents_verified=True,adoption=spouse,utilization_verified=True)
    assert r.status_code==200,r.text
    assert own(anchor)["adoption_context"]["used"]==5 and own(anchor)["adoption_context"]["remaining"]==2
    exact=linked|{"start_date":"2026-12-01","end_date":"2026-12-03","adoption_dates":["2026-12-01","2026-12-03"]}
    q=client.get("/api/employee-portal/leave/computation",params={**exact,"adoption_dates":"2026-12-01,2026-12-03"})
    assert q.status_code==200,q.text
    assert q.json()["adoption_context"]["estimated_remaining"]==0
    r=client.post(ep,json=exact,headers=emp)
    assert r.status_code==201,r.text
    ref=r.json()["reference"]
    assert r.json()["calculation"]["adoption_selected_dates"]==exact["adoption_dates"]
    assert own(anchor)["adoption_context"]["pending"]==2
    assert review(ref,"record_approved",signed_decision_verified=True,supporting_documents_verified=True,adoption=spouse,utilization_verified=True).status_code==200
    assert own(ref)["calculation"]["verified_utilization_dates"]==exact["adoption_dates"]
    dec=client.get("/api/dtr/monitor",params={"employee_code":code,"month":"2026-12"}).json()["days"]
    byday={d["date"]:d for d in dec}
    assert "leave" in byday["2026-12-01"]["display_remark"].casefold()
    assert "leave" not in (byday["2026-12-02"]["display_remark"] or "").casefold()
    assert "leave" in byday["2026-12-03"]["display_remark"].casefold()


def test_adoption_form6_renders_original_dates_and_working_days(tmp_path, monkeypatch):
    """Exercise the actual PDF writer against synthetic native-sized geometry."""
    from io import BytesIO
    from pathlib import Path
    import json
    import reportlab
    from reportlab.pdfgen import canvas
    from pypdf import PdfReader
    from app import leave_print as lp

    for filename in ("blank.pdf", "checked.pdf"):
        c = canvas.Canvas(str(tmp_path / filename), pagesize=(612, 936))
        c.drawString(40, 900, "Original front")
        c.showPage()
        c.drawString(40, 900, "Original back")
        c.showPage()
        c.save()
    slots = {"filed":[300,50,500,65], "department":[40,50,200,65],
             "name":[40,90,300,107], "position":[320,90,500,107],
             "dates":[40,200,310,214]}
    layout = {"scale":.81, "slots":slots,
              "checks":{"13":[40,130,48,138], "22":[40,270,48,278]}}
    (tmp_path / "layout.json").write_text(json.dumps(layout), encoding="utf-8")
    monkeypatch.setenv("LEAVE_ARIAL_BOLD_FONT", str(Path(reportlab.__file__).parent / "fonts" / "VeraBd.ttf"))
    monkeypatch.setattr(lp, "_installed_position_slot", lambda *a: slots["position"])
    monkeypatch.setattr(lp, "working_days_slot", lambda *a: [40,180,90,194])
    row = {"reference":"LV-FICTIONAL", "filed_at":"2026-11-01T00:00:00Z",
           "department":"AFS", "employee_name":"Fictional Tester", "position":"Officer",
           "leave_type":KIND, "start_date":"2026-11-13", "end_date":"2026-11-16",
           "session":"full", "commutation":"not_requested", "details":"",
           "calculation":{"summary_days":4,"working_days":2,"chargeable_dates":["2026-11-13","2026-11-16"]}}
    pdf, warnings = lp.build_leave_pdf(row, tmp_path)
    pages = PdfReader(BytesIO(pdf)).pages
    assert len(pages) == 2
    front = pages[0].extract_text()
    assert "Original front" in front
    assert "Original back" in pages[1].extract_text()
    assert "Nov 13, 2026 - Nov 16, 2026" in front
    assert "2" in front.splitlines()
    assert not warnings
    # A later utilization outcome must not rewrite original Section 6.C.
    changed = dict(row, calculation=dict(row["calculation"], verified_utilization_days=1,
                   verified_utilization_dates=["2026-11-13"], adoption_verified=True))
    revised, _ = lp.build_leave_pdf(changed, tmp_path)
    assert PdfReader(BytesIO(revised)).pages[0].extract_text() == front
    exact=dict(row,start_date="2026-11-09",end_date="2026-11-13",calculation={"working_days":2,"adoption_selected_dates":["2026-11-09","2026-11-13"]})
    selected_pdf, warnings=lp.build_leave_pdf(exact,tmp_path)
    selected_front=PdfReader(BytesIO(selected_pdf)).pages[0].extract_text()
    assert "Nov 9, 13, 2026" in selected_front
    assert "2" in selected_front.splitlines()
    assert not warnings


def test_adoption_standard_planning_defaults():
    from datetime import date
    first=date(2026,11,9)
    primary=lm.adoption_planning_calculation("Primary adoptive parent",first,date(2027,1,7),{"calendar_days":60})
    assert primary["adoption_planning"]=={"claimant":"primary","unit":"calendar","limit":60,"requested":60,"estimated_remaining":0,"verified":False}
    with pytest.raises(ValueError):
        lm.adoption_planning_calculation("Primary adoptive parent",first,first,{"calendar_days":1})
    spouse=lm.adoption_planning_calculation("Eligible spouse",first,date(2026,11,11),{"calendar_days":3,"chargeable_dates":["2026-11-09","2026-11-11"],"adoption_selected_dates":["2026-11-09","2026-11-11"]})
    assert spouse["adoption_planning"]["unit"]=="working"
    assert spouse["adoption_planning"]["estimated_remaining"]==5
    with pytest.raises(ValueError):
        lm.adoption_planning_calculation("Eligible spouse",first,date(2026,11,11),{"calendar_days":3,"chargeable_dates":["2026-11-09"],"adoption_selected_dates":["2026-11-09","2026-11-11"]})
    assert lm.LeaveInput(leave_type=KIND,detail_option="Eligible spouse",start_date="2026-11-09",end_date="2026-11-11",adoption_dates=["2026-11-09","2026-11-11"]).adoption_dates
