"""Curated, read-only NCSC records for ARIA.

The model submits a bounded structured query, never SQL or executable code.
All names, values, filters, comparisons and aggregates are resolved by the app.
"""
from __future__ import annotations

import calendar
import datetime as dt
import json
import re
from contextlib import closing
from dataclasses import dataclass
from decimal import Decimal, InvalidOperation
from typing import Literal

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field

from app.db import connect
from app.aria_format import date_label, date_range, quantity, table
from app.attendance_insights import read_days, internship_progress, ledger, today, minutes_label

MAX_ROWS = 10000
MAX_DISPLAY_ROWS = 500

@dataclass(frozen=True)
class Dataset:
    title: str
    fields: str
    defaults: str
    numeric: str = ""
    durations: str = ""  # seconds
    money: str = ""
    period: bool = True
    person: bool = True
    note: str = ""

    @property
    def columns(self):
        return self.fields.split()


CATALOG = {
    "directory": Dataset("Employees", "employee employee_code department employment_type position profile_status registration_date sync_authorized",
                         "employee department employment_type position profile_status", period=False,
                         note="Profile status distinguishes active registered employees, pending device registrations and archived profiles."),
    "attendance": Dataset("Employee Attendance · Resolved DTR", "employee employee_code department employment_type date month am_in am_out pm_in pm_out rendered overtime undertime arrival_after_start required_minutes status remarks holiday work_from_home",
                          "employee date am_in am_out pm_in pm_out rendered overtime undertime status", "rendered overtime undertime arrival_after_start required_minutes", "rendered overtime undertime arrival_after_start",
                          note="Overtime is recorded DTR excess time, not approved offset or payroll entitlement. Unresolved durations are unavailable, never zero. Arrival after schedule is a clock comparison, not certified tardiness."),
    "internship": Dataset("Internship monitoring", "employee employee_code employment_type required rendered credited remaining estimated_completion target_date start_date configured",
                          "employee required rendered credited remaining estimated_completion", "required rendered credited remaining", "required rendered credited remaining", period=False,
                          note="Credited hours and projected completion follow the configured training program; they are estimates, not certifications."),
    "offset_credits": Dataset("Overtime & offset · Recorded approved credits", "employee employee_code earned_date approved_minutes reserved_minutes used_minutes available_minutes reference",
                               "employee earned_date approved_minutes reserved_minutes used_minutes available_minutes", "approved_minutes reserved_minutes used_minutes available_minutes",
                               note="Recorded ledger amounts only; available figures have not been revalidated against changed DTR evidence."),
    "offset_transactions": Dataset("Overtime & offset · Reservations and usage", "employee employee_code offset_date minutes state reference",
                                    "employee offset_date minutes state reference", "minutes"),
    "leave": Dataset("Leave Management · Filings", "employee employee_code reference leave_type start_date end_date session status estimated_days utilization_confirmed",
                     "employee leave_type start_date end_date status utilization_confirmed", "estimated_days",
                     note="Filing approval and confirmed utilization are different. Estimated days are not a certified deduction. Private reasons are omitted."),
    "leave_credits": Dataset("Leave Management · Certified credit snapshots", "employee employee_code bucket balance as_of year needs_reconciliation",
                              "employee bucket balance as_of needs_reconciliation", "balance year", period=False,
                              note="Latest recorded certified balance for the requested year, not a calculated historical balance. A reconciliation flag means the snapshot needs review."),
    "aja": Dataset("AJA / Official Business · Filings and plans", "employee employee_code reference start_date end_date status destination origin filed_date days",
                   "employee reference start_date end_date status destination", "days"),
    "travel": Dataset("Travel Orders", "employee employee_code reference order_number start_date end_date destination status filed_date",
                      "employee order_number start_date end_date destination status"),
    "activities": Dataset("Official activities", "employee employee_code reference category start_date end_date status",
                          "employee category start_date end_date status reference"),
    "holidays": Dataset("Work Calendar · Declared holidays", "date name origin", "date name origin", person=False),
    "work_arrangements": Dataset("Work Calendar · Schedule, suspension and WFH orders", "kind start_date end_date reference employee_count employees",
                                 "kind start_date end_date reference employee_count", "employee_count"),
    "payroll": Dataset("Payroll & Payslips · Archived regular registers", "employee employee_no month position sg step basic gross deductions net first second refund review_status",
                       "employee month basic gross deductions net review_status", "sg step basic gross deductions net first second refund", money="basic gross deductions net first second refund",
                       note="Imported register figures, not a new salary calculation or an approved payslip; review status is included."),
    "payroll_deductions": Dataset("Payroll & Payslips · Individual deduction items", "employee employee_no month label amount",
                                  "employee month label amount", "amount", money="amount",
                                  note="All detected workbook deduction labels, including new columns. Blank amounts remain unavailable."),
    "salary_history": Dataset("Payroll & Payslips · Recorded SG and step changes", "employee employee_no effective sg step reference month",
                              "employee effective sg step reference", "sg step", period=True,
                              note="Only documented changes recorded in the salary history. An empty history does not mean no salary grade."),
    "payroll_archive": Dataset("Payroll & Payslips · Available workbooks", "month special", "month special", person=False, period=False),
    "sync": Dataset("Biometric Management · Current sync status", "enabled source_mode interval_seconds roster_enabled roster_interval_seconds roster_last_success_at in_progress total_imported latest_result last_success_at last_inserted",
                    "enabled source_mode interval_seconds latest_result last_success_at last_inserted", "interval_seconds roster_interval_seconds total_imported last_inserted", person=False, period=False),
    "sync_history": Dataset("Biometric Management · Sync runs", "date started_at finished_at outcome records_read records_inserted records_already_present records_skipped source_name",
                            "started_at finished_at outcome records_inserted records_skipped", "records_read records_inserted records_already_present records_skipped", person=False),
    "work_codes": Dataset("Biometric Management · Work-code classification", "work_code label activity_type direction", "work_code label activity_type direction", person=False, period=False),
    "imports": Dataset("Attendance import history", "date original_name total_records inserted_records", "date original_name total_records inserted_records", "total_records inserted_records", person=False),
}


