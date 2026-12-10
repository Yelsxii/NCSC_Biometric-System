"""Per-delivery Paternity Leave tracking. RA 8187 and CSC MC 05, s. 2021, Sec. 19.

Case numbers are employee declarations, not proof of eligibility. HR verifies
the delivery, applicable cutoff, any documented start restriction and prior usage.
Intermittent claims retain explicit dates and share the same delivery number.
"""
import json
from datetime import date, timedelta
from pydantic import BaseModel, ConfigDict, Field
from fastapi import HTTPException

PATERNITY = "Paternity Leave"
CAP = 7

class PaternityDecision(BaseModel):
    model_config = ConfigDict(extra="forbid")
    window_start: date | None = None
    window_end: date | None = None
    prior_days: int = Field(ge=0, le=7, strict=True)


def fail(message):
    raise HTTPException(422, message)


def group_dates(dates):
    """Split explicitly selected dates into consecutive calendar ranges."""
    if not dates or len(dates)>CAP or len(set(dates))!=len(dates):
        fail("Select one to seven unique working dates.")
    dates=sorted(dates)
    if (dates[-1]-dates[0]).days>365:
        fail("Select dates within a single authorized leave period.")
    groups=[]
    for day in dates:
        if groups and day==groups[-1][1]+timedelta(days=1):
            groups[-1]=(groups[-1][0],day)
        else:
            groups.append((day,day))
    return groups


def requested_dates(calc):
    dates = calc.get("chargeable_dates")
    if not isinstance(dates, list) or not dates or len(dates)!=len(set(dates)) or len(dates)>CAP:
        fail("Select one to seven scheduled working days.")
    return sorted(dates)


def case_context(con, code, number, exclude=None):
    """Reserve pending and approved claims, count actual dates after completion."""
    reserved=used=prior=0
    window=None
    unknown=False
    dates=set()
    rows=con.execute("""SELECT a.reference,a.status,c.calculation_json,
        EXISTS(SELECT 1 FROM leave_application_events e WHERE e.reference=a.reference AND e.action='utilization_confirmed') AS completed
        FROM leave_applications a LEFT JOIN leave_computations c ON c.reference=a.reference
        WHERE a.employee_code=? AND a.leave_type=? AND a.status IN ('pending','recommended','approval_recorded','cancelled','deferred')
        AND NOT EXISTS(SELECT 1 FROM leave_application_events e WHERE e.reference=a.reference AND e.action='utilization_voided')""",(code,PATERNITY))
    for row in rows:
        if row["reference"]==exclude: continue
        try:
            calc=json.loads(row["calculation_json"] or "{}")
            declared=calc.get("paternity_declared") or {}
            if not declared:
                if row["status"] in ("pending","recommended","approval_recorded"): unknown=True
                continue
            if declared.get("delivery")!=number: continue
            verified=calc.get("paternity_verified") or {}
            if verified:
                current=(verified["window_start"],verified["window_end"],verified["prior_days"])
                if window is not None:
                    if window[2]!=current[2] or any(a is not None and b is not None and a!=b for a,b in zip(window[:2],current[:2])):
                        fail("Existing paternity case has inconsistent authorized records. Contact HR.")
                    window=(window[0] or current[0],window[1] or current[1],current[2])
                else:
                    window=current
                prior=current[2]
            # Closed unused forms release their dates, not verified outside-system usage.
            if row["status"] in ("cancelled","deferred"): continue
            claimed=calc.get("verified_utilization_dates") if row["completed"] else (verified.get("dates") or calc.get("chargeable_dates"))
            if not isinstance(claimed,list) or not claimed or len(claimed)!=len(set(claimed)) or dates.intersection(claimed):
                fail("Existing paternity dates require HR reconciliation.")
            dates.update(claimed)
            if row["completed"]: used+=len(claimed)
            else: reserved+=len(claimed)
        except (ValueError,TypeError,KeyError,AttributeError):
            fail("Existing paternity records require HR reconciliation.")
    return {"delivery":number,"used":used,"reserved":reserved,"prior_days":prior,
            "remaining":max(0,CAP-used-reserved-prior),"window_start":window[0] if window else None,
            "window_end":window[1] if window else None,"verified":window is not None,"legacy_review":unknown,
            "dates":sorted(dates)}


def retrospective_dates(calc, filed_on):
    """Use scheduled working dates, not the calendar span or delivery date."""
    return any(day < filed_on.isoformat() for day in requested_dates(calc))


