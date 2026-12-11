"""Employee document portal must not expose HR data or another employee's identity."""
from contextlib import closing

from app.db import connect
from app.security import hash_password


def test_employee_portal_access_boundary(admin):
    client, admin_headers = admin
    # Explicitly sign out HR before testing an employee-only browser.
    assert client.post("/api/logout", headers=admin_headers).status_code == 200
    with closing(connect()) as con, con:
        con.execute("INSERT INTO employees(employee_code,display_name,department) VALUES(?,?,?)",
                    ("test-employee-1", "Test Employee", "Test Division"))
        con.execute("INSERT INTO employees(employee_code,display_name,department) VALUES(?,?,?)",
                    ("test-employee-2", "Other Employee", "Other Division"))
        con.execute("INSERT INTO employee_portal_accounts(employee_code,username,password_hash) VALUES(?,?,?)",
                    ("test-employee-1", "employee-test", hash_password("local-employee-test-password")))
    assert client.get("/api/employee-portal/me").status_code == 401
    login = client.post("/api/employee-portal/login", json={
        "username":"employee-test", "password":"local-employee-test-password"})
    assert login.status_code == 200
    assert login.json()["name"] == "Test Employee"
    assert login.json()["department"] == "Test Division"
    assert client.get("/api/me").status_code == 401
    for path in ("/api/employee-profiles", "/api/employee-profiles/test-employee-2",
                 "/api/employee-register?month=2026-11", "/api/punches",
                 "/api/dtr/monitor?employee_code=test-employee-2&month=2026-11",
                 "/api/device/status"):
        assert client.get(path).status_code == 401, path
    payload = {"days":[{"date":"2026-11-27", "departure":"09:00", "return_time":"11:00"}],
               "origin":"Office", "destination":"Other office", "purpose":"Meeting"}
    assert client.post("/api/employee-portal/aja/file", json=payload).status_code == 403
    forged = dict(payload, name="Other Employee")
    assert client.post("/api/employee-portal/aja/file", json=forged,
                       headers={"X-CSRF-Token":login.json()["csrf"]}).status_code == 422
    with closing(connect()) as con, con:
        con.execute("UPDATE employee_portal_accounts SET enabled=0 WHERE username='employee-test'")
    assert client.get("/api/employee-portal/me").status_code == 401


def test_aja_structured_days():
    import pytest
    from pydantic import ValidationError
    from app.employee_portal import EmployeeAjaInput, format_dates
    common = dict(origin="Office", destination="Venue", purpose="Meeting")
    day = dict(date="2026-11-27", departure="08:00", return_time="16:00")
    other = dict(day, date="2026-11-30", departure="09:00")
    payload = EmployeeAjaInput(days=[other, day], **common)
    assert format_dates([d.date for d in payload.days]) == "Nov 27, 2026; Nov 30, 2026"
    for days in ([day, day], [dict(day, date="2026-02-30")], [dict(day, return_time="07:00")], []):
        with pytest.raises(ValidationError):
            EmployeeAjaInput(days=days, **common)

def test_aja_print_batches_are_deterministic():
    from app.employee_portal import EmployeeAjaInput, aja_print_batches
    common = dict(origin="Office", destination="Venue", purpose="Meeting")
    def batches(dates, different=False):
        days = [dict(date=date, departure="09:00" if different and i == 1 else "08:00",
                     return_time="16:00") for i, date in enumerate(dates)]
        return aja_print_batches(EmployeeAjaInput(days=days, **common).days)
    assert len(batches(["2026-12-16"])) == 1
    assert len(batches(["2026-12-16", "2026-12-18"])) == 2
    assert len(batches(["2026-12-16", "2026-12-17", "2026-12-18"])) == 1
    assert len(batches(["2026-12-16", "2026-12-17", "2026-12-19"])) == 3
    assert len(batches(["2026-12-16", "2026-12-17"], different=True)) == 2
    assert len(batches(["2026-12-31", "2027-01-01"])) == 1


