"""HR-certified balance snapshots. No automatic accrual or payroll deductions.

Annual entitlements have separate year buckets. A snapshot represents the
remaining balance certified by HR, not an automatically granted allowance.
"""
import json
from contextlib import closing
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from typing import Literal
from fastapi import HTTPException
from pydantic import BaseModel, Field, model_validator
from app.db import connect
from app.paternity_policy import case_context as paternity_case_context
from app.solo_parent_policy import annual_context as solo_parent_context
from app.forced_leave import forced_summary, latest_forced, qualifying_days
from app.leave_sources import overview as source_overview, baseline_rows, matched_baseline, july_annual_usage, source_name_owner
import hashlib

BUCKETS = {"vacation":"Vacation Leave","sick":"Sick Leave","wellness":"Wellness Leave",
           "special_privilege":"Special Privilege Leave","solo_parent":"Solo Parent Leave",
           "emergency":"Special Emergency (Calamity) Leave"}
TYPE_BUCKET = {label:key for key,label in BUCKETS.items()} | {"Mandatory/Forced Leave":"vacation"}
ANNUAL_CAP = {"wellness":5,"special_privilege":3,"solo_parent":7,"emergency":5}
# Unverified maternity filings and credit-funded extensions may affect SL/VL.
# Verified basic benefits and unpaid extensions never reserve ordinary credits.
MATERNITY_CREDIT_RISK = """(a.leave_type='Maternity Leave' AND NOT EXISTS(
    SELECT 1 FROM leave_computations mc WHERE mc.reference=a.reference AND
    CASE WHEN json_valid(mc.calculation_json) THEN json_extract(mc.calculation_json,'$.maternity_verified.pay') END IN ('full','without_pay')))"""

# An approved VAWC extension can consume ordinary credits. Keep it in the
# same conservative reconciliation checks as other unresolved earned leave.
VAWC_CREDIT_RISK = """(a.leave_type='10-Day VAWC Leave' AND EXISTS(
    SELECT 1 FROM leave_computations vc WHERE vc.reference=a.reference AND
    CASE WHEN json_valid(vc.calculation_json) THEN json_extract(vc.calculation_json,'$.vawc_extension_pay') END IN ('sick','vacation','mixed')))"""
EARNED_CREDIT_RISK = f"({MATERNITY_CREDIT_RISK} OR {VAWC_CREDIT_RISK})"

def today():
    return datetime.now(timezone(timedelta(hours=8))).date()

def eligible_buckets(category):
    return list(BUCKETS) if category=="Permanent" else ["wellness"] if category=="COS" else []

class CreditInput(BaseModel):
    model_config={"extra":"forbid","str_strip_whitespace":True}
    employee_code: str = Field(min_length=1,max_length=64)
    bucket: Literal["vacation","sick","wellness","special_privilege","solo_parent","emergency"]
    year: int = Field(ge=0,le=2100)
    balance: Decimal = Field(ge=0,le=10000,decimal_places=3)
    as_of: date
    reference: str = Field(default="",max_length=240)

    @model_validator(mode="after")
    def check(self):
        if self.as_of>today():
            raise ValueError("Certification date cannot be in the future.")
        if self.bucket in ANNUAL_CAP:
            if not 2000<=self.year<=2100 or self.as_of.year!=self.year:
                raise ValueError("Annual entitlement must be certified within the applicable year.")
            if self.balance>ANNUAL_CAP[self.bucket]:
                raise ValueError("Balance exceeds the standard annual entitlement.")
        elif self.year!=0:
            raise ValueError("Accumulated credits do not reset annually.")
        return self

def latest(con,code,bucket,year):
    row=con.execute("""SELECT id,balance_units,as_of,reference,recorded_at FROM leave_credit_entries
        WHERE employee_code=? AND bucket=? AND credit_year=? AND NOT EXISTS (SELECT 1 FROM leave_credit_reversals v WHERE v.entry_id=leave_credit_entries.id) ORDER BY id DESC LIMIT 1""",(code,bucket,year)).fetchone()
    if not row:
        return None
    return {"id":row["id"],"balance":row["balance_units"]/1000,"as_of":row["as_of"],
            "reference":row["reference"],"recorded_at":row["recorded_at"]}

def spl_context(con,code,year,exclude=None):
    """Read-only annual availability; certified remaining credits already include posted usage."""
    snapshot=latest(con,code,"special_privilege",year)
    used=reserved=0
    uncertain=False
    cutoff_overlap=False
    for row in con.execute("""SELECT a.reference,a.status,a.start_date,a.end_date,c.calculation_json,
        EXISTS(SELECT 1 FROM leave_application_events e WHERE e.reference=a.reference AND e.action='utilization_confirmed') AS utilized
        FROM leave_applications a LEFT JOIN leave_computations c ON c.reference=a.reference
        WHERE a.employee_code=? AND a.leave_type='Special Privilege Leave'
        AND a.status IN ('pending','recommended','approval_recorded')
        AND a.start_date<=? AND a.end_date>=? AND a.reference<>?""",
        (code,f"{year:04d}-12-31",f"{year:04d}-01-01",exclude or "")):
        try:
            calc=json.loads(row["calculation_json"] or "{}")
            raw=calc.get("verified_utilization_days",calc.get("working_days")) if row["utilized"] else calc.get("working_days")
            if raw is None and not row["utilized"]: raw=calc.get("working_days_estimate")
            amount=Decimal(str(raw))
            if not amount.is_finite() or not 0<amount<=3 or row["start_date"][:4]!=str(year) or row["end_date"][:4]!=str(year):
                raise ValueError("Uncertain annual charge")
            if row["utilized"]: used+=amount
            else:
                reserved+=amount
                if snapshot and row["start_date"]<=snapshot["as_of"]: cutoff_overlap=True
        except (ValueError,TypeError,ArithmeticError,AttributeError):
            uncertain=True
    balance=max(Decimal(0),Decimal(3)-used)
    if snapshot: balance=min(balance,Decimal(str(snapshot["balance"])))
    return {"year":year,"limit":3,"balance":float(balance),"used":float(Decimal(3)-balance),
            "reserved":float(reserved),"remaining":float(max(Decimal(0),balance-reserved)),
            "verified":snapshot is not None,"needs_reconciliation":uncertain,
            "certified_cutoff":snapshot["as_of"] if snapshot else None,"cutoff_overlap":cutoff_overlap}

def validate_spl(con,code,start,end,calc,exclude=None):
    if start.year!=end.year:
        raise HTTPException(422,"File Special Privilege Leave separately for each calendar year.")
    ctx=spl_context(con,code,start.year,exclude)
    if ctx["needs_reconciliation"]:
        raise HTTPException(409,"Existing Special Privilege Leave records require annual balance reconciliation.")
    requested=calc.get("working_days")
    if requested is None: requested=calc.get("working_days_estimate")
    if requested is None or requested<=0:
        raise HTTPException(422,"Select at least one scheduled working day.")
    if requested>ctx["remaining"]:
        available,reserved=ctx["remaining"],ctx["reserved"]
        message=f"Only {available:g} working {'day is' if available==1 else 'days are'} available."
        if reserved:
            message+=f" {reserved:g} {'day is' if reserved==1 else 'days are'} reserved under existing leave applications."
        raise HTTPException(422,message)
    return dict(ctx,requested=requested,projected=round(ctx["remaining"]-requested,3))

