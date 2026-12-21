"""Leave filing pilot. No automatic leave-credit or DTR mutations."""
from contextlib import closing
from datetime import date, timedelta, datetime, timezone
import secrets
import json
import os
import threading
import logging
from app.leave_computation import compute_from_calendar, validate_new_request, MATERNITY_BASES, sick_document_requirements, form_working_dates, validate_study_period
from typing import Literal

from fastapi import HTTPException
from pydantic import BaseModel, Field, model_validator
from app.db import connect
from app.filing_void import void_state, pending_request, decide_request
from app.leave_credits import credit_quote, mandatory_report, post_verified_utilization, latest, void_verified_utilization, spl_context, validate_spl, wellness_context, validate_wellness, emergency_context, validate_emergency, prior_study_obligations, vawc_extension_credit_plan, post_vawc_extension, vawc_extension_allocations, vawc_extension_split
from app.forced_leave import apply_forced_quote, FL, VL
from app.solo_parent_policy import annual_context as solo_parent_context, validate_request as validate_solo_parent, verify_approval as verify_solo_parent, complete as complete_solo_parent
from app.paternity_policy import PaternityDecision, case_context as paternity_context, validate_request as validate_paternity_request, verify_approval as verify_paternity_approval, complete as complete_paternity_dates, group_dates as group_paternity_dates, retrospective_dates as retrospective_paternity_dates
from app.maternity_policy import MaternityDecision, is_maternity, validate_decision, require_no_dependent_case, linked_maternity_options, adjacent_maternity_case, validate_declared_decision

LEAVE_TYPES = ["Vacation Leave","Mandatory/Forced Leave","Sick Leave","Maternity Leave","Paternity Leave","Special Privilege Leave","Solo Parent Leave","Study Leave","10-Day VAWC Leave","Rehabilitation Privilege","Special Leave Benefits for Women","Special Emergency (Calamity) Leave","Adoption Leave","Wellness Leave","Others"]
ALLOCATION_LABEL = "Allocated Maternity Leave"
WELLNESS_LABEL = "Wellness Leave"

def allowed_leave_types(category):
    # Local NCSC pilot filing policy, not a determination of rights elsewhere.
    if category == "Permanent":
        return list(LEAVE_TYPES)
    if category == "COS":
        return [WELLNESS_LABEL]
    return []

def effective_leave_type(leave_type, details=""):
    if leave_type == "Others" and " ".join(details.split()).casefold() == WELLNESS_LABEL.casefold():
        return WELLNESS_LABEL
    return ALLOCATION_LABEL if allocation_claim(leave_type, details) else leave_type

def check_filing_eligibility(con, code, leave_type):
    profile = con.execute("SELECT employment_type FROM employee_profiles WHERE employee_code=?", (code,)).fetchone()
    category = profile[0] if profile else None
    allowed = allowed_leave_types(category)
    if leave_type not in allowed and not (category == "Permanent" and leave_type == ALLOCATION_LABEL):
        raise HTTPException(403, "This leave type is not available for your registered employment category. Contact HR for authorized exceptions.")
    return category


def allocation_claim(leave_type, details):
    return leave_type == "Others" and " ".join(details.split()).casefold() == ALLOCATION_LABEL.casefold()

# Standard NCSC pilot planning defaults (CSC MC 5 s. 2021; counting
# interpretations require authorized confirmation). Historical signed case
# authorizations are not rewritten or treated as annual credits.
ADOPTION_DEFAULTS = {
    "Primary adoptive parent": ("primary", "calendar", 60),
    "Eligible spouse": ("spouse", "working", 7),
}

DETAIL_OPTIONS = {
    "Adoption Leave": tuple(ADOPTION_DEFAULTS),
    "Maternity Leave": tuple(MATERNITY_BASES),
    "Vacation Leave": ("Within the Philippines", "Abroad"),
    "Special Privilege Leave": ("Within the Philippines", "Abroad"),
    "Sick Leave": ("In Hospital", "Out Patient"),
    "Study Leave": ("Completion of Master's Degree", "BAR/Board Examination Review"),
}
class LeaveInput(BaseModel):
    model_config = {"extra": "forbid", "str_strip_whitespace": True}
    leave_type: str
    start_date: date
    end_date: date
    session: Literal["full", "am", "pm"] = "full"
    detail_option: str = Field(default="", max_length=100)
    details: str = Field(default="", max_length=500)
    allocated_days: int = Field(default=0, ge=0, le=7)
    paternity_delivery: int | None = Field(default=None, ge=1, le=4, strict=True)
    paternity_date: date | None = None
    paternity_maternity_end: date | None = None
    paternity_dates: list[date] | None = Field(default=None, max_length=7)
    solo_parent_dates: list[date] | None = Field(default=None, max_length=7)
    calamity_date: date | None = None
    calamity_dates: list[date] | None = Field(default=None, max_length=5)
    vawc_dates: list[date] | None = Field(default=None, max_length=366)
    rehabilitation_accident_date: date | None = None
    rehabilitation_dates: list[date] | None = Field(default=None,max_length=184)
    women_surgery_date: date | None = None
    adoption_case_ref: str | None = Field(default=None,max_length=40)
    adoption_dates: list[date] | None = Field(default=None,max_length=366)
    commutation: Literal["not_requested", "requested"] = "not_requested"

    @model_validator(mode="after")
    def validate_application(self):
        # Old clients may still send the retired standalone type; normalize new
        # filings to the original Form 6 Others field without changing history.
        if self.leave_type == ALLOCATION_LABEL:
            self.leave_type = "Others"
            self.details = ALLOCATION_LABEL
        if effective_leave_type(self.leave_type,self.details) == WELLNESS_LABEL:
            if self.leave_type == "Others":
                self.details = ""  # Remove the legacy type label, not a supplied purpose.
            self.leave_type = WELLNESS_LABEL
            if self.commutation != "not_requested":
                raise ValueError("Wellness Leave is non-commutable.")
            # Pilot convention pending agency confirmation of fractional availment.
            # This applies to new inputs only; existing filings remain auditable.
            if self.session != "full":
                raise ValueError("Wellness Leave is filed in full working days in this pilot.")
        if self.leave_type not in LEAVE_TYPES:
            raise ValueError("Select a leave type.")
        if self.adoption_case_ref is not None and self.leave_type!="Adoption Leave":
            raise ValueError("A linked adoption case applies only to Adoption Leave.")
        if self.adoption_dates is not None:
            if self.leave_type!="Adoption Leave" or (not self.adoption_case_ref and self.detail_option!="Eligible spouse") or self.session!="full":
                raise ValueError("Select individual dates only for a verified intermittent Adoption Leave case.")
            validate_adoption_dates(self.start_date,self.end_date,self.adoption_dates)
        if self.leave_type=="10-Day VAWC Leave":
            if self.session!="full":
                raise ValueError("VAWC Leave is filed in full working days in this pilot. Contact authorized HR for exceptional arrangements.")
            if self.commutation!="not_requested":
                raise ValueError("VAWC Leave is non-commutable.")
            if self.details:
                raise ValueError("Provide supporting information privately to authorized HR. Do not enter case details in the portal.")
            if self.vawc_dates is not None:
                validate_vawc_selection(self.start_date,self.end_date,self.session,self.vawc_dates)
        elif self.vawc_dates is not None:
            raise ValueError("These selected dates apply only to VAWC Leave.")
        if not 2000 <= self.start_date.year <= self.end_date.year <= 2100:
            raise ValueError("Invalid leave dates.")
        if self.end_date < self.start_date or (self.end_date-self.start_date).days > 365:
            raise ValueError("Select a valid inclusive period of up to 366 days.")
        if self.session != "full" and self.start_date != self.end_date and self.leave_type!="Rehabilitation Privilege":
            raise ValueError("Half-day applications must cover one date.")
        if effective_leave_type(self.leave_type,self.details) in ("Maternity Leave",ALLOCATION_LABEL):
            if self.session != "full":
                raise ValueError("Maternity and allocated maternity leave require full days.")
            if self.commutation != "not_requested":
                raise ValueError("Maternity leave is non-commutable.")
        if self.leave_type=="Paternity Leave":
            if self.paternity_delivery is None or self.paternity_date is None:
                raise ValueError("Select the delivery number and expected or actual delivery date.")
            if self.paternity_date<date(1996,7,15):
                raise ValueError("Paternity Leave delivery counting starts on July 15, 1996.")
            if self.paternity_maternity_end is not None and (self.paternity_maternity_end<self.paternity_date or self.end_date>self.paternity_maternity_end):
                raise ValueError("The selected leave period must end within the declared maternity leave period.")
            if self.session!="full" or self.commutation!="not_requested":
                raise ValueError("Paternity Leave requires full working days and is non-commutable in this pilot.")
            if self.paternity_dates is not None:
                groups=group_paternity_dates(self.paternity_dates)
                if self.start_date!=groups[0][0] or self.end_date!=groups[-1][1]:
                    raise ValueError("The selected dates do not match the filing period.")
        elif self.paternity_delivery is not None or self.paternity_date is not None or self.paternity_dates is not None or self.paternity_maternity_end is not None:
            raise ValueError("Delivery details apply only to Paternity Leave.")
        if self.leave_type=="Special Emergency (Calamity) Leave":
            if self.session!="full" or self.commutation!="not_requested":
                raise ValueError("Special Emergency Leave requires full working days in this pilot and is non-commutable.")
            if self.calamity_date is None or not self.details.strip():
                raise ValueError("Provide the actual calamity date and purpose of leave.")
            if self.calamity_date>datetime.now(_MANILA).date() or not self.calamity_date<=self.start_date<=self.end_date<=self.calamity_date+timedelta(days=30):
                raise ValueError("Select leave dates within thirty (30) days of actual calamity occurrence.")
            if self.start_date.year!=self.end_date.year:
                raise ValueError("File Special Emergency Leave separately for each calendar year.")
            if self.calamity_dates is not None:
                groups=group_paternity_dates(self.calamity_dates)
                if (self.start_date,self.end_date)!=(groups[0][0],groups[-1][1]):
                    raise ValueError("Select working dates matching the filing period.")
        elif self.calamity_date is not None or self.calamity_dates is not None:
            raise ValueError("Calamity dates apply only to Special Emergency Leave.")
        if self.leave_type=="Special Privilege Leave":
            if self.commutation!="not_requested":
                raise ValueError("Special Privilege Leave is non-commutable.")
            if self.session!="full":
                raise ValueError("Special Privilege Leave is filed in full working days in this pilot.")
            if self.start_date.year!=self.end_date.year:
                raise ValueError("File Special Privilege Leave separately for each calendar year.")
        if self.leave_type=="Solo Parent Leave":
            if self.commutation!="not_requested":
                raise ValueError("Solo Parent Leave is non-commutable in this pilot.")
            if self.start_date.year!=self.end_date.year:
                raise ValueError("File Solo Parent Leave separately for each calendar year.")
            if self.solo_parent_dates is not None:
                groups=group_paternity_dates(self.solo_parent_dates)
                if self.session!="full" or (self.start_date,self.end_date)!=(groups[0][0],groups[-1][1]):
                    raise ValueError("Select full working dates matching the filing period.")
        elif self.solo_parent_dates is not None:
            raise ValueError("These selected dates apply only to Solo Parent Leave.")
        options = DETAIL_OPTIONS.get(self.leave_type, ())
        if ((options and self.detail_option not in options and not (self.leave_type in ("Maternity Leave","Adoption Leave") and not self.detail_option))
                or (not options and self.detail_option)):
            raise ValueError("Select the applicable leave details.")
        if self.leave_type=="Rehabilitation Privilege":
            validate_rehabilitation_dates(self.start_date,self.end_date,self.session,self.rehabilitation_accident_date,selected=self.rehabilitation_dates)
            if self.commutation!="not_requested":
                raise ValueError("Rehabilitation Privilege does not use commutable leave credits.")
        elif self.rehabilitation_accident_date is not None or self.rehabilitation_dates is not None:
            raise ValueError("Accident date applies only to Rehabilitation Privilege.")
        if self.leave_type=="Adoption Leave":
            if self.session!="full" or self.commutation!="not_requested":
                raise ValueError("Digital Adoption Leave is filed as full days without commutation. Refer other authorized arrangements to HR.")
            if self.details:
                raise ValueError("Submit adoption documents privately to authorized HR. Do not enter case details in the portal.")
        if self.leave_type=="Special Leave Benefits for Women":
            validate_women_period(self.start_date,self.end_date,self.session,self.women_surgery_date)
            if self.commutation!="not_requested":
                raise ValueError("Special Leave Benefits for Women is not an ordinary commutable credit.")
        elif self.women_surgery_date is not None:
            raise ValueError("Surgery date applies only to Special Leave Benefits for Women.")
        if self.leave_type=="Study Leave":
            validate_study_period(self.start_date,self.end_date,self.session,self.detail_option)
            if self.commutation!="not_requested":
                raise ValueError("Study Leave is a paid contract-based absence, not a commutable credit.")
        # Section 6.B: require complete location/illness entries for new filings.
        # Domestic location is an office form-completeness rule, not a new CSC entitlement rule.
        if self.leave_type in ("Vacation Leave", "Special Privilege Leave") and not self.details.strip():
            raise ValueError("Specify the foreign country or destination." if self.detail_option == "Abroad" else "Specify the location within the Philippines.")
        if self.leave_type in ("Sick Leave", "Special Leave Benefits for Women") and not self.details.strip():
            raise ValueError("Specify the illness for Section 6.B.")
        if self.leave_type == "Others":
            if not self.details.strip():
                raise ValueError("Specify the other leave type.")
            if " ".join(self.details.split()).casefold() in ("maternity leave","extended maternity leave","maternity leave extension"):
                raise ValueError("Select Maternity Leave for the basic entitlement or extension.")
            if " ".join(self.details.split()).casefold() in ("monetization", "monetization of leave credits", "terminal leave"):
                raise ValueError("Monetization and terminal leave require separate HR processing; do not file them as ordinary leave.")
        # For types without a corresponding Form 6 text slot, details are
        # optional application notes only. The print renderer leaves them off
        # the official form; authorized application detail views retain them.
        return self

class AdoptionAuthorization(BaseModel):
    """Record the verified paid benefit, not a newly inferred statutory grant."""
    model_config = {"extra": "forbid", "str_strip_whitespace": True}
    case_code: str = Field(min_length=3,max_length=40,pattern=r"^[A-Za-z0-9][A-Za-z0-9-]+$")
    claimant: Literal["primary","spouse"]
    unit: Literal["calendar","working"]
    arrangement: Literal["continuous","intermittent"]
    authorized_days: int = Field(gt=0,le=366,strict=True)
    prior_days: int = Field(default=0,ge=0,le=366,strict=True)
    window_start: date
    window_end: date

    @model_validator(mode="after")
    def validate_authorization(self):
        self.case_code=self.case_code.upper()
        if self.window_start>self.window_end or self.prior_days>self.authorized_days:
            raise ValueError("Verify the authorized period and prior days.")
        if self.claimant=="primary" and self.arrangement!="continuous":
            raise ValueError("Primary adoption leave uses the continuous workflow in this pilot.")
        return self


class LeaveReview(BaseModel):
    model_config = {"extra": "forbid", "str_strip_whitespace": True}
    action: Literal["recommend", "recommend_disapproval", "return", "record_approved", "record_disapproved", "confirm_utilization", "approve_cancellation", "decline_cancellation", "defer_leave", "void_completed_leave", "decline_void", "verify_maternity"]
    note: str = Field(default="", max_length=500)
    decision_reference: str = Field(default="", max_length=140)
    recommendation_verified: bool = Field(default=False, strict=True)
    signed_decision_verified: bool = Field(default=False, strict=True)
    supporting_documents_verified: bool = Field(default=False, strict=True)
    utilization_verified: bool = Field(default=False, strict=True)
    void_request_id: int | None = Field(default=None, gt=0, strict=True)
    actual_dates: list[date] | None = Field(default=None, max_length=366)
    authorized_unpaid_days: float = Field(default=0, ge=0, le=366)
    maternity: MaternityDecision | None = None
    paternity: PaternityDecision | None = None
    adoption: AdoptionAuthorization | None = None
    maternity_credit_days: float | None = Field(default=None,ge=0,le=30)
    vawc_extension_pay: Literal["sick","vacation","unpaid","mixed"] | None = None
    vawc_extension_treatments: dict[str, Literal["sick","vacation","unpaid"]] | None = Field(default=None,max_length=366)
    vawc_reallocated_basic_dates: list[date] | None = Field(default=None,max_length=366)

    @model_validator(mode="after")
    def validate_review(self):
        if (self.vawc_extension_pay is not None or self.vawc_extension_treatments is not None) and self.action!="record_approved":
            raise ValueError("VAWC extension treatment applies only to approval.")
        if (self.vawc_extension_pay=="mixed")!=(self.vawc_extension_treatments is not None):
            raise ValueError("Mixed treatment requires an explicit authorized allocation by date.")
        if self.vawc_reallocated_basic_dates is not None and self.action not in ("record_approved","confirm_utilization"):
            raise ValueError("VAWC basic reallocation applies only to verified utilization.")
        if self.adoption is not None and self.action!="record_approved":
            raise ValueError("Adoption authorization applies only to recording approval.")
        if self.paternity is not None and self.action!="record_approved":
            raise ValueError("Paternity verification applies only to recording approval.")
        if self.maternity is not None and self.action not in ("record_approved","verify_maternity"):
            raise ValueError("Maternity case verification applies only to approval or historical review.")
        if self.maternity_credit_days is not None and self.action!="confirm_utilization":
            raise ValueError("Maternity extension credit days apply only to utilization review.")
        if self.action=="verify_maternity" and not (self.signed_decision_verified and self.supporting_documents_verified):
            raise ValueError("Verify the signed maternity decision and supporting documents.")
        if (self.actual_dates is not None or self.authorized_unpaid_days) and self.action not in ("record_approved","confirm_utilization"):
            raise ValueError("Actual dates and unpaid days apply only to verified utilization.")
        if self.action == "return" and not self.note:
            raise ValueError("Provide a reason for returning the application.")
        if self.action in ("recommend", "recommend_disapproval") and not self.recommendation_verified:
            raise ValueError("Confirm the signed application and applicable leave-credit certification.")
        if self.action == "recommend_disapproval" and not self.note:
            raise ValueError("Provide the reason for disapproval.")
        if self.action.startswith("record_") and not self.signed_decision_verified:
            raise ValueError("Confirm the signed final decision.")
        if self.void_request_id is not None and self.action not in ("void_completed_leave","decline_void"):
            raise ValueError("Void request ID applies only to a void decision.")
        if self.action=="decline_void" and self.void_request_id is None:
            raise ValueError("Select the pending void request.")
        if self.action=="void_completed_leave" and (len(self.note.strip())<3 or not self.signed_decision_verified):
            raise ValueError("Provide a correction reason and verify the authorized decision to void the completed leave.")
        if self.action in ("confirm_utilization","approve_cancellation","decline_cancellation","defer_leave","void_completed_leave") and not self.utilization_verified:
            raise ValueError("Confirm the actual leave outcome and authorized HR review.")
        return self

PUBLIC_COLUMNS = ("reference", "employee_name", "position", "department", "leave_type",
                  "start_date", "end_date", "session", "estimated_weekdays", "status",
                  "filed_at", "updated_at")
DETAIL_COLUMNS = PUBLIC_COLUMNS + ("detail_option", "details", "commutation", "review_note", "decision_reference")
def view(row, detail=False):
    return {k: row[k] for k in (DETAIL_COLUMNS if detail else PUBLIC_COLUMNS)}

def calculation_for_row(con,row):
    saved=con.execute("SELECT calculation_json FROM leave_computations WHERE reference=?",(row["reference"],)).fetchone()
    if saved:
        return json.loads(saved[0])
    if row["status"]!="pending":
        # Preserve previously reviewed records; do not change their printed count.
        return {"version":"legacy","working_days":row["estimated_weekdays"],
                "warnings":["Historical filing: original weekday count retained; HR must verify the applicable leave rules."]}
    try:
        effective = effective_leave_type(row["leave_type"],row["details"])
        return compute_from_calendar(con,effective,date.fromisoformat(row["start_date"]),date.fromisoformat(row["end_date"]),row["session"],row["employee_code"])
    except ValueError:
        return {"version":"legacy-pending","working_days":None,
                "warnings":["Existing filing needs HR correction before the requested working days can be calculated."]}

