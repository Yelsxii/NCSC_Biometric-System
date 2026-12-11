"""Policy safeguards for confidential VAWC leave. No real employee or case records."""
from datetime import date
import pytest
from pydantic import ValidationError
from fastapi import HTTPException
from app.leave_management import LeaveInput, sick_requirements_for_row, require_vawc_accounting, vawc_exact_calculation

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


def test_intermittent_vawc_dates_require_unique_matching_full_dates():
    assert filing(vawc_dates=["2026-12-01","2026-12-03"]).vawc_dates == [date(2026,12,1),date(2026,12,3)]
    for dates in ([],["2026-12-01","2026-12-01","2026-12-03"],["2026-12-02","2026-12-03"]):
        with pytest.raises(ValidationError):
            filing(vawc_dates=dates)
    with pytest.raises(ValidationError):
        filing(leave_type="Wellness Leave",vawc_dates=["2026-12-01","2026-12-03"])
    with pytest.raises(ValidationError):
        filing(session="am",vawc_dates=["2026-12-01","2026-12-03"])


def test_vawc_exact_dates_do_not_count_unselected_days(monkeypatch):
    def calendar(*args):
        return dict(mode="working",chargeable_dates=["2026-12-01","2026-12-02","2026-12-03"],
                    working_days=3,working_days_estimate=3,working_days_provisional=False,warnings=[])
    monkeypatch.setattr("app.leave_management.compute_from_calendar",calendar)
    first,last=date(2026,12,1),date(2026,12,3)
    result=vawc_exact_calculation(None,"fictional",first,last,"full",[first,last])
    assert result["working_days"]==2
    assert result["chargeable_dates"]==["2026-12-01","2026-12-03"]
    assert result["vawc_entitlement_verified"] is False
    with pytest.raises(ValueError,match="scheduled working dates"):
        vawc_exact_calculation(None,"fictional",first,date(2026,12,5),"full",[first,date(2026,12,5)])


def test_vawc_same_entitlement_spans_years_and_releases_cancelled():
    import sqlite3, json
    from app.leave_management import vawc_record_context
    con=sqlite3.connect(":memory:")
    con.row_factory=sqlite3.Row
    con.executescript("""
        CREATE TABLE leave_applications(reference TEXT, employee_code TEXT, leave_type TEXT,
            status TEXT, session TEXT, start_date TEXT, end_date TEXT);
        CREATE TABLE leave_computations(reference TEXT, calculation_json TEXT);
        CREATE TABLE leave_application_events(reference TEXT, action TEXT);
    """)
    def add(ref,status,dates,verified=False):
        con.execute("INSERT INTO leave_applications VALUES(?,?,?,?,?,?,?)",
                    (ref,"fictional","10-Day VAWC Leave",status,"full",dates[0],dates[-1]))
        calc=dict(mode="working",working_days_provisional=False,chargeable_dates=dates)
        if verified:
            calc.update(vawc_entitlement_verified=True,verified_utilization_dates=dates)
            con.execute("INSERT INTO leave_application_events VALUES(?,?)",(ref,"utilization_confirmed"))
        con.execute("INSERT INTO leave_computations VALUES(?,?)",(ref,json.dumps(calc)))
    add("one","pending",["2026-12-29","2027-01-04"])
    add("two","approval_recorded",["2026-12-01"],True)
    add("three","cancelled",["2026-12-02"])
    ctx=vawc_record_context(con,"fictional")
    assert (ctx["used"],ctx["reserved"],ctx["remaining"])==(1,2,7)
    assert not ctx["verified"]
    assert ctx["scope"]=="same_entitlement_estimate"
    assert "annual_limit" not in ctx
    con.execute("UPDATE leave_applications SET status='deferred' WHERE reference='one'")
    assert vawc_record_context(con,"fictional")["remaining"]==9
    add("four","approval_recorded",["2027-01-04","2027-01-05","2027-01-06"],True)
    assert vawc_record_context(con,"fictional")["remaining"]==6
    add("five","approval_recorded",["2027-02-01","2027-02-02","2027-02-03","2027-02-04","2027-02-05","2027-02-08","2027-02-09"],True)
    assert vawc_record_context(con,"fictional")["needs_reconciliation"]
    assert vawc_record_context(con,"fictional")["remaining"] is None
    con.execute("UPDATE leave_applications SET status='cancelled' WHERE reference='five'")
    con.execute("UPDATE leave_computations SET calculation_json='{}' WHERE reference='two'")
    assert vawc_record_context(con,"fictional")["remaining"] is None


