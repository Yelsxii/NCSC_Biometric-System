"""Restricted employee document portal. Employee sessions never receive HR uid."""
from base64 import b64encode
from contextlib import closing
from datetime import date as CalendarDate, datetime, timedelta, timezone
from io import BytesIO
from functools import lru_cache
from pathlib import Path
import secrets
import threading
import hashlib
import json
import re

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from fastapi.responses import FileResponse
from pydantic import BaseModel, Field, field_validator, model_validator

from app.db import connect
from app import remote_attendance as remote
from app.filing_void import Kind, VoidRequestInput, request_void, void_state
from app.filing_cancellation import request_metadata, sweep_filing_cancellations
from app.leave_management import LeaveInput, LeaveArchiveInput, LeaveCancelInput, list_leaves, get_leave, submit_leave, cancel_leave, withdraw_leave_cancellation, quote_leave, set_leave_archive, allowed_leave_types, paternity_working_month
from app.leave_print import build_leave_pdf
from app.security import check_password
from app.aja_print import AjaPrintInput, AjaDraftPreviewInput, build_aja_pdf, folio_print_pdf

router = APIRouter()
ROOT = Path(__file__).resolve().parent
_PDF_RENDER_LOCK = threading.Lock()

def employee_identity(con, account_id):
    row = con.execute("""
        SELECT a.id, a.username, e.employee_code, e.display_name, e.department,
               p.first_name, p.middle_name, p.last_name, p.suffix, p.position, p.employment_type
        FROM employee_portal_accounts a
        JOIN employees e ON e.employee_code=a.employee_code
        LEFT JOIN employee_profiles p ON p.employee_code=e.employee_code
        WHERE a.id=? AND a.enabled=1 AND NOT EXISTS
          (SELECT 1 FROM employee_directory_archive ar WHERE ar.employee_code=e.employee_code)
    """, (account_id,)).fetchone()
    if not row:
        return None
    middle = (row["middle_name"] or "").strip()
    first = (row["first_name"] or "").strip()
    last = (row["last_name"] or "").strip()
    suffix = (row["suffix"] or "").strip()
    name = (last + ", " + " ".join(part for part in
            (first, middle[0] + "." if middle else "", suffix) if part)) if first and last else row["display_name"]
    return {"id": row["id"], "employee_code": row["employee_code"], "username": row["username"], "name": name,
            "position": row["position"] or "", "department": row["department"] or "",
            "employment_type": row["employment_type"] or "",
            "allowed_leave_types": allowed_leave_types(row["employment_type"]),
            "has_leave_history": con.execute("SELECT 1 FROM leave_applications WHERE employee_code=? LIMIT 1",(row["employee_code"],)).fetchone() is not None}

def employee_user(request: Request):
    account_id = request.session.get("employee_uid")
    if not isinstance(account_id, int) or "uid" in request.session:
        raise HTTPException(401, "Employee sign-in required.")
    with closing(connect()) as con:
        identity = employee_identity(con, account_id)
    if not identity:
        request.session.clear()
        raise HTTPException(401, "Employee account unavailable.")
    return identity

def check_csrf(request):
    expected = request.session.get("employee_csrf")
    given = request.headers.get("x-csrf-token")
    if not expected or not given or not secrets.compare_digest(expected, given):
        raise HTTPException(403, "Invalid session token. Sign in again.")

class EmployeeLogin(BaseModel):
    username: str = Field(min_length=1, max_length=40)
    password: str = Field(min_length=1, max_length=256)

class AjaDay(BaseModel):
    model_config = {"extra": "forbid"}
    date: CalendarDate
    departure: str = Field(pattern=r"^([01][0-9]|2[0-3]):[0-5][0-9]$")
    return_time: str = Field(pattern=r"^([01][0-9]|2[0-3]):[0-5][0-9]$")

    @model_validator(mode="after")
    def check_schedule(self):
        if self.return_time <= self.departure:
            raise ValueError("Return must be after departure on each selected date. Overnight trips require HR review.")
        return self


class EmployeeAjaInput(BaseModel):
    model_config = {"extra": "forbid"}
    days: list[AjaDay] = Field(min_length=1, max_length=14)
    origin: str = Field(min_length=1, max_length=200)
    destination: str = Field(min_length=1, max_length=200)
    purpose: str = Field(min_length=1, max_length=500)

    @field_validator("origin", "destination", "purpose", mode="before")
    @classmethod
    def tidy(cls, value):
        return " ".join(value.split()) if isinstance(value, str) else value

    @model_validator(mode="after")
    def unique_dates(self):
        if len({day.date for day in self.days}) != len(self.days):
            raise ValueError("Select each date only once.")
        self.days.sort(key=lambda day: day.date)
        return self


def print_date(day):
    return f"{day.strftime('%b')} {day.day}, {day.year}"


def format_dates(days):
    """Compact explicit dates, with ranges only for consecutive selected days."""
    ranges = []
    for day in sorted(days):
        if ranges and day == ranges[-1][1] + timedelta(days=1):
            ranges[-1][1] = day
        else:
            ranges.append([day, day])
    parts = []
    for first, last in ranges:
        if first == last:
            parts.append(print_date(first))
        elif (first.year, first.month) == (last.year, last.month):
            parts.append(f"{first.strftime('%b')} {first.day}-{last.day}, {first.year}")
        else:
            parts.append(f"{print_date(first)} - {print_date(last)}")
    return "; ".join(parts)


def aja_print_batches(days):
    """Only a continuous date range with one identical schedule shares a form."""
    ordered = sorted(days, key=lambda day: day.date)
    first = ordered[0]
    consecutive = all(b.date - a.date == timedelta(days=1)
                      for a, b in zip(ordered, ordered[1:]))
    same_times = all((day.departure, day.return_time) ==
                     (first.departure, first.return_time) for day in ordered)
    if consecutive and same_times:
        return [(first.departure, first.return_time, [day.date for day in ordered])]
    return [(day.departure, day.return_time, [day.date]) for day in ordered]


def build_aja_packet(payload, user, template, *, preview_only=False):
    from pypdf import PdfReader, PdfWriter
    writer = PdfWriter()
    def render(dates, departure, return_time):
        input_type = AjaDraftPreviewInput if preview_only else AjaPrintInput
        data = input_type(name=user["name"], position=user["position"],
            department=user["department"], dates=dates, origin=payload.origin,
            destination=payload.destination, purpose=payload.purpose,
            departure='' if preview_only else departure, return_time='' if preview_only else return_time)
        return build_aja_pdf(data, template)
    # Nonconsecutive dates always receive their own signed forms, regardless
    # of the amount of space in the printed date cell.
    for departure, return_time, dates in aja_print_batches(payload.days):
        label = format_dates(dates)
        pages = []
        if len(label) <= 100:
            try:
                pages.append(render(label, departure, return_time))
            except HTTPException as exc:
                if len(dates)==1 or exc.status_code!=400 or not str(exc.detail).startswith("Dates is too long"):
                    raise
        if not pages:
            pages = [render(print_date(day), departure, return_time) for day in dates]
        for pdf in pages:
            writer.append(PdfReader(BytesIO(pdf)))
    output = BytesIO()
    writer.write(output)
    return output.getvalue()

@router.get("/employee")
def employee_home():
    return FileResponse(ROOT / "employee.html", headers={"Cache-Control":"no-store"})

def employee_session_payload(identity, csrf):
    # Both login and session restoration must expose the same server-derived
    # filing permissions. Do not send internal IDs or private profile fields.
    return {key: identity[key] for key in (
        "name", "position", "department", "employment_type",
        "allowed_leave_types", "has_leave_history"
    )} | {"csrf": csrf}


@router.post("/api/employee-portal/login")
def employee_login(payload: EmployeeLogin, request: Request):
    with closing(connect()) as con:
        row = con.execute("SELECT id,password_hash FROM employee_portal_accounts WHERE username=? AND enabled=1",
                          (payload.username.strip().lower(),)).fetchone()
        if not row or not check_password(payload.password, row["password_hash"]):
            raise HTTPException(401, "Invalid employee username or password.")
        identity = employee_identity(con, row["id"])
    if not identity:
        raise HTTPException(401, "Employee account unavailable.")
    request.session.clear()
    request.session["employee_uid"] = row["id"]
    request.session["employee_csrf"] = secrets.token_urlsafe(32)
    return employee_session_payload(identity, request.session["employee_csrf"])