def test_aja_filing_persistence_and_ownership(admin, monkeypatch):
    import app.employee_portal as portal
    client, admin_user = admin
    with closing(connect()) as con, con:
        for code in ("aja-test-1","aja-test-2"):
            con.execute("INSERT INTO employees(employee_code,display_name,department) VALUES(?,?,?)",
                        (code, "Test Employee", "Division"))
            con.execute("""INSERT INTO employee_profiles(employee_code,first_name,last_name,employment_type,position,registered_by)
                VALUES(?,?,?,?,?,(SELECT id FROM users ORDER BY id LIMIT 1))""",
                (code,"Test","Employee","COS","Officer"))
            con.execute("INSERT INTO employee_portal_accounts(employee_code,username,password_hash) VALUES(?,?,?)",
                        (code,code,hash_password("local-test-password")))
    monkeypatch.setattr(portal, "build_aja_packet", lambda *args: b"saved-pdf")
    monkeypatch.setattr(portal, "render_saved_pdf", lambda pdf, **kwargs: {"pdf":"test", "previews":["test"]})
    def login(code):
        response = client.post("/api/employee-portal/login", json={"username":code,"password":"local-test-password"})
        assert response.status_code == 200
        return {"X-CSRF-Token":response.json()["csrf"]}
    headers = login("aja-test-1")
    payload = {"days":[{"date":"2026-12-16","departure":"08:00","return_time":"10:00"}],
               "origin":"Office","destination":"Venue","purpose":"Meeting"}
    first = client.post("/api/employee-portal/aja/file", json=payload, headers=headers)
    assert first.status_code == 200, first.text
    ref = first.json()["filing"]["reference"]
    assert first.json()["filing"]["status"] == "awaiting_signatures"
    retry = client.post("/api/employee-portal/aja/file", json=payload, headers=headers)
    assert retry.json()["already_filed"] is True
    assert retry.json()["filing"]["reference"] == ref
    conflict = client.post("/api/employee-portal/aja/file", json=dict(payload,purpose="Different"), headers=headers)
    assert conflict.status_code == 409
    assert len(client.get("/api/employee-portal/aja/filings").json()["filings"]) == 1
    url = "/api/employee-portal/aja/filings/"+ref+"/document"
    assert client.get(url).status_code == 200
    preview = client.get(url, params={"preview_only":True}).json()
    assert preview["can_export"] is True and "pdf" not in preview
    download = client.get(url.replace("/document","/pdf"))
    assert download.status_code == 200 and ref in download.headers["Content-Disposition"]
    assert "filename*=UTF-8" in download.headers["Content-Disposition"]
    other_headers = login("aja-test-2")
    assert client.get(url).status_code == 404
    assert client.get("/api/employee-portal/aja/filings").json()["filings"] == []
    delete_url = "/api/employee-portal/aja/filings/"+ref+"/delete"
    assert client.post(delete_url, json={}, headers=other_headers).status_code == 404
    headers = login("aja-test-1")
    assert client.post(delete_url, json={}).status_code == 403
    assert client.post(delete_url, json={}, headers=headers).status_code == 200
    assert client.get(url).status_code == 404
    assert client.get("/api/employee-portal/aja/filings/"+ref+"/pdf").status_code == 404
    assert client.get("/api/employee-portal/aja/filings").json()["filings"] == []
    assert client.post(delete_url, json={}, headers=headers).status_code == 200
    with closing(connect()) as con:
        saved = con.execute("""SELECT f.pdf,x.original_fingerprint FROM aja_filings f
            JOIN aja_filing_deletions x ON x.filing_id=f.id WHERE f.reference=?""",(ref,)).fetchone()
        assert saved["pdf"] == b"saved-pdf"
        assert len(saved["original_fingerprint"]) == 64
    refile = client.post("/api/employee-portal/aja/file", json=payload, headers=headers)
    assert refile.status_code == 200, refile.text
    assert refile.json()["filing"]["reference"] != ref
    assert len(client.get("/api/employee-portal/aja/filings").json()["filings"]) == 1
    revised_ref = refile.json()["filing"]["reference"]
    admin_login = client.post("/api/login", json={"username":"workspace-test","password":"local-workspace-test-password"})
    assert admin_login.status_code == 200
    admin_headers = {"X-CSRF-Token":admin_login.json()["csrf"]}
    review_url = "/api/admin/aja/filings/"+revised_ref+"/review"
    assert client.post(review_url,json={"decision":"returned","remarks":"Correct destination."},headers=admin_headers).status_code == 422
    assert client.post(review_url,json={"decision":"disapproved","authorized_decision_verified":True},headers=admin_headers).status_code == 200
    headers = login("aja-test-1")
    reviewed = client.get("/api/employee-portal/aja/filings").json()["filings"][0]
    assert reviewed["status"] == "disapproved"
    assert reviewed["review_remarks"] == ""
    assert client.post("/api/employee-portal/aja/filings/"+revised_ref+"/delete",json={},headers=headers).status_code == 409
    corrected = client.post("/api/employee-portal/aja/file",json=dict(payload,destination="Corrected Venue"),headers=headers)
    assert corrected.status_code == 200, corrected.text
    corrected_ref = corrected.json()["filing"]["reference"]
    assert corrected_ref != revised_ref
    assert {f["status"] for f in client.get("/api/employee-portal/aja/filings").json()["filings"]} == {"disapproved","awaiting_signatures"}
    admin_login = client.post("/api/login",json={"username":"workspace-test","password":"local-workspace-test-password"})
    admin_headers = {"X-CSRF-Token":admin_login.json()["csrf"]}
    review_url = "/api/admin/aja/filings/"+corrected_ref+"/review"
    assert client.post(review_url,json={"decision":"disapproved","remarks":"Authorized denial."},headers=admin_headers).status_code == 422
    assert client.post(review_url,json={"decision":"disapproved","authorized_decision_verified":True},headers=admin_headers).status_code == 200
    headers = login("aja-test-1")
    identical = client.post("/api/employee-portal/aja/file",json=dict(payload,destination="Corrected Venue"),headers=headers)
    assert identical.status_code == 200, identical.text
    assert identical.json()["filing"]["reference"] != corrected_ref
    with closing(connect()) as con:
        assert con.execute("SELECT COUNT(*) FROM aja_filing_reviews").fetchone()[0] == 2
        assert con.execute("SELECT COUNT(*) FROM activity_records WHERE employee_code='aja-test-1'").fetchone()[0] == 0


