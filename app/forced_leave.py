"""Mandatory vacation-leave compliance: CSC MC 41 s.1998 sec.25, Form 6 (2020).
Annual compliance is not a paid credit bucket. Certified historical utilization
is distinct from booked days; signed HR decisions never imply actual attendance.
"""
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from typing import Literal
from contextlib import closing
from fastapi import HTTPException
from pydantic import BaseModel, Field, model_validator
from app.db import connect

FL="Mandatory/Forced Leave"
VL="Vacation Leave"
def local_today():
    return datetime.now(timezone(timedelta(hours=8))).date()

class ForcedCertification(BaseModel):
    model_config={"extra":"forbid","str_strip_whitespace":True}
    employee_code: str=Field(min_length=1,max_length=64)
    year: int=Field(ge=2000,le=2100)
    as_of: date
    used: Decimal=Field(ge=0,le=5,decimal_places=3)
    protected: Decimal=Field(default=0,ge=0,le=5,decimal_places=3)
    obligation: Literal["required","optional","monetization","separated","unverified"]="unverified"
    closed: bool=False
    forfeited_credits: Decimal=Field(default=0,ge=0,le=10000,decimal_places=3)
    reference: str=Field(default="",max_length=240)

    @model_validator(mode="after")
    def check(self):
        if self.as_of>local_today() or self.as_of.year<self.year:
            raise ValueError("Use a valid certification date for the entitlement year.")
        if self.used+self.protected>5:
            raise ValueError("Certified compliance and protected days cannot together exceed five.")
        if self.closed:
            if self.as_of.year<=self.year:
                raise ValueError("Year-end settlement can only be recorded after the calendar year.")
            if self.obligation=="unverified":
                raise ValueError("Verify the annual obligation before closing the year.")
            due=self.obligation in ("required","monetization") and self.used+self.protected<5
            if not due and self.forfeited_credits>0:
                raise ValueError("No forfeiture is due under the certified annual status.")
            if due and not self.forfeited_credits and len(self.reference)<12:
                raise ValueError("Provide the HR basis for zero forfeiture despite outstanding required days.")
        elif self.forfeited_credits:
            raise ValueError("Forfeiture is a year-end settlement, not a filing deduction.")
        elif self.as_of.year!=self.year:
            raise ValueError("Open-year certification must be dated within the entitlement year.")
        return self

def latest_forced(con,code,year):
    row=con.execute("""SELECT * FROM leave_forced_certifications WHERE employee_code=? AND credit_year=?
        ORDER BY id DESC LIMIT 1""",(code,year)).fetchone()
    if not row:return None
    return {"id":row["id"],"as_of":row["as_of"],"used":row["used_units"]/1000,
            "protected":row["protected_units"]/1000,"obligation":row["obligation"],
            "closed":bool(row["closed"]),"forfeited_credits":row["forfeited_units"]/1000,
            "reference":row["reference"],"recorded_at":row["recorded_at"],"vl_entry_id":row["vl_entry_id"]}

def record_forced(payload,actor):
    with closing(connect()) as con,con:
        con.execute("BEGIN IMMEDIATE")
        profile=con.execute("""SELECT employment_type FROM employee_profiles p WHERE employee_code=?
          AND NOT EXISTS(SELECT 1 FROM employee_directory_archive a WHERE a.employee_code=p.employee_code)""",
          (payload.employee_code,)).fetchone()
        if not profile or profile[0]!="Permanent":
            raise HTTPException(403,"Mandatory leave certification is unavailable for this category.")
        prior=latest_forced(con,payload.employee_code,payload.year)
        if prior and (payload.as_of.isoformat()<prior["as_of"] or prior["closed"] and not payload.closed):
            raise HTTPException(409,"Use a later certification or a corrected closed-year record.")
        vl_entry=None
        if payload.forfeited_credits:
            # HR posts the actual forfeiture in the certified VL register first.
            # Link the latest resulting balance, never deduct a second time.
            row=con.execute("""SELECT id,as_of FROM leave_credit_entries
              WHERE employee_code=? AND bucket='vacation' AND credit_year=0 ORDER BY id DESC LIMIT 1""",
              (payload.employee_code,)).fetchone()
            if not row or row["as_of"]<date(payload.year+1,1,1).isoformat() or row["as_of"]>payload.as_of.isoformat():
                raise HTTPException(409,"Record the HR-certified VL balance including the year-end forfeiture first.")
            vl_entry=row["id"]
        cur=con.execute("""INSERT INTO leave_forced_certifications(employee_code,credit_year,as_of,used_units,
          protected_units,obligation,closed,forfeited_units,reference,recorded_by,vl_entry_id)
          VALUES(?,?,?,?,?,?,?,?,?,?,?)""",(payload.employee_code,payload.year,payload.as_of.isoformat(),
          int(payload.used*1000),int(payload.protected*1000),payload.obligation,int(payload.closed),
          int(payload.forfeited_credits*1000),payload.reference or "HR annual compliance record (no note supplied)",actor,vl_entry))
        return {"id":cur.lastrowid}

