from datetime import date
import pytest
from app.leave_computation import compute_period, RULES

def calc(kind,start,end,session="full",overrides=None):
    return compute_period(kind,date.fromisoformat(start),date.fromisoformat(end),session,overrides)

def test_weekend_and_holiday():
    r=calc("Vacation Leave","2026-12-23","2026-12-28")
    assert r["working_days"]==2
    assert r["calendar_days"]==6
    assert r["excluded_holidays"]==["2026-12-24","2026-12-25"]

def test_override_and_fraction():
    assert calc("Sick Leave","2026-12-08","2026-12-08","am",{"2026-12-08":""})["working_days"]==.5
    assert calc("Vacation Leave","2026-12-09","2026-12-09",overrides={"2026-12-09":"Local holiday"})["working_days"]==0

def test_maternity():
    r=calc("Maternity Leave","2026-12-19","2026-12-23")
    assert r["summary_days"]==5 and r["working_days"]==3
    with pytest.raises(ValueError):
        calc("Maternity Leave","2026-12-21","2026-12-21","am")

def test_unverified_calendar():
    r=calc("Vacation Leave","2030-01-01","2030-01-03")
    assert r["working_days"] is None and r["warnings"]

def test_all_types():
    for kind in RULES:
        r=calc(kind,"2026-12-09","2026-12-11")
        assert r["working_days"]==3 and r["calendar_days"]==3

def test_limit_advisory():
    r=calc("Special Privilege Leave","2026-12-14","2026-12-18")
    assert r["working_days"]==5 and any("limit" in w for w in r["warnings"])

@pytest.mark.parametrize("kind",["Mandatory/Forced Leave","Paternity Leave","Solo Parent Leave","Wellness Leave","Special Privilege Leave"])
def test_working_date_boundaries_exclude_nonworking_endpoints(kind):
    from app.leave_computation import validate_new_request
    start,end=date(2026,12,11),date(2026,12,15)
    result=calc(kind,start.isoformat(),end.isoformat())
    valid=validate_new_request(kind,start,end,"full",result)
    assert valid["chargeable_dates"]==["2026-12-11","2026-12-14","2026-12-15"]
    assert valid["working_days"]==3
    weekend=date(2026,12,12)
    with pytest.raises(ValueError,match="Select working dates"):
        validate_new_request(kind,weekend,end,"full",calc(kind,weekend.isoformat(),end.isoformat()))
    holiday=date(2026,12,15)
    with pytest.raises(ValueError,match="Select working dates"):
        validate_new_request(kind,start,holiday,"full",calc(kind,start.isoformat(),holiday.isoformat(),overrides={holiday.isoformat():"Local holiday"}))

@pytest.mark.parametrize("kind",["Wellness Leave","Special Privilege Leave","Paternity Leave","Solo Parent Leave"])
def test_form_exact_working_dates(kind):
    from app.leave_computation import form_working_dates
    from app.leave_print import intermittent_date_text
    start,end="2026-12-11","2026-12-15"
    result=calc(kind,start,end)
    selected=form_working_dates(kind,start,end,"full",result)
    assert selected==["2026-12-11","2026-12-14","2026-12-15"]
    assert intermittent_date_text(selected)=="Dec 11, 14-15, 2026"
    assert form_working_dates(kind,start,end,"full",dict(result,working_days_provisional=True)) is None
    assert form_working_dates(kind,start,end,"full",dict(result,verified_utilization_dates=selected[:1]))==selected


def test_form_continuous_periods_unchanged():
    from app.leave_computation import form_working_dates
    for kind in ("Maternity Leave","Vacation Leave","Sick Leave","Mandatory/Forced Leave"):
        start,end="2026-12-11","2026-12-15"
        assert form_working_dates(kind,start,end,"full",calc(kind,start,end)) is None
