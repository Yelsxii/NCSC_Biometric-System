"""Local, audited work calendar. All times are Manila wall-clock time.
No punch, approved leave, or payroll ledger is modified by this module.
"""
from datetime import date, datetime, time, timedelta, timezone
from contextlib import closing
from typing import Literal
import json
from fastapi import HTTPException
from pydantic import BaseModel, Field, model_validator
from app.db import connect
from app.device_access import authorized_ids
from app.holidays import DATES, national_holiday

PHT = timezone(timedelta(hours=8))
LABELS = {"suspension":"Work suspension","schedule":"Modified schedule","wfh":"Work from home"}
DEFAULT = [(480,720),(780,1020)]

def now_local():
    return datetime.now(PHT).replace(tzinfo=None)

def minute(clock):
    return int(clock[:2])*60 + int(clock[3:5])

def clock(value):
    return f"{value//60:02d}:{value%60:02d}"

def merge_ranges(ranges):
    result = []
    for a,b in sorted(ranges):
        if b<=a:
            continue
        if result and a<=result[-1][1]:
            result[-1][1] = max(result[-1][1],b)
        else:
            result.append([a,b])
    return result

def subtract_ranges(base, exclusions):
    for x,y in merge_ranges(exclusions):
        base = [(a,b) for lo,hi in base for a,b in
                ((lo,min(hi,x)),(max(lo,y),hi)) if a<b] if x<y else base
    return base

def duration(ranges):
    return sum(b-a for a,b in ranges)

def intersection(a,b):
    return merge_ranges((max(x,u),min(y,v)) for x,y in a for u,v in b)

class ArrangementInput(BaseModel):
    model_config = {"extra":"forbid","str_strip_whitespace":True}
    kind: Literal["suspension","schedule","wfh"]
    start_date: date
    end_date: date | None = None
    start_time: str = Field(default="00:00",pattern=r"^(?:[01]\d|2[0-3]):[0-5]\d$")
    end_time: str = Field(default="23:59",pattern=r"^(?:[01]\d|2[0-3]):[0-5]\d$")
    full_day: bool = True
    suspension_coverage: Literal["full","am","pm","specific"] | None = None
    employees: list[str] = Field(default_factory=list,max_length=300)
    selected_dates: list[date] | None = Field(default=None,min_length=1,max_length=31)
    repeat_daily: bool = False
    weekdays: list[int] = Field(default_factory=lambda:[0,1,2,3,4],min_length=1,max_length=7)
    work_start: str = Field(default="08:00",pattern=r"^(?:[01]\d|2[0-3]):[0-5]\d$")
    break_start: str = Field(default="12:00",pattern=r"^(?:[01]\d|2[0-3]):[0-5]\d$")
    break_end: str = Field(default="13:00",pattern=r"^(?:[01]\d|2[0-3]):[0-5]\d$")
    work_end: str = Field(default="17:00",pattern=r"^(?:[01]\d|2[0-3]):[0-5]\d$")
    reference: str = Field(min_length=1,max_length=140)
    remarks: str = Field(default="",max_length=300)

    @model_validator(mode="after")
    def check(self):
        if not 2000<=self.start_date.year<=2100 or (self.end_date and not self.start_date<=self.end_date<=date(2100,12,31)):
            raise ValueError("Choose a valid effective period.")
        if self.selected_dates is not None:
            if self.end_date is None or len(set(self.selected_dates))!=len(self.selected_dates) or any(not self.start_date<=day<=self.end_date for day in self.selected_dates):
                raise ValueError("Choose valid selected dates.")
            self.selected_dates=sorted(self.selected_dates)
            if self.selected_dates[0]!=self.start_date or self.selected_dates[-1]!=self.end_date:
                raise ValueError("The effective period must match the selected dates.")
        if len(set(self.weekdays))!=len(self.weekdays) or any(x not in range(7) for x in self.weekdays):
            raise ValueError("Choose valid working days.")
        if self.kind=="schedule" and not self.work_start<self.break_start<=self.break_end<self.work_end:
            raise ValueError("Work and break times must follow chronological order.")
        if self.kind=="suspension" and self.suspension_coverage is not None:
            self.full_day = self.suspension_coverage != "specific"
        if self.kind=="suspension" and not self.full_day and self.selected_dates is not None:
            self.repeat_daily=True
        if self.repeat_daily and (self.kind!="suspension" or self.full_day or self.end_date is None):
            raise ValueError("Daily specific time requires a fixed suspension period.")
        if self.kind=="suspension" and not self.full_day and (self.repeat_daily or self.end_date==self.start_date) and self.start_time>=self.end_time:
            raise ValueError("Suspension end must be later than its start.")
        return self

