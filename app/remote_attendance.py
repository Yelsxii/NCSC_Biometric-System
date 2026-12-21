"""Employee-authorized WFH requests and server-timestamped DTR entries."""
from contextlib import closing
from datetime import date, timedelta
import json
import uuid
from typing import Literal

from fastapi import HTTPException
from pydantic import BaseModel, Field, model_validator
from app.db import connect
from app import work_calendar as wc

SLOTS = ("am_in", "am_out", "pm_in", "pm_out")
class RequestInput(BaseModel):
    model_config = {"extra": "forbid", "str_strip_whitespace": True}
    start_date: date
    end_date: date
    reason: str = Field(min_length=1,max_length=500)

    @model_validator(mode="after")
    def period(self):
        if not 0 <= (self.end_date-self.start_date).days <= 30:
            raise ValueError("Choose a period of up to 31 calendar days.")
        return self

class ReviewInput(BaseModel):
    model_config = {"extra":"forbid","str_strip_whitespace":True}
    action: Literal["approved","declined"]
    note: str = Field(default="",max_length=300)

class PunchInput(BaseModel):
    model_config = {"extra":"forbid"}
    slot: Literal["am_in","am_out","pm_in","pm_out"]

def requests(con,code=None):
    sql = """SELECT r.id,r.employee_code,e.display_name,r.start_date,r.end_date,r.reason,r.status,
             r.review_note,r.reviewed_at,r.created_at FROM wfh_requests r
             JOIN employees e ON e.employee_code=r.employee_code"""
    return [dict(r) for r in con.execute(sql+(" WHERE r.employee_code=?" if code else "")+
        " ORDER BY CASE WHEN r.status='pending' THEN 0 ELSE 1 END,r.id DESC LIMIT 250", (code,) if code else ())]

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
        if con.execute("""SELECT 1 FROM wfh_requests WHERE employee_code=? AND status IN ('pending','approved')
            AND start_date<=? AND end_date>=?""",(code,end,start)).fetchone():
            raise HTTPException(409,"A work-from-home request already covers part of this period.")
        cur=con.execute("INSERT INTO wfh_requests(employee_code,account_id,start_date,end_date,reason) VALUES(?,?,?,?,?)",
                        (code,user["id"],start,end,payload.reason))
        return {"id":cur.lastrowid}

def cancel(user,identifier):
    with closing(connect()) as con, con:
        con.execute("BEGIN IMMEDIATE")
        active(con,user)
        cur=con.execute("UPDATE wfh_requests SET status='cancelled' WHERE id=? AND employee_code=? AND status='pending'",(identifier,user["employee_code"]))
        if not cur.rowcount:
            raise HTTPException(409,"Only your pending requests can be withdrawn.")
    return {"ok":True}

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
            config=wc.ArrangementInput(kind="wfh",start_date=max(date.fromisoformat(row["start_date"]),wc.now_local().date()),
                end_date=date.fromisoformat(row["end_date"]),employees=[row["employee_code"]],reference=f"WFH-{identifier}",remarks=row["reason"][:300])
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
    if not reason:
        minute=now.hour*60+now.minute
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
            "reason":reason,"entries":entries,"allowed_slots":allowed,"required":plan["required"],"suspended":plan["suspended"]},authorization

def status(user):
    with closing(connect()) as con:
        result,_=state(con,user,wc.now_local())
        result["requests"]=requests(con,user["employee_code"])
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