def save_calculation(con,reference,calculation):
    con.execute("INSERT OR IGNORE INTO leave_computations(reference,calculation_json) VALUES(?,?)",
                (reference,json.dumps(calculation,sort_keys=True)))

def vacation_eligibility_note(con, calculation, leave_type, employee_code):
    if leave_type == WELLNESS_LABEL:
        calculation["instruction"] = "HR must verify the authorized annual Wellness Leave allowance and remaining days."
    if leave_type == "Vacation Leave" and employee_code is not None:
        profile = con.execute("SELECT employment_type FROM employee_profiles WHERE employee_code=?", (employee_code,)).fetchone()
        if profile and profile[0] in ("COS", "GIP", "OJT"):
            calculation["instruction"] = "HR must verify vacation leave eligibility under your applicable contract or program."
    return calculation


def validate_vawc_selection(start,end,session,dates):
    if session!="full" or not dates or len(dates)>366 or len(dates)!=len(set(dates)):
        raise ValueError("Select unique full working dates for intermittent VAWC Leave.")
    if (min(dates),max(dates))!=(start,end) or (end-start).days>365:
        raise ValueError("Selected working dates must match the filing period.")


def vawc_record_context(con,code,year,exclude=None,*,approved_only=False):
    """Track qualifying dates within one calendar year. No carryover or earned-credit grant."""
    rows=con.execute("""SELECT a.reference,a.status,a.session,c.calculation_json,
        EXISTS(SELECT 1 FROM leave_application_events e WHERE e.reference=a.reference AND e.action='utilization_confirmed') AS used
        FROM leave_applications a LEFT JOIN leave_computations c ON c.reference=a.reference
        WHERE a.employee_code=? AND a.leave_type='10-Day VAWC Leave'
        AND a.status IN ('pending','recommended','approval_recorded')
        AND a.start_date<=? AND a.end_date>=? AND (? IS NULL OR a.reference<>?)""",
        (code,f"{year}-12-31",f"{year}-01-01",exclude,exclude)).fetchall()
    used=reserved=pending=0
    uncertain=False
    seen_basic=set()
    for row in rows:
        if approved_only and row["status"]!="approval_recorded":
            continue
        try:
            calc=json.loads(row["calculation_json"] or "{}")
            dates=calc.get("verified_utilization_dates") if row["used"] else calc.get("chargeable_dates")
            if not isinstance(dates,list) or not dates or len(dates)!=len(set(dates)) or calc.get("mode")!="working" or calc.get("working_days_provisional",True):
                uncertain=True
                continue
            if row["status"]=="approval_recorded" and not calc.get("vawc_entitlement_verified"):
                uncertain=True
                continue
            if row["status"]=="approval_recorded":
                basic=calc.get("verified_vawc_basic_dates" if row["used"] else "vawc_basic_dates",dates)
                if not isinstance(basic,list) or len(basic)!=len(set(basic)) or not set(basic)<=set(dates):
                    uncertain=True
                    continue
                dates=basic
            if row["session"]!="full" or any(date.fromisoformat(d).isoformat()!=d for d in dates):
                uncertain=True
                continue
            yearly={d for d in dates if date.fromisoformat(d).year==year}
            if row["status"]=="approval_recorded":
                if seen_basic.intersection(yearly):
                    uncertain=True
                seen_basic.update(yearly)
            count=len(yearly)
            if row["used"]:
                used+=count
            elif row["status"]=="approval_recorded":
                reserved+=count
            else:
                pending+=count
        except (ValueError,TypeError,KeyError):
            uncertain=True
    if used+reserved>10:
        uncertain=True
    reserved+=min(pending,max(0,10-used-reserved))
    return {"year":year,"entitlement_limit":10,"scope":"conditional_calendar_year","used":used,"reserved":reserved,
            "balance":None if uncertain else max(0,10-used),
            "remaining":None if uncertain else max(0,10-used-reserved),
            "verified":False,"record_based":True,"needs_reconciliation":uncertain}


def vawc_estimate_context(con,code,dates,years,exclude=None,*,approved_only=False):
    # Do not include a year that contains no chargeable working dates.
    selected_years={date.fromisoformat(d).year for d in dates} if dates else set(years)
    contexts=[vawc_record_context(con,code,year,exclude,approved_only=approved_only) for year in sorted(selected_years)]
    uncertain=not contexts or any(ctx["needs_reconciliation"] for ctx in contexts)
    total=lambda key:sum(ctx[key] for ctx in contexts)
    basic=None if uncertain else sum(min(ctx["remaining"],sum(d.startswith(str(ctx["year"])+"-") for d in dates)) for ctx in contexts)
    return {"scope":"conditional_calendar_year","years":contexts,"year":contexts[0]["year"] if len(contexts)==1 else None,
            "entitlement_limit":10,"used":total("used"),"reserved":total("reserved"),
            "balance":None if uncertain else total("balance"),"remaining":None if uncertain else total("remaining"),
            "estimated_basic_days":basic,"estimated_extension_days":None if basic is None else len(dates)-basic,
            "verified":False,"record_based":True,"needs_reconciliation":uncertain}


def attach_vawc_estimate(con,code,start,end,calc):
    if code is None:
        return calc
    ctx=vawc_estimate_context(con,code,calc.get("chargeable_dates",[]),range(start.year,end.year+1))
    calc["vawc_context"]=ctx
    if ctx["estimated_extension_days"] is not None and ctx["estimated_extension_days"]>0:
        calc["warnings"].append("The requested dates may exceed the remaining basic paid entitlement. Any extension requires private verification of the protection order and authorized pay treatment.")
    return calc


def vawc_exact_calculation(con,code,start,end,session,dates):
    validate_vawc_selection(start,end,session,dates)
    calc=compute_from_calendar(con,"10-Day VAWC Leave",start,end,session,code)
    exact=sorted(d.isoformat() for d in dates)
    if not set(exact)<=set(calc["chargeable_dates"]):
        raise ValueError("Select scheduled working dates. Contact authorized HR for exceptional arrangements.")
    provisional=calc.get("working_days_provisional",True)
    calc.update(chargeable_dates=exact,vawc_selected_dates=exact,working_days_estimate=len(exact),
                working_days=None if provisional else len(exact),summary_days=len(exact))
    return validate_new_request("10-Day VAWC Leave",start,end,session,calc)


def paternity_working_month(employee_code, month, leave_type="Paternity Leave",session="full"):
    """Read-only planning calendar for the employee's own working-date leave selections."""
    if month.day!=1 or not 2000<=month.year<=2100:
        raise HTTPException(422,"Select a valid calendar month.")
    following=(month.replace(day=28)+timedelta(days=4)).replace(day=1)
    with closing(connect()) as con:
        if leave_type not in ("Mandatory/Forced Leave","Paternity Leave","Solo Parent Leave","Special Privilege Leave","Wellness Leave","Special Emergency (Calamity) Leave","10-Day VAWC Leave","Rehabilitation Privilege","Adoption Leave"):
            raise HTTPException(422,"Select an applicable working-date leave type.")
        check_filing_eligibility(con,employee_code,leave_type)
        if session not in ("full","am","pm") or (session!="full" and leave_type!="Rehabilitation Privilege"):
            raise HTTPException(422,"Select an applicable working-date session.")
        calc=compute_from_calendar(con,leave_type,month,following-timedelta(days=1),session,employee_code)
        return {"working_dates":calc["chargeable_dates"],"provisional":calc["working_days_provisional"]}


def paternity_nonworking_message(dates):
    formatted=[]
    for value in sorted(dates):
        day=date.fromisoformat(value)
        formatted.append(f"{day.strftime('%b')} {day.day}, {day.year}")
    return "Exclude non-working dates from your leave selection: "+", ".join(formatted)+". These do not count toward the seven working days."


def paternity_exact_calculation(con,code,start,end,dates,leave_type="Paternity Leave"):
    """One Form 6 with explicit working dates, independent of the outer span."""
    groups=group_paternity_dates(dates)
    if (start,end)!=(groups[0][0],groups[-1][1]):
        raise ValueError("The selected dates do not match the filing period.")
    parts=[compute_from_calendar(con,leave_type,a,b,"full",code) for a,b in groups]
    exact=[d for part in parts for d in part["chargeable_dates"]]
    expected=sorted(d.isoformat() for d in dates)
    if exact!=expected:
        raise ValueError("Select only verified working dates." if leave_type=="Special Emergency (Calamity) Leave" else paternity_nonworking_message(set(expected)-set(exact)))
    calculation=dict(parts[0])
    calculation.update(chargeable_dates=exact,summary_days=len(exact),calendar_days=len(exact),
        working_days=len(exact) if all(p["working_days"] is not None for p in parts) else None,
        working_days_estimate=len(exact),working_days_provisional=any(p["working_days_provisional"] for p in parts),
        warnings=list(dict.fromkeys(w for p in parts for w in p["warnings"])),
        **({"calamity_selected_dates":exact} if leave_type=="Special Emergency (Calamity) Leave" else {"solo_parent_selected_dates":exact} if leave_type=="Solo Parent Leave" else {"paternity_selected_dates":exact,"paternity_ranges":[[a.isoformat(),b.isoformat()] for a,b in groups]}))
    return validate_new_request(leave_type,start,end,"full",calculation)


def fresh_paternity_calculation(con,row,saved):
    start,end=date.fromisoformat(row["start_date"]),date.fromisoformat(row["end_date"])
    try:
        if saved.get("paternity_selected_dates") is not None:
            return paternity_exact_calculation(con,row["employee_code"],start,end,[date.fromisoformat(d) for d in saved["paternity_selected_dates"]])
        return compute_from_calendar(con,"Paternity Leave",start,end,row["session"],row["employee_code"])
    except ValueError as exc:
        raise HTTPException(422,str(exc)) from exc


def fresh_solo_parent_calculation(con,row,saved):
    start,end=date.fromisoformat(row["start_date"]),date.fromisoformat(row["end_date"])
    try:
        selected=saved.get("solo_parent_selected_dates")
        if selected is not None:
            return paternity_exact_calculation(con,row["employee_code"],start,end,[date.fromisoformat(d) for d in selected],"Solo Parent Leave")
        return compute_from_calendar(con,"Solo Parent Leave",start,end,row["session"],row["employee_code"])
    except ValueError as exc:
        raise HTTPException(422,str(exc)) from exc


def validate_rehabilitation_dates(start,end,session,accident,*,today=None,selected=None):
    """Date sanity and a conservative outer bound, not a statutory day conversion."""
    today=today or datetime.now(_MANILA).date()
    if accident is None or not date(2000,1,1)<=accident<=today or not accident<=start<=end:
        raise ValueError("Select an actual accident date no later than today and rehabilitation dates on or after the accident.")
    if session not in ("full","am","pm"):
        raise ValueError("Select a medically recommended full-day or half-time schedule.")
    # Six consecutive Gregorian months cannot contain more than 184 days.
    # This is only an outer safety bound. Exact cumulative entitlement and
    # medically authorized duration are verified on the signed decision.
    if selected is not None:
        if (not selected or len(selected)!=len(set(selected)) or
            len(selected)>184 or (min(selected),max(selected))!=(start,end)):
            raise ValueError("Select unique scheduled working dates matching the rehabilitation period.")
    if selected is None and (end-start).days+1>184:
        raise ValueError("A continuous rehabilitation period cannot exceed six months. Verify the authorized cumulative duration with HR.")


def rehabilitation_calculation(con,code,start,end,session,accident,*,filed_on=None,selected=None):
    validate_rehabilitation_dates(start,end,session,accident,selected=selected)
    calc=compute_from_calendar(con,"Rehabilitation Privilege",start,end,session,code)
    if not calc.get("chargeable_dates"):
        raise ValueError("Select a period containing scheduled work absence. Contact HR for exceptional schedules.")
    if selected is not None:
        exact=sorted(d.isoformat() for d in selected)
        if not set(exact)<=set(calc["chargeable_dates"]):
            raise ValueError("Select scheduled working dates for intermittent rehabilitation.")
        amount=len(exact)*(1 if session=="full" else .5)
        calc.update(chargeable_dates=exact,rehabilitation_selected_dates=exact,
            working_days_estimate=amount,working_days=None if calc.get("working_days") is None else amount,
            summary_days=amount,summary_label="Selected working days")
    if session!="full":
        calc["summary_days"]=calc.get("working_days_estimate")
        calc["summary_label"]="Estimated working days" if calc.get("working_days_provisional") else "Selected working days"
    filed_on=filed_on or datetime.now(_MANILA).date()
    calc.update(rehabilitation_accident_date=accident.isoformat(),
                rehabilitation_late_filing=(filed_on-accident).days>7,
                rehabilitation_verified=False,rehabilitation_no_credit_accrual=True)
    calc["instruction"]="Paid privilege. No accumulated VL or SL deduction. HR verifies the medically recommended schedule and cumulative six-month limit."
    if calc["rehabilitation_late_filing"]:
        calc["warnings"].append("Application is beyond one week from the accident. HR must verify the justified delay.")
    return calc


WOMEN_LEAVE="Special Leave Benefits for Women"


def validate_women_period(start,end,session,surgery):
    if session!="full" or surgery is None or not date(2000,1,1)<=surgery<=start<=end or (end-start).days+1>60:
        raise ValueError("Select a full-day recovery period on or after the expected or actual surgery date, up to sixty (60) calendar days.")


def women_annual_context(con,code,year,exclude=None):
    """Recorded calendar-day reservations and grants, not a certified entitlement.

    Allocate cross-year periods by covered calendar dates for this pilot.
    Early return does not automatically release paid entitlement.
    """
    first,last=date(year,1,1),date(year,12,31)
    reserved=approved=0
    needs_review=False
    if code is not None:
        for row in con.execute("""SELECT a.reference,a.status,a.start_date,a.end_date,c.calculation_json
            FROM leave_applications a LEFT JOIN leave_computations c ON c.reference=a.reference
            WHERE a.employee_code=? AND a.leave_type=? AND a.status IN ('pending','recommended','approval_recorded')
            AND a.start_date<=? AND a.end_date>=?""",(code,WOMEN_LEAVE,last.isoformat(),first.isoformat())):
            if row["reference"]==exclude:
                continue
            try:
                a,b=date.fromisoformat(row["start_date"]),date.fromisoformat(row["end_date"])
                calc=json.loads(row["calculation_json"] or "{}")
                days=max(0,(min(b,last)-max(a,first)).days+1)
            except (TypeError,ValueError,AttributeError):
                needs_review=True
                continue
            if row["status"]=="approval_recorded":
                approved+=days
                needs_review=needs_review or not isinstance(calc,dict) or not bool(calc.get("women_verified"))
            else:
                reserved+=days
    return {"year":year,"maximum":60,"approved":approved,"reserved":reserved,
            "remaining":max(0,60-approved-reserved),"needs_review":needs_review}


def women_calculation(con,code,start,end,session,surgery,*,exclude=None,filed_on=None,approval=False):
    validate_women_period(start,end,session,surgery)
    calc=compute_from_calendar(con,WOMEN_LEAVE,start,end,session,code)
    calc=validate_new_request(WOMEN_LEAVE,start,end,session,calc)
    contexts=[]
    for year in range(start.year,end.year+1):
        ctx=women_annual_context(con,code,year,exclude)
        days=(min(end,date(year,12,31))-max(start,date(year,1,1))).days+1
        available=60-ctx["approved"]-(0 if approval else ctx["reserved"])
        if days>available:
            raise ValueError(f"Only {max(0,available)} calendar days are estimated available for {year}. Verify earlier grants with HR.")
        ctx.update(requested=days,estimated_remaining=max(0,available-days))
        contexts.append(ctx)
    filed_on=filed_on or datetime.now(_MANILA).date()
    calc.update(women_surgery_date=surgery.isoformat(),women_verified=False,
                women_annual_context=contexts,women_short_notice=(surgery-filed_on).days<5)
    calc["instruction"]="Paid calendar recovery benefit. No ordinary VL or SL debit. HR verifies medical recommendation, aggregate service and annual entitlement."
    return calc


def quote_leave(leave_type,start_date,end_date,session,detail_option="",allocated_days=0,employee_code=None,details="",paternity_delivery=None,paternity_date=None,paternity_dates=None,paternity_maternity_end=None,solo_parent_dates=None,calamity_date=None,calamity_dates=None,preview=False,vawc_dates=None,rehabilitation_accident_date=None,rehabilitation_dates=None,women_surgery_date=None,adoption_case_ref=None,adoption_dates=None):
    with closing(connect()) as con:
        try:
            effective = effective_leave_type(leave_type,details)
            if adoption_dates is not None:
                if effective!="Adoption Leave" or (not adoption_case_ref and detail_option!="Eligible spouse") or not employee_code or session!="full":
                    raise ValueError("Select individual dates only for a verified intermittent Adoption Leave case.")
                validate_adoption_dates(start_date,end_date,adoption_dates)
            if vawc_dates is not None and (effective!="10-Day VAWC Leave" or employee_code is None):
                raise ValueError("Multiple VAWC dates apply only to VAWC Leave.")
            if employee_code is not None:
                check_filing_eligibility(con,employee_code,effective)
                selected_dates=paternity_dates if paternity_dates is not None else solo_parent_dates if solo_parent_dates is not None else calamity_dates if calamity_dates is not None else vawc_dates if vawc_dates is not None else rehabilitation_dates if rehabilitation_dates is not None else adoption_dates
                check_leave_overlap(con,employee_code,leave_type,start_date.isoformat(),end_date.isoformat(),session,selected_dates)
            if effective=="Paternity Leave" and paternity_delivery is not None:
                if paternity_date is None or paternity_date<date(1996,7,15):
                    raise ValueError("Select the applicable expected or actual delivery date.")
                if paternity_maternity_end is not None and (paternity_maternity_end<paternity_date or end_date>paternity_maternity_end):
                    raise ValueError("Selected dates extend beyond the declared maternity leave period.")
            if paternity_dates is not None:
                if effective!="Paternity Leave" or employee_code is None or session!="full":
                    raise ValueError("Multiple dates apply only to full-day Paternity Leave.")
                calculation=paternity_exact_calculation(con,employee_code,start_date,end_date,paternity_dates)
                calculation["paternity_context"]=validate_paternity_request(con,employee_code,paternity_delivery,paternity_date,calculation,maternity_end=paternity_maternity_end)
                return calculation
            if calamity_dates is not None:
                if effective!="Special Emergency (Calamity) Leave" or employee_code is None or session!="full" or not 1<=len(calamity_dates)<=5:
                    raise ValueError("Select one (1) to five (5) full working dates for Special Emergency Leave.")
                calculation=paternity_exact_calculation(con,employee_code,start_date,end_date,calamity_dates,effective)
            elif vawc_dates is not None:
                calculation=vawc_exact_calculation(con,employee_code,start_date,end_date,session,vawc_dates)
            elif solo_parent_dates is not None:
                if effective!="Solo Parent Leave" or employee_code is None or session!="full":
                    raise ValueError("Select full working dates for Solo Parent Leave.")
                calculation=paternity_exact_calculation(con,employee_code,start_date,end_date,solo_parent_dates,"Solo Parent Leave")
            else:
                calculation=compute_from_calendar(con,effective,start_date,end_date,session,employee_code)
                calculation=validate_new_request(effective,start_date,end_date,session,calculation,detail_option,allocated_days)
            if adoption_case_ref is not None:
                if effective!="Adoption Leave" or not employee_code:
                    raise ValueError("Select a case from your own Adoption Leave records.")
                if adoption_dates is not None:
                    calculation=adoption_exact_calculation(con,employee_code,start_date,end_date,adoption_dates)
                calculation=linked_adoption_calculation(con,employee_code,adoption_case_ref,start_date,end_date,calculation)
                validate_linked_adoption_claimant(detail_option,calculation)
            elif effective=="Adoption Leave":
                if adoption_dates is not None:
                    calculation=adoption_exact_calculation(con,employee_code,start_date,end_date,adoption_dates)
                calculation=adoption_planning_calculation(detail_option,start_date,end_date,calculation)
            if effective==WOMEN_LEAVE:
                calculation=women_calculation(con,employee_code,start_date,end_date,session,women_surgery_date)
            elif women_surgery_date is not None:
                raise ValueError("Surgery date applies only to Special Leave Benefits for Women.")
            if effective=="Rehabilitation Privilege":
                calculation=rehabilitation_calculation(con,employee_code,start_date,end_date,session,rehabilitation_accident_date,selected=rehabilitation_dates)
            elif rehabilitation_accident_date is not None or rehabilitation_dates is not None:
                raise ValueError("Accident date applies only to Rehabilitation Privilege.")
            if effective=="Solo Parent Leave" and employee_code is not None:
                calculation["solo_parent_context"]=validate_solo_parent(con,employee_code,start_date,end_date,session,calculation,latest(con,employee_code,"solo_parent",start_date.year))
            if effective=="Paternity Leave" and paternity_delivery is not None and employee_code is not None:
                calculation["paternity_context"]=validate_paternity_request(con,employee_code,paternity_delivery,paternity_date,calculation,maternity_end=paternity_maternity_end)
            if effective=="Special Privilege Leave" and employee_code is not None:
                calculation["spl_context"]=validate_spl(con,employee_code,start_date,end_date,calculation)
            if effective=="Special Emergency (Calamity) Leave" and employee_code is not None:
                calculation["calamity_date"]=calamity_date.isoformat() if calamity_date else None
                calculation["emergency_context"]=validate_emergency(con,employee_code,start_date,end_date,calculation,preview=preview)
                if calculation["emergency_context"].get("error"):
                    calculation["error"]=calculation["emergency_context"]["error"]
            if effective==WELLNESS_LABEL and employee_code is not None:
                calculation["wellness_context"]=validate_wellness(con,employee_code,start_date,end_date,calculation)
            if effective=="Sick Leave":
                sick_chain_warning(con,employee_code,start_date,end_date,session,calculation)
            if effective=="10-Day VAWC Leave":
                attach_vawc_estimate(con,employee_code,start_date,end_date,calculation)
            credit_quote(con,employee_code,effective,start_date,end_date,vacation_eligibility_note(con,calculation,effective,employee_code))
            apply_forced_quote(con,employee_code,effective,start_date,end_date,session,calculation)
            # Display evidence only on the live quote. Do not treat it as a
            # certified compliance balance or persist it in filing calculations.
            mandatory=calculation.get("mandatory_preview")
            if mandatory is not None and mandatory["used"] is None:
                mandatory["reported"]=mandatory_report(con,employee_code,mandatory["year"])
            return calculation
        except ValueError as exc:
            raise HTTPException(422,str(exc)) from exc

