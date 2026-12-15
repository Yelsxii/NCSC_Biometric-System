"""Cross-module pilot acceptance checks. Synthetic accounts and dates only."""
from contextlib import closing
from datetime import date
import pytest
from fastapi.testclient import TestClient
from app.db import connect
from app.main import app
from app.security import hash_password
from app.leave_computation import compute_period
from app.leave_management import adoption_planning_calculation

WORKING_LEAVES = (
    "Vacation Leave", "Sick Leave", "Mandatory/Forced Leave", "Paternity Leave",
    "Special Privilege Leave", "Solo Parent Leave", "Wellness Leave",
    "Special Emergency (Calamity) Leave", "10-Day VAWC Leave",
)
CALENDAR_OR_PERIOD_LEAVES = (
    "Maternity Leave", "Special Leave Benefits for Women", "Study Leave",
    "Rehabilitation Privilege", "Adoption Leave",
)

@pytest.mark.parametrize("kind", WORKING_LEAVES + CALENDAR_OR_PERIOD_LEAVES)
def test_shared_calendar_excludes_non_duty_dates_from_dtr_candidates(kind):
    # Fri 13 through Wed 18: weekend, Monday holiday, Tuesday full suspension.
    first, last = date(2026,11,13), date(2026,11,18)
    rules = [{"id":1, "kind":"suspension", "start_at":"2026-11-17 00:00:00",
              "end_at":"2026-11-18 00:00:00","codes":[],"config":{},
              "reference":"QA-SUSPENSION"}]
    calc = compute_period(kind,first,last,overrides={"2026-11-16":"QA holiday"},
                          work_rules=rules,announced_years={2026},provisional_years=set())
    assert calc["calendar_days"]==6
    assert calc["working_days"]==2
    assert calc["chargeable_dates"]==["2026-11-13","2026-11-18"]
    if kind in WORKING_LEAVES:
        assert calc["summary_days"]==2
    else:
        assert calc["summary_days"]==6

def test_assigned_saturday_and_employee_specific_schedule():
    rules = [{"id":1,"kind":"schedule","start_at":"2026-11-01 00:00:00",
              "end_at":None,"codes":["qa-a"],"reference":"QA-SCHEDULE",
              "config":{"weekdays":[1,2,3,4,5],"work_start":"08:00",
                        "break_start":"12:00","break_end":"13:00","work_end":"17:00"}}]
    first,last=date(2026,11,13),date(2026,11,16)
    a=compute_period("Paternity Leave",first,last,work_rules=rules,employee_code="qa-a")
    b=compute_period("Paternity Leave",first,last,work_rules=rules,employee_code="qa-b")
    assert a["chargeable_dates"]==["2026-11-13","2026-11-14"]
    assert b["chargeable_dates"]==["2026-11-13","2026-11-16"]
    spouse=adoption_planning_calculation("Eligible spouse",first,date(2026,11,14),a)
    assert spouse["adoption_planning"]["requested"]==2