def interval(payload):
    start = datetime.combine(payload.start_date,time.fromisoformat(payload.start_time if payload.kind=="suspension" and not payload.full_day else "00:00"))
    if payload.end_date is None:
        return start,None
    if payload.kind=="suspension" and not payload.full_day:
        end = datetime.combine(payload.end_date,time.fromisoformat(payload.end_time))
    else:
        end = datetime.combine(payload.end_date+timedelta(days=1),time.min)
    if end<=start:
        raise HTTPException(422,"Choose an end after the start.")
    return start,end

def schedule_overlap(row,payload,start,end):
    """Check actual shared duty dates, not only overlapping date envelopes."""
    config=json.loads(row["configuration"])
    first=max(start.date(),datetime.fromisoformat(row["start_at"]).date())
    last=min((end or datetime.max).date(),datetime.fromisoformat(row["end_at"]).date() if row["end_at"] else date.max)
    weekdays=set(config["weekdays"])&set(payload.weekdays)
    if first>=last or not weekdays:
        return False
    old_dates=config.get("selected_dates")
    new_dates={d.isoformat() for d in payload.selected_dates} if payload.selected_dates else None
    if old_dates is not None or new_dates is not None:
        days=set(old_dates) if old_dates is not None else new_dates
        if new_dates is not None and old_dates is not None:
            days=days&new_dates
        return any(first<=date.fromisoformat(d)<last and date.fromisoformat(d).weekday() in weekdays for d in days)
    return any((first+timedelta(days=i)).weekday() in weekdays for i in range(min(7,(last-first).days)))


def save_arrangement(payload,actor):
    start,end = interval(payload)
    codes = sorted(set(payload.employees))
    with closing(connect()) as con, con:
        con.execute("BEGIN IMMEDIATE")
        existing = {r[0] for r in con.execute("SELECT employee_code FROM employees")}
        if not set(codes)<=existing:
            raise HTTPException(422,"One or more employees no longer exist.")
        # Concurrent schedules for overlapping scopes are ambiguous. Explicitly
        # end the earlier schedule before adding a replacement.
        if payload.kind=="schedule":
            for row in con.execute("SELECT * FROM work_arrangements WHERE kind='schedule' AND start_at<? AND (end_at IS NULL OR end_at>?)",
                    ((end or datetime.max).isoformat(sep=" "),start.isoformat(sep=" "))):
                other = set(json.loads(row["employee_codes"]))
                if (not codes or not other or other.intersection(codes)) and schedule_overlap(row,payload,start,end):
                    raise HTTPException(409,"An overlapping modified schedule exists for the selected dates and employees.")
        config = payload.model_dump(mode="json")
        cur = con.execute("""INSERT INTO work_arrangements(kind,start_at,end_at,employee_codes,configuration,reference,remarks,created_by)
            VALUES(?,?,?,?,?,?,?,?)""",(payload.kind,start.isoformat(sep=" "),end.isoformat(sep=" ") if end else None,json.dumps(codes),json.dumps(config),payload.reference,payload.remarks,actor))
        con.execute("INSERT INTO audit_events(actor_id,action,entity,entity_id,details) VALUES(?,?,?,?,?)",(actor,"created","work_arrangement",cur.lastrowid,json.dumps(config)))
        return {"id":cur.lastrowid}

