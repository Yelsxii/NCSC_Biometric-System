"""Requested leave period computation, not a grant of entitlement.

Form No. 6 (2020), CSC MC 05 s. 2021, RA 11210, RA 11861 and MC 02/16
s. 2012. See docs/leave-policy-reference.md. Office calendar overrides
take precedence. The standard Mon-Fri schedule is a pilot assumption.
"""
from datetime import date, datetime, timedelta, timezone
from app.holidays import national_holiday, VERIFIED_YEARS, PROVISIONAL_YEARS, planning_holiday

VERSION = "2026-12-04-v4"
# New-request validation is deliberately separate from historical computation.
# A calculated request is not an HR entitlement or a certified credit balance.
# Date-derived candidates, not proof of the employee's entitlement or allocation.
MATERNITY_BASES = {
    "105-day entitlement": 105,
    "120-day solo parent entitlement": 120,
    "60-day entitlement": 60,
    "30-day extension": 30,
    "Other HR-verified arrangement": None,
}
MATERNITY_KINDS = {
    "105-day entitlement": "live",
    "120-day solo parent entitlement": "solo",
    "60-day entitlement": "loss",
    "30-day extension": "extension",
    "Other HR-verified arrangement": "exception",
}
STRICT_WORK_LIMITS = {"Paternity Leave": 7, "Special Privilege Leave": 3,
                      "Solo Parent Leave": 7}
VALIDATION_VERSION = "2026-12-07-v8"

# CSC MC 21, s. 2004 uses unspecified months. The standard planning
# conversion is 30 days per month (EO 292, Book I, Sec. 31).
# The signed contract and HR verification remain the authority for the grant.
STUDY_LIMITS = {"Completion of Master's Degree": 120, "BAR/Board Examination Review": 180}

def validate_study_period(start,end,session,purpose):
    limit=STUDY_LIMITS.get(purpose)
    if limit is None:
        raise ValueError("Select the purpose of Study Leave.")
    if session!="full":
        raise ValueError("Study Leave is filed in full days under the contract in this pilot.")
    if not 1<=(end-start).days+1<=limit:
        raise ValueError(f"Study Leave for this purpose allows up to {limit//30} months ({limit} calendar days under the standard computation).")
    return limit

def sick_document_requirements(start, end, filed_on, session="full"):
    """Form 6 and Sec. 34: separate document thresholds from chargeable days."""
    days = (end - start).days + 1
    requirements = []
    if session != "full":
        requirements.append("Medical certificate for health-related partial-day absence")
    elif filed_on < start:
        requirements.append("Medical certificate for advance Sick Leave")
    elif days > 5:
        requirements.append("Medical certificate (or affidavit if no medical consultation)")
    if days >= 30:
        requirements.append("Clearance for money, property and work-related accountabilities")
    return requirements