class Condition(BaseModel):
    model_config = ConfigDict(extra="forbid")
    field: str = Field(min_length=1,max_length=40)
    op: Literal["eq","neq","contains","gt","gte","lt","lte","missing"] = "eq"
    value: str | int | float | bool | None = None


class SystemQuery(BaseModel):
    model_config = ConfigDict(extra="forbid")
    dataset: str = Field(min_length=1,max_length=40)
    employee: str | None = Field(default=None,max_length=40)
    start_date: dt.date | None = None
    end_date: dt.date | None = None
    operation: Literal["list","count","count_distinct","sum","average","min","max"] = "list"
    metric: str | None = Field(default=None,max_length=40)
    group_by: str | None = Field(default=None,max_length=40)
    filters: list[Condition] = Field(default_factory=list,max_length=6)
    fields: list[str] = Field(default_factory=list,max_length=8)
    sort_by: str | None = Field(default=None,max_length=40)
    descending: bool = False
    limit: int | None = Field(default=None,ge=1,le=500)


def guide_text():
    return ("I can check live records across the NCSC system, including:\n\n"
            "- **Employees:** names, positions, departments, employment types, registrations and counts.\n"
            "- **Attendance:** clock entries, rendered time, overtime, undertime, missing entries and comparisons by period.\n"
            "- **Internship and offset:** training targets, credited hours, remaining hours, estimated completion, recorded credits and offset assessments.\n"
            "- **Leave:** applications, recorded approval and utilization, certified credit balances.\n"
            "- **AJA, travel and work calendar:** filed or planned official business, travel orders, work arrangements and declared holidays.\n"
            "- **Payroll:** archived regular payroll figures, deductions, cutoffs and recorded salary-grade history.\n"
            "- **Biometrics:** synchronization status, history, pending registrations and work codes.\n\n"
            "Ask naturally, including follow-up questions, totals, rankings, comparisons or filters. "
            "I read records but cannot edit, approve, or send them. If a value is missing or a request is ambiguous, I will tell you.")