class EndArrangementInput(BaseModel):
    model_config = {"extra":"forbid","str_strip_whitespace":True}
    effective_date: date
    effective_time: str = Field(default="00:00",pattern=r"^(?:[01]\d|2[0-3]):[0-5]\d$")
    reference: str = Field(min_length=1,max_length=140)

def end_arrangement(identifier,payload,actor):
    with closing(connect()) as con, con:
        con.execute("BEGIN IMMEDIATE")
        row = con.execute("SELECT * FROM work_arrangements WHERE id=?",(identifier,)).fetchone()
        if not row:
            raise HTTPException(404,"Arrangement not found.")
        if not 2000<=payload.effective_date.year<=2100:
            raise HTTPException(422,"Choose a valid end date.")
        if row["kind"]=="suspension":
            end = datetime.combine(payload.effective_date,time.fromisoformat(payload.effective_time))
        else:
            end = datetime.combine(payload.effective_date,time.min)
        stamp = end.isoformat(sep=" ")
        if stamp<=row["start_at"]:
            raise HTTPException(422,"The end must be after the original start.")
        if row["end_at"] and row["end_at"]<=stamp:
            raise HTTPException(409,"The new end must be earlier than the existing end.")
        con.execute("UPDATE work_arrangements SET end_at=? WHERE id=?",(stamp,identifier))
        con.execute("INSERT INTO audit_events(actor_id,action,entity,entity_id,details) VALUES(?,?,?,?,?)",(actor,"ended","work_arrangement",identifier,json.dumps({"previous_end":row["end_at"],"end_at":stamp,"reference":payload.reference})))
    return {"ok":True}

def load_rules(con,start,end,*,official_only=False):
    # Employee filings remain attendance rules, but only HR-created arrangements
    # belong to the office-wide calendar display.
    exclusion = " AND NOT EXISTS (SELECT 1 FROM wfh_requests w WHERE w.arrangement_id=work_arrangements.id)" if official_only else ""
    return [dict(r)|{"codes":json.loads(r["employee_codes"]),"config":json.loads(r["configuration"])}
        for r in con.execute("SELECT * FROM work_arrangements WHERE start_at<? AND (end_at IS NULL OR end_at>?) AND NOT EXISTS (SELECT 1 FROM wfh_requests w WHERE w.arrangement_id=work_arrangements.id AND w.status='cancelled')"+exclusion+" ORDER BY id",
        (end+" 00:00:00",start+" 00:00:00"))]

def applicable(rule,code,day):
    selected=rule.get("config",{}).get("selected_dates")
    return (selected is None or day.isoformat() in selected) and (not rule["codes"] or code in rule["codes"]) and rule["start_at"] < (day+timedelta(days=1)).isoformat()+" 00:00:00" and (not rule["end_at"] or rule["end_at"]>day.isoformat()+" 00:00:00")