def estimated_weekdays(start, end, session):
    count = sum((start + timedelta(days=i)).weekday() < 5 for i in range((end-start).days+1))
    return count * (0.5 if session != "full" else 1)

class LeaveCancelInput(BaseModel):
    model_config={"extra":"forbid"}
    expected_status: Literal["pending","recommended","approval_recorded"] | None = None

class LeaveArchiveInput(BaseModel):
    model_config = {"extra": "forbid"}
    archived: bool = Field(strict=True)

CANCELLATION_GRACE = timedelta(days=7)
_MANILA = timezone(timedelta(hours=8))

def _event_time(value):
    parsed = datetime.fromisoformat(value)
    return parsed.replace(tzinfo=timezone.utc) if parsed.tzinfo is None else parsed.astimezone(timezone.utc)

_AUTO_CANCEL_MARKER = "Seven-day automatic cancellation policy accepted."
_cancel_stop = threading.Event()
_cancel_worker = None


def auto_cancellation_enabled():
    return os.getenv("LEAVE_AUTO_CANCEL_AFTER_7_DAYS","true").strip().lower() in ("true","1","yes")


def auto_cancellation_safe(row, now, deadline):
    # Do not cancel an already-started leave or a maternity authorization.
    # A deadline on the first leave day is not a pre-start deadline.
    return (auto_cancellation_enabled() and not is_maternity(row) and row["leave_type"]!="Adoption Leave"
            and row["status"] in ("recommended","approval_recorded")
            and row["start_date"]>max(now.astimezone(_MANILA).date(),deadline.astimezone(_MANILA).date()).isoformat())


def _leave_cancellation_has_evidence(con, row):
    """Only utilization/credit/void evidence for this exact leave application.

    Attendance scans, AJA, Travel Orders and other leave applications do not
    prove that this leave was utilized. Keep the consent and pre-start policy.
    """
    ref = row["reference"]
    return bool(con.execute("""SELECT 1 FROM leave_application_events WHERE reference=?
        AND action IN ('utilization_confirmed','utilization_voided') LIMIT 1""",(ref,)).fetchone()
        or con.execute("""SELECT 1 FROM leave_credit_entries WHERE employee_code=? AND reference=? LIMIT 1""",
            (row["employee_code"],ref)).fetchone()
        or con.execute("""SELECT 1 FROM filing_void_requests WHERE kind='leave' AND reference=?
            AND decision IN ('pending','approved') LIMIT 1""",(ref,)).fetchone())


def sweep_leave_cancellations(now=None):
    if not auto_cancellation_enabled():
        return 0
    now=now or datetime.now(timezone.utc)
    if now.tzinfo is None:
        now=now.replace(tzinfo=timezone.utc)
    count=0
    with closing(connect()) as con, con:
        con.execute("BEGIN IMMEDIATE")
        rows=con.execute("""SELECT a.*, e.id AS request_id,e.created_at AS request_at,e.note AS request_note
            FROM leave_applications a JOIN leave_application_events e ON e.reference=a.reference
            WHERE a.status IN ('recommended','approval_recorded')
            AND e.action='cancellation_requested' AND e.note=?
            AND e.id=(SELECT MAX(x.id) FROM leave_application_events x WHERE x.reference=a.reference
              AND x.action IN ('cancellation_requested','cancellation_withdrawn','cancellation_declined','cancelled',
                               'utilization_confirmed','deferred','utilization_voided'))
            """,(_AUTO_CANCEL_MARKER,)).fetchall()
        for row in rows:
            deadline=_event_time(row["request_at"])+CANCELLATION_GRACE
            if now<deadline or not auto_cancellation_safe(row,now,deadline):
                continue
            if _leave_cancellation_has_evidence(con,row):
                continue
            con.execute("INSERT INTO leave_auto_cancellations(reference,request_event_id,cancelled_at,note) VALUES(?,?,?,?)",
                        (row["reference"],row["request_id"],now.isoformat(),"Employee request unresolved after seven days before leave began."))
            con.execute("UPDATE leave_applications SET status='cancelled',updated_at=CURRENT_TIMESTAMP WHERE reference=?",(row["reference"],))
            con.execute("DELETE FROM filing_hr_seen WHERE kind='leave' AND reference=?",(row["reference"],))
            count+=1
    return count


def start_leave_cancellation_sync():
    global _cancel_worker
    if not auto_cancellation_enabled() or (_cancel_worker and _cancel_worker.is_alive()):
        return
    _cancel_stop.clear()
    def run():
        while not _cancel_stop.is_set():
            try:
                sweep_leave_cancellations()
            except Exception:
                logging.getLogger(__name__).exception("Leave cancellation reconciliation failed")
            _cancel_stop.wait(30)
    _cancel_worker=threading.Thread(target=run,name="leave-cancellation-sync",daemon=True)
    _cancel_worker.start()


def stop_leave_cancellation_sync():
    global _cancel_worker
    _cancel_stop.set()
    if _cancel_worker:
        _cancel_worker.join(timeout=5)
    _cancel_worker=None


def filed_date_manila(row):
    filed = datetime.fromisoformat(row["filed_at"].replace("Z", "+00:00"))
    if filed.tzinfo is None:
        filed = filed.replace(tzinfo=timezone.utc)
    return filed.astimezone(_MANILA).date()


def retrospective_sick_leave(row):
    return row["leave_type"] == "Sick Leave" and date.fromisoformat(row["end_date"]) < filed_date_manila(row)


def lifecycle(con,row):
    events=con.execute("""SELECT id,action,created_at,note FROM leave_application_events WHERE reference=?
        AND action IN ('cancellation_requested','cancellation_withdrawn','cancellation_declined','cancelled','utilization_confirmed','deferred','utilization_voided')
        ORDER BY id""",(row["reference"],)).fetchall()
    actions=[e["action"] for e in events]
    voided="utilization_voided" in actions
    utilized="utilization_confirmed" in actions and not voided
    requested=bool(row["status"] in ("recommended","approval_recorded") and actions and actions[-1]=="cancellation_requested")
    now=datetime.now(timezone.utc)
    day=now.astimezone(_MANILA).date().isoformat()
    deadline=_event_time(events[-1]["created_at"])+CANCELLATION_GRACE if requested else None
    auto=con.execute("SELECT cancelled_at FROM leave_auto_cancellations WHERE reference=?",(row["reference"],)).fetchone() if row["status"]=="cancelled" else None
    prior_approval=bool(row["status"]=="cancelled" and con.execute(
        "SELECT 1 FROM leave_application_events WHERE reference=? AND action='record_approved'",(row["reference"],)).fetchone())
    deferred=next((e for e in reversed(events) if e["action"]=="deferred"),None) if row["status"]=="deferred" else None
    retrospective=retrospective_sick_leave(row)
    adoption_unverified=row["leave_type"]=="Adoption Leave" and row["status"]=="approval_recorded" and not calculation_for_row(con,row).get("adoption_verified")
    void_meta=void_state(con,"leave",row["reference"],row["status"]=="approval_recorded" and utilized and not requested and not adoption_unverified)
    women_unverified=row["leave_type"]==WOMEN_LEAVE and row["status"]=="approval_recorded" and not calculation_for_row(con,row).get("women_verified")
    rehab_unverified=row["leave_type"]=="Rehabilitation Privilege" and row["status"]=="approval_recorded" and not calculation_for_row(con,row).get("rehabilitation_verified")
    vawc_unverified=row["leave_type"]=="10-Day VAWC Leave" and row["status"]=="approval_recorded" and not calculation_for_row(con,row).get("vawc_entitlement_verified")
    auto_eligible = bool(requested and events[-1]["note"]==_AUTO_CANCEL_MARKER and auto_cancellation_safe(row,now,deadline))
    auto_available = auto_cancellation_safe(row,now,now+CANCELLATION_GRACE)
    if (auto_eligible or auto_available) and _leave_cancellation_has_evidence(con,row):
        auto_eligible = auto_available = False
    return {**void_meta,"utilization_confirmed":utilized,"cancellation_requested":requested,
            "vawc_accounting_pending":vawc_unverified and not voided,
            "rehabilitation_accounting_pending":rehab_unverified and not voided,
            "women_accounting_pending":women_unverified and not voided,
            "adoption_accounting_pending":adoption_unverified and not voided,
            "utilization_voided":voided,
            "can_void_completed":row["status"]=="approval_recorded" and utilized and not requested and not adoption_unverified,
            "retrospective_sick_leave":retrospective,
            "can_approve_and_complete":row["leave_type"] in ("Sick Leave","Solo Parent Leave","Paternity Leave","Special Privilege Leave","Wellness Leave","Special Emergency (Calamity) Leave","Study Leave","10-Day VAWC Leave","Rehabilitation Privilege",WOMEN_LEAVE,"Adoption Leave") and row["status"] in ("pending","recommended")
                and not utilized and not requested and row["end_date"]<day,
            "deferred_at":_event_time(deferred["created_at"]).isoformat() if deferred else None,
            "can_defer":not is_maternity(row) and row["leave_type"] not in (WOMEN_LEAVE,"Adoption Leave") and row["status"]=="approval_recorded" and not utilized and not requested and not voided and row["end_date"]<day,
            "cancellation_deadline":deadline.isoformat() if deadline else None,
            "can_withdraw_cancellation":requested and not utilized and not voided,
            "cancellation_request_id":events[-1]["id"] if requested else None,
            "cancellation_overdue":False,
            "cancellation_auto_eligible":auto_eligible,
            "cancellation_auto_available":auto_available,
            "auto_cancelled_at":auto["cancelled_at"] if auto else None,
            "cancelled_after_approval":prior_approval,
            "can_cancel":not utilized and not requested and not voided and row["status"] in ("pending","recommended","approval_recorded"),
            "can_confirm_utilization":row["status"]=="approval_recorded" and not rehab_unverified and not women_unverified and not adoption_unverified and not utilized and not requested and not voided and row["end_date"]<day}

def archive_eligible(row):
    return row["status"] in ("cancelled","returned","disapproval_recorded","deferred") or (
        row["status"] == "approval_recorded" and
        row["end_date"] < datetime.now(timezone(timedelta(hours=8))).date().isoformat())

def set_leave_archive(reference, archived, actor, code=None):
    kind="employee" if code is not None else "hr"
    with closing(connect()) as con, con:
        con.execute("BEGIN IMMEDIATE")
        row=con.execute("SELECT * FROM leave_applications WHERE reference=?" +
                        (" AND employee_code=?" if code is not None else ""),
                        (reference,code) if code is not None else (reference,)).fetchone()
        if row is None:
            raise HTTPException(404,"Leave application not found.")
        state=lifecycle(con,row)
        if archived and (not archive_eligible(row) or state["cancellation_requested"] or state["void_requested"] or
                         row["status"]=="approval_recorded" and not state["utilization_confirmed"]):
            raise HTTPException(409,"Only closed or completed leave applications can be archived.")
        prior=con.execute("SELECT action FROM leave_application_events WHERE reference=? AND actor_kind=? AND action IN ('archived','restored') ORDER BY id DESC LIMIT 1",(reference,kind)).fetchone()
        if bool(prior and prior["action"]=="archived") != archived:
            con.execute("INSERT INTO leave_application_events(reference,actor_kind,actor_id,action) VALUES(?,?,?,?)",(reference,kind,actor,"archived" if archived else "restored"))
    return {"reference":reference,"archived":archived}

def paternity_list_metadata(con,row,calc=None):
    kind=effective_leave_type(row["leave_type"],row["details"])
    if kind in ("Special Privilege Leave","Wellness Leave","Special Emergency (Calamity) Leave"):
        calc=calculation_for_row(con,row) if calc is None else calc
        return {"form_working_dates":form_working_dates(kind,row["start_date"],row["end_date"],row["session"],calc),
                **({"retrospective_spl":any(day<filed_date_manila(row).isoformat() for day in (calc.get("chargeable_dates") or []))} if kind=="Special Privilege Leave" else {}),
                **({"calamity_selected_dates":calc.get("calamity_selected_dates"),
                    "retrospective_calamity":any(day<filed_date_manila(row).isoformat() for day in (calc.get("chargeable_dates") or []))}
                   if kind=="Special Emergency (Calamity) Leave" else {})}
    if row["leave_type"]=="10-Day VAWC Leave":
        calc=calculation_for_row(con,row) if calc is None else calc
        return {"vawc_selected_dates":calc.get("vawc_selected_dates"),
                "retrospective_vawc":row["start_date"]<filed_date_manila(row).isoformat()}
    if row["leave_type"]=="Rehabilitation Privilege":
        calc=calculation_for_row(con,row) if calc is None else calc
        return {"rehabilitation_selected_dates":calc.get("rehabilitation_selected_dates")}
    if row["leave_type"]=="Adoption Leave":
        calc=calculation_for_row(con,row) if calc is None else calc
        return {"adoption_selected_dates":calc.get("adoption_selected_dates")}
    if row["leave_type"]=="Study Leave":
        return {"retrospective_study":row["start_date"]<filed_date_manila(row).isoformat()}
    if row["leave_type"]=="Solo Parent Leave":
        calc=calculation_for_row(con,row) if calc is None else calc
        return {"solo_parent_selected_dates":calc.get("solo_parent_selected_dates"),
                "form_working_dates":form_working_dates(kind,row["start_date"],row["end_date"],row["session"],calc),
                "retrospective_solo_parent":any(day<filed_date_manila(row).isoformat() for day in (calc.get("chargeable_dates") or []))}
    if row["leave_type"]!="Paternity Leave":
        return {}
    calc=calculation_for_row(con,row) if calc is None else calc
    declared=calc.get("paternity_declared") or {}
    dates=calc.get("chargeable_dates") or []
    return {"paternity_delivery":declared.get("delivery"),
            "paternity_batch":calc.get("paternity_batch"),
            "paternity_selected_dates":calc.get("paternity_selected_dates"),
            "form_working_dates":form_working_dates(kind,row["start_date"],row["end_date"],row["session"],calc),
            "retrospective_paternity":any(day<filed_date_manila(row).isoformat() for day in dates)}


def list_leaves(code=None):
    sweep_leave_cancellations()
    with closing(connect()) as con:
        rows = con.execute("SELECT * FROM leave_applications " +
                           ("WHERE employee_code=? " if code is not None else "") +
                           "ORDER BY id DESC", (code,) if code is not None else ()).fetchall()
        kind="employee" if code is not None else "hr"
        allowed_refs={row["reference"] for row in rows}
        archived={r["reference"]:r["action"]=="archived" for r in con.execute(
            "SELECT reference,action FROM leave_application_events WHERE actor_kind=? AND action IN ('archived','restored') ORDER BY id",(kind,)) if r["reference"] in allowed_refs}
        recommendations={r["reference"]:r["action"] for r in con.execute(
            "SELECT reference,action FROM leave_application_events WHERE actor_kind='hr' AND action IN ('recommend','recommend_disapproval') ORDER BY id")
            if r["reference"] in allowed_refs}
        output=[]
        for row in rows:
            state=lifecycle(con,row)
            output.append(view(row)|state|paternity_list_metadata(con,row)|{"archived":archived.get(row["reference"],False) and not state["void_requested"],
                "can_archive":archive_eligible(row) and not state["cancellation_requested"] and not state["void_requested"] and
                    (row["status"]!="approval_recorded" or state["utilization_confirmed"]),
                "recommendation":recommendations.get(row["reference"])})
        cases=available_adoption_cases(con,code) if code is not None else []
    return {"applications":output,**({"adoption_cases":cases} if code is not None else {})}

def sick_chain(con,code,start,end,reference=None):
    """Find potentially connected full-day absences; continuity is verified by HR."""
    first,last=start,end
    connected=[]
    candidates=con.execute("""SELECT a.reference,a.start_date,a.end_date,c.calculation_json,
        EXISTS(SELECT 1 FROM leave_application_events e WHERE e.reference=a.reference AND e.action='utilization_confirmed') AS used
        FROM leave_applications a LEFT JOIN leave_computations c ON c.reference=a.reference
        WHERE a.employee_code=? AND a.leave_type='Sick Leave' AND a.session='full'
        AND a.status IN ('pending','recommended','approval_recorded') AND a.reference<>?
        ORDER BY a.start_date""",(code,reference or "")).fetchall()
    changed=True
    while changed:
        changed=False
        for item in candidates:
            if item["reference"] in connected:
                continue
            lo,hi=date.fromisoformat(item["start_date"]),date.fromisoformat(item["end_date"])
            if item["used"]:
                calc=json.loads(item["calculation_json"] or "{}")
                actual=calc.get("verified_utilization_dates")
                planned=calc.get("chargeable_dates")
                # Do not infer continuity through dates explicitly not utilized.
                if actual is not None and (planned is None or set(actual)!=set(planned)):
                    continue
            if lo<=last+timedelta(days=1) and hi>=first-timedelta(days=1):
                first,last=min(first,lo),max(last,hi)
                connected.append(item["reference"])
                changed=True
    return first,last,connected


