"""Leave pilot: ownership, CSRF, state transitions and no attendance mutation."""
from contextlib import closing

from app.db import connect
from app.security import hash_password


def test_leave_filing_and_hr_review(admin,monkeypatch):
    client, admin_headers = admin
    with closing(connect()) as con, con:
        for code in ("leave-test-1", "leave-test-2"):
            con.execute("INSERT INTO employees(employee_code,display_name,department) VALUES(?,?,?)",
                        (code, "Test Employee", "Test Division"))
            con.execute("""INSERT INTO employee_profiles(employee_code,first_name,last_name,employment_type,position,registered_by)
                VALUES(?,?,?,?,?,(SELECT id FROM users ORDER BY id LIMIT 1))""",
                (code,"Test","Employee","Permanent","Officer"))
            con.execute("INSERT INTO employee_portal_accounts(employee_code,username,password_hash) VALUES(?,?,?)",
                        (code,code,hash_password("local-test-password")))
        before = list(map(tuple, con.execute("SELECT * FROM punches")))
    def login(code):
        r = client.post("/api/employee-portal/login",json={"username":code,"password":"local-test-password"})
        assert r.status_code == 200
        return {"X-CSRF-Token":r.json()["csrf"]}
    employee = "/api/employee-portal/leave/applications"
    hr = "/api/leave/applications"
    payload = {"leave_type":"Vacation Leave","start_date":"2026-12-09","end_date":"2026-12-11",
               "detail_option":"Within the Philippines","details":"Private sample","commutation":"not_requested"}
    headers = login("leave-test-1")
    quote=client.get("/api/employee-portal/leave/computation",params={
        "leave_type":"Vacation Leave","start_date":"2026-12-23","end_date":"2026-12-28"})
    assert quote.status_code==200,quote.text
    assert quote.json()["working_days"]==2
    assert quote.json()["calendar_days"]==6
    assert client.post(employee,json=payload).status_code == 403
    assert client.post(employee,json=dict(payload,employee_code="leave-test-2"),headers=headers).status_code == 422
    assert client.post(employee,json=dict(payload,session="am"),headers=headers).status_code == 422
    r = client.post(employee,json=payload,headers=headers)
    assert r.status_code == 201, r.text
    ref = r.json()["reference"]
    assert r.json()["estimated_weekdays"] == 3
    assert r.json()["calculation"]["working_days"] == 3
    assert r.json()["calculation"]["version"] != "legacy"
    assert r.json()["status"] == "pending"
    assert client.post(employee+"/"+ref+"/archive",json={"archived":True},headers=headers).status_code==409
    assert client.post(hr+"/"+ref+"/archive",json={"archived":True},headers=admin_headers).status_code==409
    monkeypatch.setattr("app.employee_portal.build_leave_pdf",lambda row:(b"sample-pdf",[]))
    monkeypatch.setattr("app.employee_portal._render_pdf_images",lambda *args: ["front","back"])
    document=employee+"/"+ref+"/document"
    pending=client.get(document).json()
    assert pending["can_export"] is True and "pdf" not in pending
    assert client.get(document,params={"download_ready":True}).json()["pdf"] == "c2FtcGxlLXBkZg=="
    assert client.get(document,params={"print_ready":True}).json()["previews"] == ["front","back"]
    assert client.post(employee,json=payload,headers=headers).status_code == 409
    assert "details" not in client.get(employee).json()["applications"][0]
    assert client.get(employee+"/"+ref).json()["details"] == "Private sample"
    second_headers = login("leave-test-2")
    assert client.get(employee+"/"+ref).status_code == 404
    assert client.post(employee+"/"+ref+"/cancel",json={},headers=second_headers).status_code == 404
    assert client.get(employee).json()["applications"] == []
    # The HR session remains separately authenticated.
    assert client.get(hr+"/"+ref).status_code == 200
    action = hr+"/"+ref+"/review"
    # Validate authorization using an otherwise valid request, so schema errors
    # cannot mask the missing CSRF token.
    assert client.post(action,json={"action":"recommend","recommendation_verified":True}).status_code == 403
    assert client.post(action,json={"action":"record_approved"},headers=admin_headers).status_code == 422
    assert client.post(action,json={"action":"recommend"},headers=admin_headers).status_code == 422
    assert client.post(action,json={"action":"recommend_disapproval","recommendation_verified":True},headers=admin_headers).status_code == 422
    assert client.post(action,json={"action":"recommend","recommendation_verified":True},headers=admin_headers).json()["status"] == "recommended"
    assert client.get(hr+"/"+ref).json()["recommendation"] == "recommend"
    assert client.post(action,json={"action":"record_disapproved"},headers=admin_headers).status_code == 422
    assert client.post(action,json={"action":"record_approved"},headers=admin_headers).status_code == 422
    assert client.post(action,json={"action":"record_approved","signed_decision_verified":True},headers=admin_headers).json()["status"] == "approval_recorded"
    headers = login("leave-test-1")
    assert client.get(document).json()["can_export"] is True
    assert "pdf" not in client.get(document).json()
    assert client.get(document,params={"download_ready":True}).json()["pdf"] == "c2FtcGxlLXBkZg=="
    assert client.get(document,params={"print_ready":True}).json()["previews"] == ["front","back"]
    assert client.post(employee+"/"+ref+"/cancel",json={"expected_status":"pending"},headers=headers).status_code==409
    requested=client.post(employee+"/"+ref+"/cancel",json={"expected_status":"approval_recorded"},headers=headers)
    assert requested.status_code==200,requested.text
    assert requested.json()["cancellation_requested"] is True
    assert requested.json()["status"]=="approval_recorded"
    assert client.get(document).json()["can_export"] is False
    for mode in ("print_ready","download_ready"):
        assert client.get(document,params={mode:True}).status_code==409
    assert client.post(employee+"/"+ref+"/cancel",json={"expected_status":"approval_recorded"},headers=headers).json()["cancellation_requested"] is True
    assert client.post(action,json={"action":"confirm_utilization","utilization_verified":True},headers=admin_headers).status_code==409
    assert client.post(action,json={"action":"approve_cancellation","utilization_verified":True},headers=admin_headers).json()["status"]=="cancelled"
    second = dict(payload,start_date="2026-12-14",end_date="2026-12-14",session="am")
    r = client.post(employee,json=second,headers=headers)
    assert r.status_code == 201
    assert r.json()["estimated_weekdays"] == 0.5
    pending_ref=r.json()["reference"]
    for _ in range(2):
        response=client.post(employee+"/"+pending_ref+"/cancel",json={"expected_status":"pending"},headers=headers)
        assert response.status_code==200,response.text
        assert response.json()["status"]=="cancelled"
    with closing(connect()) as con:
        assert con.execute("SELECT COUNT(*) FROM leave_application_events WHERE reference=? AND action='cancelled'",(pending_ref,)).fetchone()[0]==1
    with closing(connect()) as con:
        assert list(map(tuple,con.execute("SELECT * FROM punches"))) == before
        assert con.execute("SELECT COUNT(*) FROM leave_application_events WHERE reference=?",(ref,)).fetchone()[0] == 5

    cancelled_ref=r.json()["reference"]
    path=employee+"/"+cancelled_ref+"/archive"
    assert client.post(path,json={"archived":True},headers=headers).json()["archived"] is True
    assert next(x for x in client.get(employee).json()["applications"] if x["reference"]==cancelled_ref)["archived"] is True
    assert next(x for x in client.get(hr).json()["applications"] if x["reference"]==cancelled_ref)["archived"] is False
    assert client.post(hr+"/"+cancelled_ref+"/archive",json={"archived":True},headers=admin_headers).json()["archived"] is True
    assert client.post(path,json={"archived":False},headers=headers).json()["archived"] is False
    assert next(x for x in client.get(hr).json()["applications"] if x["reference"]==cancelled_ref)["archived"] is True

    # Notes on a type without a printed text slot are stored only in the
    # authenticated application detail, not the list or attendance records.
    note_payload={"leave_type":"Rehabilitation Privilege","start_date":"2026-12-15","end_date":"2026-12-15",
                  "details":"Optional test note","commutation":"not_requested","rehabilitation_accident_date":"2026-12-14"}
    note_response=client.post(employee,json=note_payload,headers=headers)
    assert note_response.status_code==201,note_response.text
    note_ref=note_response.json()["reference"]
    assert client.get(employee+"/"+note_ref).json()["details"]=="Optional test note"
    assert client.get(hr+"/"+note_ref).json()["details"]=="Optional test note"
    assert "details" not in next(x for x in client.get(employee).json()["applications"] if x["reference"]==note_ref)

    # A signed final decision can now be recorded directly from pending.
    # No synthetic recommendation, no credit deduction, and no repeated approval.
    direct=hr+"/"+note_ref+"/review"
    assert client.post(direct,json={"action":"record_approved","recommendation_verified":True},headers=admin_headers).status_code==422
    decision={"action":"record_approved","signed_decision_verified":True,"supporting_documents_verified":True}
    assert client.post(direct,json=decision,headers=admin_headers).json()["status"]=="approval_recorded"
    assert client.get(hr+"/"+note_ref).json()["recommendation"] is None
    assert client.post(direct,json=decision,headers=admin_headers).status_code==409
    with closing(connect()) as con:
        assert [x[0] for x in con.execute("SELECT action FROM leave_application_events WHERE reference=? ORDER BY id",(note_ref,))]==["submitted","supporting_documents_verified","record_approved"]
    declined=client.post(employee,json=dict(note_payload,start_date="2026-12-16",end_date="2026-12-16"),headers=headers)
    assert declined.status_code==201,declined.text
    route=hr+"/"+declined.json()["reference"]+"/review"
    reject=dict(decision,action="record_disapproved")
    assert client.post(route,json={"action":"record_disapproved"},headers=admin_headers).status_code==422
    assert client.post(route,json=reject,headers=admin_headers).json()["status"]=="disapproval_recorded"
    declined_document=employee+"/"+declined.json()["reference"]+"/document"
    assert client.get(declined_document).json()["can_export"] is False
    assert client.get(declined_document,params={"download_ready":True}).status_code==409



