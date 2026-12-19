"""Admin-entered SG and step history. No automatic changes from workbook previews."""
from contextlib import closing
from datetime import date
from typing import Annotated

from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field, StringConstraints, field_validator

from app.db import connect
from app.payroll_rates import monthly_rate


class SalaryChange(BaseModel):
    model_config = ConfigDict(extra="forbid")
    employee_no: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=100)]
    # The selected month defaults the effective date; workbook figures are only used to refresh the review.
    month: str = Field(pattern=r"^20[0-9]{2}-(?:0[1-9]|1[0-2])$")
    workbook_sg: int | None = Field(default=None, strict=True, ge=1, le=33)
    workbook_step: int | None = Field(default=None, strict=True, ge=1, le=8)
    effective: str | None = Field(default=None, pattern=r"^20[0-9]{2}-[0-9]{2}-[0-9]{2}$")
    sg: int = Field(strict=True, ge=1, le=33)
    step: int = Field(strict=True, ge=1, le=8)
    reference: Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=150)] | None = None

    @field_validator("effective")
    @classmethod
    def valid_day(cls, value):
        if value is not None:
            date.fromisoformat(value)
        return value


def history(con, employee_no):
    rows = con.execute("""
        SELECT effective, sg, step, reference, recorded_at
        FROM payroll_salary_changes WHERE employee_key=? ORDER BY effective DESC
    """, (employee_no.strip().casefold(),))
    return [dict(row) for row in rows]


def history_check(records, month, sg, step):
    # Rows are newest first. Future changes never affect an earlier register.
    applicable = [item for item in records if item["effective"][:7] <= month]
    if not applicable:
        return None
    latest = applicable[0]
    if latest["effective"] > month + "-01":
        return ("Salary changed during this month. Check the effective date and any prorated pay "
                "against the approved register.")
    if (sg, step) != (latest["sg"], latest["step"]):
        return (f"Recorded from {latest['effective']}: SG {latest['sg']}, Step {latest['step']}. "
                "Check the workbook against the salary record.")
    return None


def attach_history(result):
    with closing(connect()) as con:
        con.execute("BEGIN")
        for row in result["rows"]:
            records = history(con, row["employee_no"])
            row["salary_history"] = records
            issue = history_check(records, result["month"], row["sg"], row["step"])
            row["history_issue"] = issue
            if issue:
                row["issues"].append(issue)
                row["review_details"].append(issue)
    result["review_count"] = sum(bool(row["issues"]) for row in result["rows"])
    return result


def salary_router(require_payroll, require_csrf):
    router = APIRouter()
    from app.payroll_slip import payroll_slip_router
    router.include_router(payroll_slip_router(require_payroll, require_csrf, attach_history))

    @router.post("/api/payroll/salary-history")
    def record_change(change: SalaryChange, request: Request, user: dict = Depends(require_payroll)):
        require_csrf(request)
        if change.sg == 33 and change.step > 2:
            raise HTTPException(422, "SG 33 has only two steps.")
        effective = change.effective or change.month + "-01"
        reference = change.reference or f"Payroll review ({change.month})"
        if monthly_rate(int(effective[:4]), change.sg, change.step) is None:
            raise HTTPException(422, "No salary schedule for this effective date.")
        with closing(connect()) as con, con:
            # Serialize the comparison and insertion. An unchanged adjustment
            # must never leave a history row, even if the client skips its guard.
            con.execute("BEGIN IMMEDIATE")
            records = history(con, change.employee_no)
            baseline = next((item for item in records if item["effective"] <= effective), None)
            if baseline is not None:
                previous = (baseline["sg"], baseline["step"])
            elif change.effective is None or change.reference is None:
                previous = (change.workbook_sg, change.workbook_step)
            else:
                # A dated, documented initial history entry may describe the
                # approved salary already reflected in the workbook.
                previous = None
            if previous == (change.sg, change.step):
                raise HTTPException(409, "Salary grade and step are unchanged. No adjustment was recorded.")
            cursor = con.execute("""
                INSERT INTO payroll_salary_changes(employee_key, effective, sg, step, reference, recorded_by)
                VALUES (?, ?, ?, ?, ?, ?) ON CONFLICT(employee_key,effective) DO NOTHING
            """, (change.employee_no.casefold(), effective, change.sg, change.step,
                  reference, user["id"]))
            if not cursor.rowcount:
                raise HTTPException(409, "A salary record already exists for this date. Reopen the register to check it.")
            records = history(con, change.employee_no)
        issue = history_check(records, change.month, change.workbook_sg, change.workbook_step)
        return JSONResponse({"records": records, "history_issue": issue}, status_code=201,
                            headers={"Cache-Control": "no-store"})

    return router