def test_admin_aja_monitor_reads_active_filings_only(admin, monkeypatch):
    import app.main as main
    client, headers = admin
    monkeypatch.setattr(main, "render_saved_pdf", lambda pdf, **kwargs: {"pdf":"test", "previews":["test"]})
    with closing(connect()) as con, con:
        con.execute("INSERT INTO employees(employee_code,display_name,department) VALUES(?,?,?)",
                    ("aja-monitor-test","Test Employee","Operations"))
        for ref in ("AJA-TEST-ACTIVE","AJA-TEST-DELETED"):
            cur = con.execute("""INSERT INTO aja_filings(employee_code,reference,fingerprint,employee_name,
                position,department,origin,destination,purpose,pdf) VALUES(?,?,?,?,?,?,?,?,?,?)""",
                ("aja-monitor-test",ref,ref,"Test Employee","Officer","Operations","Office","Venue","Meeting",b"saved-pdf"))
            con.execute("INSERT INTO aja_filing_days(filing_id,business_date,departure,return_time) VALUES(?,?,?,?)",
                        (cur.lastrowid,"2026-12-16","08:00","10:00"))
            if ref.endswith("DELETED"):
                con.execute("INSERT INTO aja_filing_deletions(filing_id,original_fingerprint) VALUES(?,?)",
                            (cur.lastrowid,ref))
        con.execute("INSERT INTO employee_portal_accounts(employee_code,username,password_hash) VALUES(?,?,?)",
                    ("aja-monitor-test","aja-monitor-employee",hash_password("local-test-password")))
    base = "/api/admin/aja/filings"
    result = client.get(base)
    assert result.status_code == 200
    assert [item["reference"] for item in result.json()["filings"]] == ["AJA-TEST-ACTIVE"]
    item = result.json()["filings"][0]
    assert item["employee_code"] == "aja-monitor-test"
    assert item["days"] == [{"date":"2026-12-16","departure":"08:00","return_time":"10:00"}]
    assert item["status"] == "awaiting_signatures"
    assert client.get(base+"/AJA-TEST-ACTIVE/document").status_code == 200
    assert "pdf" not in client.get(base+"/AJA-TEST-ACTIVE/document").json()
    assert client.get(base+"/AJA-TEST-ACTIVE/pdf").status_code == 404
    assert client.get(base+"/AJA-TEST-DELETED/document").status_code == 404
    assert client.get(base+"/AJA-TEST-DELETED/pdf").status_code == 404
    review = base+"/AJA-TEST-ACTIVE/review"
    approval = {"decision":"approved","authorized_decision_verified":True}
    assert client.post(review,json=approval).status_code == 403
    assert client.post(review,json={"decision":"approved"},headers=headers).status_code == 422
    assert client.post(review,json={"decision":"returned"},headers=headers).status_code == 422
    assert client.post(base+"/AJA-TEST-DELETED/review",json=approval,headers=headers).status_code == 404
    assert client.post(review,json=approval,headers=headers).json()["filing"]["status"] == "approved"
    assert client.post(review,json=approval,headers=headers).status_code == 409
    assert client.get(base).json()["filings"][0]["status"] == "approved"
    with closing(connect()) as con:
        assert con.execute("SELECT COUNT(*) FROM activity_records WHERE employee_code='aja-monitor-test'").fetchone()[0] == 0
    reviewer = client.post("/api/login",json={"username":"reviewer-test","password":"local-reviewer-test-password"})
    assert reviewer.status_code == 200
    assert client.get(base).status_code == 403
    assert client.post(review,json=approval).status_code == 403
    assert client.post("/api/logout",headers={"X-CSRF-Token":reviewer.json()["csrf"]}).status_code == 200
    assert client.post("/api/employee-portal/login",json={"username":"aja-monitor-employee","password":"local-test-password"}).status_code == 200
    assert client.get(base).status_code == 401
    assert client.get(base+"/AJA-TEST-ACTIVE/document").status_code == 401
    assert client.post(review,json=approval).status_code == 401
    assert client.get("/api/employee-portal/aja/filings").json()["filings"][0]["status"] == "approved"