def test_vawc_basic_completion_only_uses_actual_verified_dates(monkeypatch):
    from app.leave_management import complete_vawc, LeaveReview
    dates=["2026-12-01","2026-12-03"]
    row={"leave_type":"10-Day VAWC Leave","reference":"fictional","session":"full"}
    calc={"vawc_entitlement_verified":True,"vawc_paid_basis":"basic","chargeable_dates":dates}
    monkeypatch.setattr("app.leave_management.vawc_basic_calculation",lambda *args: calc)
    monkeypatch.setattr("app.leave_management.sick_attendance_conflicts",lambda *args: {})
    actual=LeaveReview(action="confirm_utilization",utilization_verified=True,actual_dates=["2026-12-03"])
    result=complete_vawc(None,row,calc,actual)
    assert result["verified_utilization_dates"]==["2026-12-03"]
    assert result["verified_utilization_days"]==1
    assert result["chargeable_dates"]==dates
    for selected in ([],["2026-12-02"],["2026-12-03","2026-12-03"]):
        with pytest.raises(HTTPException):
            complete_vawc(None,row,calc,LeaveReview(action="confirm_utilization",utilization_verified=True,actual_dates=selected))
    monkeypatch.setattr("app.leave_management.sick_attendance_conflicts",lambda *args: {"2026-12-03":["Biometric punches"]})
    with pytest.raises(HTTPException,match="Attendance evidence conflicts"):
        complete_vawc(None,row,calc,actual)


@pytest.mark.parametrize("session", ["am","pm"])
def test_vawc_full_day_pilot_validation(session):
    with pytest.raises(ValidationError,match="full working days"):
        filing(session=session)
    from app.leave_computation import validate_new_request
    with pytest.raises(ValueError,match="full working days"):
        validate_new_request("10-Day VAWC Leave",date(2026,12,1),date(2026,12,1),session,
                             {"chargeable_dates":["2026-12-01"],"working_days":.5,"working_days_estimate":.5,"warnings":[]})


def test_vawc_extension_plan_and_actual_dates(monkeypatch):
    from app.leave_management import vawc_basic_calculation, complete_vawc, LeaveReview
    dates=["2026-12-29","2027-01-04","2027-01-05"]
    row={"leave_type":"10-Day VAWC Leave","reference":"fictional","employee_code":"fictional",
         "session":"full","start_date":dates[0],"end_date":dates[-1]}
    saved={"mode":"working","chargeable_dates":dates,"working_days_provisional":False,"warnings":[]}
    monkeypatch.setattr("app.leave_management.compute_from_calendar",lambda *args:saved)
    monkeypatch.setattr("app.leave_management.vawc_record_context",lambda *args,**kwargs:{"remaining":1,"used":9,"needs_reconciliation":False})
    monkeypatch.setattr("app.leave_management.sick_attendance_conflicts",lambda *args:{})
    seen=[]
    monkeypatch.setattr("app.leave_management.vawc_extension_credit_plan",lambda con,row,pay,days:seen.append((pay,days)))
    with pytest.raises(HTTPException,match="authorized pay treatment"):
        vawc_basic_calculation(None,row,saved)
    plan=vawc_basic_calculation(None,row,saved,"vacation")
    assert plan["vawc_basic_dates"]==dates[:1]
    assert plan["vawc_extension_dates"]==dates[1:]
    assert seen==[("vacation",dates[1:])]
    actual=LeaveReview(action="confirm_utilization",utilization_verified=True,actual_dates=dates[:2])
    result=complete_vawc(None,row,plan,actual)
    assert result["verified_vawc_basic_dates"]==dates[:1]
    assert result["verified_vawc_extension_dates"]==dates[1:2]
    with pytest.raises(HTTPException,match="unused basic dates"):
        complete_vawc(None,row,plan,LeaveReview(action="confirm_utilization",utilization_verified=True,actual_dates=dates[1:]))