def wellness_context(con,code,year,exclude=None,*,bucket="wellness"):
    """Only certified authorized balances establish availability; never grant five days automatically."""
    emergency=bucket=="emergency"
    kind="Special Emergency (Calamity) Leave" if emergency else "Wellness Leave"
    snapshot=latest(con,code,bucket,year)
    reserved=used=Decimal(0)
    occupied=set()
    uncertain=cutoff_overlap=False
    for row in con.execute("""SELECT a.reference,a.start_date,a.end_date,a.session,c.calculation_json,
        EXISTS(SELECT 1 FROM leave_application_events e WHERE e.reference=a.reference AND e.action='utilization_confirmed') AS utilized
        FROM leave_applications a LEFT JOIN leave_computations c ON c.reference=a.reference
        WHERE a.employee_code=? AND (a.leave_type=? OR
            (?='wellness' AND a.leave_type='Others' AND lower(trim(a.details))='wellness leave'))
        AND a.status IN ('pending','recommended','approval_recorded')
        AND a.start_date<=? AND a.end_date>=? AND a.reference<>?""",
        (code,kind,bucket,f"{year:04d}-12-31",f"{year:04d}-01-01",exclude or "")):
        try:
            calc=json.loads(row["calculation_json"] or "{}")
            raw=calc.get("verified_utilization_days",calc.get("working_days")) if row["utilized"] else calc.get("working_days")
            if raw is None and not row["utilized"]:
                raw=calc.get("working_days_estimate")
            amount=Decimal(str(raw))
            dates=calc.get("verified_utilization_dates") if row["utilized"] else calc.get("chargeable_dates")
            if row["utilized"] and dates is None:
                dates=calc.get("chargeable_dates")  # Legacy full-period posting.
            factor=Decimal(1) if row["session"]=="full" else Decimal(".5")
            if (not amount.is_finite() or not 0<amount<=(5 if emergency else 3) or
                row["start_date"][:4]!=str(year) or row["end_date"][:4]!=str(year) or
                not isinstance(dates,list) or not dates or len(set(dates))!=len(dates) or
                Decimal(len(dates))*factor!=amount or
                any(not row["start_date"]<=date.fromisoformat(day).isoformat()<=row["end_date"] for day in dates)):
                raise ValueError("Uncertain annual charge")
            if emergency and (row["session"]!="full" or (not row["utilized"] and not calc.get("calamity_date"))):
                raise ValueError("Unverified calamity filing")
            occupied.update(dates)
            if row["utilized"]:
                used+=amount
            else:
                reserved+=amount
                if snapshot and min(dates)<=snapshot["as_of"]:
                    cutoff_overlap=True
        except (ValueError,TypeError,ArithmeticError,AttributeError):
            uncertain=True
    balance=Decimal(str(snapshot["balance"])) if snapshot else max(Decimal(0),Decimal(5)-used) if emergency else None
    if emergency and not snapshot and (used>5 or used+reserved>5):
        uncertain=True
    if balance is not None and (balance<0 or balance>5 or used>5 or (emergency and balance+used>5)):
        uncertain=True
    # A lower certified allowance is not evidence that the unused difference was utilized.
    return {"year":year,"limit":5,"balance":float(balance) if balance is not None else None,
            "used":float(used),"reserved":float(reserved),
            "remaining":float(max(Decimal(0),balance-reserved)) if balance is not None else None,
            "verified":snapshot is not None or emergency,"needs_reconciliation":uncertain,
            "certified_cutoff":snapshot["as_of"] if snapshot else None,"cutoff_overlap":cutoff_overlap,
            **({"record_based":snapshot is None,"historical_usage_unconfirmed":snapshot is None} if emergency else {}),
            "_occupied":sorted(occupied)}


def emergency_context(con,code,year,exclude=None):
    return wellness_context(con,code,year,exclude,bucket="emergency")


def validate_emergency(con,code,start,end,calc,exclude=None,*,preview=False):
    if start.year!=end.year:
        raise HTTPException(422,"File Special Emergency Leave separately for each calendar year.")
    try:
        occurred=date.fromisoformat(calc.get("calamity_date") or "")
    except (TypeError,ValueError):
        raise HTTPException(422,"Select the actual date of the calamity.")
    if occurred>today() or not occurred<=start<=end<=occurred+timedelta(days=30):
        raise HTTPException(422,"Select leave dates within thirty (30) days of actual calamity occurrence. Refer exceptional cases to HR.")
    dates=calc.get("chargeable_dates") or []
    requested=calc.get("working_days")
    if (calc.get("mode")!="working" or calc.get("working_days_provisional",True)
            or calc.get("requires_correction") or not dates or requested!=len(dates)
            or not 0<requested<=5):
        raise HTTPException(422,"Select one (1) to five (5) verified working days. Contact HR for authorized extensions.")
    ctx=emergency_context(con,code,start.year,exclude)
    ctx.pop("_occupied",None)
    def blocked(status,message):
        if not preview:
            raise HTTPException(status,message)
        return dict(ctx,requested=requested,projected=None,error=message)
    if not ctx["verified"]:
        return blocked(409,"HR must certify the annual Special Emergency Leave balance before filing.")
    if ctx["needs_reconciliation"] or ctx["cutoff_overlap"]:
        return blocked(409,"Existing Special Emergency Leave records require annual balance reconciliation.")
    if ctx["certified_cutoff"] and min(dates)<=ctx["certified_cutoff"]:
        return blocked(409,"The requested dates overlap the certified annual balance cutoff. Contact HR.")
    if requested>ctx["remaining"]:
        return blocked(422,f"Only {ctx['remaining']:g} working days are available. Refer authorized extensions to HR.")
    return dict(ctx,requested=requested,projected=round(ctx["remaining"]-requested,3))


def wellness_consecutive_limit(existing,requested):
    """Literal adjacent calendar dates; weekend/holiday bridging needs agency guidance."""
    requested=set(requested)
    run=[]
    for day in sorted(set(existing)|requested):
        current=date.fromisoformat(day)
        if run and (current-date.fromisoformat(run[-1])).days!=1:
            run=[]
        run.append(day)
        if len(run)>3 and requested.intersection(run):
            return False
    return True


def validate_wellness(con,code,start,end,calc,exclude=None):
    if start.year!=end.year or start.year<2026:
        raise HTTPException(422,"File Wellness Leave separately for each eligible calendar year.")
    ctx=wellness_context(con,code,start.year,exclude)
    if not ctx["verified"]:
        raise HTTPException(409,"HR must verify the authorized annual Wellness Leave balance before filing.")
    if ctx["needs_reconciliation"] or ctx["cutoff_overlap"]:
        raise HTTPException(409,"Existing Wellness Leave records require annual balance reconciliation.")
    requested=calc.get("working_days")
    if requested is None:
        requested=calc.get("working_days_estimate")
    dates=calc.get("chargeable_dates") or []
    if requested is None or not 0<requested<=3 or not dates:
        raise HTTPException(422,"Select one to three scheduled working days of Wellness Leave.")
    if requested>ctx["remaining"]:
        available,reserved=ctx["remaining"],ctx["reserved"]
        message=f"Only {available:g} working {'day is' if available==1 else 'days are'} available."
        if reserved:
            message+=f" {reserved:g} {'day is' if reserved==1 else 'days are'} reserved under existing leave applications."
        raise HTTPException(422,message)
    occupied=ctx.pop("_occupied")
    if start.month==1 and start.day<=3:
        occupied+=wellness_context(con,code,start.year-1,exclude)["_occupied"]
    if end.month==12 and end.day>=29:
        occupied+=wellness_context(con,code,start.year+1,exclude)["_occupied"]
    if not wellness_consecutive_limit(occupied,dates):
        raise HTTPException(422,"Wellness Leave may not exceed three consecutive days, including adjacent filings.")
    return dict(ctx,requested=requested,projected=round(ctx["remaining"]-requested,3))


def has_unreconciled_approval(con,code,bucket,year,snapshot):
    types=[k for k,v in TYPE_BUCKET.items() if v==bucket]
    placeholders=",".join("?" for _ in types)
    row=con.execute(f"""SELECT 1 FROM leave_applications a WHERE employee_code=?
      AND (leave_type IN ({placeholders}) OR (? IN ('sick','vacation') AND {EARNED_CREDIT_RISK})) AND status='approval_recorded' AND (updated_at>=? OR end_date>?)
      AND NOT EXISTS (SELECT 1 FROM leave_application_events e WHERE e.reference=a.reference AND e.action='utilization_confirmed')
      AND (?=0 OR substr(start_date,1,4)=CAST(? AS TEXT)) LIMIT 1""",
      (code,*types,bucket,snapshot["recorded_at"],snapshot["as_of"],year,year)).fetchone()
    # Same-second certification/approval is deliberately conservative.
    return bool(row)

def balances(con,code,year,include_history=False):
    profile=con.execute("SELECT employment_type FROM employee_profiles WHERE employee_code=?",(code,)).fetchone()
    category=profile[0] if profile else ""
    result=[]
    for bucket in eligible_buckets(category):
        keyyear=year if bucket in ANNUAL_CAP else 0
        snap=latest(con,code,bucket,keyyear)
        solo=solo_parent_context(con,code,keyyear,snap) if bucket=="solo_parent" else None
        spl=spl_context(con,code,keyyear) if bucket=="special_privilege" else None
        wellness=wellness_context(con,code,keyyear) if bucket=="wellness" else None
        emergency=emergency_context(con,code,keyyear) if bucket=="emergency" else None
        if emergency is not None:
            emergency.pop("_occupied",None)
        if wellness is not None:
            wellness.pop("_occupied",None)
        if snap:
            snap["needs_reconciliation"]=solo["needs_reconciliation"] if solo else (spl["needs_reconciliation"] or spl["cutoff_overlap"]) if spl else (wellness["needs_reconciliation"] or wellness["cutoff_overlap"]) if wellness else (emergency["needs_reconciliation"] or emergency["cutoff_overlap"]) if emergency else has_unreconciled_approval(con,code,bucket,keyyear,snap)
            if not include_history:
                snap.pop("reference",None)
                snap.pop("id",None)
                snap.pop("recorded_at",None)
        result.append({"bucket":bucket,"label":BUCKETS[bucket],"year":keyyear,"snapshot":snap,"annual_limit":ANNUAL_CAP.get(bucket),**({"solo_parent":solo} if solo else {}),**({"spl_context":spl} if spl else {}),**({"wellness_context":wellness} if wellness else {}),**({"emergency_context":emergency} if emergency else {})})
    return result