@router.get("/api/employee-portal/me")
def employee_me(request: Request, user=Depends(employee_user)):
    return employee_session_payload(user, request.session.get("employee_csrf"))

@router.post("/api/employee-portal/logout")
def employee_logout(request: Request, user=Depends(employee_user)):
    check_csrf(request)
    request.session.clear()
    return {"ok": True}

@router.get("/ojt")
def ojt_home():
    return FileResponse(ROOT / "employee.html", headers={"Cache-Control":"no-store"})

@router.get("/api/employee-portal/wfh")
def employee_wfh(response: Response, user=Depends(employee_user)):
    response.headers["Cache-Control"]="no-store"
    sweep_filing_cancellations()
    return remote.status(user)

@router.get("/api/employee-portal/wfh/attendance")
def employee_wfh_attendance(response: Response, user=Depends(employee_user)):
    response.headers["Cache-Control"]="no-store"
    return remote.attendance_overview(user)

@router.get("/api/employee-portal/wfh/calendar")
def employee_wfh_calendar(month: str, response: Response, user=Depends(employee_user)):
    response.headers["Cache-Control"]="no-store"
    return remote.request_calendar(user,month)

@router.post("/api/employee-portal/wfh/requests")
def employee_wfh_request(payload: remote.RequestInput, request: Request, user=Depends(employee_user)):
    check_csrf(request)
    return remote.file_request(user,payload)

@router.post("/api/employee-portal/wfh/requests/{identifier}/cancel")
def employee_wfh_cancel(identifier: int, request: Request, user=Depends(employee_user)):
    check_csrf(request)
    return remote.cancel(user,identifier)

@router.post("/api/employee-portal/wfh/requests/{identifier}/request-cancellation")
def employee_wfh_request_cancellation(identifier: int, payload: remote.CancellationInput, request: Request, user=Depends(employee_user)):
    check_csrf(request)
    return remote.request_cancellation(user,identifier,payload)

@router.post("/api/employee-portal/wfh/punch")
def employee_wfh_punch(payload: remote.PunchInput, request: Request, user=Depends(employee_user)):
    check_csrf(request)
    return remote.punch(user,payload)

def _render_pdf_images(pdf, scale=2.5):
    # Lock before looking up the cache: concurrent views of the same PDF
    # must not both miss and queue duplicate rasterization work.
    with _PDF_RENDER_LOCK:
        return _cached_pdf_images(pdf, scale)


@lru_cache(maxsize=32)
def _cached_pdf_images(pdf, scale):
    # Immutable PDF bytes and resolution form the key. Print-quality and
    # preview-quality rasters remain separate.
    import pypdfium2 as pdfium
    doc = pdfium.PdfDocument(pdf)
    try:
        previews = []
        for index in range(len(doc)):
            page = doc[index]
            try:
                bitmap = page.render(scale=scale)
                try:
                    image = BytesIO()
                    bitmap.to_pil().save(image, format="PNG", compress_level=1)
                    previews.append(b64encode(image.getvalue()).decode("ascii"))
                finally:
                    bitmap.close()
            finally:
                page.close()
    finally:
        doc.close()
    return tuple(previews)


def render_saved_pdf(pdf, *, include_pdf=True, scale=2.5):
    result = {"previews": list(_render_pdf_images(pdf, scale))}
    if include_pdf:
        result["pdf"] = b64encode(pdf).decode("ascii")
    return result


def local_aja_now():
    return datetime.now(timezone(timedelta(hours=8))).replace(tzinfo=None)


def can_cancel_approved(days):
    # A completed or partly elapsed multi-day application needs HR correction.
    return bool(days) and local_aja_now() < datetime.fromisoformat(
        days[0]["date"] + "T" + days[0]["departure"])


def filing_metadata(con, row):
    days = [dict(day) for day in con.execute(
        "SELECT business_date AS date,departure,return_time FROM aja_filing_days WHERE filing_id=? ORDER BY business_date",
        (row["id"],))]
    result = {key: row[key] for key in ("reference", "employee_name", "origin", "destination", "purpose", "status", "filed_at")} | {"days": days}
    review = con.execute("""SELECT decision,remarks,reviewed_at FROM aja_filing_reviews
        WHERE filing_id=?""", (row["id"],)).fetchone()
    if review:
        result.update(status=review["decision"], review_remarks=review["remarks"], reviewed_at=review["reviewed_at"])
    cancellation = con.execute("SELECT cancelled_at FROM aja_filing_cancellations WHERE filing_id=?",
                               (row["id"],)).fetchone()
    if cancellation:
        result.update(status="cancelled", cancelled_at=cancellation["cancelled_at"])
    request = con.execute("""SELECT id,reason,requested_at,decision,decided_at
        FROM aja_cancellation_requests WHERE filing_id=? ORDER BY id DESC LIMIT 1""",
        (row["id"],)).fetchone()
    if request:
        result["cancellation_request"] = request_metadata(con,"aja",row["reference"],request)
        if result["status"] == "approved" and request["decision"] == "pending":
            result["status"] = "cancellation_pending"
    result["can_cancel"] = result["status"] == "approved" and can_cancel_approved(days)
    result["can_request_cancel"] = result["status"] == "approved" and bool(days) and not can_cancel_approved(days)
    plan = con.execute("SELECT id,schedule_json,completion_json,filed_at FROM aja_plans WHERE completed_filing_id=?", (row["id"],)).fetchone()
    if plan:
        result.update(planned_days=json.loads(plan["schedule_json"]), actual_evidence=json.loads(plan["completion_json"]), filed_at=plan["filed_at"],
                      authorization=plan_authorization(con,plan["id"]))
        # A completed, unsigned document may need cancellation, not deletion.
        if result["status"] == "awaiting_signatures":
            result["can_request_cancel"] = True
            if request and request["decision"] == "pending":
                result.update(status="cancellation_pending",can_request_cancel=False)
    meta=void_state(con,"aja",row["reference"],result["status"]=="approved" and bool(days) and max(d["date"] for d in days)<datetime.now(timezone(timedelta(hours=8))).date().isoformat())
    result.update(meta)
    if meta["voided"] or meta["void_requested"]:
        result.update(status="voided" if meta["voided"] else "void_pending",can_cancel=False,can_request_cancel=False)
    return result


class PlannedAjaDay(BaseModel):
    model_config = {"extra": "forbid"}
    date: CalendarDate
    departure: str = Field(default="", pattern=r"^(?:[01][0-9]:[0-5][0-9]|2[0-3]:[0-5][0-9]|)$")
    return_time: str = Field(default="", pattern=r"^(?:[01][0-9]:[0-5][0-9]|2[0-3]:[0-5][0-9]|)$")

    @model_validator(mode="after")
    def ordered(self):
        if self.departure and self.return_time and self.departure >= self.return_time:
            raise ValueError("Expected return must follow departure.")
        return self


class PlannedAjaInput(EmployeeAjaInput):
    days: list[PlannedAjaDay] = Field(min_length=1, max_length=14)


class ActualAjaDay(AjaDay):
    out_scan: int | None = Field(default=None, gt=0, strict=True)
    in_scan: int | None = Field(default=None, gt=0, strict=True)
    reason: str = Field(default="", max_length=600)


class CompleteAjaInput(BaseModel):
    model_config = {"extra": "forbid"}
    days: list[ActualAjaDay] = Field(min_length=1, max_length=14)


def plan_authorization(con, plan_id):
    row = con.execute("SELECT decision,remarks,recorded_at FROM aja_plan_authorizations WHERE plan_id=?", (plan_id,)).fetchone()
    return dict(row) if row else {"decision": "pending"}


