"""Rehabilitation is a paid medical privilege, not an annual credit bucket."""
from datetime import date
import pytest
from pydantic import ValidationError
from fastapi import HTTPException
from app import leave_management as lm
from app.leave_credits import TYPE_BUCKET

def test_rehabilitation_date_sanity_and_outer_duration_bound():
    incident=date(2026,11,1)
    lm.validate_rehabilitation_dates(incident,date(2027,4,30),"full",incident,today=date(2026,12,14))
    lm.validate_rehabilitation_dates(incident,incident,"am",incident,today=date(2026,12,14))
    for first,last,session,accident in [
        (incident,incident,"full",None),
        (incident,incident,"full",date(2026,11,2)),
        (date(2027,1,1),date(2027,1,2),"full",date(2027,1,1)),
        (incident,date(2027,7,1),"full",incident),
        (incident,date(2026,11,2),"am",incident),
    ]:
        with pytest.raises(ValueError):
            lm.validate_rehabilitation_dates(first,last,session,accident,today=date(2026,12,14))

def test_rehabilitation_input_isolation_and_commutation():
    base=dict(leave_type="Rehabilitation Privilege",start_date="2025-11-03",
              end_date="2025-11-04",rehabilitation_accident_date="2025-11-01")
    assert lm.LeaveInput(**base).rehabilitation_accident_date==date(2025,11,1)
    for values in [dict(base,commutation="requested"),dict(base,rehabilitation_accident_date=None),
                   dict(base,leave_type="Sick Leave",detail_option="Out Patient",details="Synthetic")]:
        with pytest.raises(ValidationError):
            lm.LeaveInput(**values)
    assert "Rehabilitation Privilege" in lm.allowed_leave_types("Permanent")
    for category in ("COS","GIP","OJT"):
        assert "Rehabilitation Privilege" not in lm.allowed_leave_types(category)
    assert "Rehabilitation Privilege" not in TYPE_BUCKET

def test_rehabilitation_late_filing_advisory_not_automatic_rejection(monkeypatch):
    monkeypatch.setattr(lm,"compute_from_calendar",lambda *a,**k:{"chargeable_dates":["2025-11-10"],"warnings":[]})
    accident=date(2025,11,1)
    calc=lm.rehabilitation_calculation(None,"synthetic",date(2025,11,10),date(2025,11,10),"full",accident,filed_on=date(2025,11,10))
    assert calc["rehabilitation_late_filing"]
    assert not calc["rehabilitation_verified"]
    assert calc["rehabilitation_no_credit_accrual"]
    assert any("justified delay" in w for w in calc["warnings"])

def test_rehabilitation_supporting_requirements():
    requirements=" ".join(lm.sick_requirements_for_row({"leave_type":"Rehabilitation Privilege"})).lower()
    for term in ("agency-head","government physician","six-month","justified delay","monthly medical monitoring","non-accrual"):
        assert term in requirements

def test_rehabilitation_completion_tracks_only_verified_absence(monkeypatch):
    row={"leave_type":"Rehabilitation Privilege","employee_code":"synthetic","session":"full"}
    saved={"rehabilitation_verified":True,"chargeable_dates":["2025-11-03","2025-11-04"],"working_days":2}
    monkeypatch.setattr(lm,"verify_rehabilitation",lambda *a:saved)
    monkeypatch.setattr(lm,"sick_attendance_conflicts",lambda *a:{})
    payload=lm.LeaveReview(action="confirm_utilization",utilization_verified=True,actual_dates=["2025-11-04"])
    actual=lm.complete_rehabilitation(None,row,saved,payload)
    assert actual["verified_utilization_dates"]==["2025-11-04"]
    assert actual["verified_utilization_days"]==1
    assert actual["rehabilitation_nonaccrual_dates"]==["2025-11-04"]
    for dates in ([],["2025-11-05"],["2025-11-03","2025-11-03"]):
        with pytest.raises(HTTPException):
            lm.complete_rehabilitation(None,row,saved,lm.LeaveReview(action="confirm_utilization",utilization_verified=True,actual_dates=dates))
    with pytest.raises(HTTPException):
        lm.complete_rehabilitation(None,row,dict(saved,rehabilitation_verified=False),payload)
    with pytest.raises(HTTPException):
        lm.complete_rehabilitation(None,row,saved,lm.LeaveReview(action="confirm_utilization",utilization_verified=True,authorized_unpaid_days=1))
