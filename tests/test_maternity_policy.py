"""Synthetic policy tests; no actual employee or medical records."""
from datetime import date,timedelta
import json
import sqlite3
import pytest
from fastapi import HTTPException
from app.maternity_policy import MaternityDecision,validate_decision,require_no_dependent_case
from app.leave_management import LeaveInput
from app.dtr_sources import maternity_filing_days,apply_maternity_filing

@pytest.fixture
def con():
    db=sqlite3.connect(":memory:")
    db.row_factory=sqlite3.Row
    db.executescript("""
    CREATE TABLE leave_applications(reference TEXT PRIMARY KEY,employee_code TEXT,leave_type TEXT,details TEXT,
        start_date TEXT,end_date TEXT,session TEXT,commutation TEXT,status TEXT);
    CREATE TABLE leave_computations(reference TEXT PRIMARY KEY,calculation_json TEXT);
    CREATE TABLE leave_application_events(id INTEGER PRIMARY KEY,reference TEXT,action TEXT);
    """)
    yield db
    db.close()

def filing(ref="M",code="1",start=date(2026,1,1),days=105,kind="Maternity Leave"):
    return {"reference":ref,"employee_code":code,"leave_type":kind,"details":"","start_date":start.isoformat(),
        "end_date":(start+timedelta(days=days-1)).isoformat(),"session":"full","commutation":"not_requested",
        "status":"approval_recorded"}

def decision(kind="live",**kw):
    return MaternityDecision(**({"kind":kind,"verified":True}|kw))

def store(con,row,info,**calc):
    con.execute("INSERT INTO leave_applications VALUES(:reference,:employee_code,:leave_type,:details,:start_date,:end_date,:session,:commutation,:status)",row)
    con.execute("INSERT INTO leave_computations VALUES(?,?)",(row["reference"],json.dumps({"maternity_verified":info}|calc)))

@pytest.mark.parametrize("kind,days,allocated",[("live",105,0),("live",98,7),("solo",120,0),("solo",113,7),("loss",60,0)])
def test_basic_entitlement(con,kind,days,allocated):
    info=validate_decision(con,filing(days=days),{},decision(kind,allocated_days=allocated))
    assert info["calendar_days"]==days
    assert info["pay"]=="full"
    assert info["case_key"]=="MLM"
    assert not info["authority"]

@pytest.mark.parametrize("kind,days,allocated",[("live",3,0),("live",104,0),("solo",121,0),("loss",59,1),("loss",60,1)])
def test_wrong_entitlement_blocked(con,kind,days,allocated):
    with pytest.raises(HTTPException):
        validate_decision(con,filing(days=days),{},decision(kind,allocated_days=allocated))

def test_required_verification_and_noncommutation(con):
    with pytest.raises(HTTPException):
        validate_decision(con,filing(),{},None)
    with pytest.raises(HTTPException):
        validate_decision(con,filing()|{"commutation":"requested"},{},decision())
    with pytest.raises(ValueError):
        LeaveInput(leave_type="Maternity Leave",start_date="2026-01-01",end_date="2026-04-15",commutation="requested")

def test_extension_notice_duration_and_duplicate(con):
    base=filing()
    store(con,base,validate_decision(con,base,{},decision()))
    start=date.fromisoformat(base["end_date"])+timedelta(days=1)
    ext=filing("E",start=start,days=20)
    d=decision("extension",linked_filing=base["reference"],pay="credits",extension_notice=start-timedelta(days=60))
    info=validate_decision(con,ext,{},d)
    assert info["calendar_days"]==20
    with pytest.raises(HTTPException):
        validate_decision(con,ext,{},decision("extension",linked_filing=base["reference"],pay="credits"))
    with pytest.raises(HTTPException):
        validate_decision(con,filing("E2",start=start,days=31),{},d)
    store(con,ext,info)
    with pytest.raises(HTTPException):
        validate_decision(con,filing("E2",start=start,days=20),{},d)
    with pytest.raises(HTTPException):
        require_no_dependent_case(con,base,{"maternity_verified":{"kind":"live","case_key":"MLM"}})