def test_seven_day_cancellation_is_review_reminder_only(admin,monkeypatch):
    from datetime import datetime, timezone
    from app.leave_management import sweep_leave_cancellations, lifecycle
    with closing(connect()) as con, con:
        con.execute("INSERT INTO employees(employee_code,display_name,department) VALUES('grace-test','Test','Test')")
        for ref,start,requested,extra in (
            ("GRACE-FUTURE","2027-01-20","2027-01-01 12:00:00",None),
            ("GRACE-EARLY","2027-01-20","2027-01-01 12:00:01",None),
            ("GRACE-STARTED","2027-01-08","2027-01-01 12:00:00",None),
            ("GRACE-DECLINED","2027-01-20","2027-01-01 12:00:00","cancellation_declined"),
            ("GRACE-USED","2027-01-20","2027-01-01 12:00:00","utilization_confirmed"),
        ):
            con.execute("""INSERT INTO leave_applications(reference,employee_code,employee_name,position,department,
                leave_type,start_date,end_date,session,commutation,estimated_weekdays,status)
                VALUES(?,'grace-test','Test','Officer','Test','Vacation Leave',?,?,'full','not_requested',1,'approval_recorded')""",
                (ref,start,start))
            con.execute("INSERT INTO leave_application_events(reference,actor_kind,actor_id,action) VALUES(?,'hr',1,'record_approved')",(ref,))
            con.execute("INSERT INTO leave_application_events(reference,actor_kind,actor_id,action,created_at) VALUES(?,'employee',1,'cancellation_requested',?)",(ref,requested))
            if extra:
                con.execute("INSERT INTO leave_application_events(reference,actor_kind,actor_id,action) VALUES(?,'hr',1,?)",(ref,extra))
        punches=con.execute("SELECT COUNT(*) FROM punches").fetchone()[0]
        credits=con.execute("SELECT COUNT(*) FROM leave_credit_entries").fetchone()[0]
    now=datetime(2027,1,8,12,tzinfo=timezone.utc)
    from app import leave_management as lm
    class FrozenDateTime(datetime):
        @classmethod
        def now(cls, tz=None):
            return now.astimezone(tz) if tz else now.replace(tzinfo=None)
    monkeypatch.setattr(lm,"datetime",FrozenDateTime)
    assert sweep_leave_cancellations(now)==0
    assert sweep_leave_cancellations(now)==0
    with closing(connect()) as con:
        statuses=dict(con.execute("SELECT reference,status FROM leave_applications WHERE employee_code='grace-test'"))
        assert all(v=="approval_recorded" for v in statuses.values())
        for ref, overdue, requested in (("GRACE-FUTURE",True,True),("GRACE-EARLY",False,True),
                ("GRACE-STARTED",True,True),("GRACE-DECLINED",False,False),("GRACE-USED",False,False)):
            row=con.execute("SELECT * FROM leave_applications WHERE reference=?",(ref,)).fetchone()
            state=lifecycle(con,row)
            assert state["cancellation_requested"] is requested
            assert not state["cancellation_overdue"]
            assert not state["cancellation_auto_eligible"]
            assert not state["auto_cancelled_at"] and not state["cancelled_after_approval"]
            if requested:
                assert not state["can_cancel"] and not state["can_confirm_utilization"]
        assert con.execute("SELECT COUNT(*) FROM leave_auto_cancellations").fetchone()[0]==0
        assert con.execute("SELECT COUNT(*) FROM punches").fetchone()[0]==punches
        assert con.execute("SELECT COUNT(*) FROM leave_credit_entries").fetchone()[0]==credits


