"""Read-only attendance assessment and explicitly approved, audited offset ledger.

All durations use integer minutes. Existing DTR resolution remains authoritative;
neither training progress nor offset transactions modify source punches or payroll.
"""
from __future__ import annotations

import calendar
import datetime as dt
import hashlib
import json
import math
from contextlib import closing
from typing import Literal

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, model_validator

from app.db import connect

INTERN_TYPES = ("OJT", "GIP")
MANILA = dt.timezone(dt.timedelta(hours=8))
SLOTS = ("am_in", "am_out", "pm_in", "pm_out")


def today():
    return dt.datetime.now(MANILA).date()


def encode(value):
    return json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"), default=str)


def fingerprint(value):
    return hashlib.sha256(encode(value).encode()).hexdigest()


def minutes_label(minutes):
    return f"{minutes // 60}h {minutes % 60:02d}m"


class InternshipInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    required_minutes: int = Field(ge=1, le=600000)
    start_date: dt.date
    target_date: dt.date | None = None
    daily_limit_minutes: int = Field(default=480, ge=60, le=1440)
    include_overtime: bool = False

    @model_validator(mode="after")
    def valid_dates(self):
        if self.start_date < today()-dt.timedelta(days=3660) or not 2000 <= self.start_date.year <= 2100 or self.target_date and (
                not 2000 <= self.target_date.year <= 2100 or self.target_date < self.start_date):
            raise ValueError("Choose a valid internship start and target date.")
        return self


class AssessmentInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    employee_code: str = Field(min_length=1, max_length=64)
    start_date: dt.date
    end_date: dt.date
    offset_date: dt.date
    requested_minutes: int = Field(default=480, ge=1, le=1440)
    min_rendered_minutes: int = Field(default=600, ge=1, le=1440)
    min_after_minutes: int = Field(default=120, ge=1, le=1440)

    @model_validator(mode="after")
    def valid_dates(self):
        from app.device_access import ID_PATTERN
        if not ID_PATTERN.fullmatch(self.employee_code):
            raise ValueError("Choose a valid employee.")
        if not (dt.date(2000, 1, 1) <= self.start_date <= self.end_date <= today()
                and (self.end_date - self.start_date).days <= 366
                and self.end_date < self.offset_date <= dt.date(2100, 12, 31)):
            raise ValueError("Select a completed reporting period (up to 367 days) and a later offset date.")
        return self


class OffsetAction(BaseModel):
    model_config = ConfigDict(extra="forbid")
    assessment: AssessmentInput
    assessment_token: str = Field(min_length=64, max_length=64)
    reference: str = Field(min_length=3, max_length=180)

    @model_validator(mode="after")
    def reference_required(self):
        self.reference = " ".join(self.reference.split())
        if len(self.reference) < 3:
            raise ValueError("Enter the written approval/reference.")
        return self


class OffsetDecision(BaseModel):
    model_config = ConfigDict(extra="forbid")
    decision: Literal["used", "released"]
    reference: str = Field(min_length=3, max_length=180)

    @model_validator(mode="after")
    def reference_required(self):
        self.reference = " ".join(self.reference.split())
        if len(self.reference) < 3:
            raise ValueError("Enter the written approval/reference.")
        return self


def employee_info(code):
    with closing(connect()) as con:
        row = con.execute("""SELECT e.employee_code,e.display_name,e.department,p.position,p.employment_type
          FROM employees e JOIN employee_profiles p ON p.employee_code=e.employee_code
          WHERE e.employee_code=? AND NOT EXISTS
          (SELECT 1 FROM employee_directory_archive a WHERE a.employee_code=e.employee_code)""", (code,)).fetchone()
    if row is None:
        raise HTTPException(404, "Complete the employee's profile before using this assessment.")
    return dict(row)


def read_days(code, start, end):
    """Use the exact same evidence engine as Employee Attendance, in monthly chunks."""
    from app.main import _monitor_days
    while start <= end:
        last = min(end, start.replace(day=calendar.monthrange(start.year, start.month)[1]))
        _, rows, _, _ = _monitor_days(code, start, last + dt.timedelta(days=1))
        yield from rows
        start = last + dt.timedelta(days=1)