def validate_new_request(leave_type, start, end, session, calculation, detail_option="", allocated_days=0, filed_on=None):
    """Validate dates without guessing eligibility or granting credits."""
    if not 0 <= allocated_days <= 7:
        raise ValueError("Allocated maternity leave must be between 0 and 7 days.")
    if leave_type != "Maternity Leave" and allocated_days:
        raise ValueError("Allocation applies only to maternity leave.")
    if leave_type == "Mandatory/Forced Leave":
        if start.year != end.year:
            raise ValueError("File mandatory leave separately for each calendar year.")
        if session != "full":
            raise ValueError("Mandatory/Forced Leave is filed in full working days in this pilot. Use Vacation Leave for half-day requests.")
        if calculation.get("working_days") is not None and calculation["working_days"] > 5:
            calculation["warnings"].append("Five working days is the annual mandatory requirement, not a vacation leave ceiling. HR must verify ordinary vacation leave classification for excess days.")
    if leave_type in ("Mandatory/Forced Leave","Paternity Leave","Solo Parent Leave","Special Privilege Leave","Wellness Leave","Special Emergency (Calamity) Leave"):
        dates=calculation.get("chargeable_dates") or []
        if start.isoformat() not in dates or end.isoformat() not in dates:
            raise ValueError("Select working dates for the start and end of this leave. Non-working dates within the period are excluded from the charge.")
    if leave_type == "Special Privilege Leave":
        if start.year != end.year:
            raise ValueError("File Special Privilege Leave separately for each calendar year.")
        if session != "full":
            raise ValueError("Special Privilege Leave is filed in full working days in this pilot.")
        filed_on = filed_on or datetime.now(timezone(timedelta(hours=8))).date()
        if (start-filed_on).days < 7:
            calculation["warnings"].append("Filed less than seven days in advance. HR verifies prior approval or the applicable emergency exception.")
        if detail_option == "Abroad":
            calculation["warnings"].append("Secure the applicable travel authority before departure.")
    if leave_type == "Vacation Leave":
        filed_on = filed_on or datetime.now(timezone(timedelta(hours=8))).date()
        if (start-filed_on).days < 5:
            calculation["warnings"].append("Filed less than five days in advance; subject to HR review.")
        if detail_option == "Abroad":
            calculation["warnings"].append("Secure the applicable travel authority before departure.")
        if calculation["calendar_days"] >= 30:
            calculation["warnings"] = [w for w in calculation["warnings"]
                if w != "Check the applicable clearance requirements on the original form."]
            calculation["warnings"].append("Submit clearance for money, property and work-related accountabilities.")
        if calculation.get("compressed_workweek"):
            calculation["warnings"].append("For the approved compressed workweek, HR must verify the 1.25 credits per full workday and schedule exceptions.")
    if leave_type == "Sick Leave":
        filed_on = filed_on or datetime.now(timezone(timedelta(hours=8))).date()
        requirements = sick_document_requirements(start, end, filed_on, session)
        calculation["document_requirements"] = requirements
        calculation["instruction"] = ("Notify your supervisor; HR verifies health-related partial-day attendance and credit treatment." if session != "full" else "File immediately upon return; notify your supervisor of the absence.")
        if session != "full":
            calculation["warnings"].append("Half-day absence remains subject to applicable tardiness or undertime rules; HR must verify the chargeable duration.")
        calculation["warnings"] = [w for w in calculation["warnings"]
            if w != "Check the applicable clearance requirements on the original form."]
        calculation["warnings"].extend("Submit " + item[0].lower() + item[1:] + " to HR." for item in requirements)
    if leave_type == "Maternity Leave":
        days = calculation["calendar_days"]
        filed_on = filed_on or datetime.now(timezone(timedelta(hours=8))).date()
        # Filing time is not proof of the date of notice. Never block entitlement.
        # Short requests may be extensions, which have a separate notice rule.
        if days > 30 and (start-filed_on).days < 30:
            calculation["warnings"].append("Filing is less than 30 days before the leave starts. HR may verify prior notice when applicable.")
        # Keep support for earlier clients, but do not require classification.
        if detail_option:
            if detail_option not in MATERNITY_BASES:
                raise ValueError("Invalid maternity leave option.")
            base = MATERNITY_BASES[detail_option]
            if allocated_days and base not in (105,120):
                raise ValueError("Allocation applies to live childbirth.")
            if detail_option == "30-day extension":
                if not 1 <= days <= 30:
                    raise ValueError("Select an extension of 1 to 30 calendar days.")
            elif base is not None and days != base-allocated_days:
                raise ValueError(f"Select exactly {base-allocated_days} calendar days for this maternity leave option.")
        candidates = [(base,base-days) for base in (105,120) if 0 <= base-days <= 7]
        standard = 1<=days<=30 or days==60 or bool(candidates)
        calculation["warnings"] = [w for w in calculation["warnings"]
            if not w.startswith("The requested period is not a standard full maternity period")]
        if not standard:
            # Preserve access to legitimate nonstandard arrangements, including
            # remaining benefits and agency-specific cases. Never auto-certify.
            calculation["warnings"].append("Nonstandard maternity duration requires HR verification.")
        elif not detail_option and candidates and candidates[0][1]:
            calculation["warnings"].append("If the reduced period is due to allocation, submit Form 6a for HR verification.")
        if 1<=days<=30 and not detail_option:
            calculation["warnings"].append("A short maternity period requires verification of an authorized extension or exceptional case.")
        if detail_option=="30-day extension":
            calculation["warnings"].append("Submit the written extension notice or applicable emergency documentation to HR.")
        if detail_option:
            calculation["maternity_basis"] = detail_option
            calculation["allocated_days"] = allocated_days
            calculation["maternity_declared"] = {
                "kind": MATERNITY_KINDS[detail_option],
                "allocated_days": allocated_days,
                "calendar_days": days,
            }
        elif candidates:
            calculation["possible_maternity_base"] = candidates[0][0]
            calculation["possible_allocated_days"] = candidates[0][1]
    if leave_type == "Special Emergency (Calamity) Leave":
        if session!="full":
            raise ValueError("Special Emergency Leave is filed in full working days in this pilot.")
        if start.year!=end.year:
            raise ValueError("File Special Emergency Leave separately for each calendar year.")
        if calculation.get("working_days_estimate",0)>5:
            raise ValueError("Standard Special Emergency Leave allows up to five (5) working days annually. Contact HR for authorized extensions.")
    if leave_type == "Wellness Leave":
        if session!="full":
            raise ValueError("Wellness Leave is filed in full working days in this pilot.")
        if start.year < 2026:
            raise ValueError("Wellness Leave policy is effective January 1, 2026.")
        if start.year != end.year:
            raise ValueError("File Wellness Leave separately for each calendar year.")
        if calculation["working_days_estimate"] > 3:
            count=calculation["working_days_estimate"]
            raise ValueError(f"Wellness Leave period limit: {count:g} working days selected. Choose up to three (3) working days for this application.")
        filed_on = filed_on or datetime.now(timezone(timedelta(hours=8))).date()
        if (start-filed_on).days < 5:
            calculation["warnings"].append("File five days ahead; emergency filings require HR review upon return.")
    if leave_type == "Allocated Maternity Leave":
        calculation["allocation_claim"] = True
        calculation["warnings"].append("HR must verify the approved Form 6a, remaining allocated days and applicable counting basis; maximum seven days in total per allocation.")
        if session!="full":
            raise ValueError("Allocated maternity leave must be filed as full days.")
        # The signed Form 6a establishes the counting basis; validate the
        # aggregate cap during HR verification, not from a guessed calendar.
        if calculation["working_days"] is not None and calculation["working_days"] > 7:
            calculation["warnings"].append("Ordinary allocation is limited to seven days; exceptional remaining-benefit claims require HR reconciliation.")
    if leave_type == "Adoption Leave":
        if session != "full":
            raise ValueError("The digital Adoption Leave pilot accepts full-day periods. Coordinate other authorized arrangements with HR.")
        if not calculation.get("chargeable_dates"):
            raise ValueError("Select a period containing scheduled working days.")
        calculation["adoption_verified"] = False
    if leave_type == "Paternity Leave" and session != "full":
        raise ValueError("Paternity Leave in this pilot is filed as full working days. Contact HR for other arrangements.")
    if leave_type=="Study Leave":
        limit=validate_study_period(start,end,session,detail_option)
        if calculation.get("working_days_estimate",0)<=0:
            raise ValueError("Select a period containing scheduled working days.")
        calculation["study_max_calendar_days"]=limit
        calculation["summary_label"]="Calendar duration"
        calculation["warnings"]=[w for w in calculation["warnings"] if w!="The selected date span is not an entitlement calculation. HR must verify the applicable leave period and chargeable days."]
    if leave_type=="Special Leave Benefits for Women":
        if session!="full":
            raise ValueError("Select a continuous full-day recovery period. Refer exceptional arrangements to HR.")
        if (end-start).days+1>60:
            raise ValueError("Special Leave Benefits for Women allows up to sixty (60) calendar days per year. File additional medically required recovery under the applicable earned leave.")
        calculation["summary_label"]="Calendar duration"
        calculation["summary_days"]=(end-start).days+1
        calculation["warnings"]=[w for w in calculation["warnings"] if w!="The selected date span is not an entitlement calculation. HR must verify the applicable leave period and chargeable days."]
    if leave_type=="10-Day VAWC Leave":
        if session!="full":
            raise ValueError("VAWC Leave is filed in full working days in this pilot. Contact authorized HR for exceptional arrangements.")
        if not calculation.get("chargeable_dates"):
            raise ValueError("Select a period containing scheduled working days. Contact authorized HR for exceptional arrangements.")
        calculation["vawc_entitlement_verified"]=False
        if calculation.get("working_days_estimate",0)>10:
            calculation["warnings"].append("Requests beyond ten (10) paid days require confidential verification of authorized extension and pay treatment.")
    working = calculation["working_days"]
    if calculation["mode"] == "working" and working == 0:
        raise ValueError("Select a period with at least one scheduled working day.")
    cap = STRICT_WORK_LIMITS.get(leave_type)
    if cap is not None and working is not None and working > cap:
        raise ValueError(f"{leave_type} allows up to {cap} working days per standard request.")
    calculation["version"] = VALIDATION_VERSION
    return calculation