def qualifying_days(calculation,session):
    # Form 6 recognizes ordinary VL of at least one day. Do not infer half-day
    # compliance, provisional schedules, or unsupported chargeable periods.
    days=calculation.get("working_days")
    if session!="full" or days is None or calculation.get("working_days_provisional") or calculation.get("fl_schedule_uncertain",True):
        return None
    return int(days) if days>=1 and float(days).is_integer() else None

def forced_summary(con,code,year,exclude_reference=None,include_history=False):
    import json
    cert=latest_forced(con,code,year)
    vl=con.execute("""SELECT balance_units,as_of FROM leave_credit_entries WHERE employee_code=?
      AND bucket='vacation' AND credit_year=0 ORDER BY id DESC LIMIT 1""",(code,)).fetchone()
    suggestion=None if not vl else ("required" if vl["balance_units"]>=10000 else "optional")
    result={"year":year,"used":None,"protected":None,"remaining":None,"scheduled":0,
            "needs_reconciliation":False,"uncertain":False,"obligation":"unverified",
            "suggested_obligation":suggestion,"closed":False,"as_of":None}
    if cert:
        result.update({k:cert[k] for k in ("used","protected","obligation","closed","as_of","forfeited_credits")})
        result["remaining"]=max(0,5-cert["used"]-cert["protected"])
        if include_history:result["reference"]=cert["reference"]
    if result["closed"]:return result
    first=date(year,1,1).isoformat();last=date(year,12,31).isoformat()
    cutoff=min(cert["as_of"],last) if cert else None
    rows=con.execute("""SELECT a.reference,a.start_date,a.end_date,a.session,a.status,
      a.updated_at,c.calculation_json FROM leave_applications a LEFT JOIN leave_computations c ON c.reference=a.reference
      WHERE a.employee_code=? AND a.leave_type IN (?,?) AND a.status IN ('pending','recommended','approval_recorded')
      AND a.start_date<=? AND a.end_date>=?
      AND NOT EXISTS(SELECT 1 FROM leave_application_events e WHERE e.reference=a.reference AND e.action='utilization_confirmed')""",(code,FL,VL,last,first))
    now=local_today().isoformat()
    for row in rows:
        if row["reference"]==exclude_reference:continue
        if row["status"]=="approval_recorded" and cutoff and row["end_date"]<=cutoff:
            if row["updated_at"]>=cert["recorded_at"]:result["needs_reconciliation"]=True
            continue
        if row["status"]=="approval_recorded" and row["start_date"]<=now:
            result["needs_reconciliation"]=True
        if row["start_date"]<first or row["end_date"]>last or (cutoff and row["start_date"]<=cutoff<row["end_date"]):
            result["uncertain"]=True
            continue
        try:calc=json.loads(row["calculation_json"] or "{}")
        except (TypeError,ValueError):calc={}
        count=qualifying_days(calc,row["session"])
        if count is None:
            result["uncertain"]=True
            continue
        result["scheduled"]+=count
    return result

def apply_forced_quote(con,code,kind,start,end,session,calculation,exclude_reference=None):
    if code is None or kind not in (VL,FL):return calculation
    if start.year!=end.year:
        if kind==VL:
            calculation["warnings"].append("Mandatory leave compliance must be reconciled separately for each year.")
        return calculation
    summary=forced_summary(con,code,start.year,exclude_reference)
    calculation["mandatory_preview"]=summary
    count=qualifying_days(calculation,session)
    summary["requested"]=count
    if summary["closed"]:
        calculation["warnings"].append("This mandatory leave year is closed; HR must reconcile any historical correction.")
    if kind==FL:
        if summary["obligation"]=="unverified":
            calculation["warnings"].append("HR must certify annual mandatory leave applicability (10 VL credits or applicable exception).")
        if summary["used"] is None:
            calculation["warnings"].append("Annual mandatory leave utilization has not yet been certified.")
        if summary["needs_reconciliation"] or summary["uncertain"]:
            calculation["warnings"].append("Prior VL/FL filings require annual compliance reconciliation.")
        if count is None:
            calculation["warnings"].append("HR must verify whether the requested period counts toward mandatory compliance.")
        if summary["remaining"] is not None and count is not None and count+summary["scheduled"]>summary["remaining"]:
            calculation["warnings"].append("The requested and scheduled days exceed the remaining mandatory leave requirement. HR must verify whether excess days should be classified as ordinary Vacation Leave.")
    if summary["remaining"] is not None and count is not None and not (summary["closed"] or summary["uncertain"] or summary["needs_reconciliation"]):
        summary["projected"]=min(5-summary["protected"],summary["used"]+summary["scheduled"]+count)
    return calculation
