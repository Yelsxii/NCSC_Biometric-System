"""Employee-authorized WFH requests and server-timestamped DTR entries."""
from contextlib import closing
from datetime import date, timedelta
import json
import re
import uuid
from typing import Literal

from fastapi import HTTPException
from pydantic import BaseModel, Field, model_validator
from app.db import connect
from app import work_calendar as wc

SLOTS = ("am_in", "am_out", "pm_in", "pm_out")
class RequestInput(BaseModel):
    model_config = {"extra": "forbid", "str_strip_whitespace": True}
    start_date: date | None = None
    end_date: date | None = None
    dates: list[date] | None = Field(default=None,min_length=1,max_length=31)
    reason: str = Field(min_length=1,max_length=500)

    @model_validator(mode="after")
    def period(self):
        if self.dates is not None:
            if len(set(self.dates))!=len(self.dates):
                raise ValueError("Select each date only once.")
            if self.start_date is not None or self.end_date is not None:
                raise ValueError("Send selected dates or a date range, not both.")
            self.dates=sorted(self.dates)
            self.start_date,self.end_date=self.dates[0],self.dates[-1]
        elif self.start_date is None or self.end_date is None or not 0 <= (self.end_date-self.start_date).days <= 30:
            raise ValueError("Choose up to 31 calendar days.")
        if self.start_date.year<2000 or self.end_date.year>2100:
            raise ValueError("Choose a valid date.")
        return self

class ReviewInput(BaseModel):
    model_config = {"extra":"forbid","str_strip_whitespace":True}
    action: Literal["approved","declined"]
    note: str = Field(default="",max_length=300)

class CancellationInput(BaseModel):
    model_config = {"extra":"forbid","str_strip_whitespace":True}
    reason: str = Field(min_length=1,max_length=600)

class CancellationReviewInput(BaseModel):
    model_config = {"extra":"forbid","str_strip_whitespace":True}
    request_id: int = Field(gt=0)
    decision: Literal["confirmed","declined"]
    verified_no_activity: bool = False
    note: str = Field(default="",max_length=300)

class PunchInput(BaseModel):
    model_config = {"extra":"forbid"}
    slot: Literal["am_in","am_out","pm_in","pm_out"]

def requests(con,code=None):
    sql = """SELECT r.id,r.employee_code,e.display_name,e.department,r.start_date,r.end_date,r.reason,r.status,
             r.review_note,r.reviewed_at,r.created_at,r.arrangement_id FROM wfh_requests r
             JOIN employees e ON e.employee_code=r.employee_code"""
    rows=[dict(r) for r in con.execute(sql+(" WHERE r.employee_code=?" if code else "")+
        " ORDER BY CASE WHEN r.status='pending' THEN 0 ELSE 1 END,r.id DESC LIMIT 250", (code,) if code else ())]
    for row in rows:
        row["dates"]=explicit_dates(con,row["id"])
        row["reference"]=f"WFH-{row['id']}"
        from app.filing_cancellation import request_metadata
        cancellation=con.execute("""SELECT id,reason,requested_at,decision,decided_at,decision_note
            FROM wfh_cancellation_requests WHERE request_id=? ORDER BY id DESC LIMIT 1""",(row["id"],)).fetchone()
        row["cancellation_request"]=request_metadata(con,"wfh",row["reference"],cancellation)
        if row["status"]=="approved" and cancellation and cancellation["decision"]=="pending":
            row["status"]="cancellation_pending"
        row["can_cancel"]=row["status"]=="pending"
        try:
            row["can_request_cancel"]=row["status"]=="approved" and not cancellation_evidence(con,row)
        except (ValueError,TypeError,KeyError):
            row["can_request_cancel"]=False
        row.pop("arrangement_id",None)

    return rows

def explicit_dates(con,identifier):
    dates=[r[0] for r in con.execute("SELECT attendance_date FROM wfh_request_days WHERE request_id=? ORDER BY attendance_date",(identifier,))]
    return dates or None