def test_deferred_leave_closes_original_without_credit_or_attendance_changes(admin):
    from app.leave_management import LeaveReview, review_leave, get_leave
    from fastapi import HTTPException
    import pytest
    client, headers=admin
    with closing(connect()) as con, con:
        actor=con.execute("SELECT id FROM users ORDER BY id LIMIT 1").fetchone()[0]
        con.execute("INSERT INTO employees(employee_code,display_name,department) VALUES('defer-test','Test','Test')")
        for ref,status in (("DEFER-PAST","approval_recorded"),("DEFER-FUTURE","approval_recorded"),("DEFER-USED","approval_recorded"),("DEFER-PENDING","pending"),("DEFER-CANCEL","approval_recorded")):
            start="2020-01-06" if ref=="DEFER-PAST" else "2099-01-05"
            con.execute("""INSERT INTO leave_applications(reference,employee_code,employee_name,position,department,leave_type,start_date,end_date,session,commutation,estimated_weekdays,status)
                VALUES(?,'defer-test','Test','Officer','Test','Mandatory/Forced Leave',?,?,'full','not_requested',1,?)""",(ref,start,start,status))
            if status=="approval_recorded":
                con.execute("INSERT INTO leave_application_events(reference,actor_kind,actor_id,action) VALUES(?,'hr',?,'record_approved')",(ref,actor))
        con.execute("INSERT INTO leave_application_events(reference,actor_kind,actor_id,action) VALUES('DEFER-USED','hr',?,'utilization_confirmed')",(actor,))
        con.execute("INSERT INTO leave_application_events(reference,actor_kind,actor_id,action) VALUES('DEFER-CANCEL','employee',1,'cancellation_requested')")
        before={table:list(map(tuple,con.execute("SELECT * FROM "+table))) for table in ("leave_credit_entries","leave_forced_certifications","punches")}
    payload=LeaveReview(action="defer_leave",utilization_verified=True)
    for ref in ("DEFER-PAST",):
        saved=review_leave(ref,payload,actor)
        assert saved["status"]=="deferred" and saved["deferred_at"] and not saved["can_defer"] and not saved["can_cancel"] and not saved["can_confirm_utilization"]
        assert not saved["utilization_confirmed"]
    assert not get_leave("DEFER-FUTURE")["can_defer"]
    for ref in ("DEFER-PAST","DEFER-FUTURE","DEFER-USED","DEFER-PENDING","DEFER-CANCEL"):
        with pytest.raises(HTTPException) as exc:
            review_leave(ref,payload,actor)
        assert exc.value.status_code==409
    with closing(connect()) as con:
        assert [r[0] for r in con.execute("SELECT action FROM leave_application_events WHERE reference='DEFER-PAST' ORDER BY id")]==["record_approved","deferred"]
        assert before=={table:list(map(tuple,con.execute("SELECT * FROM "+table))) for table in before}