def sick_requirements_for_row(row,con=None):
    if row["leave_type"]=="10-Day VAWC Leave":
        # Verify offline. Never collect incident descriptions, case identifiers
        # or protection-order contents through this general-purpose form.
        requirements=[
            "Verify eligibility, dates, prior availments and remaining paid entitlement for each calendar year privately. Reconcile exceptional entitlement claims or missing records before digital approval",
            "Verify a protection order or certification of its application. If unavailable, a police report together with a medical certificate may be accepted at the immediate supervisor's discretion",
            "For any extension, verify the protection order, applicable earned-leave grounds or authorized unpaid basis, and the signed allocation by date"
        ]
        if (date.fromisoformat(row["end_date"])-date.fromisoformat(row["start_date"])).days+1>=30:
            requirements.append("Clearance from money, property and work-related accountabilities")
        return requirements
    if row["leave_type"]=="Adoption Leave":
        return ["Verify the qualifying appointment, applicable CSC and adoption authority, claimant eligibility and authorized duration and availment window. For RA 11642 benefits, verify that the adoption is not an adult adoption and prior care and custody was less than three years before the order. Verify prior or unrecorded availments of the same case and the full paid period on the signed decision",
                "For the Form 6 placement-authority route, verify an authenticated Pre-Adoptive Placement Authority (PAPA). CSC Resolution 2101012 permits a temporary photocopy during calamity, disaster or emergency, followed by the authenticated copy. For newer adoption authorities, verify the applicable documentation privately with HR"]
    if row["leave_type"]==WOMEN_LEAVE:
        requirements=["Verify female employee eligibility, qualifying government appointment, six months aggregate service in the twelve months before surgery, medical recommendation and annual prior availments",
                      "Verify the medical certificate, clinical summary, histopathological report, operative technique, surgery and confinement duration, and estimated recovery period. For advance applications, verify outstanding documents upon return. For emergency surgery, verify agency notification and filing upon return"]
        if (date.fromisoformat(row["end_date"])-date.fromisoformat(row["start_date"])).days+1>=30:
            requirements.append("Clearance from money, property and work-related accountabilities")
        return requirements
    if row["leave_type"]=="Rehabilitation Privilege":
        requirements=["Verify the qualifying appointment and agency-head determination of duty connection, including applicable commuting accident evidence",
                "Verify the letter request, relevant reports and medical certificate covering the authorized dates, treatment and recovery schedule, with written government physician concurrence when the attending physician is private",
                "Verify prior and linked availments against the cumulative six-month limit and any justified delay beyond one week. Coordinate monthly medical monitoring and non-accrual of VL and SL"]
        if (date.fromisoformat(row["end_date"])-date.fromisoformat(row["start_date"])).days+1>=30:
            requirements.append("Clearance from money, property and work-related accountabilities")
        return requirements
    if row["leave_type"]=="Study Leave":
        requirements=["Verify CSC MC 21, s. 2004 eligibility, prior grants and fulfilled service obligations, and the signed study leave contract covering the purpose, dates, total authorized duration (including any earlier period under the same grant), and service obligation"]
        if (date.fromisoformat(row["end_date"])-date.fromisoformat(row["start_date"])).days+1>=30:
            requirements.append("Clearance from money, property and work-related accountabilities")
        return requirements
    if row["leave_type"]=="Special Emergency (Calamity) Leave":
        return ["Verify direct calamity impact, actual occurrence date, affected area, applicable declaration or authorized agency-head exception, and any prior availment not yet recorded in the system"]
    if row["leave_type"]=="Solo Parent Leave":
        return ["Verify the valid Solo Parent ID and at least six months of service"]
    if row["leave_type"]=="Paternity Leave":
        return ["Verify eligibility, prior availments and the requested leave dates. Check applicable marriage and delivery evidence"]
    if is_maternity(row):
        if row["leave_type"]!="Maternity Leave":
            return ["Verify Form 6a, relationship, authorized dates and pay treatment"]
        requirements=["Proof of pregnancy or applicable medical evidence and entitlement documents"]
        if (date.fromisoformat(row["end_date"])-date.fromisoformat(row["start_date"])).days+1>=30:
            requirements.append("Clearance from money, property and work-related accountabilities")
        if con is not None:
            saved=con.execute("SELECT calculation_json FROM leave_computations WHERE reference=?",(row["reference"],)).fetchone()
            try: info=(json.loads(saved["calculation_json"] or "{}").get("maternity_verified") or {}) if saved else {}
            except (ValueError,TypeError,AttributeError): info={}
            if info.get("kind")=="solo": requirements.append("Solo parent eligibility evidence")
            if info.get("kind") in ("live","solo") and info.get("allocated_days",0)>0: requirements.append("Signed Form 6a and applicable recipient evidence")
            if info.get("kind")=="extension": requirements.append("Written extension notice or documented medical emergency exception")
            if info.get("kind")=="exception": requirements.append("Authorized exceptional determination")
        return requirements
    if row["leave_type"] != "Sick Leave":
        return []
    start,end=date.fromisoformat(row["start_date"]),date.fromisoformat(row["end_date"])
    requirements=sick_document_requirements(start,end,filed_date_manila(row),row["session"])
    if con is not None and row["session"]=="full":
        first,last,links=sick_chain(con,row["employee_code"],start,end,row["reference"])
        if links:
            span=(last-first).days+1
            if span>5 and not any("Medical certificate" in x for x in requirements):
                requirements.append("Verify continuity with adjacent Sick Leave; medical certificate or applicable affidavit if continuous")
            if span>=30 and not any("Clearance" in x for x in requirements):
                requirements.append("Verify applicable accountability clearance if continuous absence reaches 30 calendar days")
    return requirements


def sick_chain_warning(con,code,start,end,session,calculation):
    if session!="full" or not code:
        return
    first,last,links=sick_chain(con,code,start,end)
    if links:
        calculation["warnings"].append("Potential extension of adjacent Sick Leave ("+", ".join(links)+"). HR verifies continuous absence and combined documentary requirements.")
        calculation["potential_extension_references"]=links


def rehabilitation_half_time_conflicts(con,row,dates):
    """Only flag evidence in the authorized half, not ordinary opposite-half work."""
    from app.work_calendar import minute
    code=row["employee_code"]
    session=row["session"]
    keys=(session+"_in",session+"_out")
    lo,hi=(0,720) if session=="am" else (780,1440)
    def overlaps(times):
        try:
            first,last=(minute(times[k]) for k in keys)
            return first<last and max(lo,first)<min(hi,last)
        except (ValueError,TypeError,KeyError,IndexError):
            return False
    conflicts={}
    for day in sorted(set(dates)):
        sources=[]
        manual=con.execute("SELECT normalized_json FROM manual_dtr_entries WHERE employee_code=? AND attendance_date=?",(code,day)).fetchone()
        if manual and overlaps(json.loads(manual[0]).get("times",{})):
            sources.append("Manual DTR in authorized rehabilitation session")
        review=con.execute("SELECT * FROM attendance_day_reviews WHERE employee_code=? AND attendance_date=?",(code,day)).fetchone()
        if review:
            times=json.loads(review["approved_times"] or "{}")
            for key in keys:
                if not times.get(key) and review[key]:
                    punch=con.execute("SELECT happened_at FROM active_punches WHERE id=? AND employee_code=?",(review[key],code)).fetchone()
                    if punch:
                        times[key]=punch[0][11:19]
            if overlaps(times):
                sources.append("Reviewed attendance in authorized rehabilitation session")
        if con.execute("""SELECT 1 FROM activity_records WHERE employee_code=? AND status='recorded'
            AND start_at<? AND end_at>? LIMIT 1""",(code,
            day+" 12:00:00" if session=="am" else (date.fromisoformat(day)+timedelta(days=1)).isoformat()+" 00:00:00",
            day+(" 00:00:00" if session=="am" else " 13:00:00"))).fetchone():
            sources.append("Recorded activity in authorized rehabilitation session")
        if sources:
            conflicts[day]=sources
    return conflicts


def sick_attendance_conflicts(con,row,dates):
    """Read-only source flags shared by HR preview and transactional completion."""
    conflicts={}
    if row["session"]!="full":
        if row["leave_type"]=="Rehabilitation Privilege":
            return rehabilitation_half_time_conflicts(con,row,dates)
        return conflicts
    for day in sorted(set(dates)):
        next_day=(date.fromisoformat(day)+timedelta(days=1)).isoformat()
        punch=con.execute("""SELECT 1 FROM punches p WHERE p.employee_code=? AND p.happened_at>=? AND p.happened_at<?
            AND NOT EXISTS (SELECT 1 FROM punch_voids v WHERE v.employee_code=p.employee_code AND v.happened_at=p.happened_at) LIMIT 1""",
            (row["employee_code"],day,next_day)).fetchone()
        manual=con.execute("SELECT normalized_json FROM manual_dtr_entries WHERE employee_code=? AND attendance_date=?",(row["employee_code"],day)).fetchone()
        manual_times=bool(manual and any(json.loads(manual[0]).get("times",{}).values()))
        activity=con.execute("""SELECT 1 FROM activity_records WHERE employee_code=? AND status='recorded'
            AND start_at<? AND end_at>? LIMIT 1""",(row["employee_code"],next_day,day+" 00:00:00")).fetchone()
        sources=[]
        if punch:
            sources.append("Biometric punches")
        if manual_times:
            sources.append("Manual DTR")
        if activity:
            sources.append("Recorded activity")
        if sources:
            conflicts[day]=sources
    return conflicts


def sick_completion(con,row,calc,payload):
    """Record verified dates separately; preserve the original filed period."""
    if row["leave_type"]!="Sick Leave":
        if payload.actual_dates is not None or payload.authorized_unpaid_days:
            raise HTTPException(422,"Exception handling currently applies only to Sick Leave.")
        if row["leave_type"] in (FL,VL) and row["session"]=="full":
            start,end=date.fromisoformat(row["start_date"]),date.fromisoformat(row["end_date"])
            fresh=compute_from_calendar(con,row["leave_type"],start,end,row["session"],row["employee_code"])
            actual=fresh.get("chargeable_dates") or []
            if (not actual or fresh.get("working_days_provisional",True) or fresh.get("fl_schedule_uncertain",True)
                or calc.get("working_days_provisional",True) or calc.get("fl_schedule_uncertain",True)
                or actual!=calc.get("chargeable_dates") or fresh.get("vl_charge_estimate")!=calc.get("vl_charge_estimate")):
                raise HTTPException(409,"Reconcile the approved leave and current work calendar before confirming utilization.")
            if sick_attendance_conflicts(con,row,actual):
                raise HTTPException(409,"Attendance evidence conflicts with the approved leave. Reconcile attendance before confirming utilization.")
            return dict(calc,verified_utilization_dates=actual,verified_utilization_days=len(actual))
        return calc
    start,end=date.fromisoformat(row["start_date"]),date.fromisoformat(row["end_date"])
    fresh=compute_from_calendar(con,"Sick Leave",start,end,row["session"],row["employee_code"])
    if fresh.get("working_days_provisional") or any("Work calendar changes" in w for w in fresh["warnings"]):
        raise HTTPException(409,"Reconcile the official work calendar before confirming Sick Leave.")
    allowed=fresh["chargeable_dates"]
    if not allowed or fresh["working_days"]!=calc.get("working_days") or calc.get("working_days_provisional",True):
        raise HTTPException(409,"The filed and current chargeable days differ or are unverified; HR must reconcile the approved period.")
    actual=allowed if payload.actual_dates is None else [d.isoformat() for d in payload.actual_dates]
    if not actual or len(actual)!=len(set(actual)) or not set(actual)<=set(allowed):
        raise HTTPException(422,"Select unique actual working dates within the approved period. Use cancellation or deferment if none were utilized.")
    if row["session"]!="full" and set(actual)!=set(allowed):
        raise HTTPException(422,"Partial hours within a half-day require HR attendance reconciliation.")
    adjustable=payload.action=="confirm_utilization" and row["status"]=="approval_recorded"
    if not adjustable and set(actual)!=set(allowed):
        raise HTTPException(422,"Pending Sick Leave must match the filed working dates. Return the application for correction instead of adjusting utilization.")
    actual=sorted(actual)
    conflicts=sick_attendance_conflicts(con,row,actual)
    if conflicts:
        resolution=("Reconcile evidence or select only verified absence dates." if adjustable
                    else "Reconcile attendance or return the application for correction.")
        raise HTTPException(409,"Attendance evidence conflicts with full-day Sick Leave on "+", ".join(conflicts)+". "+resolution)
    calc=dict(calc)
    calc["verified_utilization_dates"]=actual
    calc["verified_utilization_days"]=len(actual)*(1 if row["session"]=="full" else .5)
    calc["authorized_unpaid_days"]=payload.authorized_unpaid_days
    return calc


def spl_fresh_calculation(con,row,calc,completion=False):
    kind=effective_leave_type(row["leave_type"],row["details"])
    check_filing_eligibility(con,row["employee_code"],kind)
    start,end=date.fromisoformat(row["start_date"]),date.fromisoformat(row["end_date"])
    if (kind!="Wellness Leave" and row["session"]!="full") or row["commutation"]!="not_requested" or start.year!=end.year:
        raise HTTPException(422,"Return the filing for correction or reconcile the historical arrangement.")
    try:
        selected=calc.get("calamity_selected_dates") if kind=="Special Emergency (Calamity) Leave" else None
        fresh=paternity_exact_calculation(con,row["employee_code"],start,end,[date.fromisoformat(d) for d in selected],kind) if selected is not None else compute_from_calendar(con,kind,start,end,row["session"],row["employee_code"])
    except ValueError as exc:
        raise HTTPException(409,str(exc)) from exc
    if not fresh.get("chargeable_dates") or set(fresh.get("chargeable_dates") or [])!=set(calc.get("chargeable_dates") or []):
        raise HTTPException(409,"The work calendar changed. Reconcile the filing before proceeding.")
    if completion and (calc.get("version") in (None,"legacy","legacy-pending") or calc.get("working_days_provisional",True)
            or fresh.get("working_days_provisional") or calc.get("requires_correction") or calc.get("mode")!="working"
            or calc.get("compressed_workweek") or fresh.get("compressed_workweek")
            or any("Work calendar changes" in w for w in [*calc.get("warnings",[]),*fresh.get("warnings",[])])):
        raise HTTPException(409,"Reconcile the official work calendar before confirming "+kind+".")
    if kind=="Special Emergency (Calamity) Leave":
        fresh["calamity_date"]=calc.get("calamity_date")
        if not fresh["calamity_date"]:
            raise HTTPException(409,"Reconcile the historical calamity occurrence with HR before proceeding.")
    return fresh


def spl_review_context(con,row,calc,state):
    """Read-only preflight using current ledger, calendar and other reservations."""
    year=date.fromisoformat(row["start_date"]).year
    kind=effective_leave_type(row["leave_type"],row["details"])
    wellness=kind=="Wellness Leave"
    emergency=kind=="Special Emergency (Calamity) Leave"
    context,validate,bucket=(emergency_context,validate_emergency,"emergency") if emergency else (wellness_context,validate_wellness,"wellness") if wellness else (spl_context,validate_spl,"special_privilege")
    ctx=context(con,row["employee_code"],year,row["reference"])
    completion=state["can_approve_and_complete"] or state["can_confirm_utilization"]
    result={"available":ctx["remaining"],"balance":ctx["balance"] if ctx["verified"] else None,
            "cutoff":ctx["certified_cutoff"],"blocker_start":None,"error":None,
            "completion":completion,"record_based":bool(emergency and ctx.get("record_based"))}
    try:
        fresh=spl_fresh_calculation(con,row,calc,completion)
        if ctx["needs_reconciliation"] or ((wellness or emergency) and ctx["cutoff_overlap"]):
            raise HTTPException(409,"Existing leave records require annual balance reconciliation.")
        if not state["can_confirm_utilization"]:
            validate(con,row["employee_code"],date.fromisoformat(row["start_date"]),date.fromisoformat(row["end_date"]),fresh,row["reference"])
        if completion and not result["record_based"]:
            snap=latest(con,row["employee_code"],bucket,year)
            if not snap:
                raise HTTPException(409,"Certified annual balance required before completion.")
            blocker=con.execute("""SELECT MIN(a.start_date) FROM leave_applications a
                WHERE a.employee_code=? AND a.reference<>? AND (a.leave_type=? OR
                    (?='wellness' AND a.leave_type='Others' AND lower(trim(a.details))='wellness leave'))
                AND a.status='approval_recorded' AND (a.end_date>? OR a.updated_at>=?)
                AND substr(a.start_date,1,4)=CAST(? AS TEXT)
                AND NOT EXISTS(SELECT 1 FROM leave_application_events e WHERE e.reference=a.reference AND e.action='utilization_confirmed')""",
                (row["employee_code"],row["reference"],kind,bucket,snap["as_of"],snap["recorded_at"],year)).fetchone()
            result["blocker_start"]=blocker[0] if blocker else None
    except HTTPException as exc:
        result["error"]=str(exc.detail)
    return result


def spl_completion(con,row,calc,payload):
    start,end=date.fromisoformat(row["start_date"]),date.fromisoformat(row["end_date"])
    fresh=spl_fresh_calculation(con,row,calc,True)
    allowed=fresh["chargeable_dates"]
    actual=allowed if payload.actual_dates is None else [d.isoformat() for d in payload.actual_dates]
    if not actual or len(actual)!=len(set(actual)) or not set(actual)<=set(allowed) or payload.authorized_unpaid_days:
        raise HTTPException(422,"Select verified working dates within the approved period. Use cancellation or deferment if none were utilized.")
    if payload.action=="record_approved" and set(actual)!=set(allowed):
        raise HTTPException(422,"Return the application for correction if not all filed dates were utilized.")
    conflicts=sick_attendance_conflicts(con,row,actual)
    if conflicts:
        raise HTTPException(409,"Attendance evidence conflicts on "+", ".join(conflicts)+". Verify attendance before completion.")
    amount=len(actual)*(1 if row["session"]=="full" else .5)
    validate=validate_emergency if effective_leave_type(row["leave_type"],row["details"])=="Special Emergency (Calamity) Leave" else validate_wellness if effective_leave_type(row["leave_type"],row["details"])=="Wellness Leave" else validate_spl
    validate(con,row["employee_code"],start,end,dict(fresh,working_days=amount,chargeable_dates=actual),row["reference"])
    return dict(calc,verified_utilization_dates=sorted(actual),verified_utilization_days=amount)

def store_completed_calculation(con,reference,calc):
    con.execute("""INSERT INTO leave_computations(reference,calculation_json) VALUES(?,?)
        ON CONFLICT(reference) DO UPDATE SET calculation_json=excluded.calculation_json""",
        (reference,json.dumps(calc,sort_keys=True)))


def sick_adjustment_context(con,row,fresh,saved):
    """Read-only certified balances and conservative posting constraints for HR."""
    result={"schedule_verified": bool(saved and fresh.get("chargeable_dates")
        and not fresh.get("working_days_provisional")
        and not saved.get("working_days_provisional",True)
        and not saved.get("requires_correction")
        and fresh.get("working_days")==saved.get("working_days")
        and not any("Work calendar changes" in w for w in fresh.get("warnings",[]))
        and not any("Work calendar changes" in w for w in saved.get("warnings",[]))
        and not saved.get("compressed_workweek")
        and saved.get("mode")=="working"
        and saved.get("version") not in (None,"legacy","legacy-pending"))}
    for bucket,types in (("sick",("Sick Leave",)),("vacation",("Vacation Leave","Mandatory/Forced Leave","Sick Leave"))):
        snap=latest(con,row["employee_code"],bucket,0)
        if not snap:
            result[bucket]=None
            continue
        blocker=con.execute(f"""SELECT MIN(a.start_date) FROM leave_applications a
            WHERE a.employee_code=? AND a.reference<>? AND a.status='approval_recorded'
            AND a.leave_type IN ({','.join('?' for _ in types)})
            AND (a.end_date>? OR a.updated_at>=?)
            AND NOT EXISTS (SELECT 1 FROM leave_application_events e
                WHERE e.reference=a.reference AND e.action='utilization_confirmed')""",
            (row["employee_code"],row["reference"],*types,snap["as_of"],snap["recorded_at"])).fetchone()[0]
        result[bucket]={"balance":snap["balance"],"as_of":snap["as_of"],"blocker_start":blocker}
    return result