def test_admin_and_employee_sessions_coexist_and_logout_independently(admin):
    client, admin_headers = admin
    with closing(connect()) as con, con:
        con.execute("INSERT INTO employees(employee_code,display_name,department) VALUES(?,?,?)",
                    ("dual-session-test", "Test Employee", "Test Division"))
        con.execute("INSERT INTO employee_portal_accounts(employee_code,username,password_hash) VALUES(?,?,?)",
                    ("dual-session-test", "dual-session-employee", hash_password("local-employee-test-password")))
    employee_login = client.post("/api/employee-portal/login", json={
        "username":"dual-session-employee", "password":"local-employee-test-password"})
    assert employee_login.status_code == 200
    employee_headers = {"X-CSRF-Token":employee_login.json()["csrf"]}
    assert client.get("/api/me").json()["username"] == "workspace-test"
    employee_me=client.get("/api/employee-portal/me")
    assert employee_me.status_code == 200
    assert employee_me.json()["name"] == "Test Employee"
    assert employee_me.json()["department"] == "Test Division"
    assert employee_me.json()["csrf"] == employee_headers["X-CSRF-Token"]
    assert employee_me.json() == employee_login.json()
    assert not {"username","employee_code","id","role","password_hash"} & employee_me.json().keys()
    assert client.get("/api/me").json()["csrf"] == admin_headers["X-CSRF-Token"]
    # Neither session's CSRF token may authorize actions in the other portal.
    assert client.post("/api/logout", headers=employee_headers).status_code == 403
    assert client.post("/api/employee-portal/logout", headers=admin_headers).status_code == 403
    assert client.post("/api/logout", headers=admin_headers).status_code == 200
    assert client.get("/api/me").status_code == 401
    assert client.get("/api/employee-portal/me").status_code == 200
    login = client.post("/api/login",json={"username":"workspace-test","password":"local-workspace-test-password"})
    assert login.status_code == 200
    assert client.get("/api/employee-portal/me").status_code == 200
    assert client.post("/api/employee-portal/logout", headers=employee_headers).status_code == 200
    assert client.get("/api/employee-portal/me").status_code == 401
    assert client.get("/api/me").status_code == 200


def test_legacy_review_constraint_migration_preserves_history(admin):
    from app.db import initialize
    with closing(connect()) as con, con:
        con.execute("INSERT INTO employees(employee_code,display_name) VALUES('legacy-review-test','Test Employee')")
        filing = con.execute("""INSERT INTO aja_filings(employee_code,reference,fingerprint,employee_name,
            position,department,origin,destination,purpose,pdf) VALUES(?,?,?,?,?,?,?,?,?,?)""",
            ("legacy-review-test","AJA-LEGACY-TEST","legacy-test","Test Employee","Officer","Division","Office","Venue","Meeting",b"saved-pdf")).lastrowid
        con.execute("DROP TABLE aja_filing_reviews")
        con.execute("""CREATE TABLE aja_filing_reviews (
            filing_id INTEGER PRIMARY KEY REFERENCES aja_filings(id),
            decision TEXT NOT NULL CHECK(decision IN ('approved','returned','disapproved')),
            remarks TEXT NOT NULL DEFAULT '',
            authorized_decision_verified INTEGER NOT NULL CHECK(authorized_decision_verified IN (0,1)),
            reviewed_by INTEGER NOT NULL REFERENCES users(id),
            reviewed_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
            original_fingerprint TEXT NOT NULL,
            CHECK(decision='returned' OR authorized_decision_verified=1),
            CHECK(decision='approved' OR length(trim(remarks))>0))""")
        con.execute("""INSERT INTO aja_filing_reviews(filing_id,decision,remarks,authorized_decision_verified,
            reviewed_by,original_fingerprint) VALUES(?,'returned','Existing remark',0,
            (SELECT id FROM users WHERE role='admin' LIMIT 1),'legacy-test')""",(filing,))
        before=tuple(con.execute("SELECT * FROM aja_filing_reviews").fetchone())
    initialize()
    initialize()
    with closing(connect()) as con:
        assert tuple(con.execute("SELECT * FROM aja_filing_reviews").fetchone()) == before
        assert "CHECK(decision<>'returned' OR length(trim(remarks))>0)" in con.execute(
            "SELECT sql FROM sqlite_master WHERE name='aja_filing_reviews'").fetchone()[0]


