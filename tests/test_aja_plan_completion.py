"""Planned and actual AJA records remain distinct and employee-owned."""
from contextlib import closing
from datetime import datetime
from app.db import connect
from app.security import hash_password


def test_plan_completion_without_scans(admin, monkeypatch, tmp_path):
    import app.employee_portal as portal
    # CI intentionally has no production AJA template. Keep the real draft
    # metadata/cache flow but provide a fictional template stamp and rasterizer.
    monkeypatch.setattr(portal, "ROOT", tmp_path)
    (tmp_path / "aja-template.pdf").touch()
    monkeypatch.setattr(portal, "_render_pdf_images", lambda *args, **kwargs: ["test"])
    client, hr = admin
    monkeypatch.setattr(portal, "local_aja_now", lambda: datetime(2026,12,1,16,0))
    monkeypatch.setattr(portal, "build_aja_packet", lambda *args, **kwargs: b"test-pdf")
    monkeypatch.setattr(portal, "render_saved_pdf", lambda pdf, **kwargs: {"pdf":"test", "previews":["test"]})
    with closing(connect()) as con, con:
        for code in ("plan-test-1", "plan-test-2"):
            con.execute("INSERT INTO employees(employee_code,display_name,department) VALUES(?,?,?)",
                        (code, "Test Employee", "Division"))
            con.execute("""INSERT INTO employee_profiles(employee_code,first_name,last_name,employment_type,position,registered_by)
                VALUES(?,?,?,?,?,(SELECT id FROM users ORDER BY id LIMIT 1))""",
                (code,"Test","Employee","COS","Officer"))
            con.execute("INSERT INTO employee_portal_accounts(employee_code,username,password_hash) VALUES(?,?,?)",
                        (code,code,hash_password("local-test-password")))
    def login(code):
        result = client.post("/api/employee-portal/login",json={"username":code,"password":"local-test-password"})
        assert result.status_code == 200
        return {"X-CSRF-Token":result.json()["csrf"]}
    headers=login("plan-test-1")
    payload={"days":[{"date":"2026-12-01"}],"origin":"Office","destination":"Venue","purpose":"Meeting"}
    response=client.post("/api/employee-portal/aja/plan",json=payload,headers=headers)
    assert response.status_code == 200, response.text
    plan=response.json()["filing"]
    ref=plan["reference"]
    assert plan["status"]=="awaiting_completion"
    assert plan["days"][0]["return_time"]==""
    base="/api/employee-portal/aja/plans/"+ref
    pdf="/api/employee-portal/aja/filings/"+ref+"/pdf"
    assert client.get(pdf).status_code==404
    doc=client.get("/api/employee-portal/aja/filings/"+ref+"/document")
    assert doc.status_code==200, doc.text
    assert doc.json()["previews"]==["test"]
    assert "pdf" not in doc.json()
    assert client.get(pdf+"?print_ready=true").status_code==404
    assert client.post("/api/employee-portal/aja/plan",json=payload,headers=headers).json()["filing"]["reference"]==ref
    other=login("plan-test-2")
    assert client.get(base).status_code==404
    assert client.get("/api/employee-portal/aja/filings/"+ref+"/document").status_code==404
    actual={"days":[{"date":"2026-12-01","departure":"09:00","return_time":"11:00","reason":"Device unavailable"}]}
    assert client.post(base+"/complete",json=actual,headers=other).status_code==409
    headers=login("plan-test-1")
    assert client.post(base+"/complete",json=actual).status_code==403
    assert client.post(base+"/complete",json={"days":[dict(actual["days"][0],reason="")]},headers=headers).status_code==400
    assert client.post(base+"/complete",json={"days":[dict(actual["days"][0],return_time="17:00")]},headers=headers).status_code==400
    done=client.post(base+"/complete",json=actual,headers=headers)
    assert done.status_code==200, done.text
    filing=done.json()["filing"]
    assert filing["reference"]==ref
    assert filing["status"]=="awaiting_signatures"
    assert filing["actual_evidence"][0]["departure"]["source"]=="employee_declaration"
    assert len(client.get("/api/employee-portal/aja/filings").json()["filings"])==1
    assert client.get(pdf).content==b"test-pdf"
    assert client.post("/api/employee-portal/aja/filings/"+ref+"/delete",json={},headers=headers).status_code==409
    with closing(connect()) as con:
        assert con.execute("SELECT COUNT(*) FROM activity_records WHERE employee_code='plan-test-1'").fetchone()[0]==0
    hr_login=client.post("/api/login",json={"username":"workspace-test","password":"local-workspace-test-password"})
    assert hr_login.status_code==200
    rows=client.get("/api/admin/aja/filings").json()["filings"]
    assert next(r for r in rows if r["reference"]==ref)["actual_evidence"][0]["reason"]=="Device unavailable"
    hr_headers={"X-CSRF-Token":hr_login.json()["csrf"]}
    review="/api/admin/aja/filings/"+ref+"/review"
    assert client.post(review,json={"decision":"approved","authorized_decision_verified":True},headers=hr_headers).status_code==400
    result=client.post(review,json={"decision":"approved","authorized_decision_verified":True,"prior_permission_verified":True},headers=hr_headers)
    assert result.status_code==200, result.text
    assert result.json()["filing"]["authorization"]["decision"]=="authorized"
    from app.filing_attendance import filing_days
    with closing(connect()) as con:
        item = filing_days(con,"plan-test-1","2026-12-01","2026-12-02","2026-12-01")["2026-12-01"][0]
        assert item["state"] == "verified" and item["actual"]
        assert item["departure"] == "09:00" and item["return_time"] == "11:00"
        assert con.execute("SELECT COUNT(*) FROM activity_records WHERE employee_code=?",("plan-test-1",)).fetchone()[0]==0