def get_leave(reference, code=None):
    sweep_leave_cancellations()
    with closing(connect()) as con:
        row = con.execute("SELECT * FROM leave_applications WHERE reference=?" +
                          (" AND employee_code=?" if code is not None else ""),
                          (reference, code) if code is not None else (reference,)).fetchone()
        recommendation = con.execute("""SELECT action,note FROM leave_application_events
            WHERE reference=? AND actor_kind='hr' AND action IN ('recommend','recommend_disapproval')
            ORDER BY id DESC LIMIT 1""", (reference,)).fetchone() if row is not None else None
        state=lifecycle(con,row) if row is not None else {}
        requirements=sick_requirements_for_row(row,con) if row is not None else []
        if row is not None:
            state["supporting_documents_recorded"]=not requirements or bool(con.execute(
                "SELECT 1 FROM leave_application_events WHERE reference=? AND action='supporting_documents_verified' AND note=?",
                (reference,"; ".join(requirements))).fetchone())
        calculation=calculation_for_row(con,row) if row is not None else None
        if row is not None and row["leave_type"]=="10-Day VAWC Leave":
            state.update(paternity_list_metadata(con,row,calculation))
            # Display estimates exclude this filing so it is not counted twice
            # as both an existing reservation and the requested days.
            years=range(date.fromisoformat(row["start_date"]).year,date.fromisoformat(row["end_date"]).year+1)
            state["vawc_context"]=vawc_estimate_context(con,row["employee_code"],calculation.get("chargeable_dates",[]),years,row["reference"])
            if code is None and row["status"] in ("pending","recommended"):
                try:
                    plan=vawc_basic_calculation(con,row,calculation,None,True)
                    state["vawc_review"]={"basic_dates":plan["vawc_basic_dates"],"extension_dates":plan["vawc_extension_dates"]}
                except HTTPException as exc:
                    state["vawc_review"]={"error":exc.detail}
            if code is None and state["can_confirm_utilization"] and not state["vawc_accounting_pending"]:
                state["vawc_date_options"]=calculation.get("chargeable_dates") or []
                state["vawc_outcome_context"]=vawc_estimate_context(con,row["employee_code"],state["vawc_date_options"],years,row["reference"],approved_only=True)
                state["vawc_attendance_conflicts"]=sick_attendance_conflicts(con,row,state["vawc_date_options"])
            if code is None and state["can_approve_and_complete"]:
                state["approval_attendance_conflicts"]=sick_attendance_conflicts(con,row,calculation.get("chargeable_dates") or [])
        if row is not None and row["leave_type"]=="Adoption Leave":
            if code is None and state["can_approve_and_complete"]:
                state["approval_attendance_conflicts"]=sick_attendance_conflicts(con,row,calculation.get("chargeable_dates") or [])
            if calculation.get("adoption_authorization"):
                try:
                    state["adoption_context"]=adoption_case_context(con,row["employee_code"],calculation["adoption_authorization"])
                except HTTPException:
                    state["adoption_context"]={"needs_reconciliation":True}
        if row is not None and row["leave_type"]==WOMEN_LEAVE:
            first,last=date.fromisoformat(row["start_date"]),date.fromisoformat(row["end_date"])
            state["women_annual_context"]=[women_annual_context(con,row["employee_code"],y,row["reference"]) for y in range(first.year,last.year+1)]
            if code is None and row["status"] in ("pending","recommended"):
                try:
                    preview=verify_women(con,row,calculation)
                    state["women_review"]={"ready":True}
                    if state["can_approve_and_complete"] and preview.get("working_days") is None:
                        state["women_review"]={"ready":False,"error":"Reconcile the official work calendar before combined approval and utilization."}
                except HTTPException as exc:
                    state["women_review"]={"ready":False,"error":exc.detail}
            if code is None and state["can_approve_and_complete"]:
                state["approval_attendance_conflicts"]=sick_attendance_conflicts(con,row,calculation.get("chargeable_dates") or [])
            if code is None and state["can_confirm_utilization"]:
                state["women_date_options"]=calculation.get("chargeable_dates") or []
                try:
                    fresh=verify_women(con,row,calculation)
                    state["women_outcome_ready"]=fresh.get("working_days") is not None and fresh.get("chargeable_dates")==state["women_date_options"]
                    if not state["women_outcome_ready"]:
                        state["women_outcome_error"]="Reconcile the approved dates with the current work calendar before confirming utilization."
                except HTTPException as exc:
                    state["women_outcome_ready"]=False
                    state["women_outcome_error"]=exc.detail
                state["women_attendance_conflicts"]=sick_attendance_conflicts(con,row,state["women_date_options"])
        if row is not None and row["leave_type"]=="Rehabilitation Privilege":
            state.update(paternity_list_metadata(con,row,calculation))
        if row is not None and row["leave_type"]=="Rehabilitation Privilege" and code is None:
            if row["status"] in ("pending","recommended"):
                state["rehabilitation_prior_filings"]=rehabilitation_prior_filings(con,row,calculation.get("rehabilitation_accident_date"))
                try:
                    preview=verify_rehabilitation(con,row,calculation)
                    state["rehabilitation_review"]={"ready":True}
                    if state["can_approve_and_complete"] and preview.get("working_days") is None:
                        state["rehabilitation_review"]={"ready":False,"error":"Reconcile the official work calendar before approving and confirming utilization."}
                except HTTPException as exc:
                    state["rehabilitation_review"]={"ready":False,"error":exc.detail}
            if state["can_confirm_utilization"]:
                try:
                    preview=verify_rehabilitation(con,row,calculation)
                    state["rehabilitation_outcome_ready"]=preview.get("working_days") is not None
                    if not state["rehabilitation_outcome_ready"]:
                        state["rehabilitation_outcome_error"]="Reconcile the official work calendar before confirming rehabilitation utilization."
                except HTTPException as exc:
                    state["rehabilitation_outcome_ready"]=False
                    state["rehabilitation_outcome_error"]=exc.detail
                state["rehabilitation_date_options"]=calculation.get("chargeable_dates") or []
                state["rehabilitation_attendance_conflicts"]=sick_attendance_conflicts(con,row,state["rehabilitation_date_options"])
            if state["can_approve_and_complete"]:
                state["approval_attendance_conflicts"]=sick_attendance_conflicts(con,row,calculation.get("chargeable_dates") or [])
        if row is not None and row["leave_type"]=="Study Leave":
            state.update(paternity_list_metadata(con,row,calculation))
            if row["status"] in ("pending","recommended"):
                before=min(row["start_date"],filed_date_manila(row).isoformat())
                state["study_prior_grants"]=prior_study_obligations(con,row["employee_code"],before,reference)
        if row is not None and row["leave_type"]=="Paternity Leave":
            state.update(paternity_list_metadata(con,row,calculation))
            declared=calculation.get("paternity_declared") or {}
            verified=calculation.get("paternity_verified") or {}
            state["paternity_review_required"]=not bool(verified)
            if declared:
                try:
                    state["paternity_context"]=paternity_context(con,row["employee_code"],declared["delivery"],
                                                                  row["reference"] if row["status"] in ("pending","recommended") else None)
                except HTTPException:
                    state["paternity_context"]={"needs_reconciliation":True}
            if not verified:
                state["can_confirm_utilization"]=False
            elif code is None and state["can_confirm_utilization"]:
                state["paternity_date_options"]=verified["dates"]
                state["paternity_attendance_conflicts"]=sick_attendance_conflicts(con,row,verified["dates"])
        if row is not None and row["leave_type"]=="Solo Parent Leave":
            state.update(paternity_list_metadata(con,row,calculation))
            year=date.fromisoformat(row["start_date"]).year
            ctx=solo_parent_context(con,row["employee_code"],year,latest(con,row["employee_code"],"solo_parent",year),
                                    row["reference"] if row["status"] in ("pending","recommended") else None)
            state["solo_parent_context"]=ctx
            verified=calculation.get("solo_parent_verified") or {}
            if not verified:
                state["can_confirm_utilization"]=False
            elif code is None and state["can_confirm_utilization"]:
                state["solo_parent_date_options"]=verified["dates"]
                state["solo_parent_attendance_conflicts"]=sick_attendance_conflicts(con,row,verified["dates"])
        if row is not None and effective_leave_type(row["leave_type"],row["details"]) in ("Special Privilege Leave","Wellness Leave","Special Emergency (Calamity) Leave"):
            wellness=effective_leave_type(row["leave_type"],row["details"])=="Wellness Leave"
            state.update(paternity_list_metadata(con,row,calculation))
            emergency=row["leave_type"]=="Special Emergency (Calamity) Leave"
            context=emergency_context if emergency else wellness_context if wellness else spl_context
            ctx=context(con,row["employee_code"],date.fromisoformat(row["start_date"]).year,
                        row["reference"] if row["status"] in ("pending","recommended") else None)
            ctx.pop("_occupied",None)
            state["emergency_context" if emergency else "wellness_context" if wellness else "spl_context"]=ctx
            if code is None and not state["cancellation_requested"] and (row["status"] in ("pending","recommended") or state["can_confirm_utilization"]):
                state["spl_review_context"]=spl_review_context(con,row,calculation,state)
            if code is None and state["can_confirm_utilization"]:
                state["spl_date_options"]=calculation.get("chargeable_dates") or []
                state["spl_attendance_conflicts"]=sick_attendance_conflicts(con,row,state["spl_date_options"])
        if row is not None and code is None and state["can_approve_and_complete"] and row["leave_type"] in ("Solo Parent Leave","Paternity Leave","Special Privilege Leave","Wellness Leave","Special Emergency (Calamity) Leave","Study Leave"):
            dates=calculation.get("chargeable_dates") or []
            if row["leave_type"]=="Study Leave":
                dates=compute_from_calendar(con,"Study Leave",date.fromisoformat(row["start_date"]),date.fromisoformat(row["end_date"]),"full",row["employee_code"])["chargeable_dates"]
            state["approval_attendance_conflicts"]=sick_attendance_conflicts(con,row,dates)
        if row is not None and is_maternity(row):
            info=calculation.get("maternity_verified") or {}
            state["maternity_case"]=True
            state["maternity_verified"]=bool(info)
            if code is None and not info and row["status"] in ("pending","recommended","approval_recorded"):
                state["maternity_link_options"]=linked_maternity_options(con,row)
                if row["leave_type"]=="Maternity Leave":
                    state["maternity_adjacent_case"]=adjacent_maternity_case(con,row)
            state["maternity_review_required"]=not info or bool(info.get("manual_reconciliation"))
            state["can_verify_maternity"]=code is None and row["status"]=="approval_recorded" and not info and not state["utilization_voided"] and not state["cancellation_requested"]
            if code is None and info.get("kind")=="extension" and info.get("pay")=="credits" and state["can_confirm_utilization"]:
                fresh=compute_from_calendar(con,"Sick Leave",date.fromisoformat(row["start_date"]),date.fromisoformat(row["end_date"]),"full",row["employee_code"])
                state["maternity_extension_charge"]=fresh.get("working_days") if not fresh.get("working_days_provisional") and not any("Work calendar changes" in w for w in fresh["warnings"]) else None
            if state["maternity_review_required"]:
                state["can_confirm_utilization"]=False
            if code is not None and info:
                # Do not disclose linked case identifiers or documentary references.
                calculation=dict(calculation)
                calculation["maternity_verified"]={k:v for k,v in info.items() if k not in ("case_reference","case_key","authority","linked_filing","exception_reason","extension_notice","emergency_notice_reason")}
        if row is not None and row["leave_type"]=="Sick Leave" and (state["can_approve_and_complete"] or state["can_confirm_utilization"]):
            fresh=compute_from_calendar(con,"Sick Leave",date.fromisoformat(row["start_date"]),date.fromisoformat(row["end_date"]),row["session"],row["employee_code"])
            state["utilization_date_options"]=fresh["chargeable_dates"]
            if code is None:
                state["utilization_credit_context"]=sick_adjustment_context(con,row,fresh,calculation)
                state["utilization_attendance_conflicts"]=sick_attendance_conflicts(con,row,fresh["chargeable_dates"])
        if row is not None and row["leave_type"] in (FL,VL) and row["status"] in ("pending","recommended"):
            calculation=live_vl_review(con,row)
        elif (row is not None and row["leave_type"] in (FL,VL) and row["status"]=="approval_recorded"
              and not state["utilization_confirmed"] and calculation and calculation.get("mandatory_preview")):
            # Refresh the display-only annual baseline for open approved filings.
            # Preserve the original saved chargeable dates, PDF count and posting rules.
            apply_forced_quote(con,row["employee_code"],row["leave_type"],date.fromisoformat(row["start_date"]),
                               date.fromisoformat(row["end_date"]),row["session"],calculation,row["reference"])
        # Display-only historical evidence, identical to the employee filing
        # summary and HR register. Never use it to certify or post credits.
        mandatory=calculation.get("mandatory_preview") if calculation else None
        if mandatory is not None and mandatory.get("used") is None:
            mandatory["reported"]=mandatory_report(con,row["employee_code"],mandatory["year"])
    if row is None:
        raise HTTPException(404, "Leave application not found.")
    return view(row, True) | state | {"calculation":calculation, "document_requirements":requirements} | {"recommendation": recommendation["action"] if recommendation else None,
                              "recommendation_note": recommendation["note"] if recommendation else ""}

def submit_leave(payload, user):
    if not all(user[k].strip() for k in ("name", "position", "department")):
        raise HTTPException(400, "Ask HR to complete your employee profile first.")
    with closing(connect()) as con, con:
        con.execute("BEGIN IMMEDIATE")
        ref=_submit_leave_in_transaction(con,payload,user)
    return get_leave(ref,user["employee_code"])


def check_leave_overlap(con,code,leave_type,start,end,session,selected_dates=None):
    """Shared read-only conflict check; submit repeats it inside BEGIN IMMEDIATE."""
    # Pending and recorded approvals reserve dates. Separate AM/PM on one
    # date is permitted. Entitlement, holidays and other filing conflicts
    # still require HR review in this pilot.
    rows = con.execute("""SELECT a.start_date,a.end_date,a.session,a.leave_type,a.details,c.calculation_json,
        EXISTS(SELECT 1 FROM leave_application_events e WHERE e.reference=a.reference AND e.action='utilization_confirmed') AS utilized
        FROM leave_applications a LEFT JOIN leave_computations c ON c.reference=a.reference
        WHERE a.employee_code=? AND a.status IN ('pending','recommended','approval_recorded')
        AND a.start_date<=? AND a.end_date>=?""", (code, end, start)).fetchall()
    selected=set(d.isoformat() for d in selected_dates) if selected_dates is not None else None
    for row in rows:
        saved=json.loads(row["calculation_json"] or "{}")
        existing=saved.get("verified_utilization_dates") if row["utilized"] else None
        if row["leave_type"]=="Adoption Leave" and saved.get("adoption_selected_dates") is not None:
            existing=saved["adoption_selected_dates"]
        if existing is None and row["leave_type"]=="Rehabilitation Privilege":
            existing=saved.get("rehabilitation_selected_dates")
        if existing is None and row["leave_type"]=="10-Day VAWC Leave":
            existing=saved.get("vawc_selected_dates")
        if existing is None and row["leave_type"] in ("Paternity Leave","Solo Parent Leave","Special Emergency (Calamity) Leave"):
            existing=saved.get("paternity_selected_dates") or saved.get("solo_parent_selected_dates") or saved.get("calamity_selected_dates")
        if selected is not None:
            if existing is not None:
                if not selected.intersection(existing): continue
            elif not any(row["start_date"]<=d<=row["end_date"] for d in selected): continue
        elif existing is not None and not any(start<=d<=end for d in existing):
            continue
        if ((start == end == row["start_date"] == row["end_date"] or leave_type=="Rehabilitation Privilege" or row["leave_type"]=="Rehabilitation Privilege")
                and session != "full" and row["session"] != "full"
                and session != row["session"]):
            continue
        if leave_type=="Maternity Leave" and is_maternity(row):
            raise HTTPException(409, "An existing maternity filing overlaps these dates. Contact HR to verify distinct contingencies and their consecutive authorized periods, or correct a duplicate filing.")
        raise HTTPException(409, "An existing leave application overlaps these dates.")


def _submit_leave_in_transaction(con,payload,user):
    code=user["employee_code"]
    start,end=payload.start_date.isoformat(),payload.end_date.isoformat()
    selected_dates=payload.paternity_dates if payload.paternity_dates is not None else payload.solo_parent_dates if payload.solo_parent_dates is not None else payload.calamity_dates if payload.calamity_dates is not None else payload.vawc_dates if payload.vawc_dates is not None else payload.rehabilitation_dates if payload.rehabilitation_dates is not None else payload.adoption_dates
    check_leave_overlap(con,code,payload.leave_type,start,end,payload.session,selected_dates)
    try:
        effective = effective_leave_type(payload.leave_type,payload.details)
        if effective=="Maternity Leave" and not payload.detail_option:
            raise ValueError("Select the applicable maternity entitlement.")
        check_filing_eligibility(con,code,effective)
        if payload.paternity_dates is not None:
            calculation=paternity_exact_calculation(con,code,payload.start_date,payload.end_date,payload.paternity_dates)
        elif payload.calamity_dates is not None:
            calculation=paternity_exact_calculation(con,code,payload.start_date,payload.end_date,payload.calamity_dates,"Special Emergency (Calamity) Leave")
        elif payload.vawc_dates is not None:
            calculation=vawc_exact_calculation(con,code,payload.start_date,payload.end_date,payload.session,payload.vawc_dates)
        elif payload.solo_parent_dates is not None:
            calculation=paternity_exact_calculation(con,code,payload.start_date,payload.end_date,payload.solo_parent_dates,"Solo Parent Leave")
        else:
            calculation=compute_from_calendar(con,effective,payload.start_date,payload.end_date,payload.session,code)
            calculation=validate_new_request(effective,payload.start_date,payload.end_date,payload.session,calculation,payload.detail_option,payload.allocated_days)
        if payload.adoption_case_ref is not None:
            if payload.adoption_dates is not None:
                calculation=adoption_exact_calculation(con,code,payload.start_date,payload.end_date,payload.adoption_dates)
            calculation=linked_adoption_calculation(con,code,payload.adoption_case_ref,payload.start_date,payload.end_date,calculation)
            validate_linked_adoption_claimant(payload.detail_option,calculation)
        elif effective=="Adoption Leave":
            if payload.adoption_dates is not None:
                calculation=adoption_exact_calculation(con,code,payload.start_date,payload.end_date,payload.adoption_dates)
            calculation=adoption_planning_calculation(payload.detail_option,payload.start_date,payload.end_date,calculation)
        if effective==WOMEN_LEAVE:
            calculation=women_calculation(con,code,payload.start_date,payload.end_date,payload.session,payload.women_surgery_date)
        if effective=="Rehabilitation Privilege":
            calculation=rehabilitation_calculation(con,code,payload.start_date,payload.end_date,payload.session,payload.rehabilitation_accident_date,selected=payload.rehabilitation_dates)
        if effective=="Paternity Leave":
            validate_paternity_request(con,code,payload.paternity_delivery,payload.paternity_date,calculation,maternity_end=payload.paternity_maternity_end)
            if retrospective_paternity_dates(calculation,datetime.now(_MANILA).date()) and not payload.details.strip():
                raise HTTPException(422,"Provide a brief reason for retrospective filing in Notes.")
            calculation["paternity_declared"]={"delivery":payload.paternity_delivery,"delivery_date":payload.paternity_date.isoformat(),"maternity_end":payload.paternity_maternity_end.isoformat() if payload.paternity_maternity_end is not None else None}
        if effective=="Solo Parent Leave":
            validate_solo_parent(con,code,payload.start_date,payload.end_date,payload.session,calculation,latest(con,code,"solo_parent",payload.start_date.year))
            if retrospective_paternity_dates(calculation,datetime.now(_MANILA).date()) and not payload.details.strip():
                raise HTTPException(422,"Provide a brief reason for retrospective filing in Notes.")
        if effective=="Special Privilege Leave":
            calculation["spl_context"]=validate_spl(con,code,payload.start_date,payload.end_date,calculation)
        if effective=="Special Emergency (Calamity) Leave":
            calculation["calamity_date"]=payload.calamity_date.isoformat()
            calculation["emergency_context"]=validate_emergency(con,code,payload.start_date,payload.end_date,calculation)
        if effective==WELLNESS_LABEL:
            calculation["wellness_context"]=validate_wellness(con,code,payload.start_date,payload.end_date,calculation)
        if effective=="Sick Leave":
            sick_chain_warning(con,code,payload.start_date,payload.end_date,payload.session,calculation)
        vacation_eligibility_note(con,calculation,effective,code)
        credit_quote(con,code,effective,payload.start_date,payload.end_date,calculation)
        apply_forced_quote(con,code,effective,payload.start_date,payload.end_date,payload.session,calculation)
    except ValueError as exc:
        raise HTTPException(422,str(exc)) from exc
    ref = "LV-" + secrets.token_hex(6).upper()
    con.execute("""INSERT INTO leave_applications(reference,employee_code,employee_name,position,department,
        leave_type,start_date,end_date,session,detail_option,details,commutation,estimated_weekdays)
        VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)""",
        (ref, code, user["name"], user["position"], user["department"], payload.leave_type, start, end,
         payload.session, payload.detail_option, payload.details, payload.commutation,
         len(selected_dates)*(1 if payload.session=="full" else .5) if selected_dates is not None else estimated_weekdays(payload.start_date,payload.end_date,payload.session)))
    save_calculation(con,ref,calculation)
    con.execute("INSERT INTO leave_application_events(reference,actor_kind,actor_id,action) VALUES(?,?,?,?)",
                (ref,"employee",user["id"],"submitted"))
    return ref

