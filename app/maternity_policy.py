"""Maternity case verification (RA 11210, CSC MC 05 s. 2021).
A signed HR determination is required; a date span is not an entitlement.
"""
from datetime import date,timedelta
import json
import re
from typing import Literal
from fastapi import HTTPException
from pydantic import BaseModel, Field, ConfigDict

MATERNITY="Maternity Leave"
ALLOCATED="Allocated Maternity Leave"
BASES={"live":105,"solo":120,"loss":60}

class MaternityDecision(BaseModel):
    model_config=ConfigDict(extra="forbid",str_strip_whitespace=True)
    kind: Literal["live","solo","loss","extension","allocation","exception"]
    case_reference: str=Field(default="",max_length=100)
    authority: str=Field(default="",max_length=140)
    linked_filing: str=Field(default="",max_length=100)
    allocated_days: int=Field(default=0,ge=0,le=7,strict=True)
    allocation_limit: int=Field(default=0,ge=0,le=7,strict=True)
    window_start: date | None=None
    window_end: date | None=None
    counting: Literal["calendar","working"]="calendar"
    pay: Literal["full","without_pay","credits","manual"]="full"
    exception_reason: str=Field(default="",max_length=500)
    extension_notice: date | None=None
    emergency_notice_reason: str=Field(default="",max_length=300)
    verified: bool=Field(default=False,strict=True)

def fail(message):
    raise HTTPException(422,message)

def is_maternity(row):
    return row["leave_type"] in (MATERNITY,ALLOCATED) or (row["leave_type"]=="Others" and " ".join((row["details"] or "").split()).casefold()==ALLOCATED.casefold())

def case_key(value):
    key=re.sub(r"[^A-Z0-9]","",value.upper())
    if len(key)<3: fail("Enter a stable HR case reference.")
    return key

def existing_cases(con,reference):
    rows=con.execute("""SELECT a.*,c.calculation_json FROM leave_applications a
        JOIN leave_computations c ON c.reference=a.reference
        WHERE a.reference<>? AND a.status='approval_recorded' AND NOT EXISTS(
        SELECT 1 FROM leave_application_events e WHERE e.reference=a.reference AND e.action='utilization_voided')""",(reference,))
    for r in rows:
        try: data=json.loads(r["calculation_json"]).get("maternity_verified")
        except (ValueError,TypeError,AttributeError): continue
        if isinstance(data,dict): yield r,data

def validate_declared_decision(saved, decision):
    """New employee declarations must match the signed decision, not be silently reclassified."""
    declared = saved.get("maternity_declared")
    if not declared:
        return  # Historical filings still use HR classification.
    if decision is None or decision.kind != declared["kind"] or decision.allocated_days != declared["allocated_days"]:
        fail("The signed determination differs from the employee declaration. Return the application for correction.")