def plan_metadata(con, row):
    days = json.loads(row["schedule_json"])
    today = local_aja_now().date().isoformat()
    authorization = plan_authorization(con, row["id"])
    request = con.execute("""SELECT id,reason,requested_at,decision,decided_at
        FROM aja_plan_cancellation_requests WHERE plan_id=? ORDER BY id DESC LIMIT 1""", (row["id"],)).fetchone()
    pending = bool(request and request["decision"] == "pending")
    cancelled = bool(row["cancelled_at"])
    future = days[0]["date"] > today
    status = ("cancelled" if cancelled else "cancellation_pending" if pending else
              "authorization_denied" if authorization["decision"] == "denied" else
              ("authorized" if authorization["decision"] == "authorized" else "pending_authorization") if future
              else "awaiting_completion")
    available = not cancelled and not pending
    return {k: row[k] for k in ("reference", "employee_code", "employee_name", "position", "department",
                                "origin", "destination", "purpose", "filed_at")} | {
        "days": days, "status": status, "is_plan": True,
        "archived": bool(con.execute("SELECT 1 FROM aja_plan_archive WHERE plan_id=?", (row["id"],)).fetchone()),
        "authorization": authorization,
        "cancellation_request": request_metadata(con,"aja_plan",row["reference"],request),
        "cancelled_at": row["cancelled_at"], "cancellation_reason": row["cancellation_reason"],
        "can_authorize": available and authorization["decision"] == "pending",
        "can_complete": available and authorization["decision"] != "denied" and days[-1]["date"] <= today,
        "can_cancel_plan": available and future, "can_cancel": available and future,
        "can_request_cancel": available and not future}


@lru_cache(maxsize=8)
def _plan_preview_images(schedule_json, origin, destination, purpose, name, position, department,
                         template_stamp):
    # Only immutable printable fields are cached. The stamp invalidates a changed template.
    payload = PlannedAjaInput(days=json.loads(schedule_json), origin=origin,
                              destination=destination, purpose=purpose)
    identity = {"name": name, "position": position, "department": department}
    pdf = build_aja_packet(payload, identity, ROOT / "aja-template.pdf", preview_only=True)
    return tuple(_render_pdf_images(pdf, 2.0))


def render_plan_preview(con, row):
    """Build the original form in memory. Never return draft PDF bytes."""
    template = ROOT / "aja-template.pdf"
    info = template.stat()
    previews = _plan_preview_images(row["schedule_json"], row["origin"], row["destination"],
                                    row["purpose"], row["employee_name"], row["position"],
                                    row["department"], (str(template), info.st_mtime_ns, info.st_size))
    return {"filing": plan_metadata(con, row), "previews": list(previews)}


def open_plan(con, reference, employee_code=None):
    sql = "SELECT * FROM aja_plans WHERE reference=? AND completed_filing_id IS NULL"
    params = (reference,)
    if employee_code is not None:
        sql += " AND employee_code=?"
        params += (employee_code,)
    return con.execute(sql, params).fetchone()


def pending_plans(con, employee_code=None):
    sql = "SELECT * FROM aja_plans WHERE completed_filing_id IS NULL"
    params = ()
    if employee_code is not None:
        sql += " AND employee_code=?"
        params = (employee_code,)
    return [plan_metadata(con, row) for row in con.execute(sql, params)]


def aja_scan_candidates(con, employee_code, day, include_linked=False):
    from app.bionet_attendance import apply_evidence
    from app.bionet_roster import reconcile_workcodes
    end = (CalendarDate.fromisoformat(day) + timedelta(days=1)).isoformat()
    events = [dict(row) for row in con.execute("""
        SELECT p.id,p.employee_code,p.happened_at,p.device_id,p.status_code,p.verification_code,
               p.work_code,w.label AS work_label,w.activity_type,w.direction AS work_direction
        FROM active_punches p LEFT JOIN work_codes w ON w.device_id=p.device_id AND w.work_code=p.work_code
        WHERE p.employee_code=? AND p.happened_at>=? AND p.happened_at<?
        ORDER BY p.happened_at,p.id LIMIT 1001
    """, (employee_code, day, end))]
    if len(events) > 1000:
        raise HTTPException(409, "Too many scan records; contact HR.")
    # Same linked K14 eligibility as the attendance monitor, including vendor
    # reconciliation when raw work codes are unavailable.
    k14_links = {(r["punch_id"],r["punch_time_local"]) for r in con.execute(
        """SELECT punch_id,punch_time_local FROM k14_sync_events
           WHERE employee_id=? AND device_ip='192.168.254.201' AND punch_time_local>=? AND punch_time_local<?""",
        (employee_code,day,end))}
    for event in events:
        if event["happened_at"] >= "2026-11-24" and (event["id"],event["happened_at"]) in k14_links:
            event["k14_state_pending"] = True
    apply_evidence(con, events)
    reconcile_workcodes(con, events)
    used = {r[0] for r in con.execute("SELECT l.punch_id FROM aja_plan_scan_links l JOIN punches p ON p.id=l.punch_id WHERE p.employee_code=?", (employee_code,))}
    return [{"id": e["id"], "time": e["happened_at"][11:16], "timestamp": e["happened_at"], "direction": e["work_direction"]}
            for e in events if (include_linked or e["id"] not in used) and e.get("activity_type") == "AJA"
            and e.get("work_direction") in ("OUT", "IN") and not e.get("work_code_conflict")
            and not e.get("work_code_pending") and e["happened_at"] <= local_aja_now().isoformat(sep=" ")[:19]]


@router.post("/api/employee-portal/aja/plan")
def employee_aja_plan(payload: PlannedAjaInput, request: Request, response: Response, user=Depends(employee_user)):
    check_csrf(request)
    response.headers["Cache-Control"] = "no-store"
    if not all(user[k].strip() for k in ("name", "position", "department")):
        raise HTTPException(400, "Ask HR to complete your employee profile first.")
    schedule = json.dumps([d.model_dump(mode="json") for d in payload.days], sort_keys=True)
    with closing(connect()) as con, con:
        con.execute("BEGIN IMMEDIATE")
        existing = con.execute("""SELECT * FROM aja_plans WHERE employee_code=? AND schedule_json=?
            AND origin=? AND destination=? AND purpose=? AND completed_filing_id IS NULL AND cancelled_at IS NULL""",
            (user["employee_code"], schedule, payload.origin, payload.destination, payload.purpose)).fetchone()
        if existing:
            return {"filing": plan_metadata(con, existing), "already_filed": True}
        ref = "AJA-" + secrets.token_hex(8).upper()
        con.execute("""INSERT INTO aja_plans(reference,employee_code,employee_name,position,department,
            origin,destination,purpose,schedule_json) VALUES(?,?,?,?,?,?,?,?,?)""",
            (ref,user["employee_code"],user["name"],user["position"],user["department"],
             payload.origin,payload.destination,payload.purpose,schedule))
        return {"filing": plan_metadata(con, open_plan(con, ref, user["employee_code"])), "already_filed": False}


@router.get("/api/employee-portal/aja/plans/{reference}")
def employee_aja_plan_detail(reference: str, response: Response, user=Depends(employee_user)):
    response.headers["Cache-Control"] = "no-store"
    with closing(connect()) as con:
        row = open_plan(con, reference, user["employee_code"])
        if not row:
            raise HTTPException(404, "Planned filing not found.")
        plan = plan_metadata(con, row)
        plan["candidates"] = {day["date"]: aja_scan_candidates(con, user["employee_code"], day["date"])
                              for day in plan["days"]} if plan["can_complete"] else {}
        # Never preselect times when multiple potential filings compete on a date.
        other_plans = [p for p in pending_plans(con,user["employee_code"]) if p["reference"] != reference and p["status"] != "cancelled"]
        plan["suggestible_dates"] = [d["date"] for d in plan["days"] if not any(
            d["date"] in {other["date"] for other in p["days"]} for p in other_plans)
            and not con.execute("""SELECT 1 FROM aja_filing_days fd JOIN aja_filings f ON f.id=fd.filing_id
                WHERE f.employee_code=? AND fd.business_date=?
                AND NOT EXISTS (SELECT 1 FROM aja_filing_deletions x WHERE x.filing_id=f.id)
                AND NOT EXISTS (SELECT 1 FROM aja_filing_cancellations c WHERE c.filing_id=f.id)
                AND NOT EXISTS (SELECT 1 FROM filing_void_requests v WHERE v.kind='aja' AND v.reference=f.reference AND v.decision='approved')""",
                (user["employee_code"],d["date"])).fetchone()]
        return plan