def cancel_leave(reference,user,expected_status=None):
    sweep_leave_cancellations()
    with closing(connect()) as con, con:
        con.execute("BEGIN IMMEDIATE")
        row = con.execute("SELECT * FROM leave_applications WHERE reference=? AND employee_code=?",
                          (reference,user["employee_code"])).fetchone()
        if row is None:
            raise HTTPException(404,"Leave application not found.")
        state=lifecycle(con,row)
        if state["utilization_confirmed"]:
            raise HTTPException(409,"Leave utilization is already confirmed. Contact HR for a correction.")
        # Retries are safe: return the existing outcome without another event.
        if row["status"]!="cancelled" and not state["cancellation_requested"]:
            if not state["can_cancel"]:
                raise HTTPException(409,"This application is no longer pending or approved; current status: "+row["status"]+".")
            if expected_status is not None and row["status"]!=expected_status:
                raise HTTPException(409,"The filing status changed. Review the updated status before cancelling.")
            action="cancelled" if row["status"]=="pending" else "cancellation_requested"
            if action=="cancellation_requested":
                con.execute("DELETE FROM filing_hr_seen WHERE kind='leave' AND reference=?",(reference,))
            if action=="cancelled":
                con.execute("UPDATE leave_applications SET status='cancelled',updated_at=CURRENT_TIMESTAMP WHERE reference=?", (reference,))
            note=_AUTO_CANCEL_MARKER if action=="cancellation_requested" and state["cancellation_auto_available"] else ""
            con.execute("INSERT INTO leave_application_events(reference,actor_kind,actor_id,action,note) VALUES(?,?,?,?,?)",
                        (reference,"employee",user["id"],action,note))
    return get_leave(reference,user["employee_code"])

def withdraw_leave_cancellation(reference,user,request_id):
    sweep_leave_cancellations()
    with closing(connect()) as con, con:
        con.execute("BEGIN IMMEDIATE")
        row=con.execute("SELECT * FROM leave_applications WHERE reference=? AND employee_code=?",
                        (reference,user["employee_code"])).fetchone()
        if row is None:
            raise HTTPException(404,"Leave application not found.")
        state=lifecycle(con,row)
        if not state["can_withdraw_cancellation"] or state["cancellation_request_id"]!=request_id:
            raise HTTPException(409,"The cancellation request is no longer pending or has changed. Reopen the filing.")
        con.execute("""INSERT INTO leave_application_events(reference,actor_kind,actor_id,action,note)
            VALUES(?,?,?,?,?)""",(reference,"employee",user["id"],"cancellation_withdrawn","Employee withdrew the pending cancellation request."))
        con.execute("UPDATE leave_applications SET updated_at=CURRENT_TIMESTAMP WHERE reference=?",(reference,))
        con.execute("DELETE FROM filing_hr_seen WHERE kind='leave' AND reference=?",(reference,))
    return get_leave(reference,user["employee_code"])


def live_vl_review(con,row):
    start,end=date.fromisoformat(row["start_date"]),date.fromisoformat(row["end_date"])
    calc=compute_from_calendar(con,row["leave_type"],start,end,row["session"],row["employee_code"])
    try:
        validate_new_request(row["leave_type"],start,end,row["session"],calc,row["detail_option"])
    except ValueError as exc:
        calc["warnings"].append(str(exc))
        calc["requires_correction"]=True
    credit_quote(con,row["employee_code"],row["leave_type"],start,end,calc)
    apply_forced_quote(con,row["employee_code"],row["leave_type"],start,end,row["session"],calc,row["reference"])
    return calc

def require_vawc_accounting(row,action,calc=None):
    """Prevent generic completion or reversal of legacy/unverified approvals."""
    if row["leave_type"]=="10-Day VAWC Leave" and action in ("confirm_utilization","void_completed_leave") and not (calc or {}).get("vawc_entitlement_verified"):
        raise HTTPException(409,"VAWC Leave requires confidential entitlement and actual-date reconciliation before utilization or credit reversal can be recorded in this portal. Contact authorized HR.")


def vawc_basic_calculation(con,row,saved,extension_pay=None,preview=False,extension_treatments=None):
    """Split verified working dates into basic benefit and authorized extension."""
    start,end=date.fromisoformat(row["start_date"]),date.fromisoformat(row["end_date"])
    if row["session"]!="full":
        raise HTTPException(409,"Fractional-day VAWC entitlement requires authorized HR reconciliation.")
    try:
        explicit=saved.get("vawc_selected_dates")
        fresh=vawc_exact_calculation(con,row["employee_code"],start,end,"full",[date.fromisoformat(d) for d in explicit]) if explicit else compute_from_calendar(con,"10-Day VAWC Leave",start,end,"full",row["employee_code"])
    except (ValueError,TypeError) as exc:
        raise HTTPException(409,"Reconcile the filed working dates with HR.") from exc
    dates=fresh.get("chargeable_dates") or []
    if (not dates or fresh.get("working_days_provisional",True) or
        any("Work calendar changes" in w for w in fresh.get("warnings",[])) or
        saved.get("mode")!="working" or dates!=saved.get("chargeable_dates")):
        raise HTTPException(409,"Reconcile the filed dates and official work calendar before recording the basic paid benefit.")
    basic,extension=[],[]
    for year in sorted({date.fromisoformat(d).year for d in dates}):
        ctx=vawc_record_context(con,row["employee_code"],year,row["reference"],approved_only=True)
        if ctx["needs_reconciliation"]:
            raise HTTPException(409,"The recorded annual entitlement requires confidential reconciliation by HR. This does not deny statutory leave.")
        selected=sorted(d for d in dates if date.fromisoformat(d).year==year)
        available=int(ctx["remaining"])
        basic.extend(selected[:available])
        extension.extend(selected[available:])
    result=dict(fresh,vawc_entitlement_verified=not preview,vawc_paid_basis="extension" if extension else "basic",
                vawc_basic_dates=basic,vawc_extension_dates=extension,vawc_extension_pay=extension_pay,
                vawc_accounting_version=2)
    if not preview:
        if extension and extension_pay not in ("sick","vacation","unpaid","mixed"):
            raise HTTPException(422,"Verify the protection order and select the authorized pay treatment for the extension.")
        if not extension and (extension_pay is not None or extension_treatments is not None):
            raise HTTPException(409,"The entitlement allocation changed. Reopen the filing and verify the current dates.")
        if extension:
            if extension_pay=="mixed":
                result["vawc_extension_treatments"]=extension_treatments
            elif extension_treatments is not None:
                raise HTTPException(422,"Date-specific treatment applies only to mixed extensions.")
            allocation=vawc_extension_allocations(result,extension)
            for bucket in ("sick","vacation"):
                selected=[d for d,pay in allocation.items() if pay==bucket]
                if selected:
                    vawc_extension_credit_plan(con,row,bucket,selected)
    return result


def complete_vawc(con,row,calc,payload):
    require_vawc_accounting(row,"confirm_utilization",calc)
    if calc.get("vawc_paid_basis") not in ("basic","extension") or payload.authorized_unpaid_days or payload.maternity_credit_days is not None:
        raise HTTPException(422,"Verify the approved VAWC pay treatment before completion.")
    extended=calc.get("vawc_paid_basis")=="extension"
    fresh=vawc_basic_calculation(con,row,calc,calc.get("vawc_extension_pay"),True) if extended else vawc_basic_calculation(con,row,calc,None,True)
    allowed=fresh["chargeable_dates"]
    actual=allowed if payload.actual_dates is None else [d.isoformat() for d in payload.actual_dates]
    if not actual or len(actual)!=len(set(actual)) or not set(actual)<=set(allowed):
        raise HTTPException(422,"Select unique actual working dates within the approved period. Use deferment if none were utilized.")
    if payload.action=="record_approved" and set(actual)!=set(allowed):
        raise HTTPException(422,"Return the filing for correction if the retrospective dates differ.")
    if sick_attendance_conflicts(con,row,actual):
        raise HTTPException(409,"Attendance evidence conflicts with the selected dates. Reconcile attendance before recording utilization.")
    basic=set(calc.get("vawc_basic_dates",allowed))
    extension=set(calc.get("vawc_extension_dates",[]))
    if basic.intersection(extension) or basic.union(extension)!=set(allowed):
        raise HTTPException(409,"Reconcile the approved basic and extension dates before completion.")
    actual_basic=sorted(set(actual)&basic)
    actual_extension=sorted(set(actual)&extension)
    if extended:
        vawc_extension_allocations(calc,actual_extension)
    reallocated=[]
    # Approved basic dates remain basic. Released basic capacity can cover
    # actual extension dates, but only with an explicitly verified correction.
    for year in sorted({date.fromisoformat(d).year for d in actual}):
        ctx=vawc_record_context(con,row["employee_code"],year,row["reference"],approved_only=True)
        b=[d for d in actual_basic if date.fromisoformat(d).year==year]
        e=[d for d in actual_extension if date.fromisoformat(d).year==year]
        if ctx["needs_reconciliation"] or len(b)>ctx["remaining"]:
            raise HTTPException(409,"Reconcile the approved annual basic entitlement before utilization.")
        shifted=e[:max(0,int(ctx["remaining"])-len(b))]
        reallocated.extend(shifted)
        if len(e)>len(shifted) and ctx["used"]+len(b)+len(shifted)!=10:
            raise HTTPException(409,"Confirm earlier actual VAWC use before charging extension days. No credits were posted.")
    confirmed=[d.isoformat() for d in (payload.vawc_reallocated_basic_dates or [])]
    if sorted(confirmed)!=sorted(reallocated):
        raise HTTPException(409,"The available basic entitlement changed. Reopen the filing and verify the revised allocation before utilization.")
    actual_basic=sorted(actual_basic+reallocated)
    actual_extension=sorted(set(actual_extension)-set(reallocated))
    return dict(calc,verified_utilization_dates=sorted(actual),verified_utilization_days=len(actual),
                verified_vawc_basic_dates=actual_basic,verified_vawc_extension_dates=actual_extension,
                vawc_reallocated_basic_dates=sorted(reallocated))


def resolve_leave_outcome(reference,payload,actor):
    sweep_leave_cancellations()
    with closing(connect()) as con, con:
        con.execute("BEGIN IMMEDIATE")
        row=con.execute("SELECT * FROM leave_applications WHERE reference=?",(reference,)).fetchone()
        if not row:
            raise HTTPException(404,"Leave application not found.")
        state=lifecycle(con,row)
        action=payload.action
        if payload.vawc_reallocated_basic_dates is not None and row["leave_type"]!="10-Day VAWC Leave":
            raise HTTPException(422,"VAWC basic reallocation applies only to VAWC Leave.")
        require_vawc_accounting(row,action,calculation_for_row(con,row) if row["leave_type"]=="10-Day VAWC Leave" else None)
        if row["leave_type"]=="Adoption Leave" and action in ("confirm_utilization","void_completed_leave") and not calculation_for_row(con,row).get("adoption_verified"):
            raise HTTPException(409,"Reconcile the original Adoption Leave authorization with HR before recording an outcome.")
        if row["leave_type"]==WOMEN_LEAVE and action in ("confirm_utilization","void_completed_leave") and not calculation_for_row(con,row).get("women_verified"):
            raise HTTPException(409,"Reconcile the original special leave authorization with HR before recording utilization or correction.")
        if row["leave_type"]=="Rehabilitation Privilege" and action in ("confirm_utilization","void_completed_leave"):
            if not calculation_for_row(con,row).get("rehabilitation_verified"):
                raise HTTPException(409,"Reconcile the original rehabilitation authorization and utilization with HR before recording a correction.")
        if action=="decline_void":
            decide_request(con,"leave",reference,payload.void_request_id,"declined",actor)
            event="void_declined"
        elif action=="void_completed_leave":
            if not state["can_void_completed"]:
                raise HTTPException(409,"Only a completed, non-voided leave may be corrected.")
            if state["void_requested"] and payload.void_request_id is None:
                raise HTTPException(409,"Review the pending employee void request first.")
            reason=payload.note
            if payload.void_request_id is not None:
                reason=pending_request(con,"leave",reference,payload.void_request_id)["reason"]
            calc=calculation_for_row(con,row)
            kind=effective_leave_type(row["leave_type"],row["details"])
            if is_maternity(row):
                info=calc.get("maternity_verified")
                if not info or info.get("manual_reconciliation"):
                    raise HTTPException(409,"Verify the historical maternity case and reconcile Central Office records before voiding.")
                require_no_dependent_case(con,row,calc)
                if info.get("kind")=="extension" and info.get("pay")=="credits":
                    if not calc.get("verified_credit_split"):
                        raise HTTPException(409,"Historical extension deductions are not verified. Reconcile the original credit ledger before voiding.")
                    kind="Sick Leave"
            if kind=="10-Day VAWC Leave":
                actual=calc.get("verified_utilization_dates")
                if calc.get("vawc_paid_basis") not in ("basic","extension") or not actual or len(actual)!=len(set(actual)) or calc.get("verified_utilization_days")!=len(actual):
                    raise HTTPException(409,"Original VAWC utilization requires confidential reconciliation before reversal.")
                basic=calc.get("verified_vawc_basic_dates",actual)
                extension=calc.get("verified_vawc_extension_dates",[])
                if len(basic)+len(extension)!=len(actual) or set(basic).intersection(extension) or set(basic+extension)!=set(actual):
                    raise HTTPException(409,"Original entitlement and extension dates require reconciliation.")
                if basic:
                    years={date.fromisoformat(d).year for d in basic}
                    for dependent in con.execute("""SELECT c.calculation_json FROM leave_applications a
                        JOIN leave_computations c ON c.reference=a.reference
                        WHERE a.employee_code=? AND a.reference<>? AND a.leave_type='10-Day VAWC Leave'
                        AND a.status='approval_recorded'""",(row["employee_code"],reference)):
                        info=json.loads(dependent["calculation_json"] or "{}")
                        if info.get("vawc_paid_basis")=="extension" and any(date.fromisoformat(d).year in years for d in info.get("vawc_extension_dates",[])):
                            raise HTTPException(409,"Reconcile any dependent VAWC extension before restoring its basic entitlement.")
                if calc.get("vawc_paid_basis")=="extension":
                    split=calc.get("verified_credit_split")
                    expected=vawc_extension_split(calc,extension)
                    if split!=expected:
                        raise HTTPException(409,"Original extension postings require reconciliation before reversal.")
                    restored=void_verified_utilization(con,row,kind,calc,actor,reason)
                else:
                    restored={}
                if basic:
                    restored["vawc"]=len(basic)
            elif kind=="Solo Parent Leave" and calc.get("solo_parent_verified"):
                actual=calc.get("verified_utilization_dates") or []
                snap=latest(con,row["employee_code"],"solo_parent",date.fromisoformat(row["start_date"]).year)
                if not actual or (snap and min(actual)<=snap["as_of"]):
                    raise HTTPException(409,"The certified annual balance requires reconciliation before voiding.")
                restored={"solo_parent":calc["verified_utilization_days"]}
            else:
                restored=void_verified_utilization(con,row,kind,calc,actor,reason)
            if payload.void_request_id is not None:
                decide_request(con,"leave",reference,payload.void_request_id,"approved",actor)
            calc["voided_utilization"]={"restored_credits":restored,"reason":reason}
            store_completed_calculation(con,reference,calc)
            con.execute("UPDATE leave_applications SET status='deferred',updated_at=CURRENT_TIMESTAMP WHERE reference=?",(reference,))
            event="utilization_voided"
        elif action=="defer_leave":
            if is_maternity(row):
                raise HTTPException(409,"Maternity leave cannot be deferred for later enjoyment. Review the authorized correction instead.")
            if not state["can_defer"]:
                raise HTTPException(409,"Only unused approved leave whose period has ended and has no pending cancellation can be deferred. Posted utilization requires a separate audited correction.")
            # Approval and the original dates remain in the audit history. No
            # credit entry, mandatory leave usage or attendance row is changed.
            # The closed status releases the original filing from active quotes.
            con.execute("UPDATE leave_applications SET status='deferred',updated_at=CURRENT_TIMESTAMP WHERE reference=?",(reference,))
            event="deferred"
        elif action=="confirm_utilization":
            if not state["can_confirm_utilization"]:
                raise HTTPException(409,"Confirm only once, after the approved period ends and cancellation is resolved.")
            requirements=sick_requirements_for_row(row,con)
            if requirements and not con.execute(
                    "SELECT 1 FROM leave_application_events WHERE reference=? AND action='supporting_documents_verified' AND note=?",
                    (reference,"; ".join(requirements))).fetchone():
                if not payload.supporting_documents_verified:
                    raise HTTPException(422,"Verify applicable supporting documents together with actual utilization.")
                con.execute("""INSERT INTO leave_application_events(reference,actor_kind,actor_id,action,note)
                    VALUES(?,?,?,?,?)""",(reference,"hr",actor,"supporting_documents_verified","; ".join(requirements)))
            if is_maternity(row):
                calc=complete_maternity(con,row,calculation_for_row(con,row),payload,actor)
                store_completed_calculation(con,reference,calc)
            elif row["leave_type"]=="Solo Parent Leave":
                if payload.authorized_unpaid_days or payload.maternity_credit_days is not None:
                    raise HTTPException(422,"Solo Parent Leave does not charge ordinary credits.")
                calc=calculation_for_row(con,row)
                fresh=fresh_solo_parent_calculation(con,row,calc)
                actual=complete_solo_parent(calc,fresh,row["session"],payload.actual_dates)
                if sick_attendance_conflicts(con,row,actual):
                    raise HTTPException(409,"Attendance evidence conflicts with the selected Solo Parent Leave dates.")
                snap=latest(con,row["employee_code"],"solo_parent",date.fromisoformat(row["start_date"]).year)
                if snap and min(actual)<=snap["as_of"]:
                    raise HTTPException(409,"Reconcile the certified annual balance cutoff before confirming utilization.")
                calc["verified_utilization_dates"]=actual
                calc["verified_utilization_days"]=len(actual)*(1 if row["session"]=="full" else .5)
                store_completed_calculation(con,reference,calc)
            elif effective_leave_type(row["leave_type"],row["details"]) in ("Special Privilege Leave","Wellness Leave","Special Emergency (Calamity) Leave"):
                if payload.maternity_credit_days is not None:
                    raise HTTPException(422,"Maternity extension credits apply only to maternity leave.")
                calc=spl_completion(con,row,calculation_for_row(con,row),payload)
                post_verified_utilization(con,row,effective_leave_type(row["leave_type"],row["details"]),calc,actor)
                store_completed_calculation(con,reference,calc)
            elif row["leave_type"]=="10-Day VAWC Leave":
                calc=complete_vawc(con,row,calculation_for_row(con,row),payload)
                if calc.get("vawc_paid_basis")=="extension":
                    post_vawc_extension(con,row,calc,actor)
                store_completed_calculation(con,reference,calc)
            elif row["leave_type"]=="Adoption Leave":
                calc=complete_adoption(con,row,calculation_for_row(con,row),payload)
                store_completed_calculation(con,reference,calc)
            elif row["leave_type"]==WOMEN_LEAVE:
                calc=complete_women(con,row,calculation_for_row(con,row),payload)
                store_completed_calculation(con,reference,calc)
            elif row["leave_type"]=="Rehabilitation Privilege":
                calc=complete_rehabilitation(con,row,calculation_for_row(con,row),payload)
                store_completed_calculation(con,reference,calc)
            elif row["leave_type"]=="Study Leave":
                calc=complete_study(con,row,calculation_for_row(con,row),payload)
                store_completed_calculation(con,reference,calc)
            elif row["leave_type"]=="Paternity Leave":
                if payload.authorized_unpaid_days or payload.maternity_credit_days is not None:
                    raise HTTPException(422,"Paternity Leave does not charge ordinary credits.")
                calc=calculation_for_row(con,row)
                fresh=fresh_paternity_calculation(con,row,calc)
                actual=complete_paternity_dates(calc,fresh,payload.actual_dates)
                if sick_attendance_conflicts(con,row,actual):
                    raise HTTPException(409,"Attendance evidence conflicts with the selected paternity dates. Reconcile evidence before confirming.")
                calc["verified_utilization_dates"]=actual
                calc["verified_utilization_days"]=len(actual)
                store_completed_calculation(con,reference,calc)
            else:
                if payload.maternity_credit_days is not None:
                    raise HTTPException(422,"Maternity extension credits apply only to maternity leave.")
                calc=sick_completion(con,row,calculation_for_row(con,row),payload)
                post_verified_utilization(con,row,effective_leave_type(row["leave_type"],row["details"]),calc,actor)
                if row["leave_type"] in ("Sick Leave",FL,VL):
                    store_completed_calculation(con,reference,calc)
            event="utilization_confirmed"
        else:
            if not state["cancellation_requested"] or state["utilization_confirmed"]:
                raise HTTPException(409,"No unresolved cancellation request.")
            event="cancelled" if action=="approve_cancellation" else "cancellation_declined"
            if event=="cancelled":
                if is_maternity(row):
                    if not payload.signed_decision_verified or len(payload.note.strip())<3:
                        raise HTTPException(422,"Record the authorized maternity cancellation decision and reason. Cancellation does not extinguish statutory entitlement.")
                    require_no_dependent_case(con,row,calculation_for_row(con,row))
                    # Attendance evidence and actual benefit use must be checked by HR; no automatic credit reversal.
                con.execute("UPDATE leave_applications SET status='cancelled',updated_at=CURRENT_TIMESTAMP WHERE reference=?",(reference,))
        con.execute("""INSERT INTO leave_application_events(reference,actor_kind,actor_id,action,note)
                       VALUES(?,?,?,?,?)""",(reference,"hr",actor,event,payload.note))
    return get_leave(reference)