def request_contains(con,row,day):
    selected=explicit_dates(con,row["id"])
    return day in selected if selected is not None else row["start_date"]<=day<=row["end_date"]

def calendar_availability(con,code,first,end,ignore_request=None):
    today=wc.now_local().date()
    rules=wc.load_rules(con,first.isoformat(),end.isoformat())
    holidays={r["day"]:r["name"] for r in wc.upcoming_office_holidays(con,first,(end-first).days)}
    requests=con.execute("""SELECT id,start_date,end_date,status FROM wfh_requests WHERE employee_code=?
        AND status IN ('pending','approved') AND start_date<? AND end_date>=?""",(code,end.isoformat(),first.isoformat())).fetchall()
    bookings=[(r,explicit_dates(con,r["id"])) for r in requests if r["id"]!=ignore_request]
    days={}
    for i in range((end-first).days):
        day=first+timedelta(days=i);key=day.isoformat();reason=""
        plan=wc.work_plan(rules,code,day,key in holidays)
        if day<today: reason="Past date"
        elif key in holidays: reason=holidays[key]
        elif not plan["required_minutes"]: reason="No scheduled work"
        elif plan["wfh"]: reason="Already authorized for work from home"
        elif any(key in selected if selected is not None else r["start_date"]<=key<=r["end_date"] for r,selected in bookings):
            reason="Existing work-from-home request"
        days[key]={"allowed":not reason,"reason":reason}
    return days

def request_calendar(user,month):
    first,end=wc.month_bounds(month,wc.now_local().date())
    with closing(connect()) as con:
        active(con,user)
        return {"month":first.strftime("%Y-%m"),"today":wc.now_local().date().isoformat(),"days":calendar_availability(con,user["employee_code"],first,end)}

def validate_selected(con,code,selected,ignore_request=None):
    months={}
    for key in selected:
        month=key[:7]
        if month not in months:
            first,end=wc.month_bounds(month,wc.now_local().date())
            months[month]=calendar_availability(con,code,first,end,ignore_request)
        entry=months[month][key]
        if not entry["allowed"]:
            raise HTTPException(409,f"{date.fromisoformat(key).strftime('%b %d, %Y')}: {entry['reason']}. Select an available working date.")

def active(con, user):
    if not con.execute("""SELECT 1 FROM employee_portal_accounts a JOIN employees e ON e.employee_code=a.employee_code
        WHERE a.id=? AND a.employee_code=? AND a.enabled=1 AND NOT EXISTS
        (SELECT 1 FROM employee_directory_archive WHERE employee_code=e.employee_code)""",(user["id"],user["employee_code"])).fetchone():
        raise HTTPException(401,"Employee account unavailable.")

def file_request(user,payload):
    today=wc.now_local().date()
    if payload.start_date<today:
        raise HTTPException(422,"Choose today or a future date.")
    code=user["employee_code"]
    start,end=payload.start_date.isoformat(),payload.end_date.isoformat()
    with closing(connect()) as con, con:
        con.execute("BEGIN IMMEDIATE")
        active(con,user)
        selected=[d.isoformat() for d in payload.dates] if payload.dates is not None else [(payload.start_date+timedelta(days=i)).isoformat() for i in range((payload.end_date-payload.start_date).days+1)]
        validate_selected(con,code,selected)
        cur=con.execute("INSERT INTO wfh_requests(employee_code,account_id,start_date,end_date,reason) VALUES(?,?,?,?,?)",
                        (code,user["id"],start,end,payload.reason))
        con.executemany("INSERT INTO wfh_request_days(request_id,attendance_date) VALUES(?,?)",[(cur.lastrowid,d) for d in selected])
        return {"id":cur.lastrowid}