def test_allocation_aggregate_and_identity(con):
    base=filing(days=98)
    store(con,base,validate_decision(con,base,{},decision(allocated_days=7)))
    d=decision("allocation",linked_filing=base["reference"],allocation_limit=7,window_start=base["start_date"],window_end=base["end_date"])
    first=filing("A1","2",date(2026,1,10),4,"Allocated Maternity Leave")
    store(con,first,validate_decision(con,first,{},d))
    second=filing("A2","2",date(2026,1,20),3,"Allocated Maternity Leave")
    assert validate_decision(con,second,{},d)["claim_days"]==3
    with pytest.raises(HTTPException):
        validate_decision(con,filing("A3","2",date(2026,1,20),4,"Allocated Maternity Leave"),{},d)
    with pytest.raises(HTTPException):
        validate_decision(con,filing("A4","3",date(2026,1,20),3,"Allocated Maternity Leave"),{},d)

def test_maternity_dtr_approved_without_overwriting_evidence(con):
    row=filing()
    info=validate_decision(con,row,{},decision())
    store(con,row,info)
    records=maternity_filing_days(con,"1","2026-01-02","2026-01-04","2026-01-02")
    assert records["2026-01-02"][0]["status"]=="approved"
    assert records["2026-01-03"][0]["status"]=="scheduled"
    day={"monitoring":{"undertime_seconds":28800},"calendar":{}}
    apply_maternity_filing(day,{"required_minutes":480},records["2026-01-02"])
    assert day["monitoring"]["undertime_seconds"] is None
    assert day["display_remark"]=="Approved Maternity Leave"
    conflict={"monitoring":{"undertime_seconds":1800},"has_attendance_entries":True,"calendar":{}}
    apply_maternity_filing(conflict,{"required_minutes":480},records["2026-01-02"])
    assert conflict["monitoring"]["undertime_seconds"]==1800
    assert "conflict" in conflict["display_remark"]
    con.execute("INSERT INTO leave_application_events(reference,action) VALUES('M','cancellation_requested')")
    assert maternity_filing_days(con,"1","2026-01-02","2026-01-04","2026-01-02")==records
    con.execute("INSERT INTO leave_application_events(reference,action) VALUES(\'M\',\'cancellation_declined\')")
    assert maternity_filing_days(con,"1","2026-01-02","2026-01-04","2026-01-02")==records
    con.execute("UPDATE leave_applications SET status=\'cancelled\' WHERE reference=\'M\'")
    con.execute("INSERT INTO leave_application_events(reference,action) VALUES(\'M\',\'cancelled\')")
    assert not maternity_filing_days(con,"1","2026-01-02","2026-01-04","2026-01-02")


def test_form6a_required_only_for_allocation(con):
    from app.leave_management import sick_requirements_for_row
    row=filing()
    info=validate_decision(con,row,{},decision())
    store(con,row,info)
    assert not any("6a" in item for item in sick_requirements_for_row(row,con))
    row2=filing("ALLOC-M",start=date(2026,5,1),days=98)
    info2=validate_decision(con,row2,{},decision(allocated_days=7))
    store(con,row2,info2)
    assert any("6a" in item for item in sick_requirements_for_row(row2,con))


@pytest.mark.parametrize("notice,expected",[(29,True),(30,False),(45,False),(-1,True)])
def test_maternity_notice_is_advisory(notice,expected):
    from app.leave_computation import compute_period,validate_new_request
    start=date(2026,5,1)
    end=start+timedelta(days=104)
    calc=compute_period("Maternity Leave",start,end)
    result=validate_new_request("Maternity Leave",start,end,"full",calc,filed_on=start-timedelta(days=notice))
    assert any("Filing is less than 30 days" in w for w in result["warnings"]) is expected
    assert result["calendar_days"]==105


def test_distinct_consecutive_cases_and_duplicate_guard(con):
    from app.maternity_policy import adjacent_maternity_case
    first=filing(days=60)
    info=validate_decision(con,first,{},decision("loss"))
    store(con,first,info)
    start=date.fromisoformat(first["end_date"])+timedelta(days=1)
    second=filing("M2",start=start,days=105)
    assert adjacent_maternity_case(con,second)
    second_info=validate_decision(con,second,{},decision())
    assert second_info["case_key"]!=info["case_key"]
    store(con,second,second_info)
    with pytest.raises(HTTPException,match="overlaps"):
        validate_decision(con,filing("DUP",start=start,days=105),{},decision())
    with pytest.raises(HTTPException,match="overlaps"):
        validate_decision(con,filing("OVERLAP",start=start-timedelta(days=1),days=105),{},decision())