def rehabilitation_prior_filings(con,row,accident):
    """Authorized HR review evidence across years and archive states, not an annual balance."""
    results=[]
    for prior in con.execute("""SELECT a.reference,a.start_date,a.end_date,a.session,a.status,c.calculation_json,
        EXISTS(SELECT 1 FROM leave_application_events e WHERE e.reference=a.reference AND e.action='utilization_confirmed') AS used
        FROM leave_applications a LEFT JOIN leave_computations c ON c.reference=a.reference
        WHERE a.employee_code=? AND a.leave_type='Rehabilitation Privilege' AND a.reference<>?
        AND a.status IN ('pending','recommended','approval_recorded')
        ORDER BY a.start_date,a.reference""",(row["employee_code"],row["reference"])):
        try:
            calc=json.loads(prior["calculation_json"] or "{}")
        except (TypeError,ValueError):
            calc={}
        if not isinstance(calc,dict):
            calc={}
        previous_accident=calc.get("rehabilitation_accident_date")
        related="same_accident_date" if accident and previous_accident==accident else "different_accident_date" if previous_accident else "unverified"
        dates=calc.get("verified_utilization_dates") if prior["used"] else calc.get("chargeable_dates")
        amount=len(dates)*(1 if prior["session"]=="full" else .5) if isinstance(dates,list) and dates and len(dates)==len(set(dates)) else None
        results.append({"reference":prior["reference"],"start_date":prior["start_date"],"end_date":prior["end_date"],
                        "session":prior["session"],"relation":related,
                        "status":"utilization_confirmed" if prior["used"] else prior["status"],
                        "working_days":amount,"verified":bool(calc.get("rehabilitation_verified"))})
    return results


def verify_rehabilitation(con,row,saved):
    check_filing_eligibility(con,row["employee_code"],"Rehabilitation Privilege")
    try:
        accident=date.fromisoformat(saved.get("rehabilitation_accident_date") or "")
        fresh=rehabilitation_calculation(con,row["employee_code"],date.fromisoformat(row["start_date"]),
                date.fromisoformat(row["end_date"]),row["session"],accident,filed_on=filed_date_manila(row),
                selected=[date.fromisoformat(d) for d in saved["rehabilitation_selected_dates"]] if saved.get("rehabilitation_selected_dates") is not None else None)
    except (ValueError,TypeError) as exc:
        raise HTTPException(409,"Return the filing for correction or reconcile its accident date and authorized schedule with HR.") from exc
    if row["commutation"]!="not_requested" or fresh["chargeable_dates"]!=saved.get("chargeable_dates"):
        raise HTTPException(409,"Reconcile the original rehabilitation dates and work calendar before approval.")
    # The signed decision and existing documentation checkbox certify the
    # cumulative medical duration and earlier grants. No invented annual cap.
    return dict(fresh,rehabilitation_verified=True)


def verify_women(con,row,saved):
    check_filing_eligibility(con,row["employee_code"],WOMEN_LEAVE)
    try:
        surgery=date.fromisoformat(saved.get("women_surgery_date") or "")
        fresh=women_calculation(con,row["employee_code"],date.fromisoformat(row["start_date"]),
            date.fromisoformat(row["end_date"]),row["session"],surgery,exclude=row["reference"],
            filed_on=filed_date_manila(row),approval=True)
    except (ValueError,TypeError) as exc:
        raise HTTPException(422,str(exc)) from exc
    if row["commutation"]!="not_requested":
        raise HTTPException(422,"Reconcile the original special leave authorization and commutation with HR.")
    return dict(fresh,women_verified=True)


def adoption_planning_calculation(detail,first,last,calc):
    """Validate standard declared claims, without granting or certifying eligibility."""
    if not detail:  # Legacy callers/filings still require case-specific HR verification.
        return calc
    if detail not in ADOPTION_DEFAULTS:
        raise ValueError("Select the applicable Adoption Leave claimant.")
    claimant,unit,limit=ADOPTION_DEFAULTS[detail]
    selected=calc.get("adoption_selected_dates")
    if claimant=="primary":
        if selected is not None or calc["calendar_days"]!=limit:
            raise ValueError("The standard primary adoption filing covers sixty (60) continuous calendar days. Refer exceptional authorizations to HR.")
        requested=limit
    else:
        working=calc.get("chargeable_dates") or []
        if selected is not None and set(selected)!=set(working):
            raise ValueError("Select only scheduled working dates.")
        if first.isoformat() not in working or last.isoformat() not in working or not 1<=len(working)<=limit:
            raise ValueError("Select up to seven (7) working days for the standard eligible spouse benefit.")
        requested=len(working)
    return dict(calc,summary_days=requested,summary_label="Calendar duration" if unit=="calendar" else "Estimated working days" if calc.get("working_days_provisional") else "Working days",adoption_planning={"claimant":claimant,"unit":unit,"limit":limit,"requested":requested,"estimated_remaining":limit-requested,"verified":False})


def validate_linked_adoption_claimant(detail,calc):
    if detail and (detail not in ADOPTION_DEFAULTS or ADOPTION_DEFAULTS[detail][0]!=calc["adoption_authorization"]["claimant"]):
        raise ValueError("The claimant must match the verified adoption case.")


def validate_adoption_dates(first,last,dates):
    if not dates or len(dates)>366 or len(set(dates))!=len(dates) or min(dates)!=first or max(dates)!=last or (last-first).days>365:
        raise ValueError("Select unique full dates within the filed period.")


def adoption_exact_calculation(con,code,first,last,dates):
    validate_adoption_dates(first,last,dates)
    days=sorted(dates)
    # Use the existing work calendar for every explicitly selected date.
    # The outer span is only an envelope, not leave coverage.
    parts=[compute_from_calendar(con,"Adoption Leave",d,d,"full",code) for d in days]
    working=[d for part in parts for d in part["chargeable_dates"]]
    calc=dict(parts[0],adoption_selected_dates=[d.isoformat() for d in days],
              calendar_days=len(days),chargeable_dates=working,
              working_days=len(working) if all(part["working_days"] is not None for part in parts) else None,
              working_days_estimate=len(working),working_days_provisional=any(part["working_days_provisional"] for part in parts),
              summary_days=len(days),summary_label="Selected days",
              warnings=list(dict.fromkeys(w for part in parts for w in part["warnings"])))
    return validate_new_request("Adoption Leave",first,last,"full",calc)


def verify_adoption(con,row):
    """Record the signed case-specific authorization, not an inferred statutory balance."""
    check_filing_eligibility(con,row["employee_code"],"Adoption Leave")
    if row["session"]!="full" or row["commutation"]!="not_requested":
        raise HTTPException(422,"Refer nonstandard Adoption Leave arrangements to HR for correction.")
    try:
        first,last=date.fromisoformat(row["start_date"]),date.fromisoformat(row["end_date"])
        saved=calculation_for_row(con,row)
        selected=saved.get("adoption_selected_dates")
        fresh=adoption_exact_calculation(con,row["employee_code"],first,last,[date.fromisoformat(d) for d in selected]) if selected is not None else validate_new_request("Adoption Leave",first,last,"full",compute_from_calendar(con,"Adoption Leave",first,last,"full",row["employee_code"]))
    except (TypeError,ValueError) as exc:
        raise HTTPException(422,str(exc)) from exc
    return dict(fresh,adoption_verified=True,adoption_authorized_calendar_days=fresh["calendar_days"])


def adoption_case_context(con,code,authorization,exclude=None):
    """Count approved and linked pending records across calendar years."""
    approved=used=pending=0
    for prior in con.execute("""SELECT a.reference,a.status,c.calculation_json,
        EXISTS(SELECT 1 FROM leave_application_events ev WHERE ev.reference=a.reference AND ev.action='utilization_confirmed') AS used
        FROM leave_applications a LEFT JOIN leave_computations c ON c.reference=a.reference
        WHERE a.employee_code=? AND a.leave_type='Adoption Leave' AND a.status IN ('pending','recommended','approval_recorded')""",(code,)):
        if prior["reference"]==exclude:
            continue
        info=json.loads(prior["calculation_json"] or "{}")
        link=info.get("adoption_authorization") or {}
        if link.get("case_code")!=authorization["case_code"]:
            continue
        if link!=authorization:
            raise HTTPException(409,"The recorded adoption case has a different authorization. Reconcile the signed grant before approval.")
        days=info.get("adoption_granted_days")
        if not isinstance(days,int) or days<1:
            raise HTTPException(409,"Reconcile the original adoption case accounting.")
        if prior["status"]!="approval_recorded":
            pending+=days
        else:
            approved+=days
            if prior["used"]:
                used+=days
    total=authorization["authorized_days"]
    prior=authorization["prior_days"]
    return {"authorized":total,"prior":prior,"approved":approved,"used":used,
            "approved_reserved":approved-used,"pending":pending,"reserved":approved-used+pending,
            "remaining":max(0,total-prior-approved-pending),"unit":authorization["unit"]}


def adoption_requested_days(first,last,fresh,authorization):
    if not authorization.window_start<=first<=last<=authorization.window_end:
        raise HTTPException(422,"The selected dates are outside the verified authorized availment period.")
    selected=fresh.get("adoption_selected_dates")
    if selected is not None and authorization.arrangement!="intermittent":
        raise HTTPException(422,"Individual dates require an authorized intermittent arrangement.")
    if authorization.unit=="working":
        if fresh.get("working_days") is None or fresh.get("working_days_provisional"):
            raise HTTPException(409,"Verify the official work calendar before approving a working-day entitlement.")
        days=len(fresh["chargeable_dates"])
        if selected is not None and set(selected)!=set(fresh["chargeable_dates"]):
            raise HTTPException(422,"Select only verified working dates for this case.")
        if first.isoformat() not in fresh["chargeable_dates"] or last.isoformat() not in fresh["chargeable_dates"]:
            raise HTTPException(422,"Select working dates at both ends of the authorized working-day period.")
    else:
        days=fresh["calendar_days"]
    return days


def available_adoption_cases(con,code):
    """Expose only the employee's own recorded intermittent cases."""
    cases={}
    for row in con.execute("SELECT * FROM leave_applications WHERE employee_code=? AND leave_type='Adoption Leave' AND status='approval_recorded' ORDER BY id ASC",(code,)):
        calc=calculation_for_row(con,row)
        a=calc.get("adoption_authorization") or {}
        if not calc.get("adoption_verified") or a.get("arrangement")!="intermittent" or a.get("case_code") in cases:
            continue
        try:
            ctx=adoption_case_context(con,code,a)
        except HTTPException:
            continue
        cases[a["case_code"]]={"reference":row["reference"],"window_start":a["window_start"],"window_end":a["window_end"],"unit":a["unit"],"claimant":a["claimant"],"remaining":ctx["remaining"],"reserved":ctx["reserved"],"authorized":ctx["authorized"]}
    return list(cases.values())


def linked_adoption_calculation(con,code,reference,first,last,calculation):
    row=con.execute("SELECT * FROM leave_applications WHERE reference=? AND employee_code=? AND leave_type='Adoption Leave' AND status='approval_recorded'",(reference,code)).fetchone()
    if row is None:
        raise HTTPException(404,"Verified adoption case not found.")
    saved=calculation_for_row(con,row)
    link=saved.get("adoption_authorization")
    if not saved.get("adoption_verified") or not link or link.get("arrangement")!="intermittent":
        raise HTTPException(409,"This case is not available for subsequent intermittent filing.")
    a=AdoptionAuthorization.model_validate(link)
    days=adoption_requested_days(first,last,calculation,a)
    ctx=adoption_case_context(con,code,link)
    if days>ctx["remaining"]:
        raise HTTPException(409,"Requested Adoption Leave exceeds the remaining verified case entitlement.")
    return dict(calculation,summary_days=days,summary_label="Calendar duration" if a.unit=="calendar" else "Working days",adoption_authorization=link,adoption_case_ref=reference,adoption_granted_days=days,
                adoption_context=dict(ctx,requested=days,estimated_remaining=ctx["remaining"]-days))


def authorize_adoption(con,row,authorization):
    fresh=verify_adoption(con,row)
    first,last=date.fromisoformat(row["start_date"]),date.fromisoformat(row["end_date"])
    days=adoption_requested_days(first,last,fresh,authorization)
    link=authorization.model_dump(mode="json")
    saved=calculation_for_row(con,row)
    planning=saved.get("adoption_planning")
    if planning and not saved.get("adoption_case_ref"):
        if (authorization.claimant,authorization.unit,authorization.authorized_days)!=(planning["claimant"],planning["unit"],planning["limit"]):
            raise HTTPException(422,"The signed authorization must match the standard declared benefit. Refer exceptional authorizations to HR for reconciliation.")
    if saved.get("adoption_case_ref") and saved.get("adoption_authorization")!=link:
        raise HTTPException(409,"A linked filing must use its recorded verified case authorization.")
    if saved.get("adoption_case_ref") and not any(c["reference"]==saved["adoption_case_ref"] or calculation_for_row(con,con.execute("SELECT * FROM leave_applications WHERE reference=?",(c["reference"],)).fetchone()).get("adoption_authorization")==link for c in available_adoption_cases(con,row["employee_code"])):
        raise HTTPException(409,"The linked adoption case is no longer active. Reconcile the authorization before approval.")
    ctx=adoption_case_context(con,row["employee_code"],link,row["reference"])
    if days>ctx["remaining"]:
        raise HTTPException(409,"Requested Adoption Leave exceeds the remaining verified case entitlement.")
    if authorization.arrangement=="continuous" and (ctx["approved"] or ctx["pending"] or ctx["prior"] or days!=ctx["authorized"]):
        raise HTTPException(422,"The continuous grant must cover the full authorized entitlement in one filing. Refer corrections or prior partial use to authorized HR.")
    # Keep the authorized counting basis across filing, approval and completion.
    # Form 6 and DTR continue to use the separate actual working-day fields.
    return dict(fresh,summary_days=days,
                summary_label="Calendar duration" if authorization.unit=="calendar" else "Working days",
                adoption_authorization=link,adoption_granted_days=days,
                **({"adoption_case_ref":saved["adoption_case_ref"]} if saved.get("adoption_case_ref") else {}),
                **({"adoption_planning":planning} if planning else {}))


def complete_adoption(con,row,calc,payload):
    if not calc.get("adoption_verified") or not payload.utilization_verified or payload.authorized_unpaid_days or payload.maternity_credit_days is not None:
        raise HTTPException(422,"Verify the signed paid Adoption Leave authorization and actual full utilization. Ordinary credit treatments do not apply.")
    fresh=verify_adoption(con,row)
    allowed=fresh.get("chargeable_dates") or []
    if not allowed or fresh.get("working_days") is None or allowed!=calc.get("chargeable_dates"):
        raise HTTPException(409,"Reconcile the authorized dates with the current work calendar before confirming utilization.")
    actual=allowed if payload.actual_dates is None else sorted(d.isoformat() for d in payload.actual_dates)
    if actual!=allowed:
        raise HTTPException(422,"Confirm all authorized working dates. Refer partial or exceptional utilization to HR for an authorized correction.")
    if sick_attendance_conflicts(con,row,actual):
        raise HTTPException(409,"Attendance evidence conflicts with the authorized Adoption Leave period.")
    return dict(calc,verified_utilization_dates=actual,verified_utilization_days=len(actual))


def complete_women(con,row,calc,payload):
    if not calc.get("women_verified"):
        raise HTTPException(409,"Verify the original approved special leave before utilization.")
    if not payload.utilization_verified or payload.authorized_unpaid_days or payload.maternity_credit_days is not None:
        raise HTTPException(422,"Verify actual utilization, return-to-work medical clearance and applicable documents. Ordinary credit treatments do not apply.")
    fresh=verify_women(con,row,calc)
    allowed=fresh["chargeable_dates"]
    if fresh.get("working_days") is None or allowed!=calc.get("chargeable_dates"):
        raise HTTPException(409,"Reconcile the approved dates with the current work calendar before confirming actual absence.")
    actual=allowed if payload.actual_dates is None else sorted(d.isoformat() for d in payload.actual_dates)
    if not actual or actual!=allowed[:len(actual)]:
        raise HTTPException(422,"Actual absence must be the continuous initial recovery period. Reconcile exceptional cases with HR.")
    if payload.action=="record_approved" and actual!=allowed:
        raise HTTPException(422,"Return the retrospective filing for correction when the actual period differs.")
    if sick_attendance_conflicts(con,row,actual):
        raise HTTPException(409,"Reconcile attendance evidence in the actual recovery period.")
    # Early return affects DTR only. Do not automatically release approved
    # paid entitlement or decide commutation/payroll after Panga-Vega.
    return dict(calc,verified_utilization_dates=actual,verified_utilization_days=len(actual),
                women_early_return=len(actual)<len(allowed))


def complete_rehabilitation(con,row,calc,payload):
    if not calc.get("rehabilitation_verified"):
        raise HTTPException(409,"Verify the authorized rehabilitation period before utilization.")
    if not payload.utilization_verified or payload.authorized_unpaid_days or payload.maternity_credit_days is not None:
        raise HTTPException(422,"Verify actual paid rehabilitation utilization. Ordinary credit and unpaid treatments do not apply.")
    fresh=verify_rehabilitation(con,row,calc)
    allowed=fresh["chargeable_dates"]
    if fresh.get("working_days") is None:
        raise HTTPException(409,"Reconcile the official work calendar before confirming rehabilitation utilization.")
    actual=allowed if payload.actual_dates is None else [d.isoformat() for d in payload.actual_dates]
    if not actual or len(actual)!=len(set(actual)) or not set(actual)<=set(allowed):
        raise HTTPException(422,"Select unique actual working dates within the approved period.")
    if payload.action=="record_approved" and set(actual)!=set(allowed):
        raise HTTPException(422,"Return the application for correction if the retrospective dates differ.")
    if sick_attendance_conflicts(con,row,actual):
        raise HTTPException(409,"Reconcile conflicting attendance before confirming rehabilitation utilization.")
    return dict(calc,verified_utilization_dates=sorted(actual),verified_utilization_days=len(actual)*(1 if row["session"]=="full" else .5),
                rehabilitation_nonaccrual_dates=sorted(actual),rehabilitation_nonaccrual_session=row["session"])