def test_approved_filing_cancellation_preserves_review_and_allows_refile(admin, monkeypatch):
    from datetime import datetime
    import app.employee_portal as portal
    client, admin_headers = admin
    monkeypatch.setattr(portal, "local_aja_now", lambda: datetime(2026, 12, 1, 9, 0))
    monkeypatch.setattr(portal, "build_aja_packet", lambda *args: b"saved-pdf")
    monkeypatch.setattr(portal, "render_saved_pdf", lambda pdf, **kwargs: {"pdf":"test", "previews":["test"]})
    with closing(connect()) as con, con:
        for code in ("cancel-test-1","cancel-test-2"):
            con.execute("INSERT INTO employees(employee_code,display_name,department) VALUES(?,?,?)",(code,"Test Employee","Division"))
            con.execute("""INSERT INTO employee_profiles(employee_code,first_name,last_name,employment_type,position,registered_by)
                VALUES(?,?,?,?,?,(SELECT id FROM users ORDER BY id LIMIT 1))""",(code,"Test","Employee","COS","Officer"))
            con.execute("INSERT INTO employee_portal_accounts(employee_code,username,password_hash) VALUES(?,?,?)",(code,code,hash_password("local-test-password")))
    def login(code):
        return {"X-CSRF-Token":client.post("/api/employee-portal/login",json={"username":code,"password":"local-test-password"}).json()["csrf"]}
    headers=login("cancel-test-1")
    payload={"days":[{"date":"2026-12-01","departure":"11:00","return_time":"12:00"}],"origin":"Office","destination":"Venue","purpose":"Meeting"}
    base="/api/employee-portal/aja/filings/"
    first=client.post("/api/employee-portal/aja/file",json=payload,headers=headers)
    assert first.status_code==200, first.text
    ref=first.json()["filing"]["reference"]
    review="/api/admin/aja/filings/"+ref+"/review"
    assert client.post(review,json={"decision":"approved","authorized_decision_verified":True},headers=admin_headers).status_code==200
    assert client.get(base+ref+"/document").json()["filing"]["can_cancel"]
    assert client.post(base+ref+"/cancel",json={}).status_code==403
    other=login("cancel-test-2")
    assert client.post(base+ref+"/cancel",json={},headers=other).status_code==404
    headers=login("cancel-test-1")
    monkeypatch.setattr(portal, "local_aja_now", lambda: datetime(2026,12,1,11,1))
    assert client.post(base+ref+"/cancel",json={},headers=headers).status_code==409
    monkeypatch.setattr(portal, "local_aja_now", lambda: datetime(2026,12,1,9,0))
    result=client.post(base+ref+"/cancel",json={},headers=headers)
    assert result.status_code==200, result.text
    assert result.json()["filing"]["status"]=="cancelled"
    assert client.post(base+ref+"/cancel",json={},headers=headers).status_code==200
    assert client.get(base+ref+"/pdf").status_code==404
    assert "pdf" not in client.get(base+ref+"/document").json()
    filings=client.get("/api/admin/aja/filings").json()["filings"]
    assert next(f for f in filings if f["reference"]==ref)["status"]=="cancelled"
    with closing(connect()) as con:
        assert con.execute("SELECT decision FROM aja_filing_reviews").fetchone()[0]=="approved"
        assert con.execute("SELECT COUNT(*) FROM aja_filing_cancellations").fetchone()[0]==1
        assert con.execute("SELECT pdf FROM aja_filings WHERE reference=?",(ref,)).fetchone()[0]==b"saved-pdf"
        assert con.execute("SELECT COUNT(*) FROM activity_records WHERE employee_code='cancel-test-1'").fetchone()[0]==0
    again=client.post("/api/employee-portal/aja/file",json=payload,headers=headers)
    assert again.status_code==200, again.text
    assert again.json()["filing"]["reference"]!=ref
    archive_url=base+ref+"/archive"
    assert client.post(archive_url,json={"archived":True}).status_code==403
    assert client.post(base+again.json()["filing"]["reference"]+"/archive",json={"archived":True},headers=headers).status_code==409
    other=login("cancel-test-2")
    assert client.post(archive_url,json={"archived":True},headers=other).status_code==404
    headers=login("cancel-test-1")
    assert client.post(archive_url,json={"archived":True},headers=headers).status_code==200
    personal=client.get("/api/employee-portal/aja/filings").json()["filings"]
    assert next(f for f in personal if f["reference"]==ref)["archived"] is True
    assert client.get(base+ref+"/document").status_code==200
    assert client.get(base+ref+"/pdf").status_code==404
    hr=client.get("/api/admin/aja/filings").json()["filings"]
    assert next(f for f in hr if f["reference"]==ref)["status"]=="cancelled"
    assert client.post(archive_url,json={"archived":False},headers=headers).status_code==200
    personal=client.get("/api/employee-portal/aja/filings").json()["filings"]
    assert next(f for f in personal if f["reference"]==ref)["archived"] is False
    with closing(connect()) as con:
        assert con.execute("SELECT COUNT(*) FROM aja_filing_cancellations").fetchone()[0]==1
        assert con.execute("SELECT COUNT(*) FROM aja_employee_filing_archive").fetchone()[0]==0
        assert con.execute("SELECT pdf FROM aja_filings WHERE reference=?",(ref,)).fetchone()[0]==b"saved-pdf"