def reconciliation_preview(con, code, snapshot, *, through=None):
    """Read-only proposal for VL/FL after the certified cutoff, never a posting.

    Signed approval is not proof of actual availment. Same-day, overlapping,
    legacy and uncertain records must not produce a suggested certified balance.
    """
    if not snapshot:
        return None
    through = through or today()
    cutoff = snapshot["as_of"]
    rows = con.execute(f"""SELECT a.reference,a.start_date,a.end_date,a.updated_at,a.leave_type,
        c.calculation_json FROM leave_applications a
        LEFT JOIN leave_computations c ON c.reference=a.reference
        WHERE a.employee_code=? AND (a.leave_type IN ('Vacation Leave','Mandatory/Forced Leave') OR {EARNED_CREDIT_RISK})
        AND a.status='approval_recorded' AND (a.end_date>? OR a.updated_at>=?)
        AND NOT EXISTS (SELECT 1 FROM leave_application_events e WHERE e.reference=a.reference AND e.action='utilization_confirmed')
        ORDER BY a.start_date,a.reference""", (code,cutoff,snapshot["recorded_at"]))
    elapsed, scheduled, issues = [], [], []
    total = Decimal("0")
    previous_end = None
    for row in rows:
        ref = row["reference"]
        if row["leave_type"] in ("Maternity Leave","10-Day VAWC Leave"):
            issues.append(ref)
            continue
        if row["start_date"] <= cutoff or row["updated_at"] <= snapshot["recorded_at"]:
            issues.append(ref)
            continue
        if previous_end is not None and row["start_date"] <= previous_end:
            issues.append(ref)
            continue
        previous_end = row["end_date"]
        if row["end_date"] >= through.isoformat():
            scheduled.append(ref)
            continue
        try:
            calc = json.loads(row["calculation_json"] or "{}")
            amount = Decimal(str(calc.get("vl_charge_estimate")))
            if (not amount.is_finite() or amount <= 0 or
                calc.get("working_days_provisional", True) or
                calc.get("fl_schedule_uncertain", True) or
                calc.get("requires_correction")):
                raise ValueError("Uncertain charge")
        except (ValueError, ArithmeticError, TypeError, AttributeError):
            issues.append(ref)
            continue
        elapsed.append({"reference":ref,"start_date":row["start_date"],
                        "end_date":row["end_date"],"charge":float(amount)})
        total += amount
    proposed = Decimal(str(snapshot["balance"])) - total
    return {"elapsed":elapsed,"scheduled":scheduled,"issues":issues,
            "charge":float(total),"projected":float(proposed) if elapsed and not issues and proposed>=0 else None,
            "cutoff":cutoff,"through":through.isoformat(),
            "requires_availment_verification":bool(elapsed)}


def post_verified_utilization(con,row,kind,calc,actor):
    """Atomic with HR outcome event; no credit grant or unverified deduction."""
    ref,code=row["reference"],row["employee_code"]
    if con.execute("SELECT 1 FROM leave_application_events WHERE reference=? AND action='utilization_confirmed'",(ref,)).fetchone():
        raise HTTPException(409,"Utilization already confirmed.")
    if row["status"]!="approval_recorded" or row["end_date"]>=today().isoformat():
        raise HTTPException(409,"Leave must be approved and the period must have ended.")
    bucket=TYPE_BUCKET.get(kind)
    if not bucket:
        return
    start,end=date.fromisoformat(row["start_date"]),date.fromisoformat(row["end_date"])
    if start.year!=end.year and bucket!="sick":
        raise HTTPException(409,"Cross-year credit allocation requires HR reconciliation.")
    if (calc.get("version") in (None,"legacy","legacy-pending") or calc.get("working_days_provisional",True)
            or calc.get("requires_correction") or calc.get("mode")!="working"):
        raise HTTPException(409,"Chargeable days are not verified; reconcile the calculation first.")
    amount=calc.get("vl_charge_estimate") if bucket=="vacation" else calc.get("verified_utilization_days",calc.get("working_days")) if bucket in ("sick","special_privilege","wellness","emergency") else calc.get("working_days")
    if (bucket=="vacation" and calc.get("fl_schedule_uncertain",True)) or (bucket!="vacation" and
            (calc.get("compressed_workweek") or any("Work calendar changes" in w for w in calc.get("warnings",[])))):
        raise HTTPException(409,"Chargeable days require schedule reconciliation.")
    try:
        units=Decimal(str(amount))*1000
        if not units.is_finite() or units<=0 or units!=units.to_integral_value():
            raise ValueError()
        units=int(units)
    except (ValueError,ArithmeticError,TypeError):
        raise HTTPException(409,"No reliable chargeable credit amount.")
    # Use actual utilized dates for posting cutoffs, not unused approved dates.
    actual_dates=calc.get("verified_utilization_dates") if bucket in ("sick","special_privilege","wellness","emergency") else None
    first_charge=min(actual_dates) if actual_dates else row["start_date"]
    last_charge=max(actual_dates) if actual_dates else row["end_date"]
    year=start.year if bucket in ANNUAL_CAP else 0
    snap=latest(con,code,bucket,year)
    if bucket=="emergency" and not snap:
        # The confirmed-utilization event, written atomically by the caller,
        # is the accounting record. No earned-credit snapshot is manufactured.
        ctx=emergency_context(con,code,year,ref)
        if ctx["needs_reconciliation"] or units>Decimal(str(ctx["remaining"]))*1000:
            raise HTTPException(409,"Special Emergency Leave utilization exceeds the recorded annual availability or requires reconciliation.")
        calc["emergency_record_based"]=True
        return
    if not snap:
        raise HTTPException(409,"HR must establish the certified opening balance first.")
    if first_charge<=snap["as_of"]:
        raise HTTPException(409,"Period overlaps the certified cutoff; reconcile to avoid duplicate deduction.")
    types=[k for k,v in TYPE_BUCKET.items() if v==bucket]
    if bucket=="vacation":
        # An unresolved earlier SL filing may consume VL under Section 56.
        types.append("Sick Leave")
    older=con.execute(f"""SELECT 1 FROM leave_applications a WHERE a.employee_code=? AND a.reference<>?
        AND a.status='approval_recorded' AND (a.leave_type IN ({','.join('?' for _ in types)})
        OR (? IN ('sick','vacation') AND {EARNED_CREDIT_RISK})
        OR (?='wellness' AND a.leave_type='Others' AND lower(trim(a.details))='wellness leave'))
        AND a.start_date<=? AND (a.end_date>? OR a.updated_at>=?)
        AND (?=0 OR substr(a.start_date,1,4)=CAST(? AS TEXT))
        AND NOT EXISTS(SELECT 1 FROM leave_application_events e WHERE e.reference=a.reference AND e.action='utilization_confirmed') LIMIT 1""",
        (code,ref,*types,bucket,bucket,last_charge,snap["as_of"],snap["recorded_at"],year,year)).fetchone()
    if older:
        raise HTTPException(409,"Resolve earlier or overlapping approved leave first.")
    balance_units=int(Decimal(str(snap["balance"]))*1000)
    if bucket=="sick" and units<=balance_units and calc.get("authorized_unpaid_days"):
        raise HTTPException(409,"No unpaid days are indicated by the certified Sick Leave balance.")
    if units>balance_units:
        if bucket!="sick":
            raise HTTPException(409,"Insufficient certified credits; HR must reconcile paid/unpaid treatment.")
        # Section 56: exhaust certified SL first, then charge the shortfall to VL.
        # Never infer unpaid days or change mandatory/forced leave utilization.
        vacation=latest(con,code,"vacation",0)
        if not vacation or first_charge<=vacation["as_of"]:
            raise HTTPException(409,"HR must reconcile the certified Vacation Leave balance before Sick Leave fallback.")
        pending_vl=con.execute(f"""SELECT 1 FROM leave_applications a WHERE a.employee_code=?
            AND a.reference<>? AND a.status='approval_recorded'
            AND (a.leave_type IN ('Vacation Leave','Mandatory/Forced Leave','Sick Leave') OR {EARNED_CREDIT_RISK})
            AND a.start_date<=? AND (a.end_date>? OR a.updated_at>=?)
            AND NOT EXISTS(SELECT 1 FROM leave_application_events e WHERE e.reference=a.reference
                AND e.action='utilization_confirmed') LIMIT 1""",
            (code,ref,last_charge,vacation["as_of"],vacation["recorded_at"])).fetchone()
        if pending_vl:
            raise HTTPException(409,"Resolve earlier or overlapping approved leave before using Vacation Leave credits.")
        vacation_units=int(Decimal(str(vacation["balance"]))*1000)
        shortfall=units-balance_units
        unpaid=max(0,shortfall-vacation_units)
        authorized=Decimal(str(calc.get("authorized_unpaid_days",0)))*1000
        if authorized!=unpaid:
            raise HTTPException(409,f"Certified balances require {unpaid/1000:g} unpaid day(s). Enter the exact authorized unpaid portion from the signed decision; no credits were posted.")
        vl_charge=min(shortfall,vacation_units)
        for charge_bucket,opening,charge in (("sick",balance_units,balance_units),("vacation",vacation_units,vl_charge)):
            if charge:
                con.execute("""INSERT INTO leave_credit_entries(employee_code,bucket,credit_year,balance_units,as_of,reference,recorded_by)
                    VALUES(?,?,?,?,?,?,?)""",(code,charge_bucket,0,opening-charge,last_charge,"Utilization "+ref,actor))
        calc["verified_credit_split"]={"sick":balance_units/1000,"vacation":vl_charge/1000,"unpaid":unpaid/1000}
        con.execute("""INSERT INTO leave_computations(reference,calculation_json) VALUES(?,?)
            ON CONFLICT(reference) DO UPDATE SET calculation_json=excluded.calculation_json""",
            (ref,json.dumps(calc,sort_keys=True)))
        return
    forced=None
    if bucket=="vacation" and row["session"]=="full":
        count=qualifying_days(calc,row["session"])
        forced=latest_forced(con,code,start.year)
        if count is None or not forced or forced["closed"] or forced["obligation"]=="unverified" or row["start_date"]<=forced["as_of"]:
            raise HTTPException(409,"Verify the mandatory leave baseline and qualifying days before posting.")
        prior=con.execute("""SELECT 1 FROM leave_applications a WHERE a.employee_code=? AND a.reference<>?
            AND a.status='approval_recorded' AND a.leave_type IN ('Vacation Leave','Mandatory/Forced Leave')
            AND a.start_date<=? AND a.end_date>? AND a.start_date>=?
            AND NOT EXISTS(SELECT 1 FROM leave_application_events e WHERE e.reference=a.reference AND e.action='utilization_confirmed') LIMIT 1""",
            (code,ref,row["end_date"],forced["as_of"],f"{start.year:04d}-01-01")).fetchone()
        if prior:
            raise HTTPException(409,"Resolve earlier mandatory leave records before posting.")
        protected=int(Decimal(str(forced["protected"]))*1000)
        used=min(5000-protected,int(Decimal(str(forced["used"]))*1000)+count*1000)
    elif kind=="Mandatory/Forced Leave":
        raise HTTPException(409,"Mandatory leave needs a verified full-day period.")
    cur=con.execute("""INSERT INTO leave_credit_entries(employee_code,bucket,credit_year,balance_units,as_of,reference,recorded_by)
        VALUES(?,?,?,?,?,?,?)""",(code,bucket,year,balance_units-units,last_charge,"Utilization "+ref,actor))
    if bucket=="sick":
        calc["verified_credit_split"]={"sick":units/1000,"vacation":0,"unpaid":0}
        con.execute("""INSERT INTO leave_computations(reference,calculation_json) VALUES(?,?)
            ON CONFLICT(reference) DO UPDATE SET calculation_json=excluded.calculation_json""",
            (ref,json.dumps(calc,sort_keys=True)))
    if forced:
        con.execute("""INSERT INTO leave_forced_certifications(employee_code,credit_year,as_of,used_units,protected_units,
            obligation,closed,forfeited_units,reference,recorded_by,vl_entry_id) VALUES(?,?,?,?,?,?,0,0,?,?,?)""",
            (code,start.year,row["end_date"],used,protected,forced["obligation"],"Utilization "+ref,actor,cur.lastrowid))