def complete_study(con,row,calc,payload):
    """Verify the contracted period; do not shorten it or post earned credits."""
    if payload.actual_dates is not None or payload.authorized_unpaid_days or payload.maternity_credit_days is not None:
        raise HTTPException(422,"Study Leave follows the signed contract. Refer changes in actual duration to HR for authorized correction.")
    start,end=date.fromisoformat(row["start_date"]),date.fromisoformat(row["end_date"])
    try:
        limit=validate_study_period(start,end,row["session"],row["detail_option"])
    except ValueError as exc:
        raise HTTPException(409,str(exc)) from exc
    fresh=compute_from_calendar(con,"Study Leave",start,end,"full",row["employee_code"])
    actual=fresh.get("chargeable_dates") or []
    # Unlike earned-credit leave, the contract fixes the calendar duration.
    # An announced year's provisional flag alone must not block verification.
    # Entirely unannounced calendars still require reconciliation.
    if fresh.get("working_days") is None or not actual:
        raise HTTPException(409,"An applicable work calendar is required before confirming Study Leave utilization.")
    if not payload.utilization_verified:
        raise HTTPException(422,"Verify actual utilization against the current office calendar.")
    if sick_attendance_conflicts(con,row,actual):
        raise HTTPException(409,"Attendance evidence conflicts with the study leave period. Reconcile the signed contract and actual attendance before confirming.")
    return dict(calc,study_max_calendar_days=limit,study_contract_verified=True,
                verified_utilization_dates=actual,verified_utilization_days=len(actual),
                verified_study_calendar_days=(end-start).days+1,
                study_utilization_calendar_provisional=bool(fresh.get("working_days_provisional")))

def complete_maternity(con,row,calc,payload,actor):
    info=calc.get("maternity_verified")
    if not info:
        raise HTTPException(409,"Verify the maternity case before confirming utilization.")
    if info.get("manual_reconciliation"):
        raise HTTPException(409,"This exceptional case requires separate Central Office reconciliation; automatic completion is disabled.")
    if payload.actual_dates is not None:
        raise HTTPException(422,"Maternity leave cannot use the ordinary partial-utilization adjustment.")
    # Do not silently shorten a continuous statutory entitlement on attendance
    # evidence. HR must resolve any real work activity separately.
    start,end=date.fromisoformat(row["start_date"]),date.fromisoformat(row["end_date"])
    days=[(start+timedelta(days=i)).isoformat() for i in range((end-start).days+1)]
    if info.get("kind")=="allocation" and info.get("counting")=="working":
        days=info.get("claim_dates") or []
        if len(days)!=info.get("claim_days") or not days:
            raise HTTPException(409,"The original allocation dates require verification.")
    conflicts=sick_attendance_conflicts(con,row,days)
    if conflicts:
        raise HTTPException(409,"Attendance evidence conflicts with maternity coverage. Reconcile actual work activity before confirming; do not reduce the statutory entitlement automatically.")
    if info.get("kind")=="extension" and info.get("pay")=="credits":
        fresh=compute_from_calendar(con,"Sick Leave",start,end,"full",row["employee_code"])
        if (fresh.get("working_days_provisional") or fresh.get("working_days") is None or
                any("Work calendar changes" in w for w in fresh["warnings"]) or
                fresh.get("working_days")!=payload.maternity_credit_days):
            raise HTTPException(409,"Verify the official work calendar and enter the authorized chargeable credit days. No credits were posted.")
        fresh["verified_utilization_dates"]=fresh["chargeable_dates"]
        fresh["verified_utilization_days"]=fresh["working_days"]
        fresh["authorized_unpaid_days"]=payload.authorized_unpaid_days
        if fresh["verified_utilization_days"]==0:
            if payload.authorized_unpaid_days:
                raise HTTPException(422,"No chargeable working days are indicated.")
            fresh["verified_credit_split"]={"sick":0,"vacation":0,"unpaid":0}
        else:
            post_verified_utilization(con,row,"Sick Leave",fresh,actor)
        calc["verified_credit_split"]=fresh["verified_credit_split"]
        calc["extension_charge_days"]=fresh["verified_utilization_days"]
        calc["extension_charge_dates"]=fresh["chargeable_dates"]
    elif payload.maternity_credit_days is not None or payload.authorized_unpaid_days:
        raise HTTPException(422,"Ordinary credit deductions apply only to a verified paid maternity extension.")
    calc["verified_maternity_utilization"]=True
    return calc

def verify_existing_maternity(reference,payload,actor):
    with closing(connect()) as con, con:
        con.execute("BEGIN IMMEDIATE")
        row=con.execute("SELECT * FROM leave_applications WHERE reference=?",(reference,)).fetchone()
        if not row: raise HTTPException(404,"Leave application not found.")
        state=lifecycle(con,row)
        calc=calculation_for_row(con,row)
        if (not is_maternity(row) or row["status"]!="approval_recorded" or state["utilization_voided"]
                or state["cancellation_requested"] or calc.get("maternity_verified")):
            raise HTTPException(409,"Only a previously approved, unverified maternity case may be reviewed here.")
        fresh=compute_from_calendar(con,effective_leave_type(row["leave_type"],row["details"]),date.fromisoformat(row["start_date"]),date.fromisoformat(row["end_date"]),row["session"],row["employee_code"])
        validate_declared_decision(calc,payload.maternity)
        calc["maternity_verified"]=validate_decision(con,row,fresh,payload.maternity)
        if state["utilization_confirmed"]:
            calc["maternity_verified"]["historical"]=True
        store_completed_calculation(con,reference,calc)
        requirements=sick_requirements_for_row(row,con)
        con.execute("""INSERT INTO leave_application_events(reference,actor_kind,actor_id,action,note)
            VALUES(?,?,?,?,?)""",(reference,"hr",actor,"supporting_documents_verified","; ".join(requirements)))
        con.execute("""INSERT INTO leave_application_events(reference,actor_kind,actor_id,action,note,decision_reference)
            VALUES(?,?,?,?,?,?)""",(reference,"hr",actor,"maternity_case_verified","Historical case reviewed; no retroactive credit posting.",payload.maternity.authority))
    return get_leave(reference)

def review_leave(reference,payload,actor):
    if payload.action=="verify_maternity":
        return verify_existing_maternity(reference,payload,actor)
    if payload.action in ("confirm_utilization","approve_cancellation","decline_cancellation","defer_leave","void_completed_leave","decline_void"):
        return resolve_leave_outcome(reference,payload,actor)
    transitions = {"recommend":("pending","recommended"),"recommend_disapproval":("pending","recommended"),"return":(("pending","recommended"),"returned"),
                   "record_approved":(("pending","recommended"),"approval_recorded"),
                   "record_disapproved":(("pending","recommended"),"disapproval_recorded")}
    before,after = transitions[payload.action]
    allowed_before=(before,) if isinstance(before,str) else before
    with closing(connect()) as con, con:
        con.execute("BEGIN IMMEDIATE")
        row = con.execute("SELECT * FROM leave_applications WHERE reference=?",(reference,)).fetchone()
        if row is None:
            raise HTTPException(404,"Leave application not found.")
        state=lifecycle(con,row)
        if row["status"] not in allowed_before or state["cancellation_requested"]:
            raise HTTPException(409,"Application status changed or cancellation is pending. Reopen the record.")
        if payload.adoption is not None and row["leave_type"]!="Adoption Leave":
            raise HTTPException(422,"Adoption authorization applies only to Adoption Leave.")
        if payload.paternity is not None and row["leave_type"]!="Paternity Leave":
            raise HTTPException(422,"Paternity verification applies only to Paternity Leave.")
        if payload.action=="record_approved" and effective_leave_type(row["leave_type"],row["details"]) in ("Special Privilege Leave","Wellness Leave","Special Emergency (Calamity) Leave"):
            calc=calculation_for_row(con,row)
            start,end=date.fromisoformat(row["start_date"]),date.fromisoformat(row["end_date"])
            fresh=spl_fresh_calculation(con,row,calc)
            validate=validate_emergency if effective_leave_type(row["leave_type"],row["details"])=="Special Emergency (Calamity) Leave" else validate_wellness if effective_leave_type(row["leave_type"],row["details"])=="Wellness Leave" else validate_spl
            validate(con,row["employee_code"],start,end,fresh,row["reference"])
        if (payload.vawc_extension_pay is not None or payload.vawc_extension_treatments is not None or payload.vawc_reallocated_basic_dates is not None) and row["leave_type"]!="10-Day VAWC Leave":
            raise HTTPException(422,"VAWC extension treatment applies only to VAWC Leave.")
        if payload.action=="record_approved" and row["leave_type"]=="10-Day VAWC Leave":
            check_filing_eligibility(con,row["employee_code"],row["leave_type"])
            if not payload.supporting_documents_verified:
                raise HTTPException(422,"Verify eligibility, supporting documents, complete prior availment records and basic paid entitlement privately.")
            fresh=vawc_basic_calculation(con,row,calculation_for_row(con,row),payload.vawc_extension_pay,extension_treatments=payload.vawc_extension_treatments)
            store_completed_calculation(con,reference,fresh)
        if payload.action=="record_approved" and row["leave_type"]=="Adoption Leave":
            if not payload.supporting_documents_verified:
                raise HTTPException(422,"Verify the applicable adoption authority, eligibility, authorized paid dates and prior case availments before approval.")
            if payload.adoption is None:
                raise HTTPException(422,"Record the signed case authorization, counting basis and applicable period before approval.")
            store_completed_calculation(con,reference,authorize_adoption(con,row,payload.adoption))
        if payload.action=="record_approved" and row["leave_type"]==WOMEN_LEAVE:
            if not payload.supporting_documents_verified:
                raise HTTPException(422,"Verify eligibility, service, medical recommendation and prior annual availments before approval.")
            store_completed_calculation(con,reference,verify_women(con,row,calculation_for_row(con,row)))
        if payload.action=="record_approved" and row["leave_type"]=="Rehabilitation Privilege":
            if not payload.supporting_documents_verified:
                raise HTTPException(422,"Verify rehabilitation eligibility, the medical recommendation, the cumulative authorized duration and supporting documents.")
            verified=verify_rehabilitation(con,row,calculation_for_row(con,row))
            verified["rehabilitation_prior_reviewed"]=[p["reference"] for p in rehabilitation_prior_filings(con,row,verified["rehabilitation_accident_date"])]
            store_completed_calculation(con,reference,verified)
        if payload.action=="record_approved" and row["leave_type"]=="Study Leave":
            check_filing_eligibility(con,row["employee_code"],"Study Leave")
            try:
                first,last=date.fromisoformat(row["start_date"]),date.fromisoformat(row["end_date"])
                limit=validate_study_period(first,last,row["session"],row["detail_option"])
            except ValueError as exc:
                raise HTTPException(422,str(exc)) from exc
            if row["commutation"]!="not_requested":
                raise HTTPException(422,"Return the filing for correction. Study Leave does not involve commutation.")
            fresh=compute_from_calendar(con,"Study Leave",first,last,"full",row["employee_code"])
            try:
                fresh=validate_new_request("Study Leave",first,last,"full",fresh,row["detail_option"])
            except ValueError as exc:
                raise HTTPException(422,str(exc)) from exc
            # This transaction also requires supporting_documents_verified below.
            fresh["study_contract_verified"]=True
            # The existing required supporting-documents confirmation includes
            # prior service fulfillment. Record precisely which known grants
            # were reviewed. No inferred fulfillment from elapsed dates.
            before=min(row["start_date"],filed_date_manila(row).isoformat())
            if payload.supporting_documents_verified:
                fresh["study_prior_service_verified"]=[g["reference"] for g in prior_study_obligations(con,row["employee_code"],before,reference)]
            store_completed_calculation(con,reference,fresh)
        if payload.action=="record_approved" and row["leave_type"]=="Solo Parent Leave":
            calc=calculation_for_row(con,row)
            fresh=fresh_solo_parent_calculation(con,row,calc)
            year=date.fromisoformat(row["start_date"]).year
            calc["solo_parent_verified"]=verify_solo_parent(con,row,calc,fresh,latest(con,row["employee_code"],"solo_parent",year))
            store_completed_calculation(con,reference,calc)
        if payload.action=="record_approved" and row["leave_type"]=="Paternity Leave":
            calc=calculation_for_row(con,row)
            fresh=fresh_paternity_calculation(con,row,calc)
            calc["paternity_verified"]=verify_paternity_approval(con,row,calc,fresh,payload.paternity)
            store_completed_calculation(con,reference,calc)
        if payload.maternity is not None and not is_maternity(row):
            raise HTTPException(422,"Maternity verification applies only to maternity cases.")
        if payload.maternity_credit_days is not None:
            raise HTTPException(422,"Maternity credit days apply only after utilization.")
        if payload.action=="record_approved" and is_maternity(row):
            calc=calculation_for_row(con,row)
            fresh=compute_from_calendar(con,effective_leave_type(row["leave_type"],row["details"]),date.fromisoformat(row["start_date"]),date.fromisoformat(row["end_date"]),row["session"],row["employee_code"])
            validate_declared_decision(calc,payload.maternity)
            calc["maternity_verified"]=validate_decision(con,row,fresh,payload.maternity)
            store_completed_calculation(con,reference,calc)
            con.execute("""INSERT INTO leave_application_events(reference,actor_kind,actor_id,action,note,decision_reference)
                VALUES(?,?,?,?,?,?)""",(reference,"hr",actor,"maternity_case_verified","Entitlement and pay treatment verified.",payload.maternity.authority))
        # The existing UI explicitly verifies full utilization for ended periods.
        # Keep approval-only API compatibility for specialized filings, e.g. older
        # clients, without ever inferring utilization from an approval alone.
        combined=payload.action=="record_approved" and state["can_approve_and_complete"] and (row["leave_type"]=="Sick Leave" or payload.utilization_verified)
        if combined and not payload.utilization_verified:
            raise HTTPException(422,"Verify actual full leave utilization together with the signed decision.")
        if payload.action=="record_approved" and payload.utilization_verified and not combined:
            raise HTTPException(409,"Combined completion is not available for this filing or its period has not ended. Reopen the record.")
        if not combined and (payload.actual_dates is not None or payload.authorized_unpaid_days or payload.vawc_reallocated_basic_dates is not None):
            raise HTTPException(422,"Actual dates and unpaid days require an eligible ended leave period.")
        combined_calc=None
        if combined:
            saved=calculation_for_row(con,row)
            if row["leave_type"]=="10-Day VAWC Leave":
                combined_calc=complete_vawc(con,row,saved,payload)
            elif row["leave_type"]=="Adoption Leave":
                combined_calc=complete_adoption(con,row,saved,payload)
            elif row["leave_type"]==WOMEN_LEAVE:
                combined_calc=complete_women(con,row,saved,payload)
            elif row["leave_type"]=="Rehabilitation Privilege":
                combined_calc=complete_rehabilitation(con,row,saved,payload)
            elif row["leave_type"]=="Study Leave":
                combined_calc=complete_study(con,row,saved,payload)
            elif row["leave_type"]=="Sick Leave":
                combined_calc=sick_completion(con,row,saved,payload)
            elif row["leave_type"] in ("Special Privilege Leave","Wellness Leave","Special Emergency (Calamity) Leave"):
                combined_calc=spl_completion(con,row,saved,payload)
            else:
                if payload.actual_dates is not None or payload.authorized_unpaid_days:
                    raise HTTPException(422,"Verify all filed dates or return the application for correction.")
                solo=row["leave_type"]=="Solo Parent Leave"
                fresh=fresh_solo_parent_calculation(con,row,saved) if solo else fresh_paternity_calculation(con,row,saved)
                actual=complete_solo_parent(saved,fresh,row["session"],None) if solo else complete_paternity_dates(saved,fresh,None)
                conflicts=sick_attendance_conflicts(con,row,actual)
                if conflicts:
                    raise HTTPException(409,"Attendance evidence conflicts on "+", ".join(conflicts)+". Return the application for correction or reconcile attendance.")
                if solo:
                    snap=latest(con,row["employee_code"],"solo_parent",date.fromisoformat(row["start_date"]).year)
                    if snap and min(actual)<=snap["as_of"]:
                        raise HTTPException(409,"Reconcile the certified annual balance cutoff before confirming utilization.")
                combined_calc=dict(saved,verified_utilization_dates=actual,
                                   verified_utilization_days=len(actual)*(1 if row["session"]=="full" else .5))
        requirements = sick_requirements_for_row(row,con)
        if payload.action in ("recommend","record_approved") and requirements:
            if not payload.supporting_documents_verified:
                raise HTTPException(422,"Verify the applicable supporting documents before recording approval.")
            con.execute("""INSERT INTO leave_application_events(reference,actor_kind,actor_id,action,note)
                VALUES(?,?,?,?,?)""",(reference,"hr",actor,"supporting_documents_verified","; ".join(requirements)))
        # Record the signed physical final outcome only. Section 7.A and 7.B
        # remain paper-based; no separate digital certification or recommendation
        # is required. LeaveReview still requires signed_decision_verified.
        if row["leave_type"] in (FL,VL) and payload.action in ("recommend","record_approved"):
            calc=live_vl_review(con,row)
            if calc.get("requires_correction"):
                raise HTTPException(422,"Correct the leave dates before recording an approval.")
            con.execute("""INSERT INTO leave_forced_reviews(reference,action,calculation_json,recorded_by)
                VALUES(?,?,?,?)""",(reference,payload.action,json.dumps(calc,sort_keys=True),actor))
            con.execute("""INSERT INTO leave_computations(reference,calculation_json) VALUES(?,?)
                ON CONFLICT(reference) DO UPDATE SET calculation_json=excluded.calculation_json""",
                (reference,json.dumps(calc,sort_keys=True)))
        elif row["status"]=="pending":
            save_calculation(con,reference,calculation_for_row(con,row))
        con.execute("""UPDATE leave_applications SET status=?,review_note=?,decision_reference=?,
                    updated_at=CURRENT_TIMESTAMP WHERE reference=?""",
                    (after,payload.note,payload.decision_reference,reference))
        con.execute("""INSERT INTO leave_application_events(reference,actor_kind,actor_id,action,note,decision_reference)
                    VALUES(?,?,?,?,?,?)""",(reference,"hr",actor,payload.action,payload.note,payload.decision_reference))
        if combined:
            # Record approval, credit entries and actual utilization atomically.
            # Any reconciliation error rolls back the entire approval.
            approved=con.execute("SELECT * FROM leave_applications WHERE reference=?",(reference,)).fetchone()
            if row["leave_type"] in ("Special Privilege Leave","Wellness Leave","Special Emergency (Calamity) Leave"):
                post_verified_utilization(con,approved,row["leave_type"],combined_calc,actor)
            if row["leave_type"]=="10-Day VAWC Leave" and combined_calc.get("vawc_paid_basis")=="extension":
                post_vawc_extension(con,approved,combined_calc,actor)
            if row["leave_type"]=="Sick Leave":
                post_verified_utilization(con,approved,"Sick Leave",combined_calc,actor)
                if not combined_calc.get("verified_credit_split"):
                    combined_calc["verified_credit_split"]={"sick":combined_calc["verified_utilization_days"],"vacation":0,"unpaid":0}
            con.execute("""INSERT INTO leave_computations(reference,calculation_json) VALUES(?,?)
                ON CONFLICT(reference) DO UPDATE SET calculation_json=excluded.calculation_json""",
                (reference,json.dumps(combined_calc,sort_keys=True)))
            con.execute("""INSERT INTO leave_application_events(reference,actor_kind,actor_id,action,note)
                VALUES(?,?,?,?,?)""",(reference,"hr",actor,"utilization_confirmed",
                "Actual utilization verified with approval after the leave period ended."))
    return get_leave(reference)