def test_late_cancellation_request_hr_decision(admin, monkeypatch):
    from datetime import datetime
    import app.employee_portal as portal
    client, admin_headers = admin
    monkeypatch.setattr(portal, "local_aja_now", lambda: datetime(2026,12,1,9,0))
    monkeypatch.setattr(portal, "build_aja_packet", lambda *args: b"saved-pdf")
    monkeypatch.setattr(portal, "render_saved_pdf", lambda pdf, **kwargs: {"pdf":"test","previews":["test"]})
    with closing(connect()) as con, con:
        for code in ("late-test-1","late-test-2"):
            con.execute("INSERT INTO employees(employee_code,display_name,department) VALUES(?,?,?)",(code,"Test Employee","Division"))
            con.execute("""INSERT INTO employee_profiles(employee_code,first_name,last_name,employment_type,position,registered_by)
                VALUES(?,?,?,?,?,(SELECT id FROM users ORDER BY id LIMIT 1))""",(code,"Test","Employee","COS","Officer"))
            con.execute("INSERT INTO employee_portal_accounts(employee_code,username,password_hash) VALUES(?,?,?)",(code,code,hash_password("local-test-password")))
    def login(code):
        return {"X-CSRF-Token":client.post("/api/employee-portal/login",json={"username":code,"password":"local-test-password"}).json()["csrf"]}
    headers=login("late-test-1")
    payload={"days":[{"date":"2026-11-30","departure":"11:00","return_time":"12:00"}],"origin":"Office","destination":"Venue","purpose":"Meeting"}
    first=client.post("/api/employee-portal/aja/file",json=payload,headers=headers)
    assert first.status_code==200, first.text
    ref=first.json()["filing"]["reference"]
    base="/api/employee-portal/aja/filings/"+ref
    hr="/api/admin/aja/filings/"+ref
    request_url=base+"/request-cancellation"
    assert client.post(request_url,json={"reason":"Did not proceed"},headers=headers).status_code==409
    assert client.post(hr+"/review",json={"decision":"approved","authorized_decision_verified":True},headers=admin_headers).status_code==200
    assert client.post(base+"/cancel",json={},headers=headers).status_code==409
    assert client.post(request_url,json={"reason":"  "},headers=headers).status_code==422
    assert client.post(request_url,json={"reason":"Did not proceed"}).status_code==403
    other=login("late-test-2")
    assert client.post(request_url,json={"reason":"Did not proceed"},headers=other).status_code==404
    headers=login("late-test-1")
    submitted=client.post(request_url,json={"reason":"Activity cancelled"},headers=headers)
    assert submitted.status_code==200, submitted.text
    filing=submitted.json()["filing"]
    assert filing["status"]=="cancellation_pending"
    assert not filing["can_cancel"] and not filing["can_request_cancel"]
    rid=filing["cancellation_request"]["id"]
    assert client.post(request_url,json={"reason":"Duplicate"},headers=headers).json()["filing"]["cancellation_request"]["id"]==rid
    assert client.post(hr+"/cancellation-review",json={"request_id":rid,"decision":"confirmed"},headers=admin_headers).status_code==422
    assert client.post(hr+"/cancellation-review",json={"request_id":rid,"decision":"confirmed","verified_no_activity":True},headers=headers).status_code==403
    assert client.post(hr+"/cancellation-review",json={"request_id":rid,"decision":"declined"},headers=admin_headers).json()["filing"]["status"]=="approved"
    second=client.post(request_url,json={"reason":"Activity did not happen"},headers=headers).json()["filing"]
    new_id=second["cancellation_request"]["id"]
    assert new_id!=rid
    assert client.post(hr+"/cancellation-review",json={"request_id":rid,"decision":"confirmed","verified_no_activity":True},headers=admin_headers).status_code==409
    result=client.post(hr+"/cancellation-review",json={"request_id":new_id,"decision":"confirmed","verified_no_activity":True},headers=admin_headers)
    assert result.status_code==200, result.text
    assert result.json()["filing"]["status"]=="cancelled"
    assert client.get(base+"/pdf").status_code==404
    assert client.get(base+"/document").json()["filing"]["status"]=="cancelled"
    assert client.post("/api/employee-portal/aja/file",json=payload,headers=headers).status_code==200
    with closing(connect()) as con:
        assert con.execute("SELECT decision FROM aja_filing_reviews").fetchone()[0]=="approved"
        assert [r[0] for r in con.execute("SELECT decision FROM aja_cancellation_requests ORDER BY id")]==["declined","confirmed"]
        assert con.execute("SELECT COUNT(*) FROM aja_filing_cancellations").fetchone()[0]==1
        assert con.execute("SELECT COUNT(*) FROM activity_records WHERE employee_code='late-test-1'").fetchone()[0]==0