WORK_LIMITS = {
    "Paternity Leave": 7, "Special Privilege Leave": 3,
    "Solo Parent Leave": 7, "Special Emergency (Calamity) Leave": 5,
}
RULES = {
    "Wellness Leave": ("working", "HR verifies authorized entitlement and remaining days. Non-cumulative and non-commutable."),
    "Vacation Leave": ("working", "Vacation leave credits require HR certification."),
    "Mandatory/Forced Leave": ("working", "Five annual forced-leave days; verify prior vacation leave and applicable exceptions."),
    "Sick Leave": ("working", "File on return; advance filing or leave over five days requires applicable medical evidence."),
    "Maternity Leave": ("calendar", "Continuous calendar period; HR verifies the applicable 105/60-day benefit, allocation or extension."),
    "Allocated Maternity Leave": ("review", "Allocated leave is separate from paternity leave; verify the approved notice and requested dates."),
    "Paternity Leave": ("working", "Seven working days per eligible delivery; HR verifies eligibility and prior availment."),
    "Special Privilege Leave": ("working", "Three days annually; file one week ahead except emergencies."),
    "Solo Parent Leave": ("working", "Up to seven working days annually; valid SPIC and applicable service requirement."),
    "Study Leave": ("review", "HR verifies eligibility and the signed study leave contract."),
    "10-Day VAWC Leave": ("working", "Estimated scheduled working days only. HR privately verifies entitlement, any authorized extension and the applicable counting basis."),
    "Rehabilitation Privilege": ("review", "Up to six months; verify the medically supported rehabilitation period."),
    "Special Leave Benefits for Women": ("review", "Up to two months; verify eligible recovery period and medical requirements."),
    "Special Emergency (Calamity) Leave": ("working", "Up to five working days annually; verify the calamity and 30-day availment window."),
    "Adoption Leave": ("review", "Case-based paid benefit. HR verifies the applicable adoption authority, eligible claimant, authorized period and earlier availments."),
    "Others": ("review", "HR identifies the applicable policy and approved computation."),
}

