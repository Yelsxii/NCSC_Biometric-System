"""Planned and actual AJA records remain distinct and employee-owned."""
from contextlib import closing
from datetime import datetime
from app.db import connect
from app.security import hash_password


def test_plan_completion_without_scans(admin, monkeypatch):
    import app.employee_portal as portal
    client, hr = admin
    monkeypatch.setattr(portal, "local_aja_now", lambda: datetime(2026,12,1,16,0))
    monkeypatch.setattr(portal, "build_aja_packet", lambda *args, **kwargs: b"test-pdf")
    monkeypatch.setattr(portal, "render_saved_pdf", lambda pdf: {"pdf":"test", "previews":["test"]})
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