def cancellation_evidence(con,row):
    # Restrict evidence to the actual authorization / selected days, never to
    # unrelated dates in the envelope of a nonconsecutive WFH filing.
    selected=explicit_dates(con,row["id"])
    if selected is None:
        start,end=date.fromisoformat(row["start_date"]),date.fromisoformat(row["end_date"])
        if not 0 <= (end-start).days <= 30:
            return "WFH dates require verification."
        selected=[(start+timedelta(days=i)).isoformat() for i in range((end-start).days+1)]
    if row["arrangement_id"]:
        if con.execute("SELECT 1 FROM remote_attendance_events WHERE arrangement_id=? LIMIT 1",(row["arrangement_id"],)).fetchone():
            return "Remote attendance has already been recorded."
    marker=re.compile(r"\bWFH\b|\bWORK(?:ING)?[ -]+FROM[ -]+HOME\b",re.I)
    if not selected or len(selected)>31:
        return "WFH dates require verification."
    where=" WHERE employee_code=? AND attendance_date IN ("+",".join("?" for _ in selected)+")"
    args=(row["employee_code"],*selected)
    if con.execute("SELECT 1 FROM remote_attendance_events"+where+" LIMIT 1",args).fetchone():
        return "Remote attendance has already been recorded."
    for source in con.execute("SELECT normalized_json FROM manual_dtr_entries"+where,args):
        try:
            notes=json.loads(source[0]).get("notes",[])
            if not isinstance(notes,list):
                return "Manual attendance requires verification."
            if marker.search(" ".join(str(n) for n in notes)):
                return "Manual work-from-home attendance requires verification."
        except (ValueError,AttributeError,TypeError):
            return "Manual attendance requires verification."
    for review in con.execute("SELECT official_activity,activity_type,remark FROM attendance_day_reviews"+where,args):
        if marker.search(" ".join(str(value or "") for value in review)):
            return "Work-from-home attendance review exists."
    return None

def cancel(user,identifier):
    with closing(connect()) as con, con:
        con.execute("BEGIN IMMEDIATE")
        active(con,user)
        cur=con.execute("UPDATE wfh_requests SET status='cancelled' WHERE id=? AND employee_code=? AND status='pending'",(identifier,user["employee_code"]))
        if not cur.rowcount:
            raise HTTPException(409,"Only your pending WFH filings can be cancelled directly.")
        con.execute("""INSERT INTO wfh_cancellation_requests(request_id,requested_by,reason,decision,decided_at)
            VALUES(?,?,?,'confirmed',CURRENT_TIMESTAMP)""",(identifier,user["id"],"Cancelled before approval."))
    return {"ok":True}

def request_cancellation(user,identifier,payload):
    with closing(connect()) as con, con:
        con.execute("BEGIN IMMEDIATE")
        active(con,user)
        row=con.execute("SELECT * FROM wfh_requests WHERE id=? AND employee_code=? AND status='approved'",(identifier,user["employee_code"])).fetchone()
        if not row:
            raise HTTPException(409,"Only your approved WFH filings can be submitted for cancellation.")
        if con.execute("SELECT 1 FROM wfh_cancellation_requests WHERE request_id=? AND decision='pending'",(identifier,)).fetchone():
            raise HTTPException(409,"Cancellation is already pending.")
        if cancellation_evidence(con,row):
            raise HTTPException(409,"Attendance has already been recorded. Contact HR for a correction rather than cancelling the entire filing.")
        con.execute("INSERT INTO wfh_cancellation_requests(request_id,requested_by,reason) VALUES(?,?,?)",(identifier,user["id"],payload.reason))
    return {"ok":True}