def catalog_prompt(datasets=None):
    """Compact field allowlist; model never receives database schema or SQL."""
    selected = datasets or list(CATALOG)
    return "\n".join(f"{key}: {CATALOG[key].fields}" for key in selected if key in CATALOG)


def _select(con, sql, code=None, dates=None, params=()):
    # sql and date column names are static module constants, never user-provided.
    clauses=[]; args=list(params)
    if code is not None:
        clauses.append("employee_code=?");args.append(code)
    if dates:
        lo,hi,start,end=dates
        clauses.append(f"{lo}<=? AND COALESCE({hi},'9999-12-31')>=?")
        args.extend([end.isoformat(),start.isoformat()])
    statement="SELECT * FROM ("+sql+")"+(" WHERE "+" AND ".join(clauses) if clauses else "")+" LIMIT ?"
    rows=[dict(r) for r in con.execute(statement,(*args,MAX_ROWS+1))]
    if len(rows)>MAX_ROWS:
        raise HTTPException(422,"Too many matching records. Choose a shorter period or one employee.")
    return rows


_DIRECTORY_SQL = """SELECT e.employee_code,e.display_name AS employee,e.department,p.employment_type,p.position,
 CASE WHEN a.employee_code IS NOT NULL THEN 'archived' WHEN p.employee_code IS NOT NULL THEN 'active'
 WHEN e.name_source IN ('device_discovered','device','bionet') THEN 'pending' ELSE 'unregistered' END AS profile_status,
 substr(p.registered_at,1,10) AS registration_date, COALESCE(k.sync_authorized,0) AS sync_authorized
 FROM employees e LEFT JOIN employee_profiles p ON p.employee_code=e.employee_code
 LEFT JOIN employee_directory_archive a ON a.employee_code=e.employee_code
 LEFT JOIN k14_authorizations k ON k.employee_code=e.employee_code ORDER BY e.display_name"""
_EMP = " JOIN employees e ON e.employee_code=t.employee_code "


def _people(code):
    with closing(connect()) as con:
        return _select(con,_DIRECTORY_SQL,code)


def _attendance(code,start,end):
    people=[p for p in _people(code) if p["profile_status"]=="active"]
    end=min(end,today())
    if start>end:
        return []
    if len(people)>40 or (len(people)*(end-start).days)>3000:
        raise HTTPException(422,"Choose one employee or a shorter period for a directory-wide attendance analysis.")
    rows=[]
    for p in people:
        for d in read_days(p["employee_code"],start,end):
            if d.get("is_future"):
                continue
            m=d.get("monitoring",{});plan=d.get("work_plan",{});slots=d.get("display_slots",{})
            conflict=bool(d.get("source_conflicts") or d.get("remark_issues"))
            verified=bool(m.get("complete") and not conflict)
            present=bool(d.get("has_attendance_entries"))
            holiday=d.get("calendar",{}).get("holiday_name") or ""
            exempt=bool(d.get("leave_status") or d.get("travel_order") or d.get("documented_status") or d.get("aja_periods") or plan.get("wfh"))
            status=("review" if conflict or (present and not m.get("complete")) else
                    "complete" if verified else "official_activity" if exempt else
                    "no_entry" if plan.get("required_minutes") and not holiday and d["date"]<today().isoformat()
                    else "offday" if not plan.get("required_minutes") or holiday else "pending")
            row={"employee":p["employee"],"employee_code":p["employee_code"],"department":p["department"],"employment_type":p["employment_type"],"date":d["date"],"month":d["date"][:7],"status":status,
                 "remarks":d.get("display_remark") or m.get("remarks") or "", "holiday":holiday,
                 "work_from_home":bool(plan.get("wfh")),"required_minutes":plan.get("required_minutes")}
            for key in ("am_in","am_out","pm_in","pm_out"):
                event=slots.get(key)
                row[key]=event["happened_at"][11:19] if event else None
            row["arrival_after_start"]=None
            required=plan.get("required") or plan.get("scheduled") or []
            if row["am_in"] and required and not conflict and not exempt and not holiday:
                stamp=dt.time.fromisoformat(row["am_in"])
                row["arrival_after_start"]=max(0,stamp.hour*3600+stamp.minute*60+stamp.second-min(a for a,b in required)*60)
            for key,field in (("rendered","total_seconds"),("overtime","overtime_seconds"),("undertime","undertime_seconds")):
                val=m.get(field)
                row[key]=val if verified and type(val) is int and val>=0 else None
            rows.append(row)
    return rows