def validate_decision(con,row,calc,decision):
    if decision is None or not decision.verified:
        fail("Verify the maternity entitlement against the signed decision and applicable documents.")
    if row["session"]!="full" or row["commutation"]!="not_requested":
        fail("Maternity benefits require full days and are not commutable. Correct the filing.")
    start,end=date.fromisoformat(row["start_date"]),date.fromisoformat(row["end_date"])
    duration=(end-start).days+1
    d=decision
    all_cases=list(existing_cases(con,row["reference"]))
    # A signed determination cannot create duplicate approved coverage. Distinct
    # contingencies can have consecutive periods, never overlapping periods.
    for other,info in all_cases:
        if other["employee_code"]==row["employee_code"] and other["start_date"]<=row["end_date"] and other["end_date"]>=row["start_date"]:
            fail("An approved maternity case overlaps these dates. HR must reconcile the signed periods consecutively for distinct contingencies, or correct the duplicate filing.")
    if d.kind in ("extension","allocation"):
        matches=[(r,x) for r,x in all_cases if r["reference"]==d.linked_filing and x.get("kind") in ("live","solo")]
        if len(matches)!=1:
            fail("Select a verified original maternity filing. External claims require documented manual reconciliation.")
        key=matches[0][1].get("case_key")
        if not key: fail("The original maternity filing requires case reconciliation.")
    else:
        if d.linked_filing: fail("An original maternity case cannot be linked to another filing.")
        key=case_key("ML-"+row["reference"])
    recipient=row["leave_type"]!=MATERNITY
    if recipient!=(d.kind=="allocation") and d.kind!="exception":
        fail("Select the applicable maternity or allocated leave classification.")
    cases=[(r,x) for r,x in all_cases if x.get("case_key")==key]
    base=[(r,x) for r,x in cases if x.get("kind") in BASES]
    if d.kind!="allocation" and (d.allocation_limit or d.window_start or d.window_end or d.counting!="calendar"):
        fail("Allocation fields apply only to a recipient claim.")
    if d.kind!="extension" and (d.extension_notice or d.emergency_notice_reason):
        fail("Extension notice fields apply only to extended maternity leave.")
    if d.kind!="exception" and d.exception_reason:
        fail("Exception details apply only to an exceptional determination.")
    if d.kind in BASES:
        if d.pay!="full" or (d.kind=="loss" and d.allocated_days):
            fail("Basic maternity leave is with full pay; allocation is only for live childbirth.")
        if duration!=BASES[d.kind]-d.allocated_days:
            fail("Filed calendar duration does not match the verified entitlement less authorized allocation.")
        if base or any(x.get("kind")=="exception" for r,x in cases):
            fail("This maternity contingency is already recorded. Review the existing case.")
        for r,x in cases:
            if x.get("kind")=="allocation" and (d.kind=="loss" or x.get("allocation_limit")!=d.allocated_days
                  or x.get("window_start")!=start.isoformat() or x.get("window_end")!=end.isoformat()
                  or r["employee_code"]==row["employee_code"]):
                fail("The existing allocation does not match this maternity case.")
    elif d.kind=="extension":
        if d.allocated_days or d.pay not in ("without_pay","credits") or not 1<=duration<=30:
            fail("File a separate extension of up to 30 calendar days with the authorized pay treatment.")
        parents=[(r,x) for r,x in base if r["employee_code"]==row["employee_code"] and x.get("kind") in ("live","solo")]
        if len(parents)!=1 or start!=date.fromisoformat(parents[0][0]["end_date"])+timedelta(days=1):
            fail("Link the extension to the same verified live-childbirth case, immediately after its basic period.")
        parent_end=date.fromisoformat(parents[0][0]["end_date"])
        if d.extension_notice and d.extension_notice>start:
            fail("The extension notice cannot be dated after the extension begins.")
        if (not d.extension_notice or d.extension_notice>parent_end-timedelta(days=45)) and len(d.emergency_notice_reason.strip())<12:
            fail("Verify written notice at least 45 days before maternity leave ends, or document the medical emergency exception.")
        if any(x.get("kind")=="extension" for r,x in cases):
            fail("An extension for this case already exists.")
    elif d.kind=="allocation":
        if d.allocated_days or d.pay not in ("full","without_pay"):
            fail("Record the authorized recipient pay treatment, not ordinary leave credits.")
        if not d.window_start or not d.window_end or not d.window_start<=start<=end<=d.window_end:
            fail("The requested dates must fall within the verified maternity period.")
        if not 1<=d.allocation_limit<=7:
            fail("Enter the total days approved in Form 6a (1 to 7).")
        if base:
            if len(base)!=1 or base[0][1]["kind"]=="loss" or base[0][1]["allocated_days"]!=d.allocation_limit:
                fail("The recipient claim does not match the verified mother's allocation.")
            if (d.window_start.isoformat(),d.window_end.isoformat())!=(base[0][0]["start_date"],base[0][0]["end_date"]):
                fail("The allocation window must match the verified maternity period.")
            if base[0][0]["employee_code"]==row["employee_code"]:
                fail("The recipient cannot be the same employee as the mother.")
        if d.counting=="working":
            amount=calc.get("working_days")
            if calc.get("working_days_provisional",True) or calc.get("requires_correction") or any("Work calendar changes" in w for w in calc.get("warnings",[])):
                fail("Verify the chargeable dates before recording a working-day allocation.")
        else: amount=duration
        if not isinstance(amount,(int,float)) or not 1<=amount<=7 or int(amount)!=amount:
            fail("The recipient claim must cover one to seven verified full days.")
        prior=[(r,x) for r,x in cases if x.get("kind")=="allocation"]
        for r,x in prior:
            if (r["employee_code"]!=row["employee_code"] or x.get("allocation_limit")!=d.allocation_limit
                or x.get("window_start")!=d.window_start.isoformat() or x.get("window_end")!=d.window_end.isoformat()
                or x.get("counting")!=d.counting or x.get("pay")!=d.pay):
                fail("The existing allocation case has different recipient, dates, limit or pay treatment.")
        if sum(x.get("claim_days",0) for _,x in prior)+amount>d.allocation_limit:
            fail("The combined allocation claims exceed the Form 6a authorization.")
    else:
        if d.pay!="manual" or d.allocated_days or len(d.exception_reason.strip())<12:
            fail("Document the specific exceptional legal basis and signed Central Office determination. Manual reconciliation is required.")
        if cases:
            fail("An existing case already uses this reference. HR must reconcile it before an exceptional correction.")
    result=d.model_dump(mode="json")
    result["case_key"]=key
    result["case_reference"]=key
    result["calendar_days"]=duration
    if d.kind=="allocation":
        result["claim_days"]=int(amount)
        if d.counting=="working":
            dates=calc.get("chargeable_dates")
            if not isinstance(dates,list) or len(dates)!=int(amount) or len(set(dates))!=len(dates) or any(not start.isoformat()<=day<=end.isoformat() for day in dates):
                fail("The approved working-day allocation requires exact verified dates.")
            result["claim_dates"]=sorted(dates)
    if d.kind=="exception": result["manual_reconciliation"]=True
    return result