@router.post("/api/employee-portal/aja/plans/{reference}/cancel")
def employee_aja_plan_cancel(reference: str, request: Request, response: Response, user=Depends(employee_user)):
    check_csrf(request)
    response.headers["Cache-Control"] = "no-store"
    with closing(connect()) as con, con:
        con.execute("BEGIN IMMEDIATE")
        row = open_plan(con, reference, user["employee_code"])
        if not row:
            raise HTTPException(404, "Planned filing not found.")
        if not plan_metadata(con, row)["can_cancel_plan"]:
            raise HTTPException(409, "Only future unused plans can be cancelled directly. Contact HR for past plans.")
        con.execute("UPDATE aja_plans SET cancelled_at=CURRENT_TIMESTAMP,cancellation_reason=? WHERE id=?",
                    ("Employee cancelled future plan.", row["id"]))
        return {"ok": True}


@router.post("/api/employee-portal/aja/plans/{reference}/complete")
def employee_aja_complete(reference: str, payload: CompleteAjaInput, request: Request, response: Response, user=Depends(employee_user)):
    check_csrf(request)
    response.headers["Cache-Control"] = "no-store"
    with closing(connect()) as con, con:
        con.execute("BEGIN IMMEDIATE")
        row = open_plan(con, reference, user["employee_code"])
        if not row or row["cancelled_at"]:
            raise HTTPException(409, "The plan is no longer open.")
        plan = plan_metadata(con, row)
        if not plan["can_complete"]:
            raise HTTPException(409, "Complete actual times after the last scheduled date begins.")
        if sorted(d.date.isoformat() for d in payload.days) != [d["date"] for d in plan["days"]]:
            raise HTTPException(400, "Complete all original dates exactly once.")
        now = local_aja_now()
        evidence, linked = [], []
        for day in sorted(payload.days, key=lambda d: d.date):
            date = day.date.isoformat()
            if datetime.fromisoformat(date+"T"+day.return_time) > now:
                raise HTTPException(400, "Actual return cannot be in the future.")
            candidates = {e["id"]: e for e in aja_scan_candidates(con, user["employee_code"], date)}
            item = {"date": date, "reason": day.reason.strip()}
            for key, direction, scan_id, clock in (("departure","OUT",day.out_scan,day.departure),
                                                   ("return_time","IN",day.in_scan,day.return_time)):
                if scan_id is not None:
                    event = candidates.get(scan_id)
                    if not event or event["direction"] != direction or event["time"] != clock or scan_id in linked:
                        raise HTTPException(409, "A selected scan changed or is already linked. Reopen the filing.")
                    linked.append(scan_id)
                    item[key] = {"source": "biometric", "time": clock, "punch_id": scan_id, "timestamp": event["timestamp"]}
                else:
                    if not item["reason"]:
                        raise HTTPException(400, "Explain any manually declared time.")
                    item[key] = {"source": "employee_declaration", "time": clock}
            if day.out_scan and day.in_scan:
                ordered = sorted(aja_scan_candidates(con, user["employee_code"], date, include_linked=True),key=lambda e:(e["timestamp"],e["id"]))
                out_index = next(i for i,e in enumerate(ordered) if e["id"] == day.out_scan)
                if out_index+1 >= len(ordered) or ordered[out_index+1]["id"] != day.in_scan:
                    raise HTTPException(409, "Selected scans are not an adjacent OUT/IN pair. Contact HR.")
            overlap = con.execute("""SELECT f.reference FROM aja_filing_days d JOIN aja_filings f ON f.id=d.filing_id
                WHERE f.employee_code=? AND d.business_date=? AND d.departure<? AND d.return_time>?
                AND NOT EXISTS (SELECT 1 FROM aja_filing_deletions x WHERE x.filing_id=f.id)
                AND NOT EXISTS (SELECT 1 FROM aja_filing_reviews r WHERE r.filing_id=f.id AND r.decision IN ('returned','disapproved'))
                AND NOT EXISTS (SELECT 1 FROM aja_filing_cancellations c WHERE c.filing_id=f.id)
                AND NOT EXISTS (SELECT 1 FROM filing_void_requests v WHERE v.kind='aja' AND v.reference=f.reference AND v.decision='approved') LIMIT 1""",
                (user["employee_code"],date,day.return_time,day.departure)).fetchone()
            if overlap:
                raise HTTPException(409, "Actual times overlap an existing filing: "+overlap["reference"])
            evidence.append(item)
        actual = EmployeeAjaInput(days=[AjaDay(date=d.date,departure=d.departure,return_time=d.return_time) for d in payload.days],
                                  origin=row["origin"],destination=row["destination"],purpose=row["purpose"])
        pdf = build_aja_packet(actual, {"name":row["employee_name"],"position":row["position"],"department":row["department"]}, ROOT/"aja-template.pdf")
        render_saved_pdf(pdf, include_pdf=False, scale=2.0)
        cursor = con.execute("""INSERT INTO aja_filings(employee_code,reference,fingerprint,employee_name,
            position,department,origin,destination,purpose,pdf) VALUES(?,?,?,?,?,?,?,?,?,?)""",
            (row["employee_code"],reference,"completed:"+reference,row["employee_name"],row["position"],row["department"],
             row["origin"],row["destination"],row["purpose"],pdf))
        fid = cursor.lastrowid
        con.executemany("INSERT INTO aja_filing_days(filing_id,business_date,departure,return_time) VALUES(?,?,?,?)",
                        [(fid,d.date.isoformat(),d.departure,d.return_time) for d in actual.days])
        con.executemany("INSERT INTO aja_plan_scan_links(punch_id,filing_id) VALUES(?,?)", [(pid,fid) for pid in linked])
        con.execute("UPDATE aja_plans SET completed_filing_id=?,completion_json=? WHERE id=?", (fid,json.dumps(evidence),row["id"]))
        saved = con.execute("SELECT * FROM aja_filings WHERE id=?", (fid,)).fetchone()
        return {"filing": filing_metadata(con,saved)}