def compute_period(leave_type, start, end, session="full", overrides=None, work_rules=None, employee_code=None, synced_dates=None, announced_years=None, provisional_years=None):
    if leave_type not in RULES:
        raise ValueError("Select a leave type.")
    if not 2000 <= start.year <= end.year <= 2100 or not 0 <= (end-start).days <= 365:
        raise ValueError("Select a valid inclusive period of up to 366 days.")
    if session not in ("full","am","pm") or (session != "full" and start != end and leave_type != "Rehabilitation Privilege"):
        raise ValueError("Half-day applications must cover one date.")
    mode, instruction = RULES[leave_type]
    if mode == "calendar" and session != "full":
        raise ValueError("Maternity leave uses continuous full calendar days.")
    overrides = overrides or {}
    synced_dates = synced_dates or {}
    announced_years = VERIFIED_YEARS if announced_years is None else announced_years
    provisional_years = PROVISIONAL_YEARS if provisional_years is None else provisional_years
    def holiday_at(key):
        return synced_dates.get(key,national_holiday(key))
    calendar_days = (end-start).days+1
    factor = 1 if session == "full" else .5
    working = 0
    chargeable_dates = []
    unknown = set()
    provisional = set()
    excluded = []
    arrangement_days = []
    compressed_workweek = False
    vl_charge_minutes = 0
    fl_schedule_uncertain = False
    from app.work_calendar import work_plan, applicable, minute
    for i in range(calendar_days):
        d = start+timedelta(days=i)
        key = d.isoformat()
        if key in overrides:
            holiday = overrides[key]
        elif d.year in announced_years:
            holiday = holiday_at(key)
            if d.year in provisional_years:
                provisional.add(d.year)
        else:
            unknown.add(d.year)
            holiday = synced_dates.get(key,planning_holiday(d))
        plan = work_plan(work_rules or [],employee_code,d,bool(holiday))
        if leave_type in ("Vacation Leave","Mandatory/Forced Leave") and plan["modified"]:
            schedules = [r["config"] for r in (work_rules or []) if r["kind"]=="schedule" and applicable(r,employee_code,d)]
            if schedules:
                cfg = schedules[-1]
                daily = minute(cfg["break_start"])-minute(cfg["work_start"])+minute(cfg["work_end"])-minute(cfg["break_end"])
                compressed_workweek = compressed_workweek or (len(cfg["weekdays"])==4 and daily==600)
        if leave_type in ("Vacation Leave","Mandatory/Forced Leave") and not holiday and plan["required_minutes"]:
            scheduled_minutes = sum(b-a for a,b in plan["scheduled"])
            if plan["suspended_minutes"] or scheduled_minutes not in (480,600):
                fl_schedule_uncertain = True
            if scheduled_minutes == 600:
                # A holiday/suspension on the CWW non-workday can require a
                # prospective schedule reversion. Require recorded verification.
                fl_schedule_uncertain = fl_schedule_uncertain or d < date(2026,3,6)
                for offset in range(5):
                    week_day=d-timedelta(days=d.weekday())+timedelta(days=offset)
                    week_key=week_day.isoformat()
                    week_holiday=overrides.get(week_key,holiday_at(week_key))
                    week_plan=work_plan(work_rules or [],employee_code,week_day,False)
                    if not week_plan["scheduled"] and (week_holiday or any(r["kind"]=="suspension" and applicable(r,employee_code,week_day) for r in (work_rules or []))):
                        fl_schedule_uncertain=True
            if session=="full":
                vl_charge_minutes+=scheduled_minutes
            else:
                vl_charge_minutes+=sum(max(0,min(b,720 if session=="am" else 1440)-max(a,0 if session=="am" else 780)) for a,b in plan["scheduled"])
        # Only date-level planning counts; partial suspensions do not invent fractional credit deductions.
        if plan["modified"] or plan["suspended_minutes"]:
            arrangement_days.append(key)
        if holiday:
            excluded.append(key)
        elif plan["required_minutes"]:
            if session=="full" or any(a<720 for a,b in plan["required"]) and session=="am" or any(b>780 for a,b in plan["required"]) and session=="pm":
                working += 1
                chargeable_dates.append(key)
    estimate = working*factor
    working = None if unknown else estimate
    warnings = []
    if unknown:
        warnings.append("Working-day estimate uses recurring holidays; official calendar pending ("+", ".join(map(str,sorted(unknown)))+").")
    elif provisional:
        warnings.append("Working-day estimate uses announced holidays; later proclamations may change it.")
    if arrangement_days:
        warnings.append("Work calendar changes affect this period; HR must verify chargeable leave days.")
    if working == 0:
        warnings.append("No scheduled working days in this period under the standard office calendar; verify the employee's schedule.")
    cap = WORK_LIMITS.get(leave_type)
    if cap is not None and working is not None and working > cap:
        warnings.append(f"Requested working days exceed the usual {cap}-day limit. HR must verify entitlement or correct the application.")
    if mode == "calendar":
        warnings.append("Maternity duration includes weekends and holidays; Section 6.C retains the scheduled working-day count, not the statutory calendar-day benefit. HR must confirm the applicable period and form convention.")
        if calendar_days not in (30,60,105,120,135,150):
            warnings.append("The requested period is not a standard full maternity period; HR must verify allocation, extension or other applicable circumstances.")
    if mode == "review":
        warnings.append("The selected date span is not an entitlement calculation. HR must verify the applicable leave period and chargeable days.")
    if calendar_days >= 30:
        warnings.append("Check the applicable clearance requirements on the original form.")
    return {"version":VERSION,"mode":mode,"working_days":working,
            "working_days_estimate":estimate,"working_days_provisional":bool(unknown or provisional),
            "compressed_workweek":compressed_workweek,
            "fl_schedule_uncertain":fl_schedule_uncertain,
            "vl_charge_estimate":round(vl_charge_minutes/480,3) if leave_type in ("Vacation Leave","Mandatory/Forced Leave") and not (unknown or provisional or fl_schedule_uncertain) else None,
            "calendar_days":calendar_days,"chargeable_dates":chargeable_dates,"summary_days":calendar_days if mode!="working" else estimate,
            "summary_label":("Estimated working days" if unknown or provisional else "Working days") if mode=="working" else "Calendar duration" if mode=="calendar" else "Selected calendar days",
            "instruction":instruction,"warnings":warnings,"excluded_holidays":excluded}