def _year_rows(code,year,kind):
    people=[p for p in _people(code) if p["profile_status"]=="active" and
            (p["employment_type"] in ("OJT","GIP") if kind=="internship" else p["employment_type"] in ("Permanent","COS"))]
    if len(people)>40:
        raise HTTPException(422,"Choose a smaller employee scope.")
    results=[]
    for p in people:
        who={"employee":p["employee"],"employee_code":p["employee_code"]}
        if kind=="internship":
            d=internship_progress(p["employee_code"]); row=who|{"employment_type":p["employment_type"],"configured":bool(d.get("configured"))}
            for k,source in (("required","required_minutes"),("rendered","rendered_minutes"),("credited","credited_minutes"),("remaining","remaining_minutes")):
                val=d.get(source);row[k]=val*60 if val is not None else None
            row.update({k:d.get(k) for k in ("estimated_completion","target_date","start_date")})
            results.append(row)
        else:
            from app.leave_credits import employee_balances
            for d in employee_balances(p["employee_code"],year)["balances"]:
                snap=d.get("snapshot") or {}
                results.append(who|{"bucket":d["bucket"],"year":d["year"],"balance":snap.get("balance"),
                                    "as_of":snap.get("as_of"),"needs_reconciliation":snap.get("needs_reconciliation")})
    return results


def _payroll_rows(dataset,code,start,end):
    from app.payroll_history import archive_items,archive_file,preview_archive
    from app.payroll_salary import attach_history
    from app.payroll_preview import MAX_PAYROLL_BYTES
    items=archive_items()
    if dataset=="payroll_archive":
        return [{"month":f["month"],"special":f["special"]} for f in items]
    regular=[f for f in items if not f["special"] and start.strftime("%Y-%m")<=f["month"]<=end.strftime("%Y-%m")]
    if len(regular)>6:
        raise HTTPException(422,"Choose at most six payroll months for one comparison.")
    if len({f["month"] for f in regular})!=len(regular):
        raise HTTPException(422,"More than one regular workbook exists for a requested month. Review the archive first.")
    key=lambda name:tuple(sorted(re.findall(r"[^\W_]+",name.casefold())))
    names={key(p["employee"]) for p in _people(code) if p["profile_status"]=="active"} if code else None
    if code and len(names)!=1:
        return []
    rows=[]
    for f in regular:
        path=archive_file(f["id"])
        if path is None:
            raise HTTPException(422,"The archived register is unavailable.")
        with path.open("rb") as stream:
            raw=stream.read(MAX_PAYROLL_BYTES+1)
        if len(raw)>MAX_PAYROLL_BYTES:
            raise HTTPException(422,"The archived register is too large.")
        try:
            data=attach_history(preview_archive(raw,f["month"],path.parent))
        except (ValueError,OSError):
            raise HTTPException(422,"The archived payroll requires review before it can be read.")
        matched=[r for r in data["rows"] if names is None or key(r["name"]) in names]
        if code and len(matched)>1:
            raise HTTPException(422,"Payroll name match is ambiguous; check the archived register.")
        for r in matched:
            who={"employee":r["name"],"employee_no":r["employee_no"],"month":f["month"]}
            if dataset=="payroll":
                rows.append(who|{k:r.get(k) for k in ("position","sg","step","basic","gross","deductions","net","first","second","refund")}|{"review_status":"for review" if r.get("issues") else "no flagged issues"})
            elif dataset=="payroll_deductions":
                for d in r.get("deduction_items",[]):
                    rows.append(who|{"label":d.get("label"),"amount":d.get("amount")})
            else:
                for d in r.get("salary_history",[]):
                    row=who|{k:d[k] for k in ("effective","sg","step","reference")}
                    if row not in rows:
                        rows.append(row)
    if dataset=="salary_history":
        unique={(r["employee_no"],r["effective"]):r for r in rows}
        rows=list(unique.values())
    return rows