def test_exception_requires_manual_reconciliation(con):
    row=filing("EX",days=40)
    info=validate_decision(con,row,{},decision("exception",pay="manual",exception_reason="Signed exceptional determination verified by HR"))
    assert info["manual_reconciliation"] is True
    store(con,row,info)
    assert not maternity_filing_days(con,"1","2026-01-02","2026-01-04","2026-01-02")


def test_form6a_download_fallback_and_offline_cache(tmp_path,monkeypatch):
    from io import BytesIO
    from app import employee_portal as portal
    monkeypatch.setattr("app.db.database_path",lambda:tmp_path/"attendance.sqlite3")
    # Synthetic bytes exercise download transport and caching only.
    sample=b"%PDF-1.4\\nsynthetic test\\n%%EOF"
    calls=[]
    class Remote(BytesIO):
        def __init__(self,url,content):
            super().__init__(content)
            self.url=url
        def geturl(self):
            return self.url
    def remote(request,timeout):
        url=request.full_url
        calls.append(url)
        return Remote(url,b"<html>survey</html>" if url==portal._FORM_6A_MIRROR else sample)
    monkeypatch.setattr("urllib.request.urlopen",remote)
    response=portal.download_allocation_form(user={})
    assert response.body==sample
    assert response.media_type=="application/pdf"
    assert calls==[portal._FORM_6A_MIRROR,portal._FORM_6A_URL]
    assert (tmp_path/"forms"/"CS-Form-6a-2020.pdf").read_bytes()==sample
    def offline(*args,**kwargs):
        raise AssertionError("Cached form should not use the network")
    monkeypatch.setattr("urllib.request.urlopen",offline)
    assert portal.download_allocation_form(user={}).body==sample


def test_form6a_rejects_non_pdf_responses(tmp_path,monkeypatch):
    from io import BytesIO
    from app import employee_portal as portal
    monkeypatch.setattr("app.db.database_path",lambda:tmp_path/"attendance.sqlite3")
    class Remote(BytesIO):
        def geturl(self):
            return portal._FORM_6A_MIRROR
    monkeypatch.setattr("urllib.request.urlopen",lambda *a,**k:Remote(b"<html>survey</html>"))
    with pytest.raises(HTTPException) as exc:
        portal.download_allocation_form(user={})
    assert exc.value.status_code==503
    assert not (tmp_path/"forms"/"CS-Form-6a-2020.pdf").exists()


@pytest.mark.parametrize("option,days,allocation,kind",[
    ("105-day entitlement",98,7,"live"),("105-day entitlement",105,0,"live"),
    ("120-day solo parent entitlement",113,7,"solo"),("60-day entitlement",60,0,"loss"),
    ("30-day extension",20,0,"extension"),("Other HR-verified arrangement",40,0,"exception")])
def test_employee_maternity_declaration(option,days,allocation,kind):
    from app.leave_computation import compute_period,validate_new_request
    start=date(2026,5,1)
    end=start+timedelta(days=days-1)
    result=validate_new_request("Maternity Leave",start,end,"full",compute_period("Maternity Leave",start,end),option,allocation)
    assert result["maternity_declared"]=={"kind":kind,"allocated_days":allocation,"calendar_days":days}


@pytest.mark.parametrize("option,days,allocation",[
    ("105-day entitlement",105,7),("120-day solo parent entitlement",105,0),
    ("60-day entitlement",59,1),("30-day extension",31,0),("30-day extension",20,1)])
def test_employee_maternity_declaration_rejects_invalid_period(option,days,allocation):
    from app.leave_computation import compute_period,validate_new_request
    start=date(2026,5,1)
    end=start+timedelta(days=days-1)
    with pytest.raises(ValueError):
        validate_new_request("Maternity Leave",start,end,"full",compute_period("Maternity Leave",start,end),option,allocation)


def test_hr_must_match_employee_declaration():
    from app.maternity_policy import validate_declared_decision
    saved={"maternity_declared":{"kind":"live","allocated_days":7,"calendar_days":98}}
    validate_declared_decision(saved,decision("live",allocated_days=7))
    validate_declared_decision({},decision("solo"))
    with pytest.raises(HTTPException,match="Return"):
        validate_declared_decision(saved,decision("live",allocated_days=0))
    with pytest.raises(HTTPException,match="Return"):
        validate_declared_decision(saved,decision("solo",allocated_days=7))