def adjacent_maternity_case(con,row):
    """HR-only advisory: adjacency is not proof of a separate contingency."""
    start,end=date.fromisoformat(row["start_date"]),date.fromisoformat(row["end_date"])
    return any(other["employee_code"]==row["employee_code"] and info.get("kind") in BASES
        and (date.fromisoformat(other["end_date"])+timedelta(days=1)==start
             or end+timedelta(days=1)==date.fromisoformat(other["start_date"]))
        for other,info in existing_cases(con,row["reference"]))


def linked_maternity_options(con,row):
    """Only HR detail responses expose candidate local filings."""
    result=[]
    start=date.fromisoformat(row["start_date"])
    for r,x in existing_cases(con,row["reference"]):
        if x.get("kind") not in ("live","solo") or not x.get("case_key") or x.get("manual_reconciliation"): continue
        if row["leave_type"]==MATERNITY:
            if r["employee_code"]!=row["employee_code"] or start!=date.fromisoformat(r["end_date"])+timedelta(days=1): continue
        else:
            if r["employee_code"]==row["employee_code"] or not x.get("allocated_days") or not r["start_date"]<=row["start_date"]<=row["end_date"]<=r["end_date"]: continue
        result.append({"reference":r["reference"],"employee":r["employee_name"],"start":r["start_date"],"end":r["end_date"],"allocated_days":x.get("allocated_days",0)})
    return result

def require_no_dependent_case(con,row,calc):
    info=calc.get("maternity_verified") or {}
    if info.get("kind") not in BASES: return
    for r,x in existing_cases(con,row["reference"]):
        if x.get("case_key")==info.get("case_key") and x.get("kind") in ("extension","allocation"):
            fail("Resolve the linked extension or allocated leave before correcting the original maternity record.")