def vawc_extension_credit_plan(con,row,bucket,dates,*,posting=False):
    """Explicit signed bucket only; do not assume sick-to-vacation fallback."""
    if not dates or bucket=="unpaid":
        return None
    if bucket not in ("sick","vacation") or len(dates)!=len(set(dates)):
        raise HTTPException(422,"Select the authorized extension pay treatment.")
    code,ref=row["employee_code"],row["reference"]
    snap=latest(con,code,bucket,0)
    if not snap or min(dates)<=snap["as_of"]:
        raise HTTPException(409,"The authorized extension overlaps an uncertified or already certified credit period. Reconcile the earned balance first.")
    # Keep the existing earned ledger chronological. A prior unresolved
    # ordinary leave may consume the same balance, even with an SL fallback.
    older=con.execute(f"""SELECT 1 FROM leave_applications a WHERE a.employee_code=? AND a.reference<>?
        AND a.status='approval_recorded'
        AND (a.leave_type IN ('Vacation Leave','Mandatory/Forced Leave','Sick Leave') OR {EARNED_CREDIT_RISK})
        AND a.start_date<=? AND (a.end_date>? OR a.updated_at>=?)
        AND NOT EXISTS(SELECT 1 FROM leave_application_events e WHERE e.reference=a.reference AND e.action='utilization_confirmed') LIMIT 1""",
        (code,ref,max(dates),snap["as_of"],snap["recorded_at"])).fetchone()
    if older:
        raise HTTPException(409,"Resolve earlier or overlapping approved earned-credit leave before recording this extension.")
    units=len(dates)*1000
    opening=int(Decimal(str(snap["balance"]))*1000)
    if units>opening:
        raise HTTPException(409,"Insufficient certified credits for the selected extension treatment. Reconcile the signed paid/unpaid allocation with HR.")
    if posting:
        if row["status"]!="approval_recorded" or row["end_date"]>=today().isoformat():
            raise HTTPException(409,"Record extension credits only after the approved period ends.")
        if con.execute("SELECT 1 FROM leave_credit_entries WHERE employee_code=? AND reference=?",(code,"Utilization "+ref)).fetchone():
            raise HTTPException(409,"An extension posting already exists. Reconcile before proceeding.")
    return opening-units


def vawc_extension_allocations(calc, dates):
    """Return the authorized treatment for each requested subset of extension dates.

    Preserve legacy single-treatment approvals. Mixed treatment is date-specific,
    and never inferred from available balances or a payroll shortfall.
    """
    planned=calc.get("vawc_extension_dates") or []
    pay=calc.get("vawc_extension_pay")
    if len(planned)!=len(set(planned)) or len(dates)!=len(set(dates)) or not set(dates)<=set(planned):
        raise HTTPException(409,"Reconcile the authorized extension dates.")
    if pay=="mixed":
        allocation=calc.get("vawc_extension_treatments")
        if (not isinstance(allocation,dict) or set(allocation)!=set(planned) or
            any(not isinstance(v,str) or v not in ("sick","vacation","unpaid") for v in allocation.values()) or len(set(allocation.values()))<2):
            raise HTTPException(409,"Reconcile the signed mixed extension allocation.")
    elif pay in ("sick","vacation","unpaid"):
        allocation={d:pay for d in planned}
    else:
        raise HTTPException(409,"Reconcile the authorized extension pay treatment.")
    return {d:allocation[d] for d in sorted(dates)}


def vawc_extension_split(calc,dates):
    allocation=vawc_extension_allocations(calc,dates)
    return {bucket:sum(pay==bucket for pay in allocation.values()) for bucket in ("sick","vacation","unpaid")}


def post_vawc_extension(con,row,calc,actor):
    """Preflight every authorized bucket before posting any actual extension."""
    if row["status"]!="approval_recorded" or row["end_date"]>=today().isoformat():
        raise HTTPException(409,"Record extension utilization only after the approved period ends.")
    dates=calc.get("verified_vawc_extension_dates") or []
    allocation=vawc_extension_allocations(calc,dates)
    if con.execute("SELECT 1 FROM leave_credit_entries WHERE employee_code=? AND reference=?",
                   (row["employee_code"],"Utilization "+row["reference"])).fetchone():
        raise HTTPException(409,"An extension posting already exists. Reconcile before proceeding.")
    postings=[]
    for bucket in ("sick","vacation"):
        charged=[day for day,pay in allocation.items() if pay==bucket]
        if charged:
            remaining=vawc_extension_credit_plan(con,row,bucket,charged,posting=True)
            postings.append((bucket,remaining,max(charged)))
    for bucket,remaining,last_day in postings:
        con.execute("""INSERT INTO leave_credit_entries(employee_code,bucket,credit_year,balance_units,as_of,reference,recorded_by)
            VALUES(?,?,?,?,?,?,?)""",(row["employee_code"],bucket,0,remaining,last_day,"Utilization "+row["reference"],actor))
    calc["verified_credit_split"]=vawc_extension_split(calc,dates)
    calc["verified_vawc_extension_treatments"]=allocation
    # Do not manufacture mandatory leave compliance or payroll deductions.