def test_pending_sick_leave_cannot_adjust_dates_but_approved_utilization_can(monkeypatch):
    import pytest
    from fastapi import HTTPException
    from app import leave_management as lm

    days=["2026-11-25","2026-11-26","2026-11-27"]
    calc={"working_days":3,"working_days_provisional":False,"chargeable_dates":days,"warnings":[]}
    monkeypatch.setattr(lm,"compute_from_calendar",lambda *args: calc)
    monkeypatch.setattr(lm,"sick_attendance_conflicts",lambda *args: {})
    row={"status":"pending","leave_type":"Sick Leave","start_date":days[0],
         "end_date":days[-1],"session":"full","employee_code":"test"}
    approval=lm.LeaveReview(action="record_approved",signed_decision_verified=True,
                            utilization_verified=True,actual_dates=days[:2])
    with pytest.raises(HTTPException) as exc:
        lm.sick_completion(None,row,calc,approval)
    assert exc.value.status_code==422
    assert "Return the application" in exc.value.detail
    full=lm.LeaveReview(action="record_approved",signed_decision_verified=True,utilization_verified=True)
    assert lm.sick_completion(None,row,calc,full)["verified_utilization_dates"]==days
    confirmation=lm.LeaveReview(action="confirm_utilization",utilization_verified=True,actual_dates=days[:2])
    approved=dict(row,status="approval_recorded")
    assert lm.sick_completion(None,approved,calc,confirmation)["verified_utilization_days"]==2
    monkeypatch.setattr(lm,"sick_attendance_conflicts",lambda *args: {days[0]:["Manual DTR"]})
    with pytest.raises(HTTPException) as exc:
        lm.sick_completion(None,row,calc,full)
    assert exc.value.status_code==409
    assert "return the application" in exc.value.detail