def test_travel_submission_history_and_hr_review(admin):
    client, headers = admin
    with closing(connect()) as con, con:
        con.execute("INSERT INTO employees(employee_code,display_name,department) VALUES('travel-test','Travel Test','Operations')")
        con.execute("INSERT INTO employee_portal_accounts(employee_code,username,password_hash) VALUES(?,?,?)",
                    ("travel-test","travel-test",hash_password("local-travel-test-password")))
    # Use the established employee identity boundary; incomplete profile must be rejected.
    assert client.post("/api/logout",headers=headers).status_code == 200
    login = client.post("/api/employee-portal/login",json={"username":"travel-test","password":"local-travel-test-password"})
    assert login.status_code == 200
    eheaders = {"X-CSRF-Token":login.json()["csrf"]}
    base = "/api/employee-portal/travel/orders"
    payload = {"order_number":"RO 1 2026/12/10","start_date":"2026-12-17","end_date":"2026-12-19","destination":"Venue","purpose":"Meeting"}
    assert client.post(base,json=payload).status_code == 403
    assert client.post(base,json=payload,headers=eheaders).status_code == 400
    assert client.post(base,json=dict(payload,end_date="2026-12-16"),headers=eheaders).status_code == 422
    assert client.post(base,json=dict(payload,employee_code="other"),headers=eheaders).status_code == 422
    assert client.get(base).json() == {"orders":[]}
    assert client.get("/api/admin/travel/orders").status_code == 401

    with closing(connect()) as con, con:
        con.execute("""INSERT INTO employee_profiles(employee_code,first_name,last_name,employment_type,position,registered_by)
            VALUES(?,?,?,?,?,(SELECT id FROM users ORDER BY id LIMIT 1))""",
            ("travel-test","Travel","Test","COS","Officer"))
        con.execute("INSERT INTO employees(employee_code,display_name,department) VALUES('travel-other','Other Employee','Operations')")
        con.execute("INSERT INTO employee_portal_accounts(employee_code,username,password_hash) VALUES(?,?,?)",
                    ("travel-other","travel-other",hash_password("local-travel-test-password")))
    for invalid_number, message in (
        ("RO 1 t", "Enter a four-digit year."),
        ("RO 1 26-12-58", "Enter a four-digit year."),
        ("RO 1 2101-12-58", "Enter a year from 1900 to 2100."),
        ("RO 1 2026", "Enter the month."),
        ("RO 1 2026-13-58", "Enter a valid month from 01 to 12."),
        ("RO 1 2026-00-58", "Enter a valid month from 01 to 12."),
        ("RO 1 2026-12", "Enter the sequence number."),
        ("RO 1 2026-12-", "Enter the sequence number."),
        ("RO 1 2026-12-00", "The sequence number must be greater than zero."),
        ("RO 1 2026-12-000", "The sequence number must be greater than zero."),
        ("RO 1 2026-12-abc", "The sequence number must contain digits only."),
        ("RO 1 2026-12-1.5", "The sequence number must contain digits only."),
        ("RO 1 2026-12-1-2", "Use the format YYYY-MM-NO."),
    ):
        invalid = client.post(base,json=dict(payload,order_number=invalid_number),headers=eheaders)
        assert invalid.status_code == 422
        assert any(message in item["msg"] for item in invalid.json()["detail"])
    created = client.post(base,json=payload,headers=eheaders)
    assert created.status_code == 200, created.text
    order = created.json()["order"]
    assert order["order_number"] == "RO 1 2026-12-10"
    ref = order["reference"]
    assert order["status"] == "pending"
    assert order["start_date"] == "2026-12-17"
    assert client.post(base,json=payload,headers=eheaders).json()["already_filed"] is True
    assert len(client.get(base).json()["orders"]) == 1
    other = client.post("/api/employee-portal/login",json={"username":"travel-other","password":"local-travel-test-password"})
    assert other.status_code == 200
    assert client.get(base).json() == {"orders":[]}
    assert client.post(base+"/"+ref+"/cancel",json={},headers={"X-CSRF-Token":other.json()["csrf"]}).status_code == 404
    hr = client.post("/api/login",json={"username":"workspace-test","password":"local-workspace-test-password"})
    assert hr.status_code == 200
    hr_headers = {"X-CSRF-Token":hr.json()["csrf"]}
    assert client.get("/api/admin/travel/orders").json()["orders"][0]["reference"] == ref
    archive = "/api/admin/travel/orders/"+ref+"/archive"
    assert client.post(archive,json={"archived":True},headers=hr_headers).status_code == 409
    review = "/api/admin/travel/orders/"+ref+"/review"
    assert client.post(review,json={"decision":"approved"},headers=hr_headers).status_code == 400
    assert client.post(review,json={"decision":"approved","issued_order_verified":True}).status_code == 403
    verified = client.post(review,json={"decision":"approved","issued_order_verified":True},headers=hr_headers)
    assert verified.status_code == 200, verified.text
    assert verified.json()["order"]["status"] == "approved"
    assert client.post(archive,json={"archived":True}).status_code == 403
    assert client.post(archive,json={"archived":True},headers=hr_headers).json() == {"archived":True}
    archived = client.get("/api/admin/travel/orders").json()["orders"][0]
    assert archived["archived"] is True and archived["status"] == "approved"
    assert client.post(archive,json={"archived":False},headers=hr_headers).json() == {"archived":False}
    assert client.get("/api/admin/travel/orders").json()["orders"][0]["archived"] is False
    assert client.post(archive,json={"archived":True},headers=hr_headers).status_code == 200
    assert client.post(review,json={"decision":"disapproved"},headers=hr_headers).status_code == 409
    assert client.post("/api/logout",headers=hr_headers).status_code == 200
    own = client.post("/api/employee-portal/login",json={"username":"travel-test","password":"local-travel-test-password"})
    eheaders = {"X-CSRF-Token":own.json()["csrf"]}
    assert client.get(base).json()["orders"][0]["status"] == "approved"
    assert client.get(base).json()["orders"][0]["archived"] is False
    assert client.post(archive,json={"archived":False},headers=eheaders).status_code == 401
    assert client.post(base+"/"+ref+"/cancel",json={},headers=eheaders).status_code == 409
    second_response = client.post(base,json=dict(payload,order_number="RO 1 2026-12-58"),headers=eheaders)
    assert second_response.status_code == 200, second_response.text
    second = second_response.json()["order"]
    assert second["order_number"] == "RO 1 2026-12-58"
    third_response = client.post(base,json=dict(payload,order_number="RO 1 2026/3/011"),headers=eheaders)
    assert third_response.status_code == 200, third_response.text
    assert third_response.json()["order"]["order_number"] == "RO 1 2026-03-011"
    assert client.post(base+"/"+second["reference"]+"/cancel",json={},headers=eheaders).json()["order"]["status"] == "cancelled"
    with closing(connect()) as con:
        assert con.execute("SELECT COUNT(*) FROM activity_records WHERE employee_code='travel-test'").fetchone()[0] == 0