def void_verified_utilization(con,row,kind,calc,actor,reason):
    """Reverse only the latest linked postings; caller owns the transaction."""
    ref,code=row["reference"],row["employee_code"]
    posting_ref="Utilization "+ref
    entries=con.execute("""SELECT e.*,v.entry_id AS reversed_entry FROM leave_credit_entries e
        LEFT JOIN leave_credit_reversals v ON v.entry_id=e.id
        WHERE e.employee_code=? AND e.reference=? ORDER BY e.id""",(code,posting_ref)).fetchall()
    bucket=TYPE_BUCKET.get(kind)
    if bucket=="emergency" and calc.get("emergency_record_based"):
        if entries or latest(con,code,bucket,date.fromisoformat(row["start_date"]).year):
            raise HTTPException(409,"A subsequent annual balance adjustment exists. Reconcile before voiding.")
        amount=calc.get("verified_utilization_days")
        if not isinstance(amount,(int,float)) or not 0<amount<=5 or int(amount)!=amount:
            raise HTTPException(409,"Original utilization is not verifiable.")
        # The void status removes the verified filing from the annual total.
        return {"emergency":amount}
    split=calc.get("verified_credit_split") if kind in ("Sick Leave","10-Day VAWC Leave") else None
    if kind in ("Sick Leave","10-Day VAWC Leave") and split:
        expected={key: int(Decimal(str(split.get(key,0)))*1000)
                  for key in ("sick","vacation") if Decimal(str(split.get(key,0)))>0}
    elif bucket:
        amount=calc.get("vl_charge_estimate") if bucket=="vacation" else calc.get("verified_utilization_days",calc.get("working_days")) if bucket in ("special_privilege","wellness","emergency") else calc.get("working_days")
        if amount is None or Decimal(str(amount))<=0:
            raise HTTPException(409,"Original credit charge is not verifiable. Reconcile the ledger before voiding.")
        expected={bucket:int(Decimal(str(amount))*1000)}
    else:
        expected={}
    if len(entries)!=len(expected) or {e["bucket"] for e in entries}!=set(expected):
        raise HTTPException(409,"Original utilization postings do not match the verified charge. Reconcile credits before voiding.")
    forced_restores=[]
    restored={}
    for e in entries:
        current=latest(con,code,e["bucket"],e["credit_year"])
        if e["reversed_entry"] is not None or not current or current["id"]!=e["id"]:
            raise HTTPException(409,"A later credit entry or prior reversal exists. HR must reconcile the balance before voiding this filing.")
        prior=con.execute("""SELECT p.* FROM leave_credit_entries p
            WHERE p.employee_code=? AND p.bucket=? AND p.credit_year=? AND p.id<?
            AND NOT EXISTS(SELECT 1 FROM leave_credit_reversals v WHERE v.entry_id=p.id)
            ORDER BY p.id DESC LIMIT 1""",(code,e["bucket"],e["credit_year"],e["id"])).fetchone()
        if not prior or prior["balance_units"]-e["balance_units"]!=expected[e["bucket"]]:
            raise HTTPException(409,"The original certified balance and deduction cannot be reconciled automatically.")
        restored[e["bucket"]]=expected[e["bucket"]]/1000
        if e["bucket"]=="vacation":
            linked=con.execute("SELECT * FROM leave_forced_certifications WHERE vl_entry_id=? ORDER BY id",(e["id"],)).fetchall()
            if linked:
                if len(linked)!=1 or linked[0]["reference"]!=posting_ref:
                    raise HTTPException(409,"Vacation credits are linked to another mandatory leave settlement. Reconcile before voiding.")
                cert=linked[0]
                active=latest_forced(con,code,cert["credit_year"])
                prev=con.execute("""SELECT * FROM leave_forced_certifications
                    WHERE employee_code=? AND credit_year=? AND id<? ORDER BY id DESC LIMIT 1""",
                    (code,cert["credit_year"],cert["id"])).fetchone()
                if not active or active["id"]!=cert["id"] or cert["closed"] or not prev or prev["closed"]:
                    raise HTTPException(409,"Mandatory leave compliance has subsequent or closed-year records. Reconcile before voiding.")
                forced_restores.append(prev)
            elif con.execute("""SELECT 1 FROM leave_forced_certifications
                    WHERE employee_code=? AND (recorded_at>=? OR as_of>=?) AND closed=1 LIMIT 1""",
                    (code,e["recorded_at"],e["as_of"])).fetchone():
                raise HTTPException(409,"A later closed-year certification may depend on this VL balance. Reconcile before voiding.")
    for e in entries:
        con.execute("INSERT INTO leave_credit_reversals(entry_id,reversed_by,reason) VALUES(?,?,?)",
                    (e["id"],actor,"Void "+ref+": "+reason))
    for prev in forced_restores:
        con.execute("""INSERT INTO leave_forced_certifications(employee_code,credit_year,as_of,used_units,
            protected_units,obligation,closed,forfeited_units,reference,recorded_by,vl_entry_id)
            VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
            (code,prev["credit_year"],prev["as_of"],prev["used_units"],prev["protected_units"],
             prev["obligation"],prev["closed"],prev["forfeited_units"],"Void "+ref,actor,prev["vl_entry_id"]))
    return restored


def mandatory_report(con,code,year):
    """Same historical source as the HR card; never a certification or live balance."""
    if year != 2026 or con.execute("SELECT 1 FROM k14_id_lifecycle WHERE employee_code=?", (code,)).fetchone():
        return None
    roster=con.execute("SELECT employee_code,display_name FROM employees").fetchall()
    baseline=matched_baseline(roster,baseline_rows(),code)
    usage=july_annual_usage(baseline).get("mandatory")
    if usage is None:
        return None
    return {"used":usage["used"],"entitlement":usage["entitlement"],
            "remaining":usage["remaining"],"as_of":baseline["as_of"]}

def employee_balances(code,year=None):
    year=year or today().year
    with closing(connect()) as con:
        rows=balances(con,code,year)
        permanent=any(r["bucket"]=="vacation" for r in rows)
        mandatory=forced_summary(con,code,year) if permanent else None
        if mandatory is not None and mandatory["used"] is None:
            mandatory["reported"]=mandatory_report(con,code,year)
        return {"year":year,"balances":rows,"mandatory":mandatory}

def july_candidates(con):
    """Read fixed July report; annual SPL/WL fractions represent utilization."""
    roster=con.execute("SELECT employee_code,display_name FROM employees").fetchall()
    rows=baseline_rows()
    permanent=con.execute("""SELECT e.employee_code,e.display_name FROM employees e
       JOIN employee_profiles p ON p.employee_code=e.employee_code
       WHERE p.employment_type='Permanent' AND NOT EXISTS
       (SELECT 1 FROM employee_directory_archive a WHERE a.employee_code=e.employee_code)
       AND NOT EXISTS (SELECT 1 FROM k14_id_lifecycle l WHERE l.employee_code=e.employee_code)
       ORDER BY e.display_name""").fetchall()
    pending, unmatched, invalid = [], [], []
    existing=0
    for employee in permanent:
        code=employee["employee_code"]
        baseline=matched_baseline(roster,rows,code)
        if not baseline:
            if rows:
                unmatched.append(employee["display_name"])
            continue
        annual=july_annual_usage(baseline)
        for bucket in ("vacation","sick","special_privilege","wellness"):
            keyyear=2026 if bucket in ANNUAL_CAP else 0
            # Existing entries are retained even if the historical report has a missing value.
            if con.execute("SELECT 1 FROM leave_credit_entries WHERE employee_code=? AND bucket=? AND credit_year=?",(code,bucket,keyyear)).fetchone():
                existing+=1
                continue
            if keyyear and bucket not in annual:
                invalid.append({"name":employee["display_name"],"bucket":bucket})
                continue
            try:
                payload=CreditInput(employee_code=str(code),bucket=bucket,year=keyyear,balance=annual[bucket]["remaining"] if keyyear else baseline.get(bucket),as_of=date(2026,7,31))
            except (ValueError,TypeError):
                invalid.append({"name":employee["display_name"],"bucket":bucket})
                continue
            pending.append({"employee_code":str(code),"name":employee["display_name"],"bucket":bucket,"year":keyyear,
                            "balance":str(payload.balance),"as_of":"2026-07-31"})
    token=hashlib.sha256(json.dumps(pending,sort_keys=True,ensure_ascii=False).encode()).hexdigest()
    eligible_codes={str(p["employee_code"]) for p in permanent}
    profiles={str(p["employee_code"]):p["employment_type"] for p in con.execute("SELECT employee_code,employment_type FROM employee_profiles")}
    archived={str(p["employee_code"]) for p in con.execute("SELECT employee_code FROM employee_directory_archive")}
    source_issues={"unmatched":[],"ineligible":[],"invalid_date":[],"ambiguous":[]}
    unresolved_codes={str(p["employee_code"]) for p in permanent if not matched_baseline(roster,rows,p["employee_code"])}
    for r in rows:
        if not isinstance(r,dict):
            continue
        name=str(r.get("name") or "Unnamed source row")
        owner=source_name_owner(roster,r.get("name"))
        if r.get("as_of")!="2026-07-31":
            kind="invalid_date"
        elif owner is None:
            kind="unmatched"
        elif owner not in eligible_codes:
            kind="ineligible"
        elif owner in unresolved_codes:
            kind="ambiguous"
        else:
            continue
        if kind=="ineligible":
            reason="Archived profile" if owner in archived else ("No completed employment profile" if not profiles.get(owner) else "Not an active Permanent profile ("+str(profiles[owner])+")")
            entry={"name":name,"reason":reason}
        else:
            entry={"name":name}
        if entry not in source_issues[kind]:
            source_issues[kind].append(entry)
    unlinked_source=[entry["name"] for kind in ("unmatched","ineligible","invalid_date","ambiguous") for entry in source_issues[kind]]
    return {"pending":pending,"existing":existing,"unmatched":unmatched,"invalid":invalid,"unlinked_source":unlinked_source,"source_issues":source_issues,"token":token,"source_rows":len(rows)}

def july_preview():
    with closing(connect()) as con:
        return july_candidates(con)

class JulyVerification(BaseModel):
    model_config={"extra":"forbid"}
    token: str = Field(pattern=r"^[0-9a-f]{64}$")

def verify_july_in_transaction(con,payload,actor):
    preview=july_candidates(con)
    if payload.token!=preview["token"]:
        raise HTTPException(409,"The July verification list changed. Review it again before saving.")
    for row in preview["pending"]:
        con.execute("""INSERT INTO leave_credit_entries(employee_code,bucket,credit_year,balance_units,as_of,reference,recorded_by)
                     VALUES(?,?,?,?,?,?,?)""",(row["employee_code"],row["bucket"],row["year"],int(Decimal(row["balance"])*1000),
                     row["as_of"],"July 31, 2026 historical leave report — HR verified (batch)",actor))
    return {"saved":len(preview["pending"]),"existing":preview["existing"]}

def verify_july(payload,actor):
    with closing(connect()) as con,con:
        con.execute("BEGIN IMMEDIATE")
        return verify_july_in_transaction(con,payload,actor)

def conditional_leave_filings(con,code,year):
    """Approved filings are evidence of an application, not proof of usage or entitlement."""
    result={}
    start,end=f"{year:04d}-01-01",f"{year:04d}-12-31"
    for bucket in ("solo_parent","emergency"):
        count=con.execute("""SELECT COUNT(*) FROM leave_applications
            WHERE employee_code=? AND leave_type=? AND status='approval_recorded'
            AND start_date<=? AND end_date>=?""",
            (code,BUCKETS[bucket],end,start)).fetchone()[0]
        result[bucket]=count
    return result

CASE_BENEFITS = (
    ("maternity","Maternity Leave"),
    ("paternity","Paternity Leave"),
    ("allocated_maternity","Allocated Maternity Leave"),
    ("study","Study Leave"),
    ("rehabilitation","Rehabilitation Privilege"),
    ("women","Special Leave Benefits for Women"),
    ("adoption","Adoption Leave"),
    ("vawc","10-Day VAWC Leave"),
    ("other","Others"),
)
CASE_STATUS_PRIORITY={"ongoing":0,"scheduled":1,"pending":2,"recommended":3,
                      "cancellation_requested":0,"void_pending":0,"period_ended":4,"utilization_confirmed":5,"needs_review":6,"returned":7,"disapproved":8,"cancelled":9,"deferred":9,"voided":9}

def study_service_obligation(calculation,end_date,through):
    """Planning estimate only, based on CSC MC 21 s. 2004, Section III.

    The signed contract and actual qualifying service determine fulfillment.
    The table does not specify grants below one month or between one and two
    months; do not invent a service requirement for those periods.
    """
    import calendar
    days=calculation.get("verified_study_calendar_days")
    months=6 if days==30 else 12 if isinstance(days,int) and 60<=days<=90 else 24 if isinstance(days,int) and 90<days<=180 else None
    if not calculation.get("study_contract_verified"):
        months=None
    estimate=None
    if months:
        end=date.fromisoformat(end_date)
        year,month=divmod(end.year*12+end.month-1+months,12)
        estimate=date(year,month+1,min(end.day,calendar.monthrange(year,month+1)[1]))
    return {"calendar_days":days,"service_months":months,
            "expected_end":estimate.isoformat() if estimate else None,
            "state":"for_verification" if estimate and through>=estimate else "pending_fulfillment" if estimate else "contract_review"}


def prior_study_obligations(con,code,before,exclude=None):
    """Only recorded completed grants, across all years and archive states."""
    rows=con.execute("""SELECT a.reference,a.end_date,c.calculation_json FROM leave_applications a
        LEFT JOIN leave_computations c ON c.reference=a.reference
        WHERE a.employee_code=? AND a.leave_type='Study Leave' AND a.status='approval_recorded'
        AND a.end_date<? AND a.reference<>?
        AND EXISTS(SELECT 1 FROM leave_application_events e WHERE e.reference=a.reference AND e.action='utilization_confirmed')
        AND NOT EXISTS(SELECT 1 FROM leave_application_events e WHERE e.reference=a.reference AND e.action='utilization_voided')
        ORDER BY a.end_date DESC,a.rowid DESC""",(code,before,exclude or "")).fetchall()
    return [dict(reference=row["reference"],end_date=row["end_date"],
                 **study_service_obligation(json.loads(row["calculation_json"] or "{}"),row["end_date"],today())) for row in rows]


def case_benefits(con,code,year,*,through=None):
    """Read-only HR view. A recorded approval is not proof of actual utilization.
    Dates spanning years remain one filing. VAWC displays conditional annual
    utilization separately, never an automatically certified grant.
    Never expose medical details, reasons, or supporting documents here.
    """
    through=through or today()
    start,end=f"{year:04d}-01-01",f"{year:04d}-12-31"
    groups={key:{"key":key,"label":label,"status":"as_applicable","filings":[]} for key,label in CASE_BENEFITS}
    labels={label:key for key,label in CASE_BENEFITS}
    rows=con.execute("""SELECT a.reference,a.leave_type,a.details,a.start_date,a.end_date,a.status,
        c.calculation_json FROM leave_applications a LEFT JOIN leave_computations c ON c.reference=a.reference
        WHERE a.employee_code=? AND (a.leave_type IN ('Paternity Leave','Study Leave','Rehabilitation Privilege','Adoption Leave') OR (a.start_date<=? AND a.end_date>=?))
        ORDER BY a.start_date DESC,a.end_date DESC,a.rowid DESC""",(code,end,start))
    for row in rows:
        label=row["leave_type"]
        if label=="Others":
            detail=" ".join((row["details"] or "").split()).casefold()
            if detail=="wellness leave":
                continue
            if detail=="allocated maternity leave":
                label="Allocated Maternity Leave"
        key=labels.get(label)
        if key is None:
            continue
        status=row["status"]
        archive_events=con.execute("""SELECT actor_kind,action FROM leave_application_events
            WHERE reference=? AND action IN ('archived','restored') ORDER BY rowid""",(row["reference"],)).fetchall()
        archived={event["actor_kind"]:event["action"]=="archived" for event in archive_events}
        case={"reference":row["reference"],"status":status,"filing_status":status,
              "employee_archived":archived.get("employee",False),"hr_archived":archived.get("hr",False),
              "start_date":row["start_date"],
              "end_date":row["end_date"],"calendar_days":None,"elapsed_calendar_days":None,
              "working_days":None,"working_days_provisional":False}
        try:
            first,last=date.fromisoformat(row["start_date"]),date.fromisoformat(row["end_date"])
            if last<first:
                raise ValueError("Invalid period")
        except (ValueError,TypeError):
            case["status"]="needs_review"
        else:
            if status=="approval_recorded":
                case["status"]="scheduled" if through<first else "period_ended" if through>last else "ongoing"
                case["calendar_days"]=(last-first).days+1
                if key in ("maternity","study"):
                    case["elapsed_calendar_days"]=max(0,min(case["calendar_days"],(through-first).days+1))
                # Use the filing's saved computation, not a new entitlement estimate.
                # Legacy/uncertain schedules must not imply verified working days.
                if key=="paternity":
                    try:
                        calc=json.loads(row["calculation_json"] or "{}")
                        verified=calc.get("paternity_verified") or {}
                        working=calc.get("verified_utilization_days",len(verified["dates"]) if verified.get("dates") else calc.get("working_days"))
                        if (calc.get("mode")=="working" and calc.get("version") not in (None,"legacy","legacy-pending")
                            and isinstance(working,(int,float)) and not isinstance(working,bool) and 0<=working<=case["calendar_days"]):
                            case["working_days"]=working
                            case["working_days_provisional"]=not bool(verified) or bool(calc.get("working_days_provisional",True) and not verified)
                            if verified:
                                case["delivery"]=verified["delivery"]
                                case["prior_days"]=verified["prior_days"]
                            else:
                                case["paternity_review_required"]=True
                    except (ValueError,TypeError,AttributeError):
                        pass
            elif status=="disapproval_recorded":
                case["status"]="disapproved"
            elif status not in ("pending","recommended","returned","cancelled","deferred"):
                case["status"]="needs_review"
        outcome=con.execute("""SELECT action FROM leave_application_events WHERE reference=?
            AND action IN ('cancellation_requested','cancellation_withdrawn','cancellation_declined','cancelled','utilization_confirmed','utilization_voided')
            ORDER BY rowid DESC LIMIT 1""",(row["reference"],)).fetchone()
        if outcome and status in ("approval_recorded","recommended"):
            if outcome["action"] in ("cancellation_requested","utilization_confirmed"):
                case["status"]=outcome["action"]
        if outcome and outcome["action"]=="utilization_voided":
            case["status"]="voided"
            case["elapsed_calendar_days"]=None
        elif key in ("maternity","allocated_maternity"):
            try: info=json.loads(row["calculation_json"] or "{}").get("maternity_verified")
            except (ValueError,TypeError,AttributeError): info=None
            if status=="approval_recorded" and (not info or info.get("manual_reconciliation")):
                case["needs_verification"]=True
                # A verification flag must not replace a cancellation or completed outcome.
                if case["status"] not in ("cancellation_requested","utilization_confirmed"):
                    case["status"]="needs_review"
                case["elapsed_calendar_days"]=None
        if key=="paternity":
            try:
                pcalc=json.loads(row["calculation_json"] or "{}")
                declared=pcalc.get("paternity_declared") or {}
                case["delivery"]=declared.get("delivery") or case.get("delivery")
                case["paternity_review_required"]=not bool(pcalc.get("paternity_verified"))
            except (ValueError,TypeError,AttributeError):
                case["paternity_review_required"]=True
        if key=="rehabilitation":
            try:
                rehab=json.loads(row["calculation_json"] or "{}")
            except (TypeError,ValueError):
                rehab={}
            if status=="approval_recorded" and not rehab.get("rehabilitation_verified"):
                case["needs_verification"]=True
                if case["status"] not in ("cancellation_requested","utilization_confirmed"):
                    case["status"]="needs_review"
            elif rehab.get("rehabilitation_verified") and status=="approval_recorded":
                if case["status"]=="utilization_confirmed":
                    case["working_days"]=rehab.get("verified_utilization_days")
                    case["nonaccrual_dates"]=rehab.get("rehabilitation_nonaccrual_dates",[])
                    case["nonaccrual_session"]=rehab.get("rehabilitation_nonaccrual_session")
                else:
                    case["working_days"]=rehab.get("working_days")
                    case["working_days_provisional"]=rehab.get("working_days_provisional",True)
            case["no_ordinary_credit_charge"]=True
            case["rehabilitation_selected_dates"]=rehab.get("rehabilitation_selected_dates")
        if key=="women":
            try:
                info=json.loads(row["calculation_json"] or "{}")
            except (TypeError,ValueError):
                info={}
            if status=="approval_recorded":
                if not info.get("women_verified"):
                    case["needs_verification"]=True
                    if case["status"] not in ("cancellation_requested","utilization_confirmed"):
                        case["status"]="needs_review"
                else:
                    case["working_days"]=info.get("verified_utilization_days",info.get("working_days"))
                    case["women_early_return"]=bool(info.get("women_early_return"))
        if key=="adoption" and status=="approval_recorded":
            try:
                info=json.loads(row["calculation_json"] or "{}")
            except (TypeError,ValueError):
                info={}
            if not info.get("adoption_verified"):
                if case["status"]!="voided":
                    case["status"]="needs_review"
            else:
                case["calendar_days"]=info.get("adoption_authorized_calendar_days",case["calendar_days"])
                case["working_days"]=info.get("verified_utilization_days",info.get("working_days"))
                case["working_days_provisional"]=bool(info.get("working_days_provisional"))
                case["adoption_selected_dates"]=info.get("adoption_selected_dates")
                if info.get("adoption_authorization"):
                    case["adoption_granted_days"]=info.get("adoption_granted_days")
                    case["adoption_unit"]=info["adoption_authorization"].get("unit")
        if key in ("study","rehabilitation","women","adoption"):
            # Match the authoritative filing lifecycle. Never treat a completed
            # contract as a new annual grant or an unverified balance.
            from app.filing_void import void_state
            if case["status"]=="utilization_confirmed" and void_state(con,"leave",row["reference"],False)["void_requested"]:
                case["status"]="void_pending"
        if key=="study":
            try:
                study_calc=json.loads(row["calculation_json"] or "{}")
            except (TypeError,ValueError):
                study_calc={}
            if case["status"] in ("utilization_confirmed","void_pending"):
                case["service_obligation"]=study_service_obligation(study_calc,row["end_date"],through)
            if status=="approval_recorded" and case["status"] not in ("voided","void_pending"):
                case["prior_service_verified"]=study_calc.get("study_prior_service_verified",[])
        # Archive is a presentation choice, not cancellation or credit restoration.
        # Closed unused filings remain accessible as history but cannot light up a current benefit.
        case["historical"]=case["status"] in ("returned","disapproved","cancelled","deferred","voided") or case["hr_archived"] or case["employee_archived"]
        groups[key]["filings"].append(case)
    # Reuse the authoritative annual VAWC engine instead of duplicating the
    # accounting in the Credits register. The import is local to avoid a
    # module initialization cycle with leave_management.
    from app.leave_management import vawc_record_context, women_annual_context
    groups["vawc"]["annual_context"]=vawc_record_context(con,code,year)
    groups["vawc"]["year_ended"]=year<through.year
    groups["women"]["annual_context"]=women_annual_context(con,code,year)
    groups["women"]["year_ended"]=year<through.year
    groups["study"]["lifetime"]=True
    groups["adoption"]["lifetime"]=True
    rehab=groups["rehabilitation"]
    rehab["lifetime"]=True
    rehab["nonaccrual_periods"]=[{"reference":f["reference"],"dates":f["nonaccrual_dates"],"session":f["nonaccrual_session"]}
        for f in rehab["filings"] if f.get("nonaccrual_dates") and f["status"] in ("utilization_confirmed","void_pending")]
    paternity=groups["paternity"]
    paternity["lifetime"]=True
    paternity["delivery_cases"]=[]
    for number in range(1,5):
        linked=[f for f in paternity["filings"] if f.get("delivery")==number]
        if not linked:
            paternity["delivery_cases"].append({"delivery":number,"linked":False})
            continue
        try:
            ctx=paternity_case_context(con,code,number)
            paternity["delivery_cases"].append({"delivery":number,"linked":True,
                "used":ctx["used"],"reserved":ctx["reserved"],"prior_days":ctx["prior_days"],
                "remaining":ctx["remaining"],"verified":ctx["verified"],
                "review_required":ctx["legacy_review"] or not ctx["verified"],
                "window_end":ctx["window_end"]})
        except (HTTPException,ValueError,TypeError,KeyError):
            paternity["delivery_cases"].append({"delivery":number,"linked":True,"review_required":True})
    for group in groups.values():
        if group["filings"]:
            latest_study=next((f for f in group["filings"] if not f["hr_archived"] and not f["employee_archived"]),None) if group["key"]=="study" else None
            group["filings"].sort(key=lambda r:CASE_STATUS_PRIORITY.get(r["status"],99))
            current=[f for f in group["filings"] if not f["historical"]]
            group["status"]=current[0]["status"] if current else "as_applicable"
            if group["key"]=="study":
                visible=[f for f in group["filings"] if not f["hr_archived"] and not f["employee_archived"]]
                active=[f for f in visible if not f["historical"] and f["status"]!="utilization_confirmed"]
                last=latest_study
                group["status"]=(active[0] if active else last)["status"] if active or last else "as_applicable"
                group["lifetime"]=True
                verified={ref for f in group["filings"] for ref in f.get("prior_service_verified",[])}
                obligations=[]
                for f in group["filings"]:
                    if not f.get("service_obligation"):
                        continue
                    ob=dict(f["service_obligation"],reference=f["reference"],end_date=f["end_date"])
                    if f["reference"] in verified:
                        ob["state"]="verified_on_subsequent_approval"
                    f["service_obligation"]=ob
                    obligations.append(ob)
                obligations.sort(key=lambda o:o["end_date"],reverse=True)
                group["service_obligation"]=next((o for o in obligations if o["state"]!="verified_on_subsequent_approval"),obligations[0] if obligations else None)
    return list(groups.values())

def admin_credits(code=None,year=None):
    year=year or today().year
    with closing(connect()) as con:
        # All cards, filing links and history use the same database read snapshot.
        con.execute("BEGIN")
        employees=[dict(r) for r in con.execute("""SELECT e.employee_code,e.display_name,p.employment_type
            FROM employees e JOIN employee_profiles p ON p.employee_code=e.employee_code
            WHERE p.employment_type IN ('Permanent','COS') AND NOT EXISTS
            (SELECT 1 FROM employee_directory_archive a WHERE a.employee_code=e.employee_code)
            ORDER BY e.display_name""")]
        if code is None:
            return {"employees":employees,"year":year}
        if code not in {e["employee_code"] for e in employees}:
            raise HTTPException(404,"Eligible employee not found.")
        history=[dict(r)|{"balance":r["balance_units"]/1000} for r in con.execute("""SELECT e.id,e.bucket,e.credit_year,
            e.balance_units,e.as_of,e.reference,e.recorded_at,v.reversed_at,v.reason AS reversal_reason FROM leave_credit_entries e LEFT JOIN leave_credit_reversals v ON v.entry_id=e.id WHERE e.employee_code=?
            AND e.credit_year IN (0,?) ORDER BY e.id DESC LIMIT 100""",(code,year))]
        rows=balances(con,code,year,True)
        active_ids={r["snapshot"]["id"] for r in rows if r["snapshot"] and r["bucket"] in ANNUAL_CAP}
        for entry in history:
            entry["can_undo"]=entry["id"] in active_ids and not entry["reversed_at"] and not entry["reference"].startswith("Utilization ")
        vacation=next((r["snapshot"] for r in rows if r["bucket"]=="vacation"),None)
        return {"year":year,"balances":rows,"history":history,
                "source_evidence":source_overview(con,code,year),
                "conditional_filings":conditional_leave_filings(con,code,year) if any(r["bucket"]=="solo_parent" for r in rows) else {},
                "case_benefits":case_benefits(con,code,year) if any(r["bucket"]=="vacation" for r in rows) else [],
                "reconciliation":reconciliation_preview(con,code,vacation) if year==today().year else None,
                "mandatory":forced_summary(con,code,year,include_history=True) if any(e["employee_code"]==code and e["employment_type"]=="Permanent" for e in employees) else None}

def record_credit(payload,actor):
    with closing(connect()) as con, con:
        con.execute("BEGIN IMMEDIATE")
        profile=con.execute("""SELECT employment_type FROM employee_profiles p WHERE employee_code=?
          AND NOT EXISTS (SELECT 1 FROM employee_directory_archive a WHERE a.employee_code=p.employee_code)""",(payload.employee_code,)).fetchone()
        if not profile or payload.bucket not in eligible_buckets(profile[0]):
            raise HTTPException(403,"Credit bucket not available for this employment category.")
        prior=latest(con,payload.employee_code,payload.bucket,payload.year)
        if prior and payload.as_of.isoformat()<prior["as_of"]:
            raise HTTPException(409,"Certification date cannot precede the latest certification.")
        cur=con.execute("""INSERT INTO leave_credit_entries(employee_code,bucket,credit_year,balance_units,as_of,reference,recorded_by)
          VALUES(?,?,?,?,?,?,?)""",(payload.employee_code,payload.bucket,payload.year,int(payload.balance*1000),payload.as_of.isoformat(),payload.reference or "HR balance adjustment (no note supplied)",actor))
        return {"id":cur.lastrowid}

class CreditUndoInput(BaseModel):
    model_config={"extra":"forbid","str_strip_whitespace":True}
    employee_code: str = Field(min_length=1,max_length=64)
    year: int = Field(ge=2000,le=2100)
    entry_id: int = Field(gt=0)

def undo_credit_in_transaction(con,payload,actor):
    # Reverse only the latest active annual balance, never accumulated VL/SL
    # (which can be referenced by a mandatory leave settlement).
    row=con.execute("SELECT * FROM leave_credit_entries WHERE id=? AND employee_code=? AND credit_year=?",
                    (payload.entry_id,payload.employee_code,payload.year)).fetchone()
    if not row or row["bucket"] not in ANNUAL_CAP:
        raise HTTPException(404,"Annual credit adjustment not found.")
    if row["reference"].startswith("Utilization "):
        raise HTTPException(409,"Verified utilization requires an audited HR correction, not adjustment undo.")
    current=latest(con,payload.employee_code,row["bucket"],payload.year)
    if not current or current["id"]!=payload.entry_id:
        raise HTTPException(409,"Only the latest active adjustment can be undone.")
    if has_unreconciled_approval(con,payload.employee_code,row["bucket"],payload.year,current):
        raise HTTPException(409,"A subsequent approval requires reconciliation before undoing this adjustment.")
    con.execute("INSERT INTO leave_credit_reversals(entry_id,reversed_by,reason) VALUES(?,?,?)",
                (payload.entry_id,actor,"Manual adjustment reversed by HR"))
    return {"id":payload.entry_id,"restored":latest(con,payload.employee_code,row["bucket"],payload.year)}

def undo_credit(payload,actor):
    with closing(connect()) as con, con:
        con.execute("BEGIN IMMEDIATE")
        profile=con.execute("""SELECT employment_type FROM employee_profiles p WHERE employee_code=?
          AND NOT EXISTS (SELECT 1 FROM employee_directory_archive a WHERE a.employee_code=p.employee_code)""",(payload.employee_code,)).fetchone()
        if not profile:
            raise HTTPException(403,"Employee not available.")
        row=con.execute("SELECT bucket FROM leave_credit_entries WHERE id=? AND employee_code=?",(payload.entry_id,payload.employee_code)).fetchone()
        if not row or row["bucket"] not in eligible_buckets(profile[0]):
            raise HTTPException(403,"Credit bucket not available.")
        return undo_credit_in_transaction(con,payload,actor)

def credit_quote(con,code,leave_type,start,end,calculation):
    if leave_type in ("Solo Parent Leave","Special Privilege Leave","Wellness Leave","Special Emergency (Calamity) Leave"):
        return calculation  # Dedicated annual availability is calculated separately.
    bucket=TYPE_BUCKET.get(leave_type)
    if not bucket or code is None:
        return calculation
    year=start.year if bucket in ANNUAL_CAP else 0
    snapshot=latest(con,code,bucket,year)
    result={"bucket":bucket,"label":BUCKETS[bucket],"year":year,"balance":None,"requested":None,"projected":None}
    calculation["credit_preview"]=result
    if snapshot is None:
        calculation["warnings"].append("Leave balance has not yet been certified by HR.")
        return calculation
    result.update(balance=snapshot["balance"],as_of=snapshot["as_of"])
    stale=has_unreconciled_approval(con,code,bucket,year,snapshot)
    result["needs_reconciliation"]=stale
    if stale:
        calculation["warnings"].append("An earlier approved filing still requires balance reconciliation. The certified balance may not reflect its final utilization.")
    if year and start.year!=end.year:
        calculation["warnings"].append("Annual entitlement must be reviewed separately for each year.")
        return calculation
    is_vl=leave_type in ("Vacation Leave","Mandatory/Forced Leave")
    requested=calculation.get("vl_charge_estimate",calculation.get("working_days")) if is_vl else calculation.get("working_days")
    if requested is None or calculation.get("working_days_provisional") or (not is_vl and (calculation.get("compressed_workweek") or any("Work calendar changes" in w for w in calculation["warnings"]))):
        calculation["warnings"].append("Chargeable credits require HR verification for this schedule.")
        return calculation
    result["requested"]=requested
    if stale:
        return calculation
    result["projected"]=round(snapshot["balance"]-requested,3)
    if result["projected"]<0:
        if bucket=="sick":
            vacation=latest(con,code,"vacation",0)
            shortfall=round(requested-snapshot["balance"],3)
            if (vacation and start.isoformat()>vacation["as_of"] and start.isoformat()>snapshot["as_of"]
                    and not has_unreconciled_approval(con,code,"vacation",0,vacation)
                    and shortfall<=vacation["balance"]):
                result["requested"]=snapshot["balance"]
                result["projected"]=0
                result["vacation_fallback"]=shortfall
                calculation["warnings"].append(f"Estimated charge: {snapshot['balance']:g} SL and {shortfall:g} VL credits; subject to HR verification.")
            else:
                calculation["warnings"].append("The requested leave exceeds the certified Sick Leave balance. HR must verify available Vacation Leave credits and any days without pay.")
        else:
            calculation["warnings"].append(f"Requested leave exceeds the last certified {BUCKETS[bucket]} balance. HR must verify the applicable treatment before utilization is recorded.")
    return calculation
