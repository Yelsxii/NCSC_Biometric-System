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