def work_plan(rules,code,day,holiday=False):
    matches = [r for r in rules if applicable(r,code,day)]
    schedules = [r for r in matches if r["kind"]=="schedule"]
    plan = schedules[-1]["config"] if schedules else None
    scheduled = [] if holiday else ([(minute(plan["work_start"]),minute(plan["break_start"])),(minute(plan["break_end"]),minute(plan["work_end"]))] if plan and day.weekday() in plan["weekdays"] else [] if plan else list(DEFAULT) if day.weekday()<5 else [])
    day_start = datetime.combine(day,time.min)
    suspended = []
    for r in matches:
        if r["kind"]=="suspension":
            lo = max(0,int((datetime.fromisoformat(r["start_at"])-day_start).total_seconds()//60))
            hi = min(1440,int((datetime.fromisoformat(r["end_at"])-day_start).total_seconds()//60)) if r["end_at"] else 1440
            if r["config"].get("repeat_daily"):
                lo=max(lo,minute(r["config"]["start_time"]))
                hi=min(hi,minute(r["config"]["end_time"]))
            if lo<hi:
                coverage = r["config"].get("suspension_coverage")
                if coverage in ("am","pm"):
                    session = scheduled[:1] if coverage=="am" else scheduled[1:]
                    suspended.extend(intersection(session, [(lo,hi)]))
                else:
                    suspended.append((lo,hi))
    suspended = intersection(scheduled,suspended)
    required = subtract_ranges(scheduled,suspended)
    # WFH changes the location/evidence of required work, not the duty calendar.
    # Retain matching orders in rules even when no work is required that day.
    wfh = bool(required) and any(r["kind"]=="wfh" and day.weekday() in r["config"]["weekdays"] for r in matches)
    return {"rules":[{"id":r["id"],"kind":r["kind"],"reference":r["reference"]} for r in matches],
        "scheduled":scheduled,"required":required,"suspended":suspended,"wfh":wfh,
        "modified":bool(plan),"required_minutes":duration(required),"suspended_minutes":duration(suspended)}

def anomaly_dates(con,start,end):
    # Only recent completed office days. Never infer a suspension from silence.
    today = now_local().date()
    first = max(date.fromisoformat(start),date(2026,12,4))
    last = min(date.fromisoformat(end),today+timedelta(days=1))
    codes = sorted(authorized_ids(con))
    if len(codes)<3 or first>=last:
        return set()
    seen = {r[0] for r in con.execute("SELECT DISTINCT substr(happened_at,1,10) FROM active_punches WHERE happened_at>=? AND happened_at<? AND employee_code IN ("+",".join("?" for _ in codes)+")",(first.isoformat(),last.isoformat(),*codes))}
    overrides = {r[0]:r[1] for r in con.execute("SELECT attendance_date,holiday_name FROM attendance_calendar WHERE attendance_date>=? AND attendance_date<?",(first.isoformat(),last.isoformat()))}
    from app.holiday_sync import cached_calendar
    synced,_,_ = cached_calendar(con,first.isoformat(),last.isoformat())
    rules = load_rules(con,first.isoformat(),last.isoformat())
    gaps = set()
    for i in range((last-first).days):
        d = first+timedelta(days=i)
        key = d.isoformat()
        if key in seen or overrides.get(key,synced.get(key,national_holiday(key))):
            continue
        plans = [work_plan(rules,code,d) for code in codes]
        expected = [p for p in plans if p["required_minutes"] and not p["wfh"]]
        if len(expected)<3:
            continue
        if d==today and minute(now_local().strftime("%H:%M"))<max(b for p in expected for a,b in p["required"]):
            continue
        gaps.add(key)
    return gaps

def upcoming_office_holidays(con, first, days=90):
    """Display the same declared dates and precedence used by attendance.
    Never invent dates from provisional planning estimates or failed source checks.
    """
    start, end = first.isoformat(), (first + timedelta(days=days - 1)).isoformat()
    records = {day: {"day": day, "name": name, "origin": "National calendar"}
               for day, name in DATES.items() if start <= day <= end}
    for row in con.execute("SELECT day,name FROM holiday_sync_dates WHERE day BETWEEN ? AND ?", (start, end)):
        records[row[0]] = {"day": row[0], "name": row[1], "origin": "Calendar update"}
    for row in con.execute("SELECT attendance_date,holiday_name FROM attendance_calendar WHERE attendance_date BETWEEN ? AND ?", (start, end)):
        if row[1]:
            records[row[0]] = {"day": row[0], "name": row[1], "origin": "Office calendar"}
        else:
            records.pop(row[0], None)
    return [records[day] for day in sorted(records)]


def month_bounds(month, today):
    if month is None:
        first = today.replace(day=1)
    else:
        try:
            first = date.fromisoformat(month + "-01")
            if first.strftime("%Y-%m") != month or not 2000 <= first.year <= 2100:
                raise ValueError
        except (TypeError, ValueError):
            raise HTTPException(422, "Choose a valid calendar month.")
    end = (first.replace(day=28) + timedelta(days=4)).replace(day=1)
    return first, end


def calendar_month_view(con, first, end):
    rules = load_rules(con, first.isoformat(), end.isoformat(), official_only=True)
    return {
        "month": first.strftime("%Y-%m"),
        "holidays": upcoming_office_holidays(con, first, (end-first).days),
        "arrangements": [
            {"id": r["id"], "kind": r["kind"], "start_at": r["start_at"],
             "end_at": r["end_at"], "reference": r["reference"],
             "employee_count": len(r["codes"]), "suspension_coverage":r["config"].get("suspension_coverage"), "selected_dates":r["config"].get("selected_dates"), "repeat_daily":r["config"].get("repeat_daily",False), "start_time":r["config"].get("start_time"), "end_time":r["config"].get("end_time")}
            for r in rules
        ],
    }


def calendar_data(month=None):
    today = now_local().date()
    first, end = month_bounds(month, today)
    with closing(connect()) as con:
        rows = [dict(r)|{"employees":json.loads(r["employee_codes"]),"suspension_coverage":json.loads(r["configuration"]).get("suspension_coverage"),"selected_dates":json.loads(r["configuration"]).get("selected_dates"),"weekdays":json.loads(r["configuration"]).get("weekdays"),"repeat_daily":json.loads(r["configuration"]).get("repeat_daily",False),"start_time":json.loads(r["configuration"]).get("start_time"),"end_time":json.loads(r["configuration"]).get("end_time"),"work_start":json.loads(r["configuration"]).get("work_start"),"work_end":json.loads(r["configuration"]).get("work_end")} for r in con.execute("SELECT id,kind,start_at,end_at,employee_codes,configuration,reference,remarks FROM work_arrangements WHERE NOT EXISTS (SELECT 1 FROM wfh_requests w WHERE w.arrangement_id=work_arrangements.id) ORDER BY start_at DESC,id DESC LIMIT 250")]
        employees = [dict(r) for r in con.execute("SELECT employee_code,display_name,department FROM employees ORDER BY display_name")]
        anomalies = sorted(anomaly_dates(con,(today-timedelta(days=14)).isoformat(),(today+timedelta(days=1)).isoformat()),reverse=True)
        from app.holiday_sync import status_view
        holidays = status_view(con)
        holidays["office_upcoming"] = upcoming_office_holidays(con, today)
        monthly = calendar_month_view(con, first, end)
    return {"arrangements":rows,"employees":employees,"anomalies":anomalies,"now":now_local().isoformat(sep=" "),"holidays":holidays,"monthly":monthly}

def _has_review_content(day):
    """A legacy empty save is not evidence that an attendance gap was resolved."""
    review = day.get("review", {})
    return (any(day.get("slots", {}).values()) or review.get("undertime_minutes") is not None
            or any(review.get(key) for key in ("approved_times", "activity_type",
                   "activity_reference", "remark", "official_activity")))


def apply_day(day,plan,anomaly=False):
    """Modify derived monitoring only; no fake time slots or automatic credit."""
    day["work_plan"] = plan
    if day.get("calendar",{}).get("holiday_name"):
        return
    metrics = day["monitoring"]
    if day["is_future"] and plan["rules"]:
        if not plan["required_minutes"] and (plan["suspended_minutes"] or plan["modified"]):
            day["work_offday"] = True
            day["work_calendar_remark"] = day["display_remark"] = "Scheduled suspension" if plan["suspended_minutes"] else "Scheduled rest day"
        return
    if day["is_future"]:
        return
    label = ""
    if plan["rules"] and (plan["modified"] or plan["suspended_minutes"] or plan["wfh"]):
        if not plan["required_minutes"] and (plan["suspended_minutes"] or plan["modified"]):
            label = "Work suspended" if plan["suspended_minutes"] else "Scheduled rest day"
            metrics.update(undertime_seconds=None,overtime_seconds=None,undertime_origin="not_applicable",complete=False,total_seconds=None)
            day["work_offday"] = True
        elif day.get("travel_order") or day.get("leave_status") or day.get("documented_status") or day.get("aja_periods"):
            # Existing official activities retain their evidence; overlapping
            # arrangements need HR review rather than inferred payable hours.
            metrics.update(undertime_seconds=None,overtime_seconds=None,undertime_origin="work_calendar_review")
            label = "Work arrangement for review"
        elif plan["wfh"] and not any(v and v.get("origin") in ("remote","hr_approved") for v in day.get("display_slots",{}).values()):
            label = "WFH for verification"
            metrics.update(undertime_seconds=None,overtime_seconds=None,undertime_origin="work_calendar_review")
        elif plan["wfh"] and not plan["modified"] and not plan["suspended_minutes"]:
            if metrics.get("complete") and not day.get("source_conflicts") and not day.get("remark_issues"):
                label = "Work from home"
            else:
                label = "WFH for verification"
                metrics.update(undertime_seconds=None,overtime_seconds=None,undertime_origin="work_calendar_review")
        else:
            slots = day.get("display_slots",{})
            pairs = []
            for a,b in (("am_in","am_out"),("pm_in","pm_out")):
                if slots.get(a) and slots.get(b):
                    lo,hi = minute(slots[a]["happened_at"][11:16]),minute(slots[b]["happened_at"][11:16])
                    if lo<hi:
                        pairs.append((lo,hi))
            coverage = duration(intersection(plan["required"],pairs))
            deficit = max(0,plan["required_minutes"]-coverage)
            label = ("Suspended "+", ".join(clock(a)+"–"+clock(b) for a,b in plan["suspended"]) if plan["suspended_minutes"] else "Modified schedule")
            # Do not finalize a penalty on incomplete evidence or during an
            # ongoing workday. Explicit reviewed undertime still needs a new
            # review when a later calendar order changes required hours.
            closed = day["date"]<now_local().date().isoformat() or minute(now_local().strftime("%H:%M"))>=max(b for a,b in plan["required"])
            expected = [(a,b) for (a,b), session in zip((("am_in","am_out"),("pm_in","pm_out")),plan["scheduled"]) if intersection([session],plan["required"])]
            complete = bool(expected) and all(slots.get(a) and slots.get(b) and slots[a]["happened_at"] < slots[b]["happened_at"] for a,b in expected)
            extra = any(slots.get(k) for pair in (("am_in","am_out"),("pm_in","pm_out")) if pair not in expected for k in pair)
            trustworthy = not day.get("source_conflicts") and not day.get("remark_issues") and complete and not extra
            if trustworthy:
                metrics.update(total_seconds=coverage*60,complete=True,metrics_origin="work_calendar",undertime_seconds=deficit*60 if closed else None,undertime_origin="work_calendar",overtime_seconds=None)
                day["missing_entries"] = []
                if plan["wfh"]:
                    label = "Work from home with partial suspension" if plan["suspended_minutes"] else "Work from home"
            else:
                metrics.update(undertime_seconds=None,undertime_origin="work_calendar_review",overtime_seconds=None)
                label += " (for review)"
    elif anomaly and plan["required_minutes"] and not day.get("has_attendance_entries") and not day.get("travel_order") and not day.get("leave_status") and not day.get("documented_status") and not _has_review_content(day):
        label = "Attendance gap for review"
        metrics.update(undertime_seconds=None,overtime_seconds=None,undertime_origin="work_calendar_review")
    if label:
        day["work_calendar_remark"] = label
        day["display_remark"] = label
        metrics["remarks"] = label
        if not day.get("has_attendance_entries"):
            day["missing_entries"] = []
        if "review" in label.lower() or "verification" in label.lower():
            day["remark_issues"] = list(dict.fromkeys(day.get("remark_issues",[])+[label]))