def _read(dataset,code,start,end,user):
    if dataset=="directory":
        return _people(code)
    if dataset=="attendance":
        return _attendance(code,start,end)
    if dataset in ("internship","leave_credits"):
        return _year_rows(code,end.year,dataset)
    if dataset in ("payroll","payroll_deductions","payroll_archive","salary_history"):
        return _payroll_rows(dataset,code,start,end)
    if dataset=="sync":
        from app.k14_sync import status_view
        d=status_view(False)
        return [{k:d.get(k) for k in CATALOG[dataset].columns}]
    with closing(connect()) as con:
        if dataset=="offset_credits":
            people=[p for p in _people(code) if p["profile_status"]=="active"]
            if len(people)>80:
                raise HTTPException(422,"Choose one employee for the credit ledger.")
            return [{"employee":p["employee"],"employee_code":p["employee_code"],"earned_date":r["earned_date"],
                     "approved_minutes":r["minutes"],"reserved_minutes":r["reserved_minutes"],"used_minutes":r["used_minutes"],
                     "available_minutes":r["available_minutes"],"reference":r["reference"]}
                    for p in people for r in ledger(con,p["employee_code"])[0] if start.isoformat()<=r["earned_date"]<=end.isoformat()]
        if dataset=="offset_transactions":
            return _select(con,"SELECT t.employee_code,e.display_name AS employee,t.offset_date,t.minutes,t.state,t.reference FROM offset_transactions t"+_EMP,code,("offset_date","offset_date",start,end))
        if dataset=="leave":
            sql="""SELECT t.employee_code,t.employee_name AS employee,t.reference,t.leave_type,t.start_date,t.end_date,t.session,
              CASE WHEN EXISTS(SELECT 1 FROM leave_application_events v WHERE v.reference=t.reference AND v.action='utilization_voided') THEN 'voided' ELSE t.status END AS status,
              t.estimated_weekdays AS estimated_days,
              (EXISTS(SELECT 1 FROM leave_application_events v WHERE v.reference=t.reference AND v.action='utilization_confirmed')
               AND NOT EXISTS(SELECT 1 FROM leave_application_events v WHERE v.reference=t.reference AND v.action='utilization_voided')) AS utilization_confirmed
              FROM leave_applications t"""
            return _select(con,sql,code,("start_date","end_date",start,end))
        if dataset=="travel":
            from app.employee_portal import travel_order_metadata
            dates=(start.isoformat(),end.isoformat())
            p=[dates[1],dates[0]]
            statement="SELECT * FROM travel_orders WHERE start_date<=? AND end_date>=?"
            if code is not None:
                statement+=" AND employee_code=?";p.append(code)
            records=con.execute(statement+" LIMIT ?",(*p,MAX_ROWS+1)).fetchall()
            if len(records)>MAX_ROWS:
                raise HTTPException(422,"Choose a shorter travel period.")
            return [{k:(r["employee_name"] if k=="employee" else r["employee_code"] if k=="employee_code" else r["filed_at"][:10] if k=="filed_date" else meta.get(k))
                     for k in CATALOG[dataset].columns} for r in records for meta in [travel_order_metadata(r,con)]]
        if dataset=="aja":
            from app.employee_portal import filing_metadata,pending_plans
            statement="""SELECT id,reference,employee_code,employee_name,position,department,origin,destination,purpose,status,filed_at FROM aja_filings f
                       WHERE NOT EXISTS(SELECT 1 FROM aja_filing_deletions x WHERE x.filing_id=f.id)"""
            if code is not None:
                statement+=" AND employee_code=?"
            filings=con.execute(statement+" LIMIT ?",((code,MAX_ROWS+1) if code is not None else (MAX_ROWS+1,))).fetchall()
            if len(filings)>MAX_ROWS:
                raise HTTPException(422,"Select an employee for AJA filings.")
            docs=[filing_metadata(con,r)|{"employee_code":r["employee_code"]} for r in filings]+pending_plans(con,code)
            if len(docs)>MAX_ROWS:
                raise HTTPException(422,"Select an employee for AJA filings.")
            result=[]
            for d in docs:
                dates=sorted(x["date"] for x in d.get("days",[]))
                if not dates or dates[0]>end.isoformat() or dates[-1]<start.isoformat():
                    continue
                result.append({"employee":d["employee_name"],"employee_code":d["employee_code"],"reference":d["reference"],
                    "start_date":dates[0],"end_date":dates[-1],"days":len(dates),"status":d["status"],"destination":d["destination"],
                    "origin":d["origin"],"filed_date":d["filed_at"][:10]})
            return result
        if dataset=="activities":
            return _select(con,"SELECT t.employee_code,e.display_name AS employee,t.reference,t.category,substr(t.start_at,1,10) AS start_date,substr(t.end_at,1,10) AS end_date,t.status FROM activity_records t"+_EMP,code,("start_date","end_date",start,end))
        if dataset=="holidays":
            from app.work_calendar import upcoming_office_holidays
            return [{"date":r["day"],"name":r["name"],"origin":r["origin"]} for r in upcoming_office_holidays(con,start,(end-start).days+1)]
        if dataset=="work_arrangements":
            from app.work_calendar import load_rules
            names={p["employee_code"]:p["employee"] for p in _people(None) if p["profile_status"]=="active"}
            return [{"kind":r["kind"],"start_date":r["start_at"][:10],"end_date":r["end_at"][:10] if r["end_at"] else None,"reference":r["reference"],
                     "employee_count":len(r["codes"]) if r["codes"] else len(names),"employees":", ".join(names[c] for c in r["codes"] if c in names) if r["codes"] else "All employees"}
                    for r in load_rules(con,start.isoformat(),(end+dt.timedelta(days=1)).isoformat()) if code is None or not r["codes"] or code in r["codes"]]
        if dataset=="sync_history":
            return _select(con,"SELECT substr(started_at,1,10) AS date,started_at,finished_at,outcome,records_read,records_inserted,records_already_present,records_skipped,source_name FROM k14_sync_runs",dates=("date","date",start,end))
        if dataset=="work_codes":
            return _select(con,"SELECT work_code,label,activity_type,direction FROM work_codes")
        if dataset=="imports":
            return _select(con,"SELECT substr(imported_at,1,10) AS date,original_name,total_records,inserted_records FROM import_batches",dates=("date","date",start,end))
    raise HTTPException(422,"This records section is not available.")