def review_cancellation(identifier,payload,actor):
    with closing(connect()) as con, con:
        con.execute("BEGIN IMMEDIATE")
        row=con.execute("SELECT * FROM wfh_requests WHERE id=? AND status='approved'",(identifier,)).fetchone()
        request=con.execute("SELECT * FROM wfh_cancellation_requests WHERE id=? AND request_id=? AND decision='pending'",(payload.request_id,identifier)).fetchone()
        if not row or not request:
            raise HTTPException(409,"This cancellation request is no longer pending.")
        if payload.decision=="confirmed":
            if not payload.verified_no_activity:
                raise HTTPException(422,"Confirm that the entire work-from-home activity did not proceed.")
            if cancellation_evidence(con,row):
                raise HTTPException(409,"Recorded WFH attendance exists. Reconcile the attendance instead of cancelling the entire filing.")
            con.execute("UPDATE wfh_requests SET status='cancelled' WHERE id=?",(identifier,))
        con.execute("UPDATE wfh_cancellation_requests SET decision=?,decided_by=?,decided_at=CURRENT_TIMESTAMP,decision_note=? WHERE id=?",
                    (payload.decision,actor,payload.note,payload.request_id))
        con.execute("INSERT INTO audit_events(actor_id,action,entity,entity_id,details) VALUES(?,?,?,?,?)",
                    (actor,payload.decision,"wfh_cancellation",identifier,json.dumps({"request_id":payload.request_id,"note":payload.note})))
    return {"ok":True}

def sweep_cancellations(con,now,grace):
    """Invoked by the existing shared seven-day cancellation worker."""
    from app.filing_cancellation import utc_time
    count=0
    rows=con.execute("""SELECT r.*,c.id AS cancellation_id,c.requested_at FROM wfh_requests r
        JOIN wfh_cancellation_requests c ON c.request_id=r.id
        WHERE r.status='approved' AND c.decision='pending'""").fetchall()
    for row in rows:
        if now<utc_time(row["requested_at"])+grace:
            continue
        try:
            if cancellation_evidence(con,row):
                continue
        except (ValueError,TypeError,KeyError):
            continue
        con.execute("UPDATE wfh_requests SET status='cancelled' WHERE id=?",(row["id"],))
        con.execute("""UPDATE wfh_cancellation_requests SET decision='auto_cancelled',decided_at=?,decision_note=?
            WHERE id=?""",(now.isoformat(),"Cancellation pending for seven days; no recorded WFH activity.",row["cancellation_id"]))
        count+=1
    return count

def review(identifier,payload,actor):
    with closing(connect()) as con, con:
        con.execute("BEGIN IMMEDIATE")
        row=con.execute("SELECT * FROM wfh_requests WHERE id=? AND status='pending'",(identifier,)).fetchone()
        if not row:
            raise HTTPException(409,"This request is no longer pending.")
        arrangement=None
        if payload.action=="approved":
            if row["end_date"]<wc.now_local().date().isoformat():
                raise HTTPException(422,"This request has already ended.")
            if con.execute("SELECT 1 FROM employee_directory_archive WHERE employee_code=?",(row["employee_code"],)).fetchone():
                raise HTTPException(409,"Employee is no longer active.")
            selected=explicit_dates(con,identifier)
            if selected is not None:
                selected=[key for key in selected if key>=wc.now_local().date().isoformat()]
                if not selected:
                    raise HTTPException(422,"This request has already ended.")
                validate_selected(con,row["employee_code"],selected,identifier)
            config=wc.ArrangementInput(kind="wfh",start_date=date.fromisoformat(selected[0]) if selected else max(date.fromisoformat(row["start_date"]),wc.now_local().date()),
                end_date=date.fromisoformat(selected[-1] if selected else row["end_date"]),employees=[row["employee_code"]],reference=f"WFH-{identifier}",remarks=row["reason"][:300],
                selected_dates=[date.fromisoformat(key) for key in selected] if selected else None,
                weekdays=list(range(7)) if selected else [0,1,2,3,4])
            start,end=wc.interval(config)
            cur=con.execute("""INSERT INTO work_arrangements(kind,start_at,end_at,employee_codes,configuration,reference,remarks,created_by)
                VALUES(?,?,?,?,?,?,?,?)""",("wfh",start.isoformat(sep=" "),end.isoformat(sep=" "),json.dumps(config.employees),
                json.dumps(config.model_dump(mode="json")),config.reference,config.remarks,actor))
            arrangement=cur.lastrowid
        con.execute("UPDATE wfh_requests SET status=?,arrangement_id=?,review_note=?,reviewed_by=?,reviewed_at=CURRENT_TIMESTAMP WHERE id=?",
                    (payload.action,arrangement,payload.note,actor,identifier))
        con.execute("INSERT INTO audit_events(actor_id,action,entity,entity_id,details) VALUES(?,?,?,?,?)",
                    (actor,payload.action,"wfh_request",identifier,json.dumps({"arrangement_id":arrangement,"note":payload.note})))
    return {"ok":True}