def form_working_dates(leave_type, start, end, session, calculation):
    """Exact originally filed work dates for short, working-day entitlements.
    
    Keep continuous medical/other periods, unverified calendars and legacy
    records unchanged. Never substitute actual utilization for filed dates.
    """
    caps={"Wellness Leave":3,"Special Privilege Leave":3,
          "Paternity Leave":7,"Solo Parent Leave":7,"Special Emergency (Calamity) Leave":5}
    calc=calculation or {}
    cap=caps.get(leave_type)
    if not cap or calc.get("mode")!="working" or calc.get("working_days_provisional",True) or calc.get("requires_correction"):
        return None
    dates=calc.get("chargeable_dates")
    if not isinstance(dates,list) or not 0<len(dates)<=cap:
        return None
    try:
        unique=sorted(set(dates))
        if len(unique)!=len(dates) or any(not start<=date.fromisoformat(d).isoformat()<=end for d in unique):
            return None
        if session not in ("full","am","pm") or calc.get("working_days")!=len(unique)*(1 if session=="full" else .5):
            return None
    except (TypeError,ValueError):
        return None
    return unique


def compute_from_calendar(con, leave_type, start, end, session, employee_code=None):
    week_start=start-timedelta(days=start.weekday())
    week_end=end+timedelta(days=6-end.weekday())
    overrides = {r[0]:r[1] for r in con.execute(
        "SELECT attendance_date,holiday_name FROM attendance_calendar WHERE attendance_date BETWEEN ? AND ?",
        (week_start.isoformat(),week_end.isoformat()))}
    from app.work_calendar import load_rules
    rules = load_rules(con,week_start.isoformat(),(week_end+timedelta(days=1)).isoformat()) if employee_code is not None else []
    from app.holiday_sync import cached_calendar
    synced,announced,provisional = cached_calendar(con,week_start.isoformat(),week_end.isoformat())
    return compute_period(leave_type,start,end,session,overrides,rules,employee_code,synced,announced,provisional)