@router.post("/api/employee-portal/aja/file")
def employee_aja_file(payload: EmployeeAjaInput, request: Request, response: Response, user=Depends(employee_user)):
    response.headers['Cache-Control'] = 'no-store'
    check_csrf(request)
    if not all(user[key].strip() for key in ("name", "position", "department")):
        raise HTTPException(400, "Ask HR to complete your name, position and department before filing AJA.")
    fingerprint = hashlib.sha256(json.dumps(payload.model_dump(mode="json"), sort_keys=True,
        ensure_ascii=False, separators=(",", ":")).encode("utf-8")).hexdigest()
    # Validate against the original template before writing a new filing.
    # Identical retries reopen the original immutable document, rather than filing twice.
    with closing(connect()) as con:
        row = con.execute("SELECT * FROM aja_filings WHERE employee_code=? AND fingerprint=? AND NOT EXISTS (SELECT 1 FROM aja_filing_deletions x WHERE x.filing_id=aja_filings.id)",
                          (user["employee_code"], fingerprint)).fetchone()
        if row:
            return {"filing": filing_metadata(con, row), "already_filed": True}
    pdf = build_aja_packet(payload, user, ROOT / "aja-template.pdf")
    # Preflight page rendering before accepting a filing.
    render_saved_pdf(pdf, include_pdf=False, scale=2.0)
    with closing(connect()) as con, con:
        con.execute("BEGIN IMMEDIATE")
        row = con.execute("SELECT * FROM aja_filings WHERE employee_code=? AND fingerprint=? AND NOT EXISTS (SELECT 1 FROM aja_filing_deletions x WHERE x.filing_id=aja_filings.id)",
                          (user["employee_code"], fingerprint)).fetchone()
        if row:
            return {"filing": filing_metadata(con, row), "already_filed": True}
        # Do not silently file conflicting schedules for the same employee/date.
        for day in payload.days:
            overlap = con.execute("""SELECT f.reference FROM aja_filing_days d
                JOIN aja_filings f ON f.id=d.filing_id
                WHERE f.employee_code=? AND d.business_date=? AND d.departure<? AND d.return_time>?
                AND NOT EXISTS (SELECT 1 FROM aja_filing_deletions x WHERE x.filing_id=f.id)
                AND NOT EXISTS (SELECT 1 FROM aja_filing_reviews r WHERE r.filing_id=f.id AND r.decision IN ('returned','disapproved'))
                AND NOT EXISTS (SELECT 1 FROM aja_filing_cancellations c WHERE c.filing_id=f.id)
                AND NOT EXISTS (SELECT 1 FROM filing_void_requests v WHERE v.kind='aja' AND v.reference=f.reference AND v.decision='approved')
                LIMIT 1""", (user["employee_code"], day.date.isoformat(), day.return_time, day.departure)).fetchone()
            if overlap:
                raise HTTPException(409, f"An overlapping AJA is already filed for {day.date.isoformat()} ({overlap['reference']}).")
        reference = "AJA-" + secrets.token_hex(8).upper()
        cursor = con.execute("""INSERT INTO aja_filings(employee_code,reference,fingerprint,employee_name,
            position,department,origin,destination,purpose,pdf) VALUES(?,?,?,?,?,?,?,?,?,?)""",
            (user["employee_code"],reference,fingerprint,user["name"],user["position"],user["department"],
             payload.origin,payload.destination,payload.purpose,pdf))
        con.executemany("INSERT INTO aja_filing_days(filing_id,business_date,departure,return_time) VALUES(?,?,?,?)",
            [(cursor.lastrowid,day.date.isoformat(),day.departure,day.return_time) for day in payload.days])
        row = con.execute("SELECT * FROM aja_filings WHERE id=?", (cursor.lastrowid,)).fetchone()
        return {"filing": filing_metadata(con, row), "already_filed": False}


@router.get("/api/employee-portal/aja/filings")
def employee_aja_filings(response: Response, user=Depends(employee_user)):
    sweep_filing_cancellations()
    response.headers['Cache-Control'] = 'no-store'
    with closing(connect()) as con:
        rows = con.execute("""SELECT id,reference,employee_name,origin,destination,purpose,status,filed_at
            FROM aja_filings WHERE employee_code=? AND NOT EXISTS (SELECT 1 FROM aja_filing_deletions x WHERE x.filing_id=aja_filings.id) ORDER BY id DESC""",
            (user["employee_code"],)).fetchall()
        archived = {row["filing_id"] for row in con.execute(
            "SELECT a.filing_id FROM aja_employee_filing_archive a JOIN aja_filings f ON f.id=a.filing_id WHERE f.employee_code=?",
            (user["employee_code"],))}
        filings = [{**filing_metadata(con, row), "archived": row["id"] in archived} for row in rows]
        return {"filings": sorted(filings+pending_plans(con,user["employee_code"]),key=lambda f:f["filed_at"],reverse=True)}


class AjaArchiveInput(BaseModel):
    model_config = {"extra": "forbid"}
    archived: bool


@router.post("/api/employee-portal/aja/filings/{reference}/archive")
def employee_aja_archive(reference: str, payload: AjaArchiveInput, request: Request,
                         response: Response, user=Depends(employee_user)):
    """Organize the employee's own cancelled filings without changing official records."""
    check_csrf(request)
    response.headers["Cache-Control"] = "no-store"
    with closing(connect()) as con, con:
        con.execute("BEGIN IMMEDIATE")
        plan = open_plan(con, reference, user["employee_code"])
        if plan:
            if not plan["cancelled_at"]:
                raise HTTPException(409, "Only cancelled plans can be archived.")
            if payload.archived:
                con.execute("INSERT OR IGNORE INTO aja_plan_archive(plan_id,archived_by) VALUES(?,?)",(plan["id"],user["id"]))
            else:
                con.execute("DELETE FROM aja_plan_archive WHERE plan_id=?", (plan["id"],))
            return {"archived": payload.archived}
        row = con.execute("""SELECT * FROM aja_filings WHERE reference=? AND employee_code=?
            AND NOT EXISTS (SELECT 1 FROM aja_filing_deletions x WHERE x.filing_id=aja_filings.id)""",
            (reference, user["employee_code"])).fetchone()
        if not row:
            raise HTTPException(404, "AJA filing not found.")
        if payload.archived:
            if filing_metadata(con, row)["status"] not in ("cancelled","voided"):
                raise HTTPException(409, "Only cancelled filings can be archived.")
            con.execute("INSERT OR IGNORE INTO aja_employee_filing_archive(filing_id,archived_by) VALUES(?,?)",
                        (row["id"], user["id"]))
        else:
            con.execute("DELETE FROM aja_employee_filing_archive WHERE filing_id=?", (row["id"],))
        return {"archived": payload.archived}


@router.get("/api/employee-portal/aja/filings/{reference}/document")
def employee_aja_document(reference: str, response: Response, preview_only: bool=False, user=Depends(employee_user)):
    sweep_filing_cancellations()
    response.headers['Cache-Control'] = 'no-store'
    with closing(connect()) as con:
        plan = open_plan(con, reference, user["employee_code"])
        if plan:
            return render_plan_preview(con, plan)
        row = con.execute("SELECT * FROM aja_filings WHERE reference=? AND employee_code=? AND NOT EXISTS (SELECT 1 FROM aja_filing_deletions x WHERE x.filing_id=aja_filings.id)",
                          (reference,user["employee_code"])).fetchone()
        if not row:
            raise HTTPException(404, "AJA filing not found.")
        metadata = filing_metadata(con, row)
        pdf = row["pdf"]
    can_export=metadata["status"] not in ("cancelled","voided","void_pending")
    rendered = render_saved_pdf(pdf, include_pdf=can_export and not preview_only, scale=2.0)
    if not can_export:
        rendered.pop("pdf", None)
    if preview_only:
        rendered.pop("pdf", None)
    return {"filing": metadata, "can_export": can_export, **rendered}


def filing_download_filename(kind, employee_name, reference):
    """Use the name captured on the filing, retaining Unicode and initials."""
    import re
    def clean(value):
        value = re.sub(r'[<>:"/\\|?*\x00-\x1f\x7f]', " ", str(value or ""))
        return " ".join(value.split()).strip(" .")
    name = clean(employee_name)[:120].rstrip(" .") or "Employee"
    ref = clean(reference)[:60].rstrip(" .") or "Filing"
    return f"{kind} - {name} - {ref}.pdf"


@router.get("/api/employee-portal/aja/filings/{reference}/pdf")
def employee_aja_download(reference: str, print_ready: bool = False, user=Depends(employee_user)):
    with closing(connect()) as con:
        row = con.execute("SELECT reference,employee_name,pdf FROM aja_filings WHERE reference=? AND employee_code=? AND NOT EXISTS (SELECT 1 FROM aja_filing_deletions x WHERE x.filing_id=aja_filings.id) AND NOT EXISTS (SELECT 1 FROM aja_filing_cancellations c WHERE c.filing_id=aja_filings.id)",
                          (reference, user["employee_code"])).fetchone()
        if not row:
            raise HTTPException(404, "AJA filing not found.")
        if con.execute("SELECT 1 FROM filing_void_requests WHERE kind='aja' AND reference=? AND decision IN ('pending','approved')",(reference,)).fetchone():
            raise HTTPException(409,"This filing is under correction or has been voided.")
        original = row["pdf"]
        filename = filing_download_filename("AJA", row["employee_name"], row["reference"])
    if print_ready:
        try:
            original = folio_print_pdf(original)
        except (ValueError, TypeError) as exc:
            raise HTTPException(422, str(exc)) from exc
    from urllib.parse import quote
    disposition = "inline" if print_ready else "attachment"
    fallback = filename.encode("ascii", "replace").decode("ascii").replace("?", "_")
    return Response(content=original, media_type="application/pdf", headers={
        "Cache-Control": "no-store",
        "Content-Disposition": f'{disposition}; filename="{fallback}"' + "; filename*=UTF-8''" + quote(filename, safe=""),
        "X-Content-Type-Options": "nosniff",
    })