def state(con,user,now):
    active(con,user)
    code=user["employee_code"]; day=now.date(); key=day.isoformat(); end=(day+timedelta(days=1)).isoformat()
    rules=wc.load_rules(con,key,end)
    holiday=bool(wc.upcoming_office_holidays(con,day,1))
    plan=wc.work_plan(rules,code,day,holiday)
    authorization=next((r for r in rules if r["kind"]=="wfh" and wc.applicable(r,code,day) and day.weekday() in r["config"]["weekdays"]),None)
    entries={r["slot"]:r["happened_at"] for r in con.execute("""SELECT e.slot,p.happened_at FROM remote_attendance_events e
        JOIN punches p ON p.id=e.punch_id WHERE e.employee_code=? AND e.attendance_date=?""",(code,key))}
    reason=""
    if not plan["wfh"] or not authorization:
        reason="No authorized work-from-home session today."
    elif con.execute("SELECT 1 FROM punches WHERE employee_code=? AND happened_at>=? AND happened_at<? AND source!='remote'",(code,key,end)).fetchone():
        reason="Biometric attendance already exists. Contact HR to reconcile the records."
    elif con.execute("""SELECT 1 FROM attendance_day_reviews WHERE employee_code=? AND attendance_date=?
        AND (am_in IS NOT NULL OR am_out IS NOT NULL OR pm_in IS NOT NULL OR pm_out IS NOT NULL OR approved_times!='{}' OR official_activity IS NOT NULL)""",(code,key)).fetchone():
        reason="HR has adjusted today's attendance. Contact HR for further entries."
    else:
        manual=con.execute("SELECT normalized_json FROM manual_dtr_entries WHERE employee_code=? AND attendance_date=?",(code,key)).fetchone()
        if manual and (any(json.loads(manual[0]).get("times",{}).values()) or json.loads(manual[0]).get("notes")):
            reason="Manual attendance already exists. Contact HR to reconcile the records."
    if not reason and (con.execute("SELECT 1 FROM leave_applications WHERE employee_code=? AND start_date<=? AND end_date>=? AND status='approval_recorded'",(code,key,key)).fetchone()
        or con.execute("SELECT 1 FROM travel_orders WHERE employee_code=? AND start_date<=? AND end_date>=? AND status='approved'",(code,key,key)).fetchone()
        or con.execute("SELECT 1 FROM activity_records WHERE employee_code=? AND status='recorded' AND start_at<? AND end_at>?",(code,end,key+" 00:00:00")).fetchone()):
        reason="Official attendance coverage exists. Contact HR before recording remote time."
    allowed=[]
    # A recording window is not a change to contracted duty hours or DTR credit.
    minute=now.hour*60+now.minute
    if not reason and not 420<=minute<=1020:
        reason="Remote time entries are available from 7:00 AM to 5:00 PM."
    if not reason:
        for i, session in enumerate(plan["scheduled"]):
            required=wc.intersection([session],plan["required"])
            if not required: continue
            a,b=SLOTS[i*2:i*2+2]
            lower=max(0,session[0]-120) if i==0 else plan["scheduled"][0][1]
            deadline=plan["scheduled"][1][0] if i==0 and len(plan["scheduled"])>1 else 1440
            # Out may close a real earlier entry even after a suspension begins.
            # A later session cannot precede an unfinished earlier one.
            earlier_open=i>0 and "am_in" in entries and "am_out" not in entries
            later_recorded=i==0 and ("pm_in" in entries or "pm_out" in entries)
            if a not in entries and b not in entries and lower<=minute<required[-1][1] and not earlier_open and not later_recorded:
                # Do not start during a suspended portion, except normal early arrival.
                if (minute<session[0] and required[0][0]==session[0]) or any(x<=minute<y for x,y in required):
                    allowed.append(a)
            if a in entries and b not in entries and minute<deadline and now.isoformat(sep=" ",timespec="seconds")>entries[a] and not later_recorded:
                allowed.append(b)
    # A subsequent slot must be strictly later than every recorded slot.
    if entries and now.isoformat(sep=" ",timespec="seconds")<=max(entries.values()):
        allowed=[]
    return {"date":key,"now":now.isoformat(sep=" ",timespec="seconds"),"authorized":bool(authorization and plan["wfh"]),
            "reason":reason,"recording_window_open":420<=minute<=1020,"entries":entries,"allowed_slots":allowed,"required":plan["required"],"suspended":plan["suspended"]},authorization