def _number(value):
    if value is None or isinstance(value,bool):
        return None
    try:
        d=Decimal(str(value))
        return d if d.is_finite() else None
    except (InvalidOperation,TypeError,ValueError):
        return None


def _match(row,condition,numeric):
    value=row.get(condition.field)
    if condition.op=="missing":
        return value is None or value==""
    if value is None:
        return False
    other=condition.value
    if condition.field in numeric:
        a,b=_number(value),_number(other)
        if a is None or b is None:
            return False
    else:
        a,b=str(value).casefold(),str(other).casefold()
        if isinstance(value,bool):
            b={"1":"true","0":"false","yes":"true","no":"false"}.get(b,b)
    op=condition.op
    if op=="contains":
        return str(b) in str(a)
    return {"eq":lambda:a==b,"neq":lambda:a!=b,"gt":lambda:a>b,"gte":lambda:a>=b,
            "lt":lambda:a<b,"lte":lambda:a<=b}[op]()


def _format(spec,key,value):
    if value is None or value=="":
        return "Not recorded"
    if key in spec.durations.split():
        seconds=int(Decimal(str(value)))
        return minutes_label(seconds//60)+(f" {seconds%60:02d}s" if seconds%60 else "")
    if key in spec.money.split():
        return f"₱{Decimal(str(value)):,.2f}" if _number(value) is not None else "Not recorded"
    if key.endswith("_minutes") or key=="minutes":
        return minutes_label(int(Decimal(str(value)))) if _number(value) is not None else "Not recorded"
    if isinstance(value,Decimal):
        return format(value.quantize(Decimal("0.001")).normalize(),"f")
    if isinstance(value,bool):
        return "Yes" if value else "No"
    if key in ("date","month","as_of","effective","estimated_completion","target_date","start_date","end_date","registration_date","earned_date","offset_date","filed_date") or key.endswith("_at"):
        return date_label(value)
    return str(value).replace("\n"," ")[:180]


def _label(field):
    labels={"employee":"Employee","employee_code":"Biometric ID","employee_no":"Employee number","sg":"Salary grade","step":"Step","basic":"Basic salary","gross":"Gross pay","net":"Net pay","deductions":"Deductions","first":"First cutoff","second":"Second cutoff","required":"Required hours","rendered":"Rendered hours","credited":"Credited hours","remaining":"Remaining hours","overtime":"Overtime","undertime":"Undertime","arrival_after_start":"Arrival after scheduled start","required_minutes":"Required work time","am_in":"AM time in","am_out":"AM time out","pm_in":"PM time in","pm_out":"PM time out","approved_minutes":"Approved credits","reserved_minutes":"Reserved credits","used_minutes":"Used credits","available_minutes":"Available credits","total_imported":"Total imported records","as_of":"As of","bucket":"Leave type"}
    return labels.get(field,field.replace("_"," ").capitalize())


def execute_query(query,employee_code,start,end,user):
    if user.get("role")!="admin":
        raise HTTPException(403,"Administrator access is required.")
    spec=CATALOG.get(query.dataset)
    if spec is None:
        raise HTTPException(422,"I couldn't identify the records section. Which part of the system do you want to check?")
    if not dt.date(2000,1,1)<=start<=end<=dt.date(2100,12,31) or (end-start).days>366:
        raise HTTPException(422,"Choose a valid period of at most 367 days.")
    columns=set(spec.columns);numeric=set(spec.numeric.split())
    requested=set(query.fields)|{f.field for f in query.filters}
    requested.update(f for f in (query.metric,query.group_by,query.sort_by) if f)
    if not requested<=columns:
        raise HTTPException(422,"That field is not available in this records section. Please clarify the value you want.")
    if query.operation=="count_distinct" and query.metric not in columns:
        raise HTTPException(422,"Choose a field to count distinct values.")
    if query.operation not in ("count","count_distinct","list") and query.metric not in numeric:
        raise HTTPException(422,"Choose a numeric value to calculate.")
    if query.group_by and query.operation=="list":
        raise HTTPException(422,"Choose a total, count or average for grouped results.")
    if spec.person and isinstance(employee_code,list):
        rows=[r for code in employee_code for r in _read(query.dataset,code,start,end,user)]
    else:
        rows=_read(query.dataset,employee_code if spec.person else None,start,end,user)
    if len(rows)>MAX_ROWS:
        raise HTTPException(422,"Too many matching records. Narrow the request.")
    # Default to the active register; archived/pending profiles can be explicitly requested.
    if query.dataset=="directory" and not any(f.field=="profile_status" for f in query.filters):
        rows=[r for r in rows if r.get("profile_status")=="active"]
    rows=[r for r in rows if all(_match(r,f,numeric) for f in query.filters)]
    scope=f"**Period:** {date_range(start,end)}" if spec.period else ""
    if query.dataset=="leave_credits":
        scope=f"**Credit year:** {end.year}"
    heading=f"### {spec.title.replace(' · ', ' — ')}"
    if query.operation=="list":
        fields=query.fields or spec.defaults.split()
        sort=query.sort_by or ("date" if "date" in columns else None)
        if sort:
            valid=lambda r:r.get(sort) is not None and (sort not in numeric or _number(r[sort]) is not None)
            known=[r for r in rows if valid(r)];unknown=[r for r in rows if not valid(r)]
            known.sort(key=lambda r:_number(r[sort]) if sort in numeric else str(r[sort]).casefold(),reverse=query.descending)
            rows=known+unknown
        if query.limit is None and len(rows)>MAX_DISPLAY_ROWS:
            raise HTTPException(422,f"There are {len(rows):,} matching records. A complete answer can contain up to {MAX_DISPLAY_ROWS} rows. Please narrow the date range or choose an employee.")
        visible=rows[:query.limit]
        if len(visible)==1:
            row=visible[0]
            body="\n".join(f"- **{_label(k)}:** {_format(spec,k,row.get(k))}" for k in fields)
        elif visible:
            body=table([_label(k) for k in fields], [[_format(spec,k,row.get(k)) for k in fields] for row in visible])
        else:
            body="No matching records found for the requested selection."
        if query.limit is not None and len(rows)>query.limit:
            body+=f"\n\nShowing the requested {query.limit} of {len(rows)} matching records."
        elif len(rows)>1:
            body+=f"\n\n**Total records:** {len(rows)}"
    else:
        groups={}
        for row in rows:
            label=(_format(spec,query.group_by,row.get(query.group_by)) if query.group_by else "Total")
            groups.setdefault(label,[]).append(row)
        if not query.group_by and not groups:
            groups["Total"]=[]
        values=[]
        for label,group in groups.items():
            nums=[n for r in group if (n:=_number(r.get(query.metric))) is not None] if query.metric else []
            op=query.operation
            val=len(group) if op=="count" else len({str(r.get(query.metric)) for r in group if r.get(query.metric) is not None}) if op=="count_distinct" else None if not nums else sum(nums) if op=="sum" else sum(nums)/len(nums) if op=="average" else min(nums) if op=="min" else max(nums)
            values.append((label,val,len(group),len(nums)))
        values=sorted((x for x in values if x[1] is not None),key=lambda x:x[1],reverse=query.descending)+[x for x in values if x[1] is None]
        if query.limit is None and len(values)>MAX_DISPLAY_ROWS:
            raise HTTPException(422,f"There are {len(values):,} groups. Please narrow the selection to at most {MAX_DISPLAY_ROWS} groups.")
        lines=[]
        for label,val,n,used in values[:query.limit]:
            formatted=(str(val) if query.operation in ("count","count_distinct") else _format(spec,query.metric,val))
            detail="" if query.operation in ("count","count_distinct") else f" ({used} recorded values; {n-used} unavailable)" if n!=used else ""
            lines.append(f"- **{label}: {formatted}**{detail}")
        metric=("employees" if query.dataset=="directory" else "records") if query.operation=="count" else ("employees" if query.operation=="count_distinct" and query.metric=="employee" else _label(query.metric).lower())
        label={"sum":"Total","count":"Number of","count_distinct":"Unique","average":"Average","min":"Minimum","max":"Maximum"}[query.operation]
        heading=f"### {label} {metric}"
        if not query.group_by and employee_code and not isinstance(employee_code,list):
            names=sorted({str(r["employee"]) for r in rows if r.get("employee")})
            if len(names)==1:
                heading+=f" — {names[0]}"
        body="\n".join(lines) or "No matching records found."
        if query.limit is not None and len(values)>query.limit:
            body+=f"\n\nShowing the requested {query.limit} of {len(values)} groups."
    if spec.note and query.dataset!="directory":
        note=spec.note
        if query.dataset=="attendance":
            # Show only the context needed for the particular metric, not every warning.
            if query.metric=="overtime":note="Recorded overtime is not an approved offset balance."
            elif query.metric=="arrival_after_start":note="Arrival after schedule is a clock comparison, not certified tardiness."
            elif query.metric in ("rendered","undertime"):note="Incomplete or conflicting durations are excluded, not counted as zero."
            else:note="Review dates may include incomplete or conflicting attendance."
        body+="\n\n*"+note+"*"
    return {"answer":"\n\n".join(part for part in (heading,scope,body) if part),"sources":[spec.title.replace(" · "," — ")],"record_lookup":True}