def overtime_summary(code, start, end, include_days=False):
    """Total the resolved Employee Attendance 'Overtime earned' column.

    This is a DTR monitoring total, not an authorized offset or payroll credit.
    Numeric zero is distinct from missing/unresolved overtime.
    """
    end = min(end, today())
    if start < dt.date(2000, 1, 1) or start > end or (end-start).days > 366:
        raise HTTPException(422, "Choose an elapsed attendance period of at most 367 days.")
    person = employee_info(code)
    total, counted, positive, held = 0, 0, 0, []
    daily=[]
    for day in read_days(code, start, end):
        if day.get("is_future"):
            continue
        m = day.get("monitoring", {})
        seconds = m.get("overtime_seconds")
        unresolved = not m.get("complete") or day.get("source_conflicts") or day.get("remark_issues")
        if unresolved:
            needs_review=bool(day.get("has_attendance_entries") or type(seconds) is int)
            if needs_review:
                held.append(day["date"])
            if include_days:daily.append({"date":day["date"],"seconds":None,"status":"Needs review" if needs_review else "No resolved entry"})
            continue
        if type(seconds) is not int or seconds < 0:
            if include_days:daily.append({"date":day["date"],"seconds":None,"status":"Not recorded"})
            continue
        if include_days:daily.append({"date":day["date"],"seconds":seconds,"status":"Recorded"})
        counted += 1
        positive += seconds > 0
        total += seconds
    result={"employee": person, "start_date": start.isoformat(), "end_date": end.isoformat(),
            "total_seconds": total if counted else None, "counted_days": counted,
            "overtime_days": positive, "held_dates": held}
    if include_days:
        result["days"]=daily
    return result


def verified_day(day):
    """No credit for future/ambiguous/official activity or incomplete punches."""
    m = day.get("monitoring", {})
    plan = day.get("work_plan", {})
    slots = day.get("display_slots", {})
    # Calendar-authorized half days require only the pairs in the remaining
    # duty sessions. WFH requires authenticated remote or explicit HR evidence.
    calendar_complete = m.get("undertime_origin") == "work_calendar" and bool(plan.get("suspended_minutes") or plan.get("modified"))
    remote_verified = bool(plan.get("wfh") and any(v and v.get("origin") in ("remote","hr_approved") for v in slots.values())
                           and day.get("work_calendar_remark") in ("Work from home","Work from home with partial suspension"))
    return bool(not day.get("official_activity") and not day.get("is_future") and m.get("complete")
                and isinstance(m.get("total_seconds"), int) and m["total_seconds"] > 0
                and not day.get("source_conflicts") and not day.get("remark_issues")
                and not day.get("travel_order") and not day.get("leave_status")
                and not day.get("documented_status") and not day.get("aja_periods")
                and not m.get("aja_review") and (not plan.get("wfh") or remote_verified)
                and (all(day.get("display_slots", {}).get(k) for k in SLOTS)
                     or calendar_complete or (day.get("is_weekend") or day.get("calendar",{}).get("holiday_name"))))


def internship_settings(con, code):
    row = con.execute("""SELECT required_minutes,start_date,target_date,daily_limit_minutes,include_overtime
                         FROM internship_programs WHERE employee_code=?""", (code,)).fetchone()
    if row is None:
        return None
    return {**dict(row), "include_overtime": bool(row["include_overtime"])}