@router.post("/api/employee-portal/aja/filings/{reference}/delete")
def employee_aja_delete(reference: str, request: Request, response: Response, user=Depends(employee_user)):
    """Remove a pending filing from active records while preserving its audit copy."""
    check_csrf(request)
    response.headers["Cache-Control"] = "no-store"
    with closing(connect()) as con, con:
        con.execute("BEGIN IMMEDIATE")
        row = con.execute("SELECT id,status,fingerprint FROM aja_filings WHERE reference=? AND employee_code=?",
                          (reference, user["employee_code"])).fetchone()
        if not row:
            raise HTTPException(404, "AJA filing not found.")
        if con.execute("SELECT 1 FROM aja_filing_deletions WHERE filing_id=?", (row["id"],)).fetchone():
            return {"deleted": True}
        if con.execute("SELECT 1 FROM aja_plans WHERE completed_filing_id=?", (row["id"],)).fetchone():
            raise HTTPException(409, "Completed actual-time filings must be corrected through HR; the source evidence is retained.")
        if row["status"] != "awaiting_signatures" or con.execute("SELECT 1 FROM aja_filing_reviews WHERE filing_id=?", (row["id"],)).fetchone():
            raise HTTPException(409, "Only filings awaiting signatures can be deleted. Contact HR.")
        con.execute("INSERT INTO aja_filing_deletions(filing_id,original_fingerprint) VALUES(?,?)",
                    (row["id"], row["fingerprint"]))
        # Free the unique active fingerprint so an identical filing can be
        # submitted again. The original hash, PDF and daily schedule remain intact.
        con.execute("UPDATE aja_filings SET fingerprint=? WHERE id=?",
                    ("deleted:" + reference + ":" + row["fingerprint"], row["id"]))
        return {"deleted": True}


@router.post("/api/employee-portal/aja/filings/{reference}/cancel")
def employee_aja_cancel(reference: str, request: Request, response: Response, user=Depends(employee_user)):
    """Cancel an unused approved application, preserving its original approval and PDF."""
    check_csrf(request)
    response.headers["Cache-Control"] = "no-store"
    with closing(connect()) as con, con:
        con.execute("BEGIN IMMEDIATE")
        row = con.execute("""SELECT * FROM aja_filings WHERE reference=? AND employee_code=?
            AND NOT EXISTS (SELECT 1 FROM aja_filing_deletions x WHERE x.filing_id=aja_filings.id)""",
            (reference, user["employee_code"])).fetchone()
        if not row:
            raise HTTPException(404, "AJA filing not found.")
        metadata = filing_metadata(con, row)
        if metadata["status"] == "cancelled":
            return {"filing": metadata}
        if not metadata["can_cancel"]:
            raise HTTPException(409, "Only approved filings before their first departure can be cancelled. Contact HR for started or past applications.")
        con.execute("INSERT INTO aja_filing_cancellations(filing_id,cancelled_by,original_fingerprint) VALUES(?,?,?)",
                    (row["id"], user["id"], row["fingerprint"]))
        con.execute("UPDATE aja_filings SET fingerprint=? WHERE id=?",
                    ("cancelled:" + reference + ":" + row["fingerprint"], row["id"]))
        # Never remove existing approval or modify attendance evidence.
        return {"filing": filing_metadata(con, row)}


class LateAjaCancellationInput(BaseModel):
    model_config = {"extra": "forbid"}
    reason: str = Field(min_length=1, max_length=600)

    @field_validator("reason")
    @classmethod
    def nonblank_reason(cls, value):
        value = value.strip()
        if not value:
            raise ValueError("Enter the reason for cancellation.")
        return value


@router.post("/api/employee-portal/aja/filings/{reference}/request-cancellation")
def employee_aja_request_cancellation(reference: str, payload: LateAjaCancellationInput,
                                      request: Request, response: Response, user=Depends(employee_user)):
    """Request HR confirmation that an entire started/past application did not proceed."""
    check_csrf(request)
    response.headers["Cache-Control"] = "no-store"
    with closing(connect()) as con, con:
        con.execute("BEGIN IMMEDIATE")
        plan = open_plan(con, reference, user["employee_code"])
        if plan:
            metadata = plan_metadata(con,plan)
            if metadata["status"] == "cancellation_pending":
                return {"filing":metadata}
            if not metadata["can_request_cancel"]:
                raise HTTPException(409, "This plan is not eligible for a cancellation request.")
            con.execute("INSERT INTO aja_plan_cancellation_requests(plan_id,requested_by,reason) VALUES(?,?,?)",
                        (plan["id"], user["id"], payload.reason))
            return {"filing":plan_metadata(con,plan)}
        row = con.execute("""SELECT * FROM aja_filings WHERE reference=? AND employee_code=?
            AND NOT EXISTS (SELECT 1 FROM aja_filing_deletions x WHERE x.filing_id=aja_filings.id)""",
            (reference, user["employee_code"])).fetchone()
        if not row:
            raise HTTPException(404, "AJA filing not found.")
        metadata = filing_metadata(con, row)
        if metadata["status"] == "cancellation_pending":
            return {"filing": metadata}
        if not metadata["can_request_cancel"]:
            raise HTTPException(409, "This filing is not eligible for a cancellation request.")
        con.execute("""INSERT INTO aja_cancellation_requests(filing_id,requested_by,reason)
            VALUES(?,?,?)""", (row["id"], user["id"], payload.reason))
        return {"filing": filing_metadata(con, row)}


class TravelOrderInput(BaseModel):
    model_config = {"extra": "forbid"}
    order_number: str = Field(min_length=6, max_length=105)
    start_date: CalendarDate
    end_date: CalendarDate
    destination: str = Field(min_length=1, max_length=200)
    purpose: str = Field(min_length=1, max_length=500)

    @field_validator("order_number", mode="before")
    @classmethod
    def validate_order_number(cls, value):
        if not isinstance(value, str) or not value.strip():
            raise ValueError("Enter the Travel Order number.")
        match = re.fullmatch(r"RO\s*1(?:\s+(.*))?", value.strip(), re.IGNORECASE)
        if not match:
            raise ValueError("Use the format RO 1 YYYY-MM-NO.")
        suffix = (match.group(1) or "").strip()
        if not suffix:
            raise ValueError("Enter the Travel Order number.")
        parts = re.split(r"[-/]", suffix)
        if len(parts) > 3:
            raise ValueError("Use the format YYYY-MM-NO.")
        year, month, sequence = (parts + [""] * (3 - len(parts)))
        if not re.fullmatch(r"[0-9]{4}", year):
            raise ValueError("Enter a four-digit year.")
        if not 1900 <= int(year) <= 2100:
            raise ValueError("Enter a year from 1900 to 2100.")
        if not month:
            raise ValueError("Enter the month.")
        if not re.fullmatch(r"[0-9]{1,2}", month) or not 1 <= int(month) <= 12:
            raise ValueError("Enter a valid month from 01 to 12.")
        if not sequence:
            raise ValueError("Enter the sequence number.")
        if not re.fullmatch(r"[0-9]+", sequence):
            raise ValueError("The sequence number must contain digits only.")
        if not any(c != "0" for c in sequence):
            raise ValueError("The sequence number must be greater than zero.")
        reference = f"RO 1 {year}-{int(month):02d}-{sequence}"
        if len(reference) > 105:
            raise ValueError("The Travel Order number is too long.")
        return reference

    @field_validator("destination", "purpose", mode="before")
    @classmethod
    def tidy(cls, value):
        return " ".join(value.split()) if isinstance(value, str) else value

    @model_validator(mode="after")
    def validate_period(self):
        if self.end_date < self.start_date:
            raise ValueError("Travel end date must not precede the start date.")
        if (self.end_date - self.start_date).days > 365:
            raise ValueError("Travel period cannot exceed 366 calendar days.")
        if not 1900 <= self.start_date.year <= self.end_date.year <= 2100:
            raise ValueError("Select a valid travel period.")
        return self