def test_overlap_preflight_tracks_cancellation():
    import sqlite3
    import pytest
    from fastapi import HTTPException
    from app.leave_management import check_leave_overlap
    con=sqlite3.connect(":memory:")
    con.row_factory=sqlite3.Row
    try:
        con.executescript("""
            CREATE TABLE leave_applications(reference TEXT,employee_code TEXT,start_date TEXT,end_date TEXT,
                session TEXT,leave_type TEXT,details TEXT,status TEXT);
            CREATE TABLE leave_computations(reference TEXT,calculation_json TEXT);
            CREATE TABLE leave_application_events(reference TEXT,action TEXT);
            INSERT INTO leave_applications VALUES('L','E','2026-12-11','2026-12-14','full',
                'Wellness Leave','','pending');
        """)
        def check(code="E"):
            check_leave_overlap(con,code,"Wellness Leave","2026-12-11","2026-12-14","full")
        with pytest.raises(HTTPException) as conflict:
            check()
        assert conflict.value.status_code==409
        check("OTHER")
        con.execute("UPDATE leave_applications SET status='approval_recorded'")
        con.execute("INSERT INTO leave_application_events VALUES('L','cancellation_requested')")
        with pytest.raises(HTTPException):
            check()
        con.execute("UPDATE leave_applications SET status='cancelled'")
        check()
    finally:
        con.close()


def test_employee_withdraw_pending_cancellation(admin):
    client,admin_headers=admin
    code="withdraw-test"
    with closing(connect()) as con, con:
        actor=con.execute("SELECT id FROM users ORDER BY id LIMIT 1").fetchone()[0]
        for employee_code in (code,"withdraw-other"):
            con.execute("INSERT INTO employees(employee_code,display_name,department) VALUES(?,?,?)",(employee_code,"Test","Test"))
            con.execute("INSERT INTO employee_profiles(employee_code,first_name,last_name,employment_type,position,registered_by) VALUES(?,?,?,?,?,?)",(employee_code,"Test","Employee","Permanent","Officer",actor))
            con.execute("INSERT INTO employee_portal_accounts(employee_code,username,password_hash) VALUES(?,?,?)",(employee_code,employee_code,hash_password("local-test-password")))
        for ref,status in (("WITHDRAW-APPROVED","approval_recorded"),("WITHDRAW-RECOMMENDED","recommended")):
            con.execute("""INSERT INTO leave_applications(reference,employee_code,employee_name,position,department,
                leave_type,start_date,end_date,session,commutation,estimated_weekdays,status)
                VALUES(?,?,'Test','Officer','Test','Vacation Leave','2099-01-05','2099-01-05','full','not_requested',1,?)""",(ref,code,status))
            con.execute("INSERT INTO leave_application_events(reference,actor_kind,actor_id,action) VALUES(?,'employee',1,'cancellation_requested')",(ref,))
        before={table:list(map(tuple,con.execute("SELECT * FROM "+table))) for table in ("leave_credit_entries","punches")}
    def login(name):
        result=client.post("/api/employee-portal/login",json={"username":name,"password":"local-test-password"})
        assert result.status_code==200
        return {"X-CSRF-Token":result.json()["csrf"]}
    base="/api/employee-portal/leave/applications/"
    headers=login(code)
    for ref,status in (("WITHDRAW-APPROVED","approval_recorded"),("WITHDRAW-RECOMMENDED","recommended")):
        original=client.get(base+ref).json()
        assert original["can_withdraw_cancellation"]
        rid=original["cancellation_request_id"]
        url=base+ref+"/withdraw-cancellation"
        assert client.post(url,params={"request_id":rid}).status_code==403
        other=login("withdraw-other")
        assert client.post(url,params={"request_id":rid},headers=other).status_code==404
        headers=login(code)
        result=client.post(url,params={"request_id":rid},headers=headers)
        assert result.status_code==200,result.text
        saved=result.json()
        assert saved["status"]==status and not saved["cancellation_requested"]
        assert not saved["can_withdraw_cancellation"] and saved["can_cancel"]
        assert saved["start_date"]==original["start_date"] and saved["end_date"]==original["end_date"]
        assert client.post(url,params={"request_id":rid},headers=headers).status_code==409
        assert client.post("/api/leave/applications/"+ref+"/review",headers=admin_headers,json={"action":"approve_cancellation","utilization_verified":True}).status_code==409
        new=client.post(base+ref+"/cancel",headers=headers,json={"expected_status":status}).json()
        assert new["cancellation_requested"] and new["cancellation_request_id"]!=rid
        assert client.post(url,params={"request_id":rid},headers=headers).status_code==409
        assert client.post(url,params={"request_id":new["cancellation_request_id"]},headers=headers).status_code==200
    with closing(connect()) as con:
        assert {table:list(map(tuple,con.execute("SELECT * FROM "+table))) for table in before}==before