def test_hr_archive_requires_resolved_filing_and_is_independent(admin):
    client, headers = admin
    with closing(connect()) as con, con:
        con.execute("INSERT INTO employees(employee_code,display_name,department) VALUES('hr-archive-test','Archive Test','Operations')")
        con.execute("""INSERT INTO aja_plans(reference,employee_code,employee_name,position,department,
            origin,destination,purpose,schedule_json) VALUES(?,?,?,?,?,?,?,?,?)""",
            ("AJA-HR-ARCHIVE","hr-archive-test","Archive Test","Officer","Operations","Office","Venue","Meeting",
             '[{"date":"2099-01-01","departure":"09:00","return_time":"11:00"}]'))
    base = "/api/admin/aja/filings"
    route = base + "/AJA-HR-ARCHIVE/archive"
    assert client.post(route,json={"archived":True}).status_code == 403
    assert client.post(route,json={"archived":True},headers=headers).status_code == 409
    with closing(connect()) as con, con:
        con.execute("UPDATE aja_plans SET cancelled_at=CURRENT_TIMESTAMP WHERE reference='AJA-HR-ARCHIVE'")
    assert client.post(route,json={"archived":True},headers=headers).json() == {"archived":True}
    assert client.get(base).json()["filings"][0]["archived"] is True
    with closing(connect()) as con:
        assert con.execute("SELECT COUNT(*) FROM aja_plan_archive").fetchone()[0] == 0
    assert client.post(route,json={"archived":False},headers=headers).json() == {"archived":False}
    assert client.get(base).json()["filings"][0]["archived"] is False