def test_draft_preview_validation_keeps_final_times_required():
    import pytest
    from pydantic import ValidationError
    from app.aja_print import AjaPrintInput, AjaDraftPreviewInput
    data=dict(name="Test Employee",position="Officer",department="Division",dates="Dec 2, 2026",
              origin="Office",destination="Venue",purpose="Meeting",departure="",return_time="")
    draft=AjaDraftPreviewInput(**data)
    assert draft.departure==draft.return_time==""
    with pytest.raises(ValidationError):
        AjaPrintInput(**data)
    with pytest.raises(ValidationError):
        AjaDraftPreviewInput(**dict(data,departure="09:00"))


def test_advance_authorization_and_cancellation(admin, monkeypatch, tmp_path):
    import app.employee_portal as portal
    # CI intentionally has no production AJA template. Keep the real draft
    # metadata/cache flow but provide a fictional template stamp and rasterizer.
    monkeypatch.setattr(portal, "ROOT", tmp_path)
    (tmp_path / "aja-template.pdf").touch()
    monkeypatch.setattr(portal, "_render_pdf_images", lambda *args, **kwargs: ["test"])
    client, hr_headers=admin
    now=[datetime(2026,12,1,16,0)]
    monkeypatch.setattr(portal,"local_aja_now",lambda:now[0])
    monkeypatch.setattr(portal,"build_aja_packet",lambda *args,**kwargs:b"test-pdf")
    monkeypatch.setattr(portal,"render_saved_pdf",lambda pdf, **kwargs:{"pdf":"test","previews":["test"]})
    with closing(connect()) as con, con:
        code="plan-authorize-test"
        con.execute("INSERT INTO employees(employee_code,display_name,department) VALUES(?,?,?)",(code,"Test Employee","Division"))
        con.execute("""INSERT INTO employee_profiles(employee_code,first_name,last_name,employment_type,position,registered_by)
                      VALUES(?,?,?,?,?,(SELECT id FROM users ORDER BY id LIMIT 1))""",(code,"Test","Employee","COS","Officer"))
        con.execute("INSERT INTO employee_portal_accounts(employee_code,username,password_hash) VALUES(?,?,?)",(code,code,hash_password("local-test-password")))
    def employee():
        result=client.post("/api/employee-portal/login",json={"username":code,"password":"local-test-password"})
        assert result.status_code==200
        return {"X-CSRF-Token":result.json()["csrf"]}
    def hr():
        result=client.post("/api/login",json={"username":"workspace-test","password":"local-workspace-test-password"})
        assert result.status_code==200
        return {"X-CSRF-Token":result.json()["csrf"]}
    headers=employee()
    payload={"days":[{"date":"2026-12-02"}],"origin":"Office","destination":"Venue","purpose":"Test meeting"}
    plan=client.post("/api/employee-portal/aja/plan",json=payload,headers=headers).json()["filing"]
    assert plan["status"]=="pending_authorization" and not plan["can_complete"] and plan["can_cancel"]
    ref=plan["reference"]
    base="/api/employee-portal/aja/filings/"+ref
    admin_base="/api/admin/aja/filings/"+ref
    auth={"decision":"authorized","permission_verified":True}
    assert client.post(admin_base+"/authorization",json=auth,headers=headers).status_code in (401,403)
    hr_headers=hr()
    def inbox_row():
        return next(f for f in client.get("/api/admin/aja/filings").json()["filings"] if f["reference"]==ref)
    assert inbox_row()["unread"] is True
    doc=client.get(admin_base+"/document")
    assert doc.status_code==200
    version=doc.json()["filing"]["event_version"]
    assert client.post(admin_base+"/seen",json={"event_version":version}).status_code==403
    assert client.post(admin_base+"/seen",json={"event_version":version},headers=hr_headers).json()["unread"] is False
    assert inbox_row()["unread"] is False
    assert client.post(admin_base+"/authorization",json=dict(auth,permission_verified=False),headers=hr_headers).status_code==400
    response=client.post(admin_base+"/authorization",json=auth,headers=hr_headers)
    assert response.status_code==200,response.text
    assert response.json()["filing"]["status"]=="authorized"
    assert response.json()["filing"]["authorization"]["remarks"]=="Authorized official's decision confirmed by HR."
    from app.filing_attendance import filing_days
    with closing(connect()) as con:
        item = filing_days(con,code,"2026-12-02","2026-12-03","2026-12-01")["2026-12-02"][0]
        assert item["state"]=="scheduled" and not item["actual"]
    headers=employee()
    assert client.get(base+"/pdf").status_code==404
    now[0]=datetime(2026,12,2,16,0)
    plan=client.get("/api/employee-portal/aja/plans/"+ref).json()
    assert plan["status"]=="awaiting_completion" and plan["can_request_cancel"] and not plan["can_cancel"]
    request=client.post(base+"/request-cancellation",json={"reason":"Test meeting cancelled"},headers=headers)
    assert request.status_code==200,request.text
    pending=request.json()["filing"]
    assert pending["status"]=="cancellation_pending" and not pending["can_complete"]
    rid=pending["cancellation_request"]["id"]
    hr_headers=hr()
    assert inbox_row()["unread"] is True
    # An older preview cannot acknowledge a newer employee request.
    assert client.post(admin_base+"/seen",json={"event_version":version},headers=hr_headers).json()["unread"] is True
    latest=client.get(admin_base+"/document").json()["filing"]["event_version"]
    assert latest!=version
    assert client.post(admin_base+"/seen",json={"event_version":latest},headers=hr_headers).json()["unread"] is False
    assert inbox_row()["unread"] is False
    assert client.post(admin_base+"/cancellation-review",json={"request_id":rid,"decision":"confirmed"},headers=hr_headers).status_code==422
    response=client.post(admin_base+"/cancellation-review",json={"request_id":rid,"decision":"confirmed","verified_no_activity":True},headers=hr_headers)
    assert response.status_code==200,response.text
    assert response.json()["filing"]["status"]=="cancelled"
    with closing(connect()) as con:
        assert filing_days(con,code,"2026-12-02","2026-12-03","2026-12-02")=={}
    assert response.json()["filing"]["authorization"]["decision"]=="authorized"
    headers=employee()
    assert client.post(base+"/archive",json={"archived":True},headers=headers).status_code==200
    assert client.get("/api/employee-portal/aja/filings").json()["filings"][0]["archived"] is True
    # Direct future cancellation retains the plan without an HR request.
    future=client.post("/api/employee-portal/aja/plan",json=dict(payload,days=[{"date":"2026-12-03"}]),headers=headers).json()["filing"]
    assert client.post("/api/employee-portal/aja/plans/"+future["reference"]+"/cancel",json={},headers=headers).status_code==200
    with closing(connect()) as con:
        assert con.execute("SELECT COUNT(*) FROM aja_filings WHERE employee_code=?",(code,)).fetchone()[0]==0
        assert con.execute("SELECT COUNT(*) FROM activity_records WHERE employee_code=?",(code,)).fetchone()[0]==0


def test_hr_inbox_event_versions():
    from app.main import admin_aja_inbox_metadata
    plan={"is_plan":True,"status":"pending_authorization"}
    assert admin_aja_inbox_metadata(plan)["unread"] is True
    assert admin_aja_inbox_metadata(dict(plan,status="authorized"),"plan:0")["unread"] is False
    assert admin_aja_inbox_metadata(dict(plan,status="awaiting_completion"),"plan:0")["unread"] is False
    completed={"status":"awaiting_signatures","actual_evidence":[]}
    assert admin_aja_inbox_metadata(completed,"plan:0")["unread"] is True
    assert admin_aja_inbox_metadata(completed,"completed:0")["unread"] is False
    requested=dict(completed,status="cancellation_pending",cancellation_request={"id":3})
    assert admin_aja_inbox_metadata(requested,"completed:0")["unread"] is True
    assert admin_aja_inbox_metadata(dict(requested,status="cancelled"),"completed:3")["unread"] is False
    assert admin_aja_inbox_metadata({"status":"approved"})["unread"] is False