def status(user):
    with closing(connect()) as con:
        result,_=state(con,user,wc.now_local())
        result["requests"]=requests(con,user["employee_code"])
        return result

def attendance_overview(user):
    """Employee-only attendance view; no filing-list sweep or duplicate authorizations."""
    with closing(connect()) as con:
        now=wc.now_local()
        result,_=state(con,user,now)
        code=user["employee_code"]
        first=now.date()+timedelta(days=1)
        end=first+timedelta(days=90)
        rules=wc.load_rules(con,first.isoformat(),end.isoformat())
        # Both official and individually approved WFH use the same work plan.
        holidays={row["day"] for row in wc.upcoming_office_holidays(con,first,90)}
        upcoming=[]
        for i in range(90):
            day=first+timedelta(days=i)
            if wc.work_plan(rules,code,day,day.isoformat() in holidays)["wfh"]:
                upcoming.append(day.isoformat())
        history={}
        for event in con.execute("""SELECT e.attendance_date,e.slot,p.happened_at
                FROM remote_attendance_events e JOIN punches p ON p.id=e.punch_id
                WHERE e.employee_code=? ORDER BY e.attendance_date DESC,e.slot""",(code,)):
            day=event["attendance_date"]
            history.setdefault(day,{"date":day,"entries":{}})["entries"][event["slot"]]=event["happened_at"]
        result.update(upcoming_dates=upcoming,history=list(history.values()))
        return result


def punch(user,payload):
    with closing(connect()) as con, con:
        con.execute("BEGIN IMMEDIATE")
        now=wc.now_local()
        result,authorization=state(con,user,now)
        if payload.slot in result["entries"]:
            return result
        if payload.slot not in result["allowed_slots"]:
            raise HTTPException(409,result["reason"] or "This time entry is not available at the current time.")
        stamp=result["now"]
        batch=con.execute("""INSERT INTO import_batches(file_sha256,original_name,total_records,inserted_records,imported_by)
            VALUES(?,?,?,?,?)""",(uuid.uuid4().hex,"Remote attendance (employee portal)",1,1,authorization["created_by"])).lastrowid
        employee=user["employee_code"]
        scan=con.execute("""INSERT INTO punches(employee_code,happened_at,device_id,status_code,verification_code,work_code,imported_batch_id,source)
            VALUES(?,?,?,?,?,?,?,'remote')""",(employee,stamp,"REMOTE",payload.slot,"portal","0",batch)).lastrowid
        con.execute("INSERT INTO remote_attendance_events(punch_id,employee_code,account_id,arrangement_id,attendance_date,slot) VALUES(?,?,?,?,?,?)",
                    (scan,employee,user["id"],authorization["id"],result["date"],payload.slot))
        return {"ok":True,"recorded_at":stamp}