def test_leave_access_and_ownership_boundaries(admin):
    client, hr = admin
    with closing(connect()) as con, con:
        for code in ("qa-owner","qa-other"):
            con.execute("INSERT INTO employees(employee_code,display_name,department) VALUES(?,?,?)",(code,code,"QA Department"))
            con.execute("""INSERT INTO employee_profiles(employee_code,first_name,last_name,employment_type,position,registered_by)
                VALUES(?,?,?,'Permanent','Officer',(SELECT id FROM users WHERE role='admin' LIMIT 1))""",(code,"Fictional","Tester"))
            con.execute("INSERT INTO employee_portal_accounts(employee_code,username,password_hash) VALUES(?,?,?)",
                        (code,code,hash_password("fictional-local-test-password")))
    root="/api/employee-portal/leave/applications"
    hr_root="/api/leave/applications"
    with TestClient(app) as owner, TestClient(app) as other, TestClient(app) as reviewer, TestClient(app) as anonymous:
        def login(c,code):
            r=c.post("/api/employee-portal/login",json={"username":code,"password":"fictional-local-test-password"})
            assert r.status_code==200,r.text
            return {"X-CSRF-Token":r.json()["csrf"]}
        owner_csrf=login(owner,"qa-owner")
        other_csrf=login(other,"qa-other")
        r=owner.post(root,json={"leave_type":"Adoption Leave","start_date":"2026-11-13","end_date":"2026-11-16","detail_option":"Eligible spouse"},headers=owner_csrf)
        assert r.status_code==201,r.text
        ref=r.json()["reference"]
        assert owner.get(root+"/"+ref).status_code==200
        assert "no-store" in owner.get(root+"/"+ref).headers["cache-control"]
        assert client.get(hr_root+"/"+ref).status_code==200
        assert "no-store" in client.get(hr_root+"/"+ref).headers["cache-control"]
        assert other.get(root+"/"+ref).status_code==404
        assert other.get(root+"/"+ref+"/document").status_code==404
        assert other.post(root+"/"+ref+"/cancel",json={"expected_status":"pending"},headers=other_csrf).status_code==404
        assert ref not in other.get(root).text
        assert owner.get(hr_root).status_code in (401,403)
        assert anonymous.get(hr_root).status_code in (401,403)
        assert anonymous.get(root).status_code in (401,403)
        r=reviewer.post("/api/login",json={"username":"reviewer-test","password":"local-reviewer-test-password"})
        assert r.status_code==200,r.text
        token={"X-CSRF-Token":r.json()["csrf"]}
        for path in (hr_root,hr_root+"/"+ref,hr_root+"/"+ref+"/document","/api/leave/credits"):
            assert reviewer.get(path).status_code==403
        assert reviewer.post(hr_root+"/"+ref+"/review",json={"action":"return","note":"QA"},headers=token).status_code==403
        assert client.post(hr_root+"/"+ref+"/review",json={"action":"return","note":"QA"}).status_code==403
        assert owner.get(root+"/"+ref).json()["status"]=="pending"
        # Approval and completion must preserve the spouse's two-day entitlement
        # rather than changing the displayed summary to four calendar days.
        decision={"action":"record_approved","signed_decision_verified":True,
                  "supporting_documents_verified":True,"utilization_verified":True,
                  "adoption":{"case_code":"QA-PRIVATE-CASE","claimant":"spouse",
                              "unit":"working","arrangement":"intermittent",
                              "authorized_days":7,"prior_days":0,
                              "window_start":"2026-11-01","window_end":"2026-12-31"}}
        approved=client.post(hr_root+"/"+ref+"/review",json=decision,headers=hr)
        assert approved.status_code==200,approved.text
        calc=owner.get(root+"/"+ref).json()["calculation"]
        assert calc["summary_days"]==2 and calc["summary_label"]=="Working days"
        assert calc["calendar_days"]==4
        assert calc["verified_utilization_dates"]==["2026-11-13","2026-11-16"]
        response=reviewer.get("/api/dtr/monitor",params={"employee_code":"qa-owner","month":"2026-11"})
        assert response.status_code==200,response.text
        days={d["date"]:d for d in response.json()["days"]}
        for day in ("2026-11-13","2026-11-16"):
            assert "leave" in days[day]["display_remark"].lower()
            assert "adoption" not in str(days[day]).lower()
            assert ref not in str(days[day])
            assert "QA-PRIVATE-CASE" not in str(days[day])
        for day in ("2026-11-14","2026-11-15"):
            assert "leave" not in (days[day].get("display_remark") or "").lower()


def test_upcoming_office_holidays_use_declared_dates_and_local_precedence():
    import sqlite3
    from app.work_calendar import upcoming_office_holidays
    with closing(sqlite3.connect(":memory:")) as con:
        con.execute("CREATE TABLE holiday_sync_dates(day TEXT, name TEXT)")
        con.execute("CREATE TABLE attendance_calendar(attendance_date TEXT, holiday_name TEXT)")
        con.execute("INSERT INTO holiday_sync_dates VALUES('2026-12-23','QA declared holiday')")
        con.execute("INSERT INTO attendance_calendar VALUES('2026-12-23','QA office holiday')")
        con.execute("INSERT INTO attendance_calendar VALUES('2026-12-24','')")
        rows = upcoming_office_holidays(con, date(2026,12,15), 30)
        by_day = {r["day"]:r for r in rows}
        assert by_day["2026-12-23"]["name"] == "QA office holiday"
        assert by_day["2026-12-23"]["origin"] == "Office calendar"
        assert "2026-12-24" not in by_day
        assert by_day["2026-12-25"]["name"] == "Christmas Day"
        assert by_day["2027-01-01"]["origin"] == "National calendar"
        assert list(by_day) == sorted(by_day)
        assert upcoming_office_holidays(con, date(2035,1,1), 30) == []


def test_month_calendar_bounds_and_declared_holidays():
    import sqlite3
    from app.work_calendar import month_bounds, calendar_month_view
    from fastapi import HTTPException
    first,end = month_bounds("2026-12", date(2026,12,15))
    assert (first,end)==(date(2026,12,1),date(2027,1,1))
    with pytest.raises(HTTPException):
        month_bounds("2026-13",date(2026,12,15))
    with closing(sqlite3.connect(":memory:")) as con:
        con.row_factory=sqlite3.Row
        con.execute("CREATE TABLE holiday_sync_dates(day TEXT,name TEXT)")
        con.execute("CREATE TABLE attendance_calendar(attendance_date TEXT,holiday_name TEXT)")
        con.execute("CREATE TABLE work_arrangements(id INTEGER,kind TEXT,start_at TEXT,end_at TEXT,employee_codes TEXT,configuration TEXT,reference TEXT)")
        con.execute("INSERT INTO work_arrangements VALUES(1,'suspension','2026-12-30 00:00:00','2027-01-01 00:00:00','[]','{}','QA')")
        con.execute("INSERT INTO work_arrangements VALUES(2,'suspension','2026-11-30 00:00:00','2026-12-01 00:00:00','[]','{}','QA ended')")
        result=calendar_month_view(con,first,end)
        assert any(h["day"]=="2026-12-25" for h in result["holidays"])
        assert [r["id"] for r in result["arrangements"]]==[1]