def travel_order_metadata(row,con=None):
    result={key: row[key] for key in (
        "reference", "employee_name", "position", "department", "order_number",
        "start_date", "end_date", "destination", "purpose", "filed_at",
        "status", "reviewed_at", "cancelled_at")}
    if con is not None:
        request=con.execute("""SELECT id,reason,requested_at,decision,decided_at FROM travel_cancellation_requests
            WHERE order_id=? ORDER BY id DESC LIMIT 1""",(row["id"],)).fetchone()
        result["cancellation_request"]=request_metadata(con,"travel",row["reference"],request)
        pending=bool(row["status"]=="approved" and request and request["decision"]=="pending")
        meta=void_state(con,"travel",row["reference"],row["status"]=="approved" and not pending and row["end_date"]<datetime.now(timezone(timedelta(hours=8))).date().isoformat())
        result.update(meta)
        if pending:
            result["status"]="cancellation_pending"
        if meta["voided"] or meta["void_requested"]:
            result["status"]="voided" if meta["voided"] else "void_pending"
        result["can_request_cancel"]=result["status"]=="approved"
    return result


@router.get("/api/employee-portal/travel/orders")
def employee_travel_orders(response: Response, user=Depends(employee_user)):
    sweep_filing_cancellations()
    response.headers["Cache-Control"] = "no-store"
    with closing(connect()) as con:
        return {"orders": [{**travel_order_metadata(row,con), "archived": bool(row["employee_archived"])} for row in con.execute(
            """SELECT t.*, EXISTS (SELECT 1 FROM travel_employee_archive a WHERE a.order_id=t.id) AS employee_archived
            FROM travel_orders t WHERE t.employee_code=? ORDER BY t.id DESC""",
            (user["employee_code"],))]}


@router.post("/api/employee-portal/travel/orders/{reference}/archive")
def employee_travel_archive(reference: str, payload: AjaArchiveInput, request: Request,
                            response: Response, user=Depends(employee_user)):
    """Organize personal history without changing official review or attendance."""
    check_csrf(request)
    response.headers["Cache-Control"] = "no-store"
    with closing(connect()) as con, con:
        con.execute("BEGIN IMMEDIATE")
        row = con.execute("SELECT id,status FROM travel_orders WHERE reference=? AND employee_code=?",
                          (reference, user["employee_code"])).fetchone()
        if row is None:
            raise HTTPException(404, "Travel Order not found.")
        if payload.archived:
            if row["status"] not in ("cancelled", "disapproved"):
                raise HTTPException(409, "Only cancelled or declined Travel Orders can be archived.")
            con.execute("INSERT OR IGNORE INTO travel_employee_archive(order_id,archived_by) VALUES(?,?)",
                        (row["id"], user["id"]))
        else:
            con.execute("DELETE FROM travel_employee_archive WHERE order_id=?", (row["id"],))
        return {"archived": payload.archived}


@router.post("/api/employee-portal/travel/orders")
def employee_travel_submit(payload: TravelOrderInput, request: Request,
                           response: Response, user=Depends(employee_user)):
    check_csrf(request)
    response.headers["Cache-Control"] = "no-store"
    if not all(user[k].strip() for k in ("name", "position", "department")):
        raise HTTPException(400, "Ask HR to complete your employee profile first.")
    with closing(connect()) as con, con:
        con.execute("BEGIN IMMEDIATE")
        values = (user["employee_code"], payload.order_number, payload.start_date.isoformat(),
                  payload.end_date.isoformat(), payload.destination, payload.purpose)
        existing = con.execute("""SELECT * FROM travel_orders WHERE employee_code=? AND order_number=?
            AND start_date=? AND end_date=? AND destination=? AND purpose=?
            AND status NOT IN ('cancelled','disapproved')""", values).fetchone()
        if existing:
            return {"order": travel_order_metadata(existing,con), "already_filed": True}
        ref = "TO-" + secrets.token_hex(8).upper()
        con.execute("""INSERT INTO travel_orders(reference,employee_code,order_number,start_date,end_date,
            destination,purpose,employee_name,position,department) VALUES(?,?,?,?,?,?,?,?,?,?)""",
            (ref, *values, user["name"], user["position"], user["department"]))
        row = con.execute("SELECT * FROM travel_orders WHERE reference=?", (ref,)).fetchone()
        return {"order": travel_order_metadata(row,con), "already_filed": False}


@router.post("/api/employee-portal/travel/orders/{reference}/cancel")
def employee_travel_cancel(reference: str, request: Request, response: Response,
                           user=Depends(employee_user)):
    check_csrf(request)
    response.headers["Cache-Control"] = "no-store"
    with closing(connect()) as con, con:
        con.execute("BEGIN IMMEDIATE")
        row = con.execute("SELECT * FROM travel_orders WHERE reference=? AND employee_code=?",
                          (reference, user["employee_code"])).fetchone()
        if row is None:
            raise HTTPException(404, "Travel Order not found.")
        if row["status"] != "pending":
            raise HTTPException(409, "Only pending Travel Orders can be cancelled here. Contact HR for reviewed orders.")
        con.execute("UPDATE travel_orders SET status='cancelled',cancelled_at=CURRENT_TIMESTAMP WHERE id=?",
                    (row["id"],))
        return {"order": travel_order_metadata(con.execute(
            "SELECT * FROM travel_orders WHERE id=?", (row["id"],)).fetchone(),con)}


@router.post("/api/employee-portal/travel/orders/{reference}/request-cancellation")
def employee_travel_request_cancellation(reference: str, payload: LateAjaCancellationInput,
                                         request: Request, response: Response, user=Depends(employee_user)):
    check_csrf(request)
    response.headers["Cache-Control"]="no-store"
    with closing(connect()) as con, con:
        con.execute("BEGIN IMMEDIATE")
        row=con.execute("SELECT * FROM travel_orders WHERE reference=? AND employee_code=?",
                        (reference,user["employee_code"])).fetchone()
        if row is None:
            raise HTTPException(404,"Travel Order not found.")
        meta=travel_order_metadata(row,con)
        if meta["status"]=="cancellation_pending":
            return {"order":meta}
        if not meta["can_request_cancel"]:
            raise HTTPException(409,"This Travel Order is not eligible for cancellation.")
        con.execute("INSERT INTO travel_cancellation_requests(order_id,requested_by,reason) VALUES(?,?,?)",
                    (row["id"],user["id"],payload.reason))
        con.execute("DELETE FROM travel_hr_archive WHERE order_id=?",(row["id"],))
        con.execute("DELETE FROM travel_employee_archive WHERE order_id=?",(row["id"],))
        con.execute("DELETE FROM filing_hr_seen WHERE kind='travel' AND reference=?",(reference,))
        return {"order":travel_order_metadata(row,con)}


# Official blank supplementary form; no employee data is transmitted.
_FORM_6A_URL = "https://www.csc.gov.ph/downloads/memorandum-circulars/category/298-mc-no-05-s-2021-amendment-to-omnibus-rules-on-leave-csc-mc-no-41-s-1998-as-amended?download=2333%3Acs-form-no-6a-s-2020-notice-of-allocation-of-maternity-leave-secured"
# The CSC download page can return a survey instead of PDF bytes. MIAA hosts
# the same official blank two-page form as a direct government PDF.
_FORM_6A_MIRROR = "https://www.miaa.gov.ph/images/stories/downloads2/CS-FORM-NO-6A-SERIES-OF-2020-NOTICE-OF-ALLOCATION-OF-MATERNITY-LEAVE.pdf"
_FORM_6A_LOCK = threading.Lock()