def test_authorized_auto_cancellation_only_for_new_prestart_requests(admin,monkeypatch):
    from datetime import datetime,timezone
    from app import leave_management as lm
    monkeypatch.delenv("LEAVE_AUTO_CANCEL_AFTER_7_DAYS", raising=False)
    assert lm.auto_cancellation_enabled()
    with closing(connect()) as con, con:
        code="auto-cancel-test"
        con.execute("INSERT INTO employees(employee_code,display_name,department) VALUES(?,?,?)",(code,"Test","Test"))
        for ref,start,kind,marker,outcome in (
            ("AUTO-NEW","2027-02-01","Vacation Leave",True,None),
            ("AUTO-LEGACY","2027-02-01","Vacation Leave",False,None),
            ("AUTO-STARTED","2027-01-08","Vacation Leave",True,None),
            ("AUTO-MATERNITY","2027-02-01","Maternity Leave",True,None),
            ("AUTO-WITHDRAWN","2027-02-01","Vacation Leave",True,"cancellation_withdrawn"),
            ("AUTO-USED","2027-02-01","Vacation Leave",True,"utilization_confirmed"),
        ):
            con.execute("""INSERT INTO leave_applications(reference,employee_code,employee_name,position,department,
                leave_type,start_date,end_date,session,commutation,estimated_weekdays,status)
                VALUES(?,?,'Test','Officer','Test',?,?,?,'full','not_requested',1,'approval_recorded')""",
                (ref,code,kind,start,start))
            con.execute("""INSERT INTO leave_application_events(reference,actor_kind,actor_id,action,created_at,note)
                VALUES(?,'employee',1,'cancellation_requested','2027-01-01 00:00:00',?)""",
                (ref,lm._AUTO_CANCEL_MARKER if marker else ""))
            if outcome:
                con.execute("INSERT INTO leave_application_events(reference,actor_kind,actor_id,action) VALUES(?,'employee',1,?)",(ref,outcome))
        before={table:list(map(tuple,con.execute("SELECT * FROM "+table))) for table in ("leave_credit_entries","punches")}
    assert lm.sweep_leave_cancellations(datetime(2027,1,7,23,59,tzinfo=timezone.utc))==0
    assert lm.sweep_leave_cancellations(datetime(2027,1,8,0,0,tzinfo=timezone.utc))==1
    assert lm.sweep_leave_cancellations(datetime(2027,1,8,0,1,tzinfo=timezone.utc))==0
    with closing(connect()) as con:
        rows=dict(con.execute("SELECT reference,status FROM leave_applications WHERE employee_code=?",(code,)))
        assert rows["AUTO-NEW"]=="cancelled"
        assert all(status=="approval_recorded" for ref,status in rows.items() if ref!="AUTO-NEW")
        assert con.execute("SELECT COUNT(*) FROM leave_auto_cancellations WHERE reference='AUTO-NEW'").fetchone()[0]==1
        assert {table:list(map(tuple,con.execute("SELECT * FROM "+table))) for table in before}==before
    monkeypatch.setenv("LEAVE_AUTO_CANCEL_AFTER_7_DAYS","false")
    assert lm.sweep_leave_cancellations(datetime(2027,1,9,tzinfo=timezone.utc))==0