def save_internship(con, code, program, actor):
    old = internship_settings(con, code)
    if old == (program.model_dump(mode="json") if program else None):
        return
    if program is None:
        con.execute("DELETE FROM internship_programs WHERE employee_code=?", (code,))
    else:
        values = program.model_dump(mode="json")
        con.execute("""INSERT INTO internship_programs(employee_code,required_minutes,start_date,target_date,
          daily_limit_minutes,include_overtime,updated_by) VALUES(?,?,?,?,?,?,?)
          ON CONFLICT(employee_code) DO UPDATE SET required_minutes=excluded.required_minutes,start_date=excluded.start_date,
          target_date=excluded.target_date,daily_limit_minutes=excluded.daily_limit_minutes,
          include_overtime=excluded.include_overtime,updated_by=excluded.updated_by,updated_at=CURRENT_TIMESTAMP""",
          (code, *[values[k] for k in ("required_minutes", "start_date", "target_date", "daily_limit_minutes", "include_overtime")], actor))
    new = internship_settings(con, code)
    if old != new:
        audit(con, actor, "internship_configured", {"employee_code":code,"before":old,"after":new})


def internship_progress(code):
    person = employee_info(code)
    if person["employment_type"] not in INTERN_TYPES:
        return {"applicable": False}
    with closing(connect()) as con:
        config = internship_settings(con, code)
    if not config:
        return {"applicable": True, "configured": False}
    first = dt.date.fromisoformat(config["start_date"])
    last = today()
    # Bounded to avoid accidentally walking decades of data.
    if (last-first).days > 3660:
        raise HTTPException(422, "Internship history exceeds the supported ten-year period; verify the start date.")
    # OJT training targets use all validated DTR rendered time, matching the
    # internship sheet (including overtime). Legacy eight-hour caps and the
    # optional overtime setting remain applicable to GIP only. No stored
    # program dates, targets, or original attendance records are rewritten.
    include_overtime = person["employment_type"] == "OJT" or config["include_overtime"]
    rendered, credited, held, days = 0, 0, [], 0
    for day in read_days(code, first, last):
        official = day.get("official_activity")
        if official:
            # Explicit HR-certified activity hours are training credit, but
            # never overtime or offset entitlement.
            actual = official["credited_minutes"]
            rendered += actual
            credited += actual if include_overtime else min(actual, config["daily_limit_minutes"])
            days += 1
            continue
        if not verified_day(day):
            if day.get("has_attendance_entries") or day.get("review", {}).get("official_activity"):
                held.append(day["date"])
            continue
        actual = day["monitoring"]["total_seconds"] // 60
        rendered += actual
        scheduled = day.get("work_plan", {}).get("required_minutes", 480)
        cap = min(config["daily_limit_minutes"], scheduled)
        count = actual if include_overtime else min(actual, cap)
        credited += count
        days += bool(count)
    required = config["required_minutes"]
    remaining = max(0, required - credited)
    # Estimate on actual configured calendar, skipping holidays and suspensions.
    from app.work_calendar import load_rules, work_plan
    from app.holiday_sync import cached_calendar
    from app.holidays import national_holiday
    estimate, estimated_days = None, 0
    forecast_start = max(last + dt.timedelta(days=1), first)
    forecast_end = forecast_start + dt.timedelta(days=730)
    with closing(connect()) as con:
        rules = load_rules(con, forecast_start.isoformat(), forecast_end.isoformat())
        synced, _, _ = cached_calendar(con, forecast_start.isoformat(), forecast_end.isoformat())
        manual_holidays = dict(con.execute("SELECT attendance_date,holiday_name FROM attendance_calendar WHERE attendance_date BETWEEN ? AND ?", (forecast_start.isoformat(),forecast_end.isoformat())))
    left = remaining
    if left:
        for i in range(731):
            day = forecast_start + dt.timedelta(days=i)
            iso = day.isoformat()
            holiday = manual_holidays.get(iso, synced.get(iso, national_holiday(iso)))
            available = min(config["daily_limit_minutes"],work_plan(rules,code,day,bool(holiday))["required_minutes"])
            if available <= 0:
                continue
            estimated_days += 1
            left -= available
            if left <= 0:
                estimate = iso
                break
    return {"applicable": True, "configured": True, **config, "include_overtime": include_overtime,
            "as_of": last.isoformat(), "rendered_minutes": rendered,"credited_minutes": credited,
            "remaining_minutes": remaining, "excess_minutes":max(0,credited-required),
            "percentage": min(100, round(100*credited/required,1)), "credited_days": days,
            "held_dates": held, "estimated_days": estimated_days if estimate else (0 if not remaining else None),
            "estimated_completion": estimate,
            "note":"Credited DTR hours are a monitoring estimate, not a certification. Incomplete or conflicting records are held; only explicitly credited official activities are included."}