def validate_request(con,code,number,delivery_date,calc,exclude=None,maternity_end=None):
    if number not in (1,2,3,4): fail("Select the applicable first through fourth delivery.")
    dates=requested_dates(calc)
    if maternity_end is not None:
        if delivery_date is None or maternity_end<delivery_date:
            fail("The declared maternity leave end must not precede the delivery date.")
        if any(d>maternity_end.isoformat() for d in dates):
            fail("Paternity Leave cannot extend beyond the declared maternity leave end date.")
    context=case_context(con,code,number,exclude)
    if set(dates).intersection(context["dates"]):
        fail("Paternity Leave is already reserved for one or more selected dates.")
    if len(dates)>context["remaining"]:
        available,reserved=context["remaining"],context["reserved"]
        message=f"Only {available:g} working {'day is' if available==1 else 'days are'} available for this delivery."
        if reserved:
            message+=f" {reserved:g} working {'day is' if reserved==1 else 'days are'} reserved under existing leave applications, not yet counted as utilized."
        fail(message)
    if any((context["window_end"] and d>context["window_end"]) or (context["window_start"] and d<context["window_start"]) for d in dates):
        fail("Select dates within the existing HR-authorized availment period.")
    if delivery_date is not None:
        # Prevent accidental reclassification of the same declared event.
        for row in con.execute("""SELECT c.calculation_json FROM leave_applications a JOIN leave_computations c ON c.reference=a.reference
            WHERE a.employee_code=? AND a.leave_type=? AND a.reference<>? AND a.status IN ('pending','recommended','approval_recorded')""",(code,PATERNITY,exclude or "")):
            old=json.loads(row[0]).get("paternity_declared") or {}
            if not old.get("delivery_date") or not old.get("delivery"): continue
            old_date=date.fromisoformat(old["delivery_date"])
            old_number=old["delivery"]
            if old_number==number and old_date!=delivery_date:
                # A corrected expected/actual date never creates a fresh entitlement.
                # The delivery number still shares the same reserved/used balance.
                context["delivery_date_review"]=True
            if old_number!=number and (old_date==delivery_date or (old_number<number)!=(old_date<delivery_date)):
                fail("Delivery number and date conflict with existing delivery history. Contact HR for reconciliation.")
    return context


def verify_approval(con,row,saved,fresh,decision):
    declared=saved.get("paternity_declared")
    if not declared: fail("Return this historical filing for delivery declaration or reconcile it with HR.")
    dates=requested_dates(fresh)
    if dates!=requested_dates(saved):
        fail("The working calendar changed. Reconcile the filed dates before approval.")
    ctx=validate_request(con,row["employee_code"],declared["delivery"],date.fromisoformat(declared["delivery_date"]),fresh,row["reference"])
    # The signed-decision confirmation attests to the requested dates.
    # An unknown cutoff stays unknown; later filings are verified independently.
    declared_end=declared.get("maternity_end")
    if decision is None:
        if ctx["legacy_review"] and not ctx["verified"]:
            fail("Confirm prior unrecorded usage for the earlier delivery records before approval.")
        decision=PaternityDecision(prior_days=ctx["prior_days"])
    if ctx["verified"] and decision.prior_days!=ctx["prior_days"]:
        fail("Previously verified prior usage cannot be changed here. Contact HR for reconciliation.")
    proposed_start=decision.window_start.isoformat() if decision.window_start else None
    proposed_end=decision.window_end.isoformat() if decision.window_end else None
    if any(old and new and old!=new for old,new in ((ctx["window_start"],proposed_start),(ctx["window_end"],proposed_end))):
        fail("Existing authorized period differs from this decision. Contact HR for reconciliation.")
    start=ctx["window_start"] or proposed_start
    end=ctx["window_end"] or proposed_end or declared_end
    if start and end and end<start:
        fail("Select a valid authorized availment period.")
    if any((start and d<start) or (end and d>end) for d in dates+ctx["dates"]):
        fail("Requested or existing dates fall outside the authorized period. Reconcile the delivery records.")
    if declared_end and any(d>declared_end for d in dates):
        fail("The requested dates exceed the employee-declared maternity leave period. Return for correction.")
    if ctx["used"]+ctx["reserved"]+decision.prior_days+len(dates)>CAP:
        fail("Combined paternity claims and prior usage exceed seven working days for this delivery.")
    return {"delivery":declared["delivery"],"window_start":start,"window_end":end,
            "prior_days":decision.prior_days,"dates":dates,
            "verification_basis":"recorded_period" if end else "signed_requested_dates"}


def complete(saved,fresh,actual_dates):
    info=saved.get("paternity_verified")
    if not info: fail("This paternity case requires HR reconciliation before completion.")
    if requested_dates(fresh)!=info["dates"]:
        fail("The work calendar changed. Reconcile the authorized dates before completion.")
    actual=info["dates"] if actual_dates is None else [d.isoformat() for d in actual_dates]
    if not actual or len(actual)!=len(set(actual)) or not set(actual)<=set(info["dates"]):
        fail("Select unique utilized dates within the approved period, or cancel/defer if no leave was used.")
    return sorted(actual)
