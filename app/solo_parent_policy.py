"""Solo Parent Leave: annual entitlement and actual-utilization reservations.

RA 11861, Sec. 8 as amended, and revised IRR Sec. 24. Eligibility is
confirmed by HR on the existing signed application (valid SPIC and service).
No family details, assumed eligibility or automatic credit grant.
"""
import json
from datetime import date
from fastapi import HTTPException

SOLO_PARENT = "Solo Parent Leave"
CAP = 7


def fail(message):
    raise HTTPException(422, message)


def requested_dates(calc, session):
    dates = calc.get("chargeable_dates")
    if not isinstance(dates, list) or not dates or len(set(dates)) != len(dates):
        fail("Select at least one scheduled working day.")
    if session not in ("full", "am", "pm") or (session != "full" and len(dates) != 1):
        fail("A half-day application must cover one working date.")
    if len(dates) > CAP:
        fail("Solo Parent Leave is limited to seven working days per calendar year.")
    return sorted(dates)


def annual_context(con, code, year, snapshot=None, exclude=None):
    """A certified snapshot, when present, is a remaining balance through its cutoff.

    New filings reserve exact dates. Actual utilization is derived from audited
    outcomes, not from fabricated opening credits. Previously posted utilization
    is not deducted twice from an existing certified snapshot.
    """
    first, last = f"{year:04d}-01-01", f"{year:04d}-12-31"
    cutoff = snapshot["as_of"] if snapshot else None
    base = float(snapshot["balance"]) if snapshot else CAP
    used = after_cutoff = reserved = 0.0
    verified = False
    uncertain = False
    rows = con.execute("""SELECT a.reference,a.status,a.start_date,a.end_date,a.session,c.calculation_json,
        EXISTS(SELECT 1 FROM leave_application_events e WHERE e.reference=a.reference AND e.action='utilization_confirmed') AS completed
        FROM leave_applications a LEFT JOIN leave_computations c ON c.reference=a.reference
        WHERE a.employee_code=? AND a.leave_type=? AND a.status IN ('pending','recommended','approval_recorded','cancelled','deferred')
        AND a.start_date<=? AND a.end_date>=?
        AND NOT EXISTS(SELECT 1 FROM leave_application_events e WHERE e.reference=a.reference AND e.action='utilization_voided')""",
        (code, SOLO_PARENT, last, first))
    for row in rows:
        if row["reference"] == exclude:
            continue
        try:
            calc = json.loads(row["calculation_json"] or "{}")
            info = calc.get("solo_parent_verified") or {}
            verified = verified or bool(info)
            if row["status"] in ("cancelled", "deferred"):
                continue
            factor = 1 if row["session"] == "full" else .5
            dates = (calc.get("verified_utilization_dates") or
                     (calc.get("chargeable_dates") if not info else None)) if row["completed"] else (info.get("dates") or calc.get("chargeable_dates"))
            if (not isinstance(dates, list) or not dates or len(set(dates)) != len(dates)
                    or any(not row["start_date"] <= d <= row["end_date"] for d in dates)):
                # A certified cutoff may already account for a historical completed
                # filing. Otherwise do not invent or silently omit its usage.
                if not (row["completed"] and cutoff and row["end_date"] <= cutoff):
                    uncertain = True
                continue
            dates = [d for d in dates if first <= d <= last]
            if row["completed"]:
                used += len(dates) * factor
                after_cutoff += sum(1 for d in dates if not cutoff or d > cutoff) * factor
            else:
                reserved += len(dates) * factor
        except (ValueError, TypeError, KeyError, AttributeError):
            uncertain = True
    # The statutory cap always applies even if a snapshot omits known filings.
    balance = max(0, min(CAP-used, base-after_cutoff))
    used = CAP-balance
    return {"year": year, "limit": CAP, "used": used, "reserved": reserved,
            "remaining": max(0, balance-reserved), "balance": balance,
            "verified": verified or bool(snapshot), "needs_reconciliation": uncertain or reserved > balance,
            "certified_cutoff": cutoff}


def validate_request(con, code, start, end, session, calc, snapshot=None, exclude=None):
    # One annual accounting period per application is a pilot convention, not
    # an extra statutory condition. A new year has its own seven-day allowance.
    if start.year != end.year:
        fail("File Solo Parent Leave separately for each calendar year.")
    dates = requested_dates(calc, session)
    ctx = annual_context(con, code, start.year, snapshot, exclude)
    if ctx["needs_reconciliation"]:
        fail("Existing Solo Parent Leave records require HR reconciliation.")
    if ctx["certified_cutoff"] and any(d <= ctx["certified_cutoff"] for d in dates):
        fail("The requested dates overlap an existing certified balance cutoff. Contact HR to reconcile the record.")
    amount = len(dates) * (1 if session == "full" else .5)
    if amount > ctx["remaining"]:
        available,reserved=ctx["remaining"],ctx["reserved"]
        message=f"Only {available:g} working {'day is' if available==1 else 'days are'} available for {start.year}."
        if reserved:
            message+=f" {reserved:g} working {'day is' if reserved==1 else 'days are'} reserved under existing leave applications, not yet counted as utilized."
        fail(message)
    return dict(ctx, requested=amount, projected=ctx["remaining"]-amount)


def verify_approval(con, row, saved, fresh, snapshot=None):
    dates = requested_dates(fresh, row["session"])
    if dates != requested_dates(saved, row["session"]):
        fail("The work calendar changed. Return the filing for correction.")
    start, end = date.fromisoformat(row["start_date"]), date.fromisoformat(row["end_date"])
    validate_request(con,row["employee_code"],start,end,row["session"],fresh,snapshot,row["reference"])
    return {"year": start.year, "dates": dates, "eligibility_verified": True}


def complete(saved, fresh, session, actual_dates):
    info = saved.get("solo_parent_verified")
    if not info:
        fail("This historical filing requires eligibility reconciliation before completion.")
    if requested_dates(fresh,session) != info["dates"]:
        fail("The work calendar changed. Reconcile the approved dates.")
    actual = info["dates"] if actual_dates is None else [d.isoformat() for d in actual_dates]
    if not actual or len(actual) != len(set(actual)) or not set(actual) <= set(info["dates"]):
        fail("Select unique utilized working dates. Use cancellation or deferment if none were used.")
    return sorted(actual)