def qualifying_record(day, policy):
    if not verified_day(day) or not all(day.get("display_slots",{}).get(k) for k in SLOTS):
        return None
    scheduled = day.get("work_plan", {}).get("scheduled", [])
    if not scheduled or day.get("is_weekend") or day.get("calendar",{}).get("holiday_name"):
        return None
    # Count only recorded working intervals after the actual scheduled logout.
    # Default regular schedule ends at 5 PM; modified schedules use their own end.
    logout = max(b for _,b in scheduled)
    times = {k:day["display_slots"][k]["happened_at"][11:19] for k in SLOTS}
    seconds = {k:sum(int(v)*60**(2-i) for i,v in enumerate(t.split(":"))) for k,t in times.items()}
    after = sum(max(0,seconds[b]-max(seconds[a],logout*60)) for a,b in (("am_in","am_out"),("pm_in","pm_out"))) //60
    rendered = day["monitoring"]["total_seconds"] //60
    ot = day["monitoring"].get("overtime_seconds")
    record = {"date":day["date"],"times":times,"rendered_minutes":rendered,
              "dtr_overtime_minutes":None if ot is None else max(0,ot//60),
              "after_minutes":after,"logout":f"{logout//60:02d}:{logout%60:02d}",
              "qualified":rendered>=policy.min_rendered_minutes and after>=policy.min_after_minutes}
    # Evidence fingerprint deliberately excludes the assessment thresholds: a
    # credit approved under one policy can only be spent against the same evidence.
    record["evidence"] = fingerprint({k:v for k,v in record.items() if k!="qualified"})
    return record


def audit(con, actor, action, details):
    con.execute("INSERT INTO audit_events(actor_id,action,entity,entity_id,details) VALUES(?,?,?,0,?)",
                (actor,action,"attendance_insights",encode(details)))


def ledger(con, code):
    credits = [dict(r) for r in con.execute("""SELECT c.*,
      COALESCE(SUM(CASE WHEN t.state='reserved' THEN a.minutes ELSE 0 END),0) AS reserved_minutes,
      COALESCE(SUM(CASE WHEN t.state='used' THEN a.minutes ELSE 0 END),0) AS used_minutes
      FROM offset_credits c LEFT JOIN offset_allocations a ON a.employee_code=c.employee_code AND a.earned_date=c.earned_date
      LEFT JOIN offset_transactions t ON t.id=a.transaction_id
      WHERE c.employee_code=? GROUP BY c.employee_code,c.earned_date ORDER BY c.earned_date""",(code,))]
    for item in credits:
        item["available_minutes"]=item["minutes"]-item["reserved_minutes"]-item["used_minutes"]
    transactions=[dict(r) for r in con.execute("SELECT id,offset_date,minutes,state,reference,decision_reference,created_at,updated_at FROM offset_transactions WHERE employee_code=? ORDER BY id DESC LIMIT 200",(code,))]
    return credits,transactions


def revision(con):
    return con.execute("SELECT version FROM attendance_refresh_revision WHERE id=1").fetchone()[0]


def assessment(policy):
    with closing(connect()) as con:
        before=revision(con)
    person=employee_info(policy.employee_code)
    records, held = [], []
    for day in read_days(policy.employee_code,policy.start_date,policy.end_date):
        row=qualifying_record(day,policy)
        if row and row["qualified"]:
            records.append(row)
        elif row is None and day.get("has_attendance_entries"):
            held.append(day["date"])
    with closing(connect()) as con:
        credits, history=ledger(con,policy.employee_code)
        if revision(con)!=before:
            raise HTTPException(409,"Attendance changed during assessment. Please retry.")
    current={r["date"]:r for r in records}
    # Frozen approvals remain in the ledger. Changed source records are held
    # from further use until HR reconciles them; used allocations are never erased.
    available=approved=reserved=used=stale=0
    for credit in credits:
        if not policy.start_date.isoformat() <= credit["earned_date"] <= policy.end_date.isoformat():
            continue
        approved+=credit["minutes"];reserved+=credit["reserved_minutes"];used+=credit["used_minutes"]
        row=current.get(credit["earned_date"])
        if row and row["evidence"]==credit["evidence"] and credit["minutes"]<=row["after_minutes"]:
            available+=credit["available_minutes"]
        else:
            stale+=credit["available_minutes"]
    qualifying=sum(r["after_minutes"] for r in records)
    token=fingerprint({"policy":policy.model_dump(mode="json"),"records":records,"credits":credits,"history":history})
    return {"employee":person,"policy":policy.model_dump(mode="json"),"records":records,"held_dates":held,
            "recorded_minutes":qualifying,"remaining_assessment_minutes":qualifying-policy.requested_minutes,
            "approved_minutes":approved,"reserved_minutes":reserved,"used_minutes":used,"available_minutes":available,
            "stale_minutes":stale,"remaining_approved_minutes":available-policy.requested_minutes,
            "sufficient_assessment":qualifying>=policy.requested_minutes,"sufficient_approved":available>=policy.requested_minutes,
            "history":history,"assessment_token":token,"source_revision":before}


def record_action(action,actor,kind):
    # Do not trust the client's reported numbers. Re-evaluate current evidence,
    # then serialize ledger changes under BEGIN IMMEDIATE to prevent duplicate use.
    data=assessment(action.assessment)
    if data["assessment_token"]!=action.assessment_token:
        raise HTTPException(409,"The assessment changed. Review it again before recording an action.")
    code=action.assessment.employee_code
    records={r["date"]:r for r in data["records"]}
    with closing(connect()) as con,con:
        con.execute("BEGIN IMMEDIATE")
        if revision(con)!=data["source_revision"]:
            raise HTTPException(409,"Attendance changed. Review it again.")
        credits,history=ledger(con,code)
        token=fingerprint({"policy":data["policy"],"records":data["records"],"credits":credits,"history":history})
        if token!=action.assessment_token:
            raise HTTPException(409,"The offset ledger changed. Review the assessment again.")
        if kind=="approve":
            if not records:
                raise HTTPException(422,"There are no qualifying records to approve.")
            existing={c["earned_date"]:c for c in credits}
            added=0
            for date,row in records.items():
                if date in existing:
                    old=existing[date]
                    if old["evidence"]!=row["evidence"]:
                        if old["reserved_minutes"] or old["used_minutes"]:
                            raise HTTPException(409,"An approved record with an existing allocation changed. Release any reservation and reconcile used credits with HR.")
                        con.execute("""UPDATE offset_credits SET minutes=?,evidence=?,policy_json=?,reference=?,approved_by=?,approved_at=CURRENT_TIMESTAMP
                            WHERE employee_code=? AND earned_date=?""",
                            (row["after_minutes"],row["evidence"],encode(data["policy"]),action.reference,actor,code,date))
                        audit(con,actor,"offset_credit_reapproved",{"employee_code":code,"date":date,"before":old,"after":row,"reference":action.reference})
                    continue
                con.execute("""INSERT INTO offset_credits(employee_code,earned_date,minutes,evidence,policy_json,
                  reference,approved_by) VALUES(?,?,?,?,?,?,?)""",
                  (code,date,row["after_minutes"],row["evidence"],encode(data["policy"]),action.reference,actor))
                added+=row["after_minutes"]
            if added:
                audit(con,actor,"offset_credit_approved",{"employee_code":code,"minutes":added,"reference":action.reference,"assessment":data["policy"]})
        else:
            need=action.assessment.requested_minutes
            if con.execute("SELECT 1 FROM offset_transactions WHERE employee_code=? AND offset_date=? AND state IN ('reserved','used')",(code,action.assessment.offset_date.isoformat())).fetchone():
                raise HTTPException(409,"An offset already exists for this employee and date.")
            eligible=[c for c in credits if c["earned_date"] in records and c["evidence"]==records[c["earned_date"]]["evidence"]
                      and c["minutes"]<=records[c["earned_date"]]["after_minutes"] and c["available_minutes"]>0]
            if sum(c["available_minutes"] for c in eligible)<need:
                raise HTTPException(409,"Insufficient approved, unused hours. Review credits first.")
            tx=con.execute("""INSERT INTO offset_transactions(employee_code,offset_date,minutes,state,reference,created_by)
                VALUES(?,?,?,'reserved',?,?)""",(code,action.assessment.offset_date.isoformat(),need,action.reference,actor)).lastrowid
            for c in eligible:
                count=min(need,c["available_minutes"])
                con.execute("INSERT INTO offset_allocations(transaction_id,employee_code,earned_date,minutes) VALUES(?,?,?,?)",
                    (tx,code,c["earned_date"],count))
                need-=count
                if not need:break
            audit(con,actor,"offset_reserved",{"employee_code":code,"transaction_id":tx,"reference":action.reference})
    # The transaction is committed before recalculating; distinguish a
    # concurrent refresh from an unsuccessful write so HR does not retry it.
    for _ in range(2):
        try:
            return assessment(action.assessment)
        except HTTPException as exc:
            if exc.status_code != 409:
                raise
    raise HTTPException(409, "Action recorded. Attendance changed during refresh; assess again to view the updated balance.")


def decide_offset(transaction_id, payload, actor):
    # Source evidence can be corrected while a reservation is outstanding.
    # Never mark changed evidence used without releasing/reassessing it.
    checked_revision=None
    if payload.decision=="used":
        with closing(connect()) as con:
            checked_revision=revision(con)
            entry=con.execute("SELECT * FROM offset_transactions WHERE id=?",(transaction_id,)).fetchone()
            allocations=[dict(r) for r in con.execute("""SELECT c.* FROM offset_allocations a
                JOIN offset_credits c ON c.employee_code=a.employee_code AND c.earned_date=a.earned_date
                WHERE a.transaction_id=?""",(transaction_id,))]
        if entry is None:raise HTTPException(404,"Offset transaction not found.")
        if entry["state"]!="reserved":raise HTTPException(409,"Only reserved offsets can be updated.")
        if entry["offset_date"]>today().isoformat():raise HTTPException(422,"A future offset cannot be marked used.")
        for credit in allocations:
            day=dt.date.fromisoformat(credit["earned_date"])
            saved_policy=AssessmentInput.model_validate_json(credit["policy_json"])
            resolved=list(read_days(credit["employee_code"],day,day))
            current=qualifying_record(resolved[0],saved_policy) if resolved else None
            if not current or current["evidence"]!=credit["evidence"]:
                raise HTTPException(409,"Reserved source evidence changed. Release and reassess the offset before marking it used.")
    with closing(connect()) as con,con:
        con.execute("BEGIN IMMEDIATE")
        if checked_revision is not None and revision(con)!=checked_revision:
            raise HTTPException(409,"Attendance changed. Retry the decision.")
        row=con.execute("SELECT * FROM offset_transactions WHERE id=?",(transaction_id,)).fetchone()
        if row is None:raise HTTPException(404,"Offset transaction not found.")
        if row["state"]!="reserved":raise HTTPException(409,"Only reserved offsets can be updated.")
        if payload.decision=="used" and row["offset_date"]>today().isoformat():
            raise HTTPException(422,"A future offset cannot be marked used.")
        con.execute("UPDATE offset_transactions SET state=?,decision_reference=?,updated_by=?,updated_at=CURRENT_TIMESTAMP WHERE id=?",
                    (payload.decision,payload.reference,actor,transaction_id))
        audit(con,actor,"offset_"+payload.decision,{"transaction_id":transaction_id,"employee_code":row["employee_code"],"reference":payload.reference})
    return {"ok":True}
