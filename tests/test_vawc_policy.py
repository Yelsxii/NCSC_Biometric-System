"""Policy safeguards for confidential VAWC leave. No real employee or case records."""
from datetime import date
import pytest
from pydantic import ValidationError
from fastapi import HTTPException
from app.leave_management import LeaveInput, sick_requirements_for_row, require_vawc_accounting

def filing(**overrides):
    payload=dict(leave_type="10-Day VAWC Leave",start_date="2026-12-01",
                 end_date="2026-12-03",session="full",commutation="not_requested")
    payload.update(overrides)
    return LeaveInput(**payload)

def test_vawc_retrospective_and_extension_are_not_blanket_rejected():
    assert filing().start_date==date(2026,12,1)
    assert filing(end_date="2026-12-17").end_date==date(2026,12,17)

def test_vawc_new_application_cannot_commute_or_store_case_narrative():
    with pytest.raises(ValidationError,match="non-commutable"):
        filing(commutation="requested")
    with pytest.raises(ValidationError,match="privately"):
        filing(details="Fictional confidential case narrative")
    assert filing().details==""

def test_vawc_requirements_verify_eligibility_evidence_and_pay_treatment():
    row={"leave_type":"10-Day VAWC Leave","start_date":"2026-12-01","end_date":"2026-12-03"}
    requirements=" ".join(sick_requirements_for_row(row)).lower()
    for term in ("eligibility","prior availments","remaining paid entitlement","protection order","certification","police report","medical certificate","supervisor","extension","unpaid"):
        assert term in requirements
    assert any("Clearance" in r for r in sick_requirements_for_row(dict(row,end_date="2026-12-30")))

def test_vawc_privacy_rule_does_not_override_other_leave_details():
    regular=LeaveInput(leave_type="Vacation Leave",start_date="2026-12-01",end_date="2026-12-03",
                       detail_option="Within the Philippines",details="Fictional domestic trip")
    assert regular.details=="Fictional domestic trip"


def test_vawc_generic_accounting_cannot_record_false_completion_or_reversal():
    row={"leave_type":"10-Day VAWC Leave"}
    for action in ("confirm_utilization","void_completed_leave"):
        with pytest.raises(HTTPException,match="reconciliation") as exc:
            require_vawc_accounting(row,action)
        assert exc.value.status_code==409
    for action in ("record_approved","defer_leave","approve_cancellation","decline_void"):
        require_vawc_accounting(row,action)
    for action in ("confirm_utilization","void_completed_leave"):
        require_vawc_accounting({"leave_type":"Wellness Leave"},action)