@router.get("/api/employee-portal/leave/forms/6a")
def download_allocation_form(user=Depends(employee_user)):
    from app.db import database_path
    from urllib.request import Request as URLRequest, urlopen
    from urllib.parse import urlparse
    import os
    cache = database_path().parent / "forms" / "CS-Form-6a-2020.pdf"
    limit = 8 * 1024 * 1024
    def valid_pdf(content):
        return content.startswith(b"%PDF-") and b"%%EOF" in content[-2048:]
    with _FORM_6A_LOCK:
        if cache.is_file() and cache.stat().st_size <= limit:
            try:
                existing = cache.read_bytes()
                if valid_pdf(existing):
                    return Response(existing, media_type="application/pdf", headers={"Content-Disposition": 'attachment; filename="CS-Form-6a-2020.pdf"', "Cache-Control":"private, max-age=86400"})
            except OSError:
                pass
        content = None
        for source in (_FORM_6A_MIRROR, _FORM_6A_URL):
            try:
                request = URLRequest(source, headers={"Accept":"application/pdf","User-Agent":"Mozilla/5.0 (compatible; NCSC Forms Download)"})
                with urlopen(request, timeout=8) as remote:
                    destination = urlparse(remote.geturl())
                    if destination.scheme != "https" or destination.hostname not in ("www.csc.gov.ph","csc.gov.ph","www.miaa.gov.ph","miaa.gov.ph"):
                        raise ValueError("Unexpected government download location.")
                    candidate = remote.read(limit+1)
                if len(candidate)>limit or not valid_pdf(candidate):
                    raise ValueError("Government source did not return a complete PDF.")
                content = candidate
                break
            except (OSError,ValueError):
                continue
        if content is None:
            raise HTTPException(503,"The official PDF is temporarily unavailable. Use the official form link or ask HR for a local copy.")
        try:
            cache.parent.mkdir(parents=True,exist_ok=True)
            temporary = cache.with_suffix(".tmp")
            temporary.write_bytes(content)
            os.replace(temporary,cache)
        except OSError:
            pass  # A cache write failure must not prevent this download.
    return Response(content,media_type="application/pdf",headers={"Content-Disposition": 'attachment; filename="CS-Form-6a-2020.pdf"', "Cache-Control":"private, max-age=86400"})


@router.get("/api/employee-portal/leave/credits")
def employee_leave_credits(response: Response,user=Depends(employee_user)):
    from app.leave_credits import employee_balances
    response.headers["Cache-Control"] = "no-store"
    return employee_balances(user["employee_code"])

@router.get("/api/employee-portal/leave/paternity-calendar")
def employee_paternity_calendar(month: CalendarDate,response: Response,leave_type: str="Paternity Leave",session: str="full",user=Depends(employee_user)):
    response.headers["Cache-Control"]="no-store"
    return paternity_working_month(user["employee_code"],month,leave_type,session)


@router.get("/api/employee-portal/leave/computation")
def employee_leave_computation(leave_type: str,start_date: CalendarDate,end_date: CalendarDate,response: Response,
                               session: str="full",detail_option: str="",allocated_days: int=0,details: str="",paternity_delivery: int | None=None,paternity_date: CalendarDate | None=None,paternity_dates: str | None=None,paternity_maternity_end: CalendarDate | None=None,solo_parent_dates: str | None=None,calamity_date: CalendarDate | None=None,calamity_dates: str | None=None,preview: bool=False,vawc_dates: str | None=None,rehabilitation_accident_date: CalendarDate | None=None,rehabilitation_dates: str | None=None,women_surgery_date: CalendarDate | None=None,adoption_case_ref: str | None=None,adoption_dates: str | None=None,user=Depends(employee_user)):
    response.headers["Cache-Control"]="no-store"
    try:
        selected=[CalendarDate.fromisoformat(d) for d in paternity_dates.split(",")] if paternity_dates is not None else None
        solo=[CalendarDate.fromisoformat(d) for d in solo_parent_dates.split(",")] if solo_parent_dates is not None else None
        calamity=[CalendarDate.fromisoformat(d) for d in calamity_dates.split(",")] if calamity_dates is not None else None
        vawc=[CalendarDate.fromisoformat(d) for d in vawc_dates.split(",")] if vawc_dates is not None else None
        rehab=[CalendarDate.fromisoformat(d) for d in rehabilitation_dates.split(",")] if rehabilitation_dates is not None else None
        adoption=[CalendarDate.fromisoformat(d) for d in adoption_dates.split(",")] if adoption_dates is not None else None
    except ValueError:
        raise HTTPException(422,"Invalid intermittent leave dates.")
    return quote_leave(leave_type,start_date,end_date,session,detail_option,allocated_days,user["employee_code"],details,paternity_delivery,paternity_date,selected,paternity_maternity_end,solo,calamity_date,calamity,preview,vawc_dates=vawc,rehabilitation_accident_date=rehabilitation_accident_date,rehabilitation_dates=rehab,women_surgery_date=women_surgery_date,adoption_case_ref=adoption_case_ref,adoption_dates=adoption)


@router.get("/api/employee-portal/leave/applications")
def employee_leave_list(response: Response,user=Depends(employee_user)):
    response.headers["Cache-Control"] = "no-store"
    return list_leaves(user["employee_code"])

@router.get("/api/employee-portal/leave/applications/{reference}")
def employee_leave_detail(reference: str,response: Response,user=Depends(employee_user)):
    response.headers["Cache-Control"] = "no-store"
    return get_leave(reference,user["employee_code"])

@router.get("/api/employee-portal/leave/applications/{reference}/document")
def employee_leave_document(reference: str,response: Response,print_ready: bool=False,
                            download_ready: bool=False,user=Depends(employee_user)):
    import hashlib
    import json
    response.headers["Cache-Control"] = "no-store"
    row=get_leave(reference,user["employee_code"])
    allowed=row["status"] in ("pending", "recommended", "approval_recorded") and not row["cancellation_requested"] and not row["void_requested"]
    if print_ready and download_ready:
        raise HTTPException(400,"Select either printing or downloading.")
    if (print_ready or download_ready) and not allowed:
        raise HTTPException(409,"Print and download are available for active filings with no pending cancellation.")
    version=hashlib.sha256(json.dumps(row,sort_keys=True,default=str).encode("utf-8")).hexdigest()
    pdf,warnings=build_leave_pdf(row)
    if print_ready:
        return {"previews":list(_render_pdf_images(pdf,300/72)), "version":version, "can_export":True}
    if download_ready:
        return {"pdf":b64encode(pdf).decode("ascii"), "version":version, "can_export":True,
                "filename":filing_download_filename("Leave",row["employee_name"],reference)}
    return {"previews":list(_render_pdf_images(pdf, 2.0)), "warnings":warnings,
            "version":version, "can_export":allowed, "filing":row}


@router.post("/api/employee-portal/leave/applications",status_code=201)
def employee_leave_submit(payload: LeaveInput,request: Request,response: Response,user=Depends(employee_user)):
    check_csrf(request)
    response.headers["Cache-Control"] = "no-store"
    return submit_leave(payload,user)

@router.post("/api/employee-portal/leave/applications/{reference}/archive")
def employee_leave_archive(reference: str,payload: LeaveArchiveInput,request: Request,response: Response,user=Depends(employee_user)):
    check_csrf(request)
    response.headers["Cache-Control"] = "no-store"
    return set_leave_archive(reference,payload.archived,user["id"],user["employee_code"])

@router.post("/api/employee-portal/leave/applications/{reference}/cancel")
def employee_leave_cancel(reference: str,request: Request,response: Response,payload: LeaveCancelInput | None = None,user=Depends(employee_user)):
    check_csrf(request)
    response.headers["Cache-Control"] = "no-store"
    return cancel_leave(reference,user,payload.expected_status if payload else None)


@router.post("/api/employee-portal/leave/applications/{reference}/withdraw-cancellation")
def employee_withdraw_cancellation(reference: str,request: Request,response: Response,request_id: int,user=Depends(employee_user)):
    check_csrf(request)
    response.headers["Cache-Control"]="no-store"
    return withdraw_leave_cancellation(reference,user,request_id)


@router.post("/api/employee-portal/filings/{kind}/{reference}/request-void")
def employee_request_void(kind: Kind, reference: str, payload: VoidRequestInput, request: Request, user=Depends(employee_user)):
    check_csrf(request)
    return request_void(kind,reference,payload,user)
