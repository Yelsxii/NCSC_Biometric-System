"""NCSC Biometric Attendance System — local-only FastAPI application.

Attendance scans stay on this machine. Connector sync reads a local SQLite
file and does not open the K14.
"""
from __future__ import annotations

import datetime as dt
import calendar
import json
import os
import re
import secrets
import sqlite3
from contextlib import closing
from pathlib import Path
from typing import Literal

from dotenv import load_dotenv
from fastapi import BackgroundTasks, Depends, FastAPI, File, Form, HTTPException, Request, UploadFile
from itsdangerous import URLSafeTimedSerializer, BadSignature, SignatureExpired
from fastapi.responses import FileResponse, JSONResponse, Response
from app.employee_portal import router as employee_portal_router, filing_metadata, render_saved_pdf, pending_plans, open_plan, plan_metadata, render_plan_preview, travel_order_metadata
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, Field, field_validator, model_validator
from starlette.middleware.sessions import SessionMiddleware

from app.db import connect, initialize, register_scan_metadata
from app.filing_void import Kind, VoidDecisionInput, review_void
from app.filing_cancellation import start_filing_cancellation_sync, stop_filing_cancellation_sync, sweep_filing_cancellations
from app.leave_management import LeaveReview, LeaveArchiveInput, list_leaves, get_leave, review_leave, set_leave_archive, start_leave_cancellation_sync, stop_leave_cancellation_sync
from app.leave_print import build_leave_pdf
from app.leave_adjustment_report import build_report as build_leave_adjustment_report
from app.parser import MAX_BYTES, digest, parse_attlog
from app.payroll_preview import MAX_PAYROLL_BYTES
from app.payroll_history import archive_items, archive_file, import_preview, preview_archive, warm_archive
from app.payroll_salary import salary_router, attach_history
from app.ingestion import insert_punches
from app.k14_sync import run_sync, safe_error, start_background_sync, status_view, stop_background_sync
from app.security import check_password
from app.reports import preview_k14_report
from app.registry import parse_staff, clean
from app.lan import status as lan_status, tcp_probe
from app.attendance_insights import (AssessmentInput, OffsetAction, OffsetDecision, assessment,
    internship_progress, record_action, decide_offset)
from app.offset_report import pdf_report, docx_report, report_preview
from app.profiles import RegistrationInput, ProfileUpdateInput, get_profile, list_profiles, save_profile, set_directory_archived, employee_name_order
from app.attendance import (DayReviewInput, CalendarInput, decorate_days, save_day_review, save_calendar,
                            apply_official_activity, official_activity_conflict, valid_day)
from app.activity_mapping import activity_pairs, dtr_aja_periods
from app.dtr_sources import present_day
from app import remote_attendance as remote
from app.work_calendar import ArrangementInput, EndArrangementInput, calendar_data, save_arrangement, end_arrangement, load_rules, work_plan, anomaly_dates, apply_day
from app.holiday_sync import start_holiday_sync, stop_holiday_sync, request_holiday_sync, review_candidate
from app.live_attendance import live_status
from app.filing_attendance import filing_days
from app.dtr_sources import sick_filing_days, apply_sick_filing, maternity_filing_days, apply_maternity_filing
from app.bionet_roster import reconcile_workcodes
from app.bionet_attendance import apply_evidence, active as bionet_active
from app.manual_dtr import (MAX_MANUAL_BYTES, parse_package, preview_package, import_package,
                            mapping_hash, automatic_status, start_local_source_sync, stop_local_source_sync)

load_dotenv()
secret = os.environ.get("SECRET_KEY", "")
if len(secret) < 32 or secret == "CHANGE_ME_TO_A_LONG_RANDOM_VALUE":
    raise RuntimeError("Set a random SECRET_KEY (at least 32 characters) in your .env file.")

app = FastAPI(title="NCSC Biometric System", docs_url=None, redoc_url=None, openapi_url=None)
class PortalSessionMiddleware:
    """Choose exactly one session namespace per request; never merge identities.

    Different cookie names and derived signing keys prevent cross-portal
    authentication, including when a cookie is manually copied between names.
    """
    def __init__(self, app, secret_key: str, https_only: bool = False):
        import hashlib
        import hmac
        def signing_key(portal: str) -> str:
            return hmac.new(secret_key.encode("utf-8"), ("ncsc-session:" + portal).encode("utf-8"),
                            hashlib.sha256).hexdigest()
        options = dict(same_site="strict", https_only=https_only, max_age=8 * 60 * 60)
        self.app = app
        self.admin = SessionMiddleware(app, secret_key=signing_key("admin"),
                                       session_cookie="ncsc_admin_session", **options)
        self.employee = SessionMiddleware(app, secret_key=signing_key("employee"),
                                          session_cookie="ncsc_employee_session",
                                          path="/api/employee-portal", **options)

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http":
            await self.app(scope, receive, send)
            return
        path = scope.get("path", "")
        if path == "/api/employee-portal" or path.startswith("/api/employee-portal/"):
            await self.employee(scope, receive, send)
        elif path.startswith("/api/"):
            await self.admin(scope, receive, send)
        else:
            await self.app(scope, receive, send)


app.add_middleware(
    PortalSessionMiddleware, secret_key=secret,
    https_only=os.getenv("COOKIE_HTTPS_ONLY", "false").lower() == "true",
)
ROOT = Path(__file__).resolve().parent
app.mount("/static", StaticFiles(directory=ROOT / "static"), name="static")
app.include_router(employee_portal_router)
CODE_RE = re.compile(r"^[A-Za-z0-9._-]{1,64}$")


@app.on_event("startup")
def on_startup() -> None:
    initialize()
    start_leave_cancellation_sync()
    start_filing_cancellation_sync()
    start_background_sync()
    start_local_source_sync()
    start_holiday_sync()


@app.on_event("shutdown")
def on_shutdown() -> None:
    stop_filing_cancellation_sync()
    stop_leave_cancellation_sync()
    stop_background_sync()
    stop_local_source_sync()
    stop_holiday_sync()


@app.middleware("http")
async def no_cache_sensitive(request: Request, call_next):
    response = await call_next(request)
    if request.url.path.startswith("/api/"):
        response.headers["Cache-Control"] = "no-store"
    response.headers["X-Content-Type-Options"] = "nosniff"
    response.headers["X-Frame-Options"] = "DENY"
    return response


def current_user(request: Request) -> dict:
    uid = request.session.get("uid")
    if not isinstance(uid, int):
        raise HTTPException(401, "Sign in required.")
    with closing(connect()) as con:
        row = con.execute("SELECT id,username,role FROM users WHERE id=?", (uid,)).fetchone()
        if row is None:
            request.session.clear()
            raise HTTPException(401, "Session expired.")
        return dict(row)


def require_admin(user: dict = Depends(current_user)) -> dict:
    if user["role"] != "admin":
        raise HTTPException(403, "Administrator access required.")
    return user


def payroll_access(user: dict) -> bool:
    return user.get("role") == "admin"

def require_payroll(user: dict = Depends(current_user)) -> dict:
    if not payroll_access(user):
        raise HTTPException(403, "Payroll access requires a Regional Admin account.")
    return user

def require_csrf(request: Request) -> None:
    expected = request.session.get("csrf")
    received = request.headers.get("x-csrf-token")
    if not expected or not received or not secrets.compare_digest(expected, received):
        raise HTTPException(403, "Invalid session token. Refresh and try again.")


class LoginInput(BaseModel):
    username: str = Field(min_length=1, max_length=40)
    password: str = Field(min_length=1, max_length=256)


class ActivityInput(BaseModel):
    employee_code: str = Field(min_length=1, max_length=64)
    category: Literal["AJA", "Fieldwork", "Official Business", "Travel Order"]
    reference: str = Field(default="", max_length=140)
    purpose: str = Field(default="", max_length=600)
    start_at: dt.datetime
    end_at: dt.datetime

    @field_validator("employee_code", "reference", "purpose", mode="before")
    @classmethod
    def trim_text(cls, value):
        return value.strip() if isinstance(value, str) else value

    @field_validator("employee_code")
    @classmethod
    def valid_code(cls, value: str) -> str:
        if not CODE_RE.fullmatch(value):
            raise ValueError("Employee code contains unsupported characters.")
        return value

    @model_validator(mode="after")
    def valid_times(self):
        if self.start_at.tzinfo is not None or self.end_at.tzinfo is not None:
            raise ValueError("Use local timestamps without timezone offsets (Asia/Manila).")
        if self.end_at <= self.start_at:
            raise ValueError("End must be later than start.")
        if not all(2000 <= value.year <= 2100 for value in (self.start_at, self.end_at)):
            raise ValueError("Dates must be between 2000 and 2100.")
        if self.end_at - self.start_at > dt.timedelta(days=366):
            raise ValueError("A single record cannot exceed 366 days.")
        if not self.reference and not self.purpose:
            raise ValueError("Enter an existing document reference or a short purpose.")
        return self


class VoidInput(BaseModel):
    reason: str = Field(min_length=3, max_length=300)

    @field_validator("reason", mode="before")
    @classmethod
    def trim_reason(cls, value):
        return value.strip() if isinstance(value, str) else value


class EmployeeInput(BaseModel):
    display_name: str = Field(min_length=1, max_length=140)
    department: str = Field(default="", max_length=140)

    @field_validator("display_name", "department", mode="before")
    @classmethod
    def valid_text(cls, value):
        return clean(value, 140, "Staff metadata") if isinstance(value, str) else value


class WorkCodeInput(BaseModel):
    label: str = Field(min_length=1, max_length=100)
    activity_type: Literal["Unclassified", "Regular", "AJA", "Fieldwork", "Official Business", "Travel Order"]
    direction: Literal["Unspecified", "IN", "OUT"] = "Unspecified"

    @model_validator(mode="after")
    def direction_matches_activity(self):
        if self.activity_type not in ("AJA", "Travel Order") and self.direction != "Unspecified":
            raise ValueError("IN/OUT mapping is only for AJA or Travel Order.")
        return self

    @field_validator("label", mode="before")
    @classmethod
    def valid_label(cls, value):
        return clean(value, 100, "Work code label") if isinstance(value, str) else value


@app.get("/api/employee-profiles")
def employee_profiles(q: str = "", category: str = "All", status: str = "All", page: int = 1,
                      limit: int = 15, archived: bool = False, user: dict = Depends(current_user)):
    if archived and user["role"] != "admin":
        raise HTTPException(403, "Administrator access required.")
    return list_profiles(q.strip(), category, status, page, limit, archived)


@app.get("/api/employee-profiles/{employee_code}")
def employee_profile(employee_code: str, user: dict = Depends(current_user)):
    return get_profile(employee_code)


@app.post("/api/employee-profiles", status_code=201)
def register_employee_profile(payload: RegistrationInput, request: Request, user: dict = Depends(require_admin)):
    require_csrf(request)
    return save_profile(payload.employee_code, payload, user["id"], creating=True)


@app.put("/api/employee-profiles/{employee_code}")
def update_employee_profile(employee_code: str, payload: ProfileUpdateInput, request: Request,
                            user: dict = Depends(require_admin)):
    require_csrf(request)
    return save_profile(employee_code, payload, user["id"], creating=False)


@app.delete("/api/employee-profiles/{employee_code}")
def archive_employee_profile(employee_code: str, request: Request, user: dict = Depends(require_admin)):
    require_csrf(request)
    return set_directory_archived(employee_code, True, user["id"])


class PermanentEmployeeDelete(BaseModel):
    token: str = Field(pattern=r"^[0-9a-f]{64}$")
    confirmation: str = Field(pattern=r"^DELETE$")


@app.post("/api/employee-profiles/{employee_code}/permanent-delete")
def permanently_delete_employee(employee_code: str, payload: PermanentEmployeeDelete,
                                request: Request, user: dict = Depends(require_admin)):
    require_csrf(request)
    from app.employee_deletion import delete_confirmed
    try:
        if not delete_confirmed(employee_code,payload.token,user["id"]):
            raise HTTPException(404, "Employee record not found.")
    except ValueError as exc:
        raise HTTPException(409,str(exc)) from exc
    except sqlite3.IntegrityError as exc:
        raise HTTPException(409,"Linked records prevented deletion. Nothing was deleted.") from exc
    return {"ok":True,"permanently_deleted":True}


@app.post("/api/employee-profiles/{employee_code}/restore")
def restore_employee_profile(employee_code: str, request: Request, user: dict = Depends(require_admin)):
    require_csrf(request)
    return set_directory_archived(employee_code, False, user["id"])


@app.get("/")
def home():
    return FileResponse(ROOT / "index.html")


@app.post("/api/login")
def login(payload: LoginInput, request: Request):
    with closing(connect()) as con:
        row = con.execute(
            "SELECT id,username,role,password_hash FROM users WHERE username=?",
            (payload.username.strip().lower(),),
        ).fetchone()
    if not row or not check_password(payload.password, row["password_hash"]):
        raise HTTPException(401, "Invalid username or password.")
    request.session.clear()
    request.session["uid"] = row["id"]
    request.session["csrf"] = secrets.token_urlsafe(32)
    return {"username": row["username"], "role": row["role"], "csrf": request.session["csrf"], "payroll_access": payroll_access(dict(row))}


@app.post("/api/logout")
def logout(request: Request, _user: dict = Depends(current_user)):
    require_csrf(request)
    request.session.clear()
    return {"ok": True}


@app.get("/api/me")
def me(request: Request, user: dict = Depends(current_user)):
    return {**user, "csrf": request.session.get("csrf"), "payroll_access": payroll_access(user)}


@app.get("/api/overview")
def overview(user: dict = Depends(current_user)):
    with closing(connect()) as con:
        totals = {
            "scans": con.execute("SELECT COUNT(*) FROM punches").fetchone()[0],
            "employees": con.execute("SELECT COUNT(*) FROM employees").fetchone()[0],
            "imports": con.execute("SELECT COUNT(*) FROM import_batches").fetchone()[0],
            "activities": con.execute("SELECT COUNT(*) FROM activity_records WHERE status='recorded'").fetchone()[0],
        }
        recent = [dict(x) for x in con.execute(
            "SELECT id,original_name,total_records,inserted_records,imported_at "
            "FROM import_batches ORDER BY id DESC LIMIT 6"
        ).fetchall()]
        latest = con.execute("SELECT MAX(happened_at) FROM punches").fetchone()[0]
        daily = []
        if latest:
            end = dt.date.fromisoformat(latest[:10])
            start = end - dt.timedelta(days=6)
            counts = dict(con.execute(
                "SELECT substr(happened_at,1,10),COUNT(*) FROM punches "
                "WHERE happened_at>=? GROUP BY substr(happened_at,1,10)",
                (start.isoformat(),),
            ).fetchall())
            daily = [{"date": (start + dt.timedelta(days=i)).isoformat(),
                      "scans": counts.get((start + dt.timedelta(days=i)).isoformat(), 0)}
                     for i in range(7)]
    return {"totals": totals, "recent_imports": recent, "daily_scans": daily,
            "phase": "Attendance monitoring", "connection": _device_payload(user),
            "attendance_sync": status_view(include_errors=user["role"] == "admin")}


@app.get("/api/punches")
def punches(limit: int = 100, employee_code: str = "", offset: int = 0,
            date_from: dt.date | None = None, date_to: dt.date | None = None,
            user: dict = Depends(current_user)):
    if not 1 <= limit <= 250:
        raise HTTPException(400, "Limit must be between 1 and 250.")
    if employee_code and not CODE_RE.fullmatch(employee_code):
        raise HTTPException(400, "Invalid employee code.")
    if not 0 <= offset <= 1_000_000:
        raise HTTPException(400, "Invalid page offset.")
    if any(d and not 2000 <= d.year <= 2100 for d in (date_from, date_to)):
        raise HTTPException(400, "Dates must be between 2000 and 2100.")
    if date_from and date_to and date_to < date_from:
        raise HTTPException(400, "End date must be on or after the start date.")
    sql = ("SELECT p.id,p.employee_code,e.display_name,p.happened_at,p.device_id,p.status_code,p.verification_code,p.work_code, "
           "w.label AS work_label,w.activity_type,EXISTS(SELECT 1 FROM punch_voids v WHERE v.employee_code=p.employee_code AND v.happened_at=p.happened_at) AS voided, "
           "(SELECT v.reason FROM punch_voids v WHERE v.employee_code=p.employee_code AND v.happened_at=p.happened_at) AS void_reason FROM punches p LEFT JOIN employees e ON e.employee_code=p.employee_code "
           "LEFT JOIN work_codes w ON w.device_id=p.device_id AND w.work_code=p.work_code ")
    args: list = []
    filters = []
    if employee_code:
        filters.append("p.employee_code=?")
        args.append(employee_code)
    if date_from:
        filters.append("p.happened_at>=?")
        args.append(date_from.isoformat())
    if date_to:
        filters.append("p.happened_at<?")
        args.append((date_to + dt.timedelta(days=1)).isoformat())
    where = "WHERE " + " AND ".join(filters) + " " if filters else ""
    sql += where + "ORDER BY p.happened_at DESC, p.id DESC LIMIT ? OFFSET ?"
    with closing(connect()) as con:
        total = con.execute("SELECT COUNT(*) FROM punches p " + where, args).fetchone()[0]
        rows = [dict(x) for x in con.execute(sql, [*args, limit, offset]).fetchall()]
    return {"items": rows, "total": total,
            "note": "Raw codes are not yet verified as clock-IN or clock-OUT."}


app.include_router(salary_router(require_payroll, require_csrf))


@app.get("/api/payroll/history")
def payroll_history(background_tasks: BackgroundTasks, user: dict = Depends(require_payroll)):
    items = archive_items()
    newest = next((item["id"] for item in items if not item["special"]), None)
    if newest:
        background_tasks.add_task(warm_archive, newest)
    return JSONResponse({"items": items}, headers={"Cache-Control": "no-store"})


@app.get("/api/payroll/history/{source_id}/file")
def payroll_history_file(source_id: str, user: dict = Depends(require_payroll)):
    path = archive_file(source_id)
    if path is None:
        raise HTTPException(404, "Archived workbook not found.")
    return FileResponse(path, filename=path.name, media_type="application/octet-stream",
                        headers={"Cache-Control": "no-store", "X-Content-Type-Options": "nosniff"})


@app.get("/api/payroll/history/{source_id}/preview")
def payroll_history_preview(source_id: str, user: dict = Depends(require_payroll)):
    path = archive_file(source_id)
    if path is None:
        raise HTTPException(404, "Archived workbook not found.")
    if "-special" in source_id:
        raise HTTPException(400, "Special payroll requires separate review.")
    try:
        with path.open("rb") as stream:
            raw = stream.read(MAX_PAYROLL_BYTES + 1)
        result = attach_history(preview_archive(raw, source_id[:7], path.parent))
        return JSONResponse(result, headers={"Cache-Control": "no-store", "Pragma": "no-cache"})
    except ValueError as exc:
        return JSONResponse({"detail": str(exc)}, status_code=400, headers={"Cache-Control": "no-store"})
    except Exception:
        return JSONResponse({"detail": "Cannot safely read this archived workbook."}, status_code=400,
                            headers={"Cache-Control": "no-store"})


@app.post("/api/payroll/preview")
async def payroll_import_preview(request: Request, file: UploadFile = File(...),
                                 month: str = Form(...), user: dict = Depends(require_payroll)):
    require_csrf(request)
    try:
        if not (file.filename or "").lower().endswith((".xlsx", ".xlsm")):
            raise ValueError("Choose an XLSX or XLSM payroll workbook.")
        raw = await file.read(MAX_PAYROLL_BYTES + 1)
        from starlette.concurrency import run_in_threadpool
        result = await run_in_threadpool(import_preview, raw, month)
        result = await run_in_threadpool(attach_history, result)
        return JSONResponse(result, headers={"Cache-Control": "no-store", "Pragma": "no-cache"})
    except ValueError as exc:
        return JSONResponse({"detail": str(exc)}, status_code=400, headers={"Cache-Control": "no-store"})
    except Exception:
        return JSONResponse({"detail": "Cannot safely read this payroll workbook."}, status_code=400, headers={"Cache-Control": "no-store"})
    finally:
        await file.close()


@app.post("/api/imports/preview")
async def preview(request: Request, file: UploadFile = File(...), user: dict = Depends(require_admin)):
    require_csrf(request)
    raw = await file.read(MAX_BYTES + 1)
    try:
        filename = (file.filename or "").lower()
        if filename.endswith(".xls"):
            return preview_k14_report(raw)
        if not filename.endswith((".dat", ".txt")):
            raise ValueError("Choose a .dat/.txt source log or a .xls device report.")
        records = parse_attlog(raw)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    fingerprint = digest(raw)
    with closing(connect()) as con:
        exists = con.execute("SELECT id FROM import_batches WHERE file_sha256=?", (fingerprint,)).fetchone()
    return {
        "format": "source", "rows": len(records), "employees": len({r.employee_code for r in records}),
        "earliest": min(r.happened_at for r in records),
        "latest": max(r.happened_at for r in records),
        "sha256": fingerprint, "already_imported": bool(exists),
        "codes": sorted({r.status_code for r in records}),
        "message": "Preview only. No data was stored.",
    }


@app.post("/api/imports")
async def import_file(request: Request, file: UploadFile = File(...), user: dict = Depends(require_admin)):
    require_csrf(request)
    if (file.filename or "").lower().endswith(".xls"):
        raise HTTPException(400, "Excel reports cannot supply raw scans. Use Import staff names for the roster, or select the _attlog.dat file for attendance.")
    raw = await file.read(MAX_BYTES + 1)
    try:
        records = parse_attlog(raw)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    filename = (file.filename or "attlog.dat").replace("\\", "/").split("/")[-1]
    if not re.fullmatch(r"[A-Za-z0-9._() -]{1,140}", filename) or not filename.lower().endswith((".dat", ".txt")):
        raise HTTPException(400, "Please upload a .dat or .txt attendance log.")
    with closing(connect()) as con:
        try:
            with con:
                cur = con.execute(
                    "INSERT INTO import_batches(file_sha256,original_name,total_records,inserted_records,imported_by) "
                    "VALUES(?,?,?,?,?)", (digest(raw), filename, len(records), 0, user["id"]),
                )
                batch_id = cur.lastrowid
                inserted = insert_punches(con, records, batch_id)
                con.execute("UPDATE import_batches SET inserted_records=? WHERE id=?", (inserted,batch_id))
                con.execute(
                    "INSERT INTO audit_events(actor_id,action,entity,entity_id,details) VALUES(?,?,?,?,?)",
                    (user["id"],"import","import_batch",batch_id,f"{inserted} new records"),
                )
        except sqlite3.IntegrityError as exc:
            if "file_sha256" in str(exc):
                raise HTTPException(409, "This exact file has already been imported.") from exc
            raise HTTPException(409, "Could not import this file.") from exc
    return {"batch_id": batch_id, "total": len(records), "inserted": inserted, "duplicates": len(records)-inserted}


@app.get("/api/fieldwork")
def list_fieldwork(user: dict = Depends(current_user)):
    with closing(connect()) as con:
        rows = [dict(x) for x in con.execute(
            "SELECT id,employee_code,category,location,reason,start_at,end_at,status,created_at,reviewed_at "
            "FROM fieldwork ORDER BY id DESC LIMIT 250"
        ).fetchall()]
    return {"items": rows}


@app.post("/api/fieldwork")
@app.post("/api/fieldwork/{item_id}/decision")
def retired_approval_flow(request: Request, user: dict = Depends(require_admin)):
    """Keep old records readable; an outdated client must not create new requests."""
    require_csrf(request)
    raise HTTPException(410, "Activity approvals have been retired. Record an existing office reference in /api/activities.")


@app.get("/api/activities")
def list_activities(user: dict = Depends(current_user)):
    with closing(connect()) as con:
        rows = [dict(x) for x in con.execute(
            "SELECT id,employee_code,category,reference,purpose,start_at,end_at,status,created_at,void_reason "
            "FROM activity_records ORDER BY id DESC LIMIT 250"
        )]
        legacy = [dict(x) for x in con.execute(
            "SELECT id,employee_code,category,location,reason,start_at,end_at,status "
            "FROM fieldwork ORDER BY id DESC LIMIT 250"
        )]
    return {"items": rows, "legacy_items": legacy}


@app.post("/api/activities", status_code=201)
def record_activity(payload: ActivityInput, request: Request, user: dict = Depends(require_admin)):
    require_csrf(request)
    with closing(connect()) as con:
        try:
            with con:
                con.execute("BEGIN IMMEDIATE")
                if con.execute("SELECT 1 FROM k14_id_lifecycle l WHERE employee_code=? AND NOT EXISTS(SELECT 1 FROM employee_profiles p WHERE p.employee_code=l.employee_code)", (payload.employee_code,)).fetchone():
                    raise HTTPException(409, "Complete the fresh K14 registration before adding activity records.")
                cur = con.execute(
                    "INSERT INTO activity_records(employee_code,category,reference,purpose,start_at,end_at,recorded_by) "
                    "VALUES(?,?,?,?,?,?,?)",
                    (payload.employee_code,payload.category,payload.reference,payload.purpose,
                     payload.start_at.isoformat(sep=" "),payload.end_at.isoformat(sep=" "),user["id"]),
                )
                aid = cur.lastrowid
                # Approved-office references may cover staff without any office scans.
                # Keep those employee IDs in the attendance register as unscanned IDs.
                con.execute("INSERT OR IGNORE INTO employees(employee_code) VALUES(?)",
                            (payload.employee_code,))
                con.execute(
                    "INSERT INTO audit_events(actor_id,action,entity,entity_id) VALUES(?,?,?,?)",
                    (user["id"],"recorded","activity_record",aid),
                )
        except sqlite3.IntegrityError as exc:
            raise HTTPException(409, "This activity reference has already been recorded.") from exc
    return {"id": aid, "status": "recorded"}


@app.post("/api/activities/{item_id}/void")
def void_activity(item_id: int, payload: VoidInput, request: Request, user: dict = Depends(require_admin)):
    require_csrf(request)
    with closing(connect()) as con:
        with con:
            cur = con.execute(
                "UPDATE activity_records SET status='voided',voided_by=?,voided_at=CURRENT_TIMESTAMP,void_reason=? "
                "WHERE id=? AND status='recorded'", (user["id"],payload.reason,item_id),
            )
            if cur.rowcount != 1:
                raise HTTPException(409, "Record not found or already voided.")
            con.execute(
                "INSERT INTO audit_events(actor_id,action,entity,entity_id,details) VALUES(?,?,?,?,?)",
                (user["id"],"voided","activity_record",item_id,payload.reason),
            )
    return {"ok": True, "status": "voided"}


@app.get("/api/employees")
def employee_ids(user: dict = Depends(current_user)):
    with closing(connect()) as con:
        codes = [r[0] for r in con.execute(
            "SELECT employee_code FROM punches UNION SELECT employee_code FROM activity_records "
            "UNION SELECT employee_code FROM fieldwork UNION SELECT employee_code FROM employees ORDER BY employee_code"
        )]
        names = {r["employee_code"]: dict(r) for r in con.execute("SELECT * FROM employees")}
    return {"items": codes, "staff": [names.get(code, {"employee_code": code, "display_name": "", "department": "", "name_source": "reference"}) for code in codes]}


@app.put("/api/employees/{employee_code}")
def save_employee(employee_code: str, payload: EmployeeInput, request: Request, user: dict = Depends(require_admin)):
    require_csrf(request)
    if not CODE_RE.fullmatch(employee_code):
        raise HTTPException(400, "Invalid employee ID.")
    with closing(connect()) as con, con:
        if con.execute("SELECT 1 FROM k14_id_lifecycle WHERE employee_code=?", (employee_code,)).fetchone():
            raise HTTPException(409, "Complete the fresh K14 registration through Employees.")
        if con.execute("SELECT 1 FROM employee_profiles WHERE employee_code=?", (employee_code,)).fetchone():
            raise HTTPException(409, "Use Edit profile to update this employee's verified name and department.")
        con.execute(
            "INSERT INTO employees(employee_code,display_name,department,name_source) VALUES(?,?,?,'manual') "
            "ON CONFLICT(employee_code) DO UPDATE SET display_name=excluded.display_name,department=excluded.department,"
            "name_source='manual',updated_at=CURRENT_TIMESTAMP",
            (employee_code,payload.display_name,payload.department),
        )
        con.execute("INSERT INTO audit_events(actor_id,action,entity,entity_id,details) VALUES(?,?,?,0,?)",
                    (user["id"],"saved","employee",employee_code))
    return {"ok": True}


def roster_changes(con, rows: list[dict]) -> list[dict]:
    existing = {r["employee_code"]: dict(r) for r in con.execute("SELECT * FROM employees")}
    verified = {r[0] for r in con.execute("SELECT employee_code FROM employee_profiles")}
    result = []
    for row in rows:
        old = existing.get(row["employee_code"])
        if row["employee_code"] not in verified and con.execute("SELECT 1 FROM k14_id_lifecycle WHERE employee_code=?", (row["employee_code"],)).fetchone():
            result.append({**row,"change":"conflict","existing_name":old["display_name"] if old else ""})
            continue
        if row["employee_code"] in verified:
            same = row["display_name"] == old["display_name"] and (not row["department"] or row["department"] == old["department"])
            result.append({**row, "change": "unchanged" if same else "conflict", "existing_name": old["display_name"]})
            continue
        change = "new"
        if old:
            conflict = any(old[key] and row[key] and old[key] != row[key] for key in ("display_name", "department"))
            fills = any(not old[key] and row[key] for key in ("display_name", "department"))
            change = "conflict" if conflict else "fill" if fills else "unchanged"
        result.append({**row, "change": change, "existing_name": old["display_name"] if old else ""})
    return result


async def read_roster(file: UploadFile) -> list[dict]:
    raw = await file.read(MAX_BYTES + 1)
    try:
        return parse_staff(raw, file.filename or "")
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc


@app.post("/api/employees/import/preview")
async def preview_employees(request: Request, file: UploadFile = File(...), user: dict = Depends(require_admin)):
    require_csrf(request)
    rows = await read_roster(file)
    with closing(connect()) as con:
        changes = roster_changes(con, rows)
    counts = {kind: sum(row["change"] == kind for row in changes) for kind in ("new", "fill", "unchanged", "conflict")}
    return {"total": len(changes), "counts": counts, "items": changes[:100], "preview_limit": 100}


@app.post("/api/employees/import")
async def import_employees(request: Request, file: UploadFile = File(...), user: dict = Depends(require_admin)):
    require_csrf(request)
    rows = await read_roster(file)
    with closing(connect()) as con, con:
        # Acquire the write transaction before comparing names to avoid a stale
        # preview overwriting a concurrently edited staff record.
        con.execute("BEGIN IMMEDIATE")
        changes = roster_changes(con, rows)
        for row in changes:
            if row["change"] == "new":
                con.execute("INSERT INTO employees(employee_code,display_name,department,name_source) VALUES(?,?,?,'roster')",
                            (row["employee_code"],row["display_name"],row["department"]))
            elif row["change"] == "fill":
                con.execute(
                    "UPDATE employees SET display_name=CASE WHEN display_name='' THEN ? ELSE display_name END,"
                    "department=CASE WHEN department='' THEN ? ELSE department END,name_source='roster',updated_at=CURRENT_TIMESTAMP "
                    "WHERE employee_code=?", (row["display_name"],row["department"],row["employee_code"]),
                )
        counts = {kind: sum(row["change"] == kind for row in changes) for kind in ("new", "fill", "unchanged", "conflict")}
        con.execute("INSERT INTO audit_events(actor_id,action,entity,entity_id,details) VALUES(?,?,?,0,?)",
                    (user["id"],"imported","employee_roster",str(counts)))
    return {"total": len(changes), "counts": counts}


@app.get("/api/work-codes")
def work_code_list(user: dict = Depends(current_user)):
    with closing(connect()) as con:
        items = [dict(r) for r in con.execute(
            "SELECT w.*,COUNT(p.id) AS scan_count FROM work_codes w LEFT JOIN punches p "
            "ON p.device_id=w.device_id AND p.work_code=w.work_code GROUP BY w.device_id,w.work_code ORDER BY w.device_id,w.work_code"
        )]
    return {"items": items}


@app.put("/api/work-codes/{device_id}/{work_code}")
def save_work_code(device_id: str, work_code: str, payload: WorkCodeInput, request: Request,
                   user: dict = Depends(require_admin)):
    require_csrf(request)
    if not CODE_RE.fullmatch(device_id) or not CODE_RE.fullmatch(work_code):
        raise HTTPException(400, "Invalid device or work code.")
    with closing(connect()) as con, con:
        previous = con.execute(
            "SELECT label,activity_type,direction FROM work_codes WHERE device_id=? AND work_code=?",
            (device_id, work_code),
        ).fetchone()
        con.execute(
            "INSERT INTO work_codes(device_id,work_code,label,activity_type,direction) VALUES(?,?,?,?,?) "
            "ON CONFLICT(device_id,work_code) DO UPDATE SET label=excluded.label,activity_type=excluded.activity_type,"
            "direction=excluded.direction,updated_at=CURRENT_TIMESTAMP",
            (device_id,work_code,payload.label,payload.activity_type,payload.direction),
        )
        con.execute("INSERT INTO audit_events(actor_id,action,entity,entity_id,details) VALUES(?,?,?,0,?)",
                    (user["id"],"mapped","work_code",json.dumps({
                        "device_id": device_id, "work_code": work_code,
                        "before": dict(previous) if previous else None,
                        "after": payload.model_dump(),
                    })))
    return {"ok": True}


@app.get("/api/dtr/monitor")
def monitor_dtr(employee_code: str, month: str, user: dict = Depends(current_user)):
    """Daily evidence for checking the office DTR, without attendance/payroll rules.

    A source event is not assigned an AM/PM slot based on an unverified code.
    Activity coverage is a reference, never an automatic credit of elapsed hours.
    """
    if not CODE_RE.fullmatch(employee_code):
        raise HTTPException(400, "Choose a valid employee ID.")
    if not re.fullmatch(r"\d{4}-\d{2}", month):
        raise HTTPException(400, "Use a month in YYYY-MM format.")
    try:
        start = dt.date.fromisoformat(month + "-01")
    except ValueError as exc:
        raise HTTPException(400, "Invalid month.") from exc
    if not 2000 <= start.year <= 2100:
        raise HTTPException(400, "Dates must be between 2000 and 2100.")
    day_count = calendar.monthrange(start.year, start.month)[1]
    end = start + dt.timedelta(days=day_count)
    employee, rows, scans, activities = _monitor_days(employee_code, start, end)
    return {"employee_code": employee_code, "display_name": employee[0] if employee else "",
            "name_source": employee["name_source"] if employee else "scan",
            "department": employee["department"] if employee else "",
            "employment_type": employee["employment_type"] if employee else None,
            "position": employee["position"] if employee else "",
            **{key: employee[key] if employee else None
               for key in ("first_name", "middle_name", "last_name", "suffix")},
            "month": month, "days": rows,
            "summary": {"scans": len(scans), "days_with_scans": sum(bool(r["scans"]) for r in rows),
                        "activity_records": len(activities)},
            "calculation_status": "not_calculated", "manual_source_status": automatic_status()}


def _monitor_days(employee_code: str, start: dt.date, end: dt.date):
    """Shared evidence resolution for a requested range, including today's single day."""
    day_count = (end - start).days
    with closing(connect()) as con:
        scans = [dict(x) for x in con.execute(
            "SELECT p.id,p.employee_code,p.happened_at,p.device_id,p.status_code,p.verification_code,p.work_code,p.source,w.label AS work_label,w.activity_type,w.direction AS work_direction "
            "FROM punches p LEFT JOIN work_codes w ON w.device_id=p.device_id AND w.work_code=p.work_code "
            "WHERE p.employee_code=? AND p.happened_at>=? AND p.happened_at<? AND NOT EXISTS (SELECT 1 FROM punch_voids v WHERE v.employee_code=p.employee_code AND v.happened_at=p.happened_at) ORDER BY p.happened_at,p.id LIMIT 10001",
            (employee_code,start.isoformat(),end.isoformat()),
        )]
        # Historical audit confirmed agreement between the local K14 state and
        # vendor state. Keep old states as evidence, not unconditional slot choices:
        # the employee may have left the terminal in its default state.
        from app.device_access import authorized_ids
        allowed = authorized_ids(con)
        links = {row["punch_id"]: dict(row) for row in con.execute(
            """SELECT punch_id, punch_time_local, MIN(device_punch_type) AS state_min,
                      MAX(device_punch_type) AS state_max
               FROM k14_sync_events
               WHERE employee_id=? AND device_ip='192.168.254.201'
                 AND punch_time_local>=? AND punch_time_local<?
               GROUP BY punch_id,punch_time_local""",
            (employee_code,start.isoformat(),end.isoformat()))}
        for scan in scans:
            if scan["source"] == "k14_live":
                scan["work_code_pending"] = True
            link = links.get(scan["id"])
            if not link or link["punch_time_local"] != scan["happened_at"]:
                continue
            state = link["state_min"] if link["state_min"]==link["state_max"] else None
            slot = {"0":"am_in", "1":"am_out", "4":"pm_out", "5":"pm_in"}.get(state)
            if scan["happened_at"] >= "2026-11-24":
                scan["k14_state_pending"] = True
                scan["k14_punch_type"] = state
                scan["verified_slot"] = slot
            elif employee_code in allowed:
                scan["historical_k14_state"] = state
                scan["historical_slot"] = slot
        apply_evidence(con, scans)
        reconcile_workcodes(con, scans)
        remote_slots = {r["punch_id"]:r["slot"] for r in con.execute(
            "SELECT punch_id,slot FROM remote_attendance_events WHERE employee_code=? AND attendance_date>=? AND attendance_date<?",
            (employee_code,start.isoformat(),end.isoformat()))}
        for scan in scans:
            if scan["source"]=="remote" and scan["id"] in remote_slots:
                scan.update(verified_slot=remote_slots[scan["id"]],work_label="Remote attendance",activity_type=None)
                if scan.get("bionet_evidence") or scan["id"] in links:
                    scan["work_code_conflict"]=True
                elif not scan.get("work_code_conflict"):
                    scan["work_code_pending"]=False
        employee = con.execute(
            "SELECT e.display_name,e.name_source,e.department,ep.employment_type,ep.position,"
            "ep.first_name,ep.middle_name,ep.last_name,ep.suffix FROM employees e "
            "LEFT JOIN employee_profiles ep ON ep.employee_code=e.employee_code WHERE e.employee_code=?",
            (employee_code,),
        ).fetchone()
        activities = [dict(x) for x in con.execute(
            "SELECT id,category,reference,purpose,start_at,end_at FROM activity_records "
            "WHERE employee_code=? AND status='recorded' AND start_at<? AND end_at>? ORDER BY start_at,id LIMIT 1001",
            (employee_code,end.isoformat(),start.isoformat() + " 00:00:00"),
        )]
        today = dt.datetime.now(dt.timezone(dt.timedelta(hours=8))).date().isoformat()
        portal_records = filing_days(con, employee_code, start.isoformat(), end.isoformat(), today)
        sick_records = sick_filing_days(con,employee_code,start.isoformat(),end.isoformat(),today)
        maternity_records = maternity_filing_days(con,employee_code,start.isoformat(),end.isoformat(),today)
        work_rules = load_rules(con,start.isoformat(),end.isoformat())
        attendance_gaps = anomaly_dates(con,start.isoformat(),end.isoformat()) if employee_code in allowed else set()
    if len(scans) > 10000 or len(activities) > 1000:
        raise HTTPException(400, "Too many records for one employee/month. Check the source records.")
    rows = []
    for i in range(day_count):
        date = start + dt.timedelta(days=i)
        after = (date + dt.timedelta(days=1)).isoformat() + " 00:00:00"
        before = date.isoformat() + " 00:00:00"
        day_scans = [s for s in scans if s["happened_at"][:10] == date.isoformat()]
        support = [a for a in activities if a["start_at"] < after and a["end_at"] > before]
        rows.append({"date": date.isoformat(), "day": date.strftime("%a"),
                     "scans": day_scans, "activities": support,
                     "coverage": "scans" if day_scans else "reference_only" if support else "no_records",
                     "travel_order": any(a["category"]=="Travel Order" for a in support),
                     "travel_remark": "OFFICIAL TRAVEL" if any(a["category"]=="Travel Order" for a in support) else "",
                     "undertime_review": "TO coverage for HR verification" if any(a["category"]=="Travel Order" for a in support) else "Not calculated"})
    decorate_days(employee_code, rows)
    for day in rows:
        day["activity_mappings"] = activity_pairs(day["scans"])
        day["aja_periods"] = dtr_aja_periods(day)
        # AJA-only notes or missing endpoints are review evidence, not complete intervals.
        if not day["travel_order"] and day["aja_periods"]:
            if day["tone"] != "holiday":
                day["tone"] = "aja" if (any(p["out"] or p["in"] for p in day["aja_periods"]) or any(s["activity_type"]=="AJA" for s in day["scans"])) else "entry" if any(day["display_slots"].values()) else "future" if day["is_future"] else "weekend" if day["is_weekend"] else "missing"
            if any(p["review"] for p in day["aja_periods"]):
                day["monitoring"]["aja_review"] = True
        present_day(day)
        day["aja_filing_records"] = portal_records.get(day["date"], [])
        plan = work_plan(work_rules,employee_code,dt.date.fromisoformat(day["date"]),bool(day["calendar"]["holiday_name"]))
        apply_day(day,plan,day["date"] in attendance_gaps)
        apply_sick_filing(day,plan,sick_records.get(day["date"],[]))
        apply_maternity_filing(day,plan,maternity_records.get(day["date"],[]))
        day["official_activity_available"] = day["date"] < today and not official_activity_conflict(day)
        apply_official_activity(day)
    return employee, rows, scans, activities


@app.put("/api/attendance/{employee_code}/{date}")
def review_attendance_day(employee_code: str, date: str, payload: DayReviewInput, request: Request,
                          user: dict = Depends(require_admin)):
    require_csrf(request)
    if not CODE_RE.fullmatch(employee_code):
        raise HTTPException(400, "Choose a valid employee.")
    if payload.official_activity and payload.official_activity.credited_minutes is not None:
        day_date = valid_day(date)
        person, days, _, _ = _monitor_days(employee_code, day_date, day_date + dt.timedelta(days=1))
        if not person:
            raise HTTPException(404, "Employee not found.")
        if official_activity_conflict(days[0]):
            raise HTTPException(409, "Existing attendance or official coverage must be resolved before crediting an activity.")
    return save_day_review(employee_code, date, payload, user["id"])


@app.put("/api/attendance-calendar/{date}")
def update_attendance_calendar(date: str, payload: CalendarInput, request: Request,
                               user: dict = Depends(require_admin)):
    require_csrf(request)
    return save_calendar(date, payload, user["id"])


# ── Streamlined employee records ─────────────────────────────────────────────

@app.get("/api/work-calendar")
def get_work_calendar(month: str | None = None, user: dict = Depends(require_admin)):
    return calendar_data(month)

@app.get("/api/wfh/requests")
def hr_wfh_requests(response: Response, user: dict = Depends(require_admin)):
    sweep_filing_cancellations()
    response.headers["Cache-Control"]="no-store"
    with closing(connect()) as con:
        return {"requests":remote.requests(con)}

@app.post("/api/wfh/requests/{identifier}/review")
@app.post("/api/work-calendar/wfh-requests/{identifier}/review", include_in_schema=False)
def review_wfh_request(identifier: int, payload: remote.ReviewInput, request: Request, user: dict = Depends(require_admin)):
    require_csrf(request)
    return remote.review(identifier,payload,user["id"])


@app.post("/api/wfh/requests/{identifier}/cancellation-review")
def review_wfh_cancellation(identifier: int, payload: remote.CancellationReviewInput, request: Request, user: dict = Depends(require_admin)):
    require_csrf(request)
    return remote.review_cancellation(identifier,payload,user["id"])

@app.post("/api/work-calendar/holidays/check")
def check_holiday_sources(request: Request, user: dict = Depends(require_admin)):
    require_csrf(request)
    return request_holiday_sync()


class HolidayReviewInput(BaseModel):
    action: Literal["apply","dismiss"]


@app.post("/api/work-calendar/holidays/{identifier}/review")
def review_holiday_source(identifier: str, payload: HolidayReviewInput, request: Request, user: dict = Depends(require_admin)):
    require_csrf(request)
    return review_candidate(identifier,payload.action,user["id"])


@app.post("/api/work-calendar")
def create_work_arrangement(payload: ArrangementInput, request: Request, user: dict = Depends(require_admin)):
    require_csrf(request)
    return save_arrangement(payload,user["id"])


@app.post("/api/work-calendar/{identifier}/end")
def close_work_arrangement(identifier: int, payload: EndArrangementInput, request: Request, user: dict = Depends(require_admin)):
    require_csrf(request)
    return end_arrangement(identifier,payload,user["id"])


@app.get('/api/manual-dtr/status')
def manual_dtr_status(user: dict = Depends(current_user)):
    return automatic_status()

async def manual_dtr_request(file: UploadFile, mapping: str):
    raw = await file.read(MAX_MANUAL_BYTES + 1)
    try:
        packet = parse_package(raw)
        mapped = json.loads(mapping)
        if not isinstance(mapped, dict):
            raise ValueError("Invalid employee mapping.")
        return raw, packet, mapped
    except (ValueError, TypeError, RecursionError) as exc:
        raise HTTPException(400, "Invalid manual DTR package or employee mapping. Check the file and try again.") from exc


@app.post("/api/manual-dtr/preview")
async def preview_manual_dtr(request: Request, file: UploadFile = File(...), mapping: str = Form("{}"),
                             user: dict = Depends(require_admin)):
    require_csrf(request)
    raw, packet, mapped = await manual_dtr_request(file, mapping)
    try:
        result = preview_package(packet, mapped)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    result["preview_token"] = URLSafeTimedSerializer(secret, salt="manual-dtr-preview").dumps(
        {"file": digest(raw), "mapping": mapping_hash(mapped), "actor": user["id"]})
    return result


@app.post("/api/manual-dtr/import")
async def import_manual_dtr(request: Request, file: UploadFile = File(...), mapping: str = Form(...),
                            preview_token: str = Form(...), user: dict = Depends(require_admin)):
    require_csrf(request)
    raw, packet, mapped = await manual_dtr_request(file, mapping)
    try:
        expected = {"file": digest(raw), "mapping": mapping_hash(mapped), "actor": user["id"]}
        observed = URLSafeTimedSerializer(secret, salt="manual-dtr-preview").loads(preview_token, max_age=900)
        if observed != expected or not mapped:
            raise ValueError("Preview the chosen employee matches before importing.")
        return {"counts": import_package(packet, mapped, digest(raw), user["id"])}
    except (BadSignature, SignatureExpired, ValueError) as exc:
        raise HTTPException(400, "Preview the current file and employee matches before importing.") from exc

@app.get("/api/attendance/refresh-state")
def attendance_refresh_state(user: dict = Depends(current_user)):
    """Constant-size authenticated revision; no full-table scans at 1 Hz."""
    with closing(connect()) as con:
        version = con.execute("SELECT version FROM attendance_refresh_revision WHERE id=1").fetchone()[0]
    return JSONResponse({"revision": str(version)}, headers={"Cache-Control": "no-store"})


@app.get("/api/attendance/internship/{employee_code}")
def get_internship_progress(employee_code: str, user: dict = Depends(current_user)):
    return internship_progress(employee_code)


@app.get("/api/attendance/assessment/employees")
def assessment_employees(user: dict = Depends(current_user)):
    with closing(connect()) as con:
        return {"items": [dict(r) for r in con.execute("""SELECT e.employee_code,e.display_name,p.employment_type FROM employees e
          JOIN employee_profiles p ON p.employee_code=e.employee_code WHERE NOT EXISTS
          (SELECT 1 FROM employee_directory_archive a WHERE a.employee_code=e.employee_code)
          ORDER BY e.display_name COLLATE NOCASE LIMIT 500""")]}


@app.post("/api/attendance/offset/assessment")
def offset_assessment(payload: AssessmentInput, request: Request, user: dict = Depends(current_user)):
    require_csrf(request)
    return assessment(payload)


@app.post("/api/attendance/offset/{action}")
def offset_record(action: Literal["approve", "reserve"], payload: OffsetAction, request: Request,
                  user: dict = Depends(require_admin)):
    require_csrf(request)
    return record_action(payload, user["id"], action)


@app.post("/api/attendance/offset/transactions/{transaction_id}")
def offset_decision(transaction_id: int, payload: OffsetDecision, request: Request, user: dict = Depends(require_admin)):
    require_csrf(request)
    return decide_offset(transaction_id, payload, user["id"])


class OffsetReportInput(BaseModel):
    assessment: AssessmentInput
    assessment_token: str = Field(min_length=64,max_length=64)
    prepared_by: str = Field(default="",max_length=140)
    reviewed_by: str = Field(default="",max_length=140)
    prepared_position: str = Field(default="",max_length=140)
    reviewed_position: str = Field(default="",max_length=140)
    preview_version: str = Field(default="",max_length=64)


@app.post("/api/attendance/offset/report/{format}")
def offset_report(format: Literal["pdf","docx","preview","print"], payload: OffsetReportInput, request: Request,
                  user: dict = Depends(current_user)):
    require_csrf(request)
    data = assessment(payload.assessment)
    if data["assessment_token"] != payload.assessment_token:
        raise HTTPException(409, "Assessment changed. Refresh before generating the report.")
    prepared, reviewed = payload.prepared_by.strip(), payload.reviewed_by.strip()
    positions = dict(prepared_position=payload.prepared_position.strip(), reviewed_position=payload.reviewed_position.strip())
    if format in ("preview","print"):
        return JSONResponse(report_preview(data,prepared,reviewed,print_ready=format=="print",version=payload.preview_version,**positions),headers={"Cache-Control":"no-store"})
    if format == "pdf":
        content = pdf_report(data,prepared,reviewed,**positions)
        media = "application/pdf"
    else:
        content = docx_report(data,prepared,reviewed,**positions)
        media = "application/vnd.openxmlformats-officedocument.wordprocessingml.document"
    name = "Overtime-and-Offset-Assessment." + format
    return Response(content,media_type=media,headers={"Content-Disposition": f'attachment; filename="{name}"'})


@app.get("/api/employee-register")
def employee_register(month: str, q: str = "", live: bool = False, user: dict = Depends(current_user)):
    """Directory-first list for one chosen calendar month, including unscanned staff.

    No scan is interpreted as time-in/out here. The same personnel registry
    powers offline USB and the future LAN connector.
    """
    if not re.fullmatch(r"\d{4}-\d{2}", month):
        raise HTTPException(400, "Month must be YYYY-MM.")
    try:
        start = dt.date.fromisoformat(month + "-01")
    except ValueError as exc:
        raise HTTPException(400, "Invalid month.") from exc
    if not 2000 <= start.year <= 2100:
        raise HTTPException(400, "Unsupported year.")
    end = start + dt.timedelta(days=calendar.monthrange(start.year, start.month)[1])
    search = q.strip()
    if len(search) > 80 or any(ord(c) < 32 for c in search):
        raise HTTPException(400, "Invalid search term.")
    with closing(connect()) as con:
        rows = [dict(row) for row in con.execute(
            """SELECT e.employee_code, e.display_name, e.name_source, e.department, ep.employment_type, ep.position,
                      ep.first_name, ep.middle_name, ep.last_name, ep.suffix,
                      COUNT(p.id) AS scan_count,
                      COUNT(DISTINCT substr(p.happened_at,1,10)) AS days_with_scans,
                      MAX(p.happened_at) AS last_scan
               FROM employees e
               LEFT JOIN employee_profiles ep ON ep.employee_code=e.employee_code
               LEFT JOIN active_punches p ON p.employee_code=e.employee_code
                    AND p.happened_at>=? AND p.happened_at<?
               WHERE (?='' OR instr(lower(e.employee_code),lower(?))>0
                       OR instr(lower(e.display_name),lower(?))>0)
                 AND NOT EXISTS (SELECT 1 FROM k14_roster_removals r
                     WHERE r.employee_code=e.employee_code AND strftime('%Y-%m',r.removed_at,'+8 hours')<=?)
                 AND (e.name_source<>'device_discovered' OR ep.employee_code IS NOT NULL
                      OR EXISTS(SELECT 1 FROM k14_authorizations a WHERE a.employee_code=e.employee_code AND a.sync_authorized=1))
               GROUP BY e.employee_code,e.display_name,e.name_source,e.department
               ORDER BY """ + employee_name_order("ep") + " LIMIT 1000",
            (start.isoformat(), end.isoformat(), search, search, search, month),
        ).fetchall()]
    result = {"items": rows, "month": month, "search": search,
              "note": "Scan counts only; no automatic absence or undertime calculation."}
    if live:
        now = dt.datetime.now(dt.timezone(dt.timedelta(hours=8))).replace(tzinfo=None, microsecond=0)
        today = now.date()
        cutoff = os.getenv("ATTENDANCE_ARRIVAL_TIME", "").strip()
        for row in rows:
            try:
                _, days, _, _ = _monitor_days(row["employee_code"], today, today + dt.timedelta(days=1))
                row["live"] = live_status(days[0], now, cutoff)
            except HTTPException:
                row["live"] = {"status": "review", "label": "For review", "at": None,
                               "reason": "Too many source records to classify safely."}
        result["live_as_of"] = now.isoformat(sep=" ")
        result["live_date"] = today.isoformat()
    return result


# ── LAN configuration without unauthorized reads/writes ────────────────────

def _device_payload(user: dict) -> dict:
    try:
        payload = lan_status()
    except ValueError as exc:
        payload = {"host": "Invalid configuration", "port": None, "probe_enabled": False,
                   "configuration_error": safe_error(str(exc))}
    sync = status_view(include_errors=user["role"] == "admin")
    payload["sync_enabled"] = sync["enabled"]
    payload["attendance_sync"] = sync
    payload["mode"] = "ZKBio Time.Net + USB backup" if bionet_active() else "Local connector database + USB backup"
    payload["message"] = (
        "Administrators can read the local connector file with automatic imports off. "
        "The optional TCP test does not control imports or confirm that device polling is running. "
        "Restart the website after changing local settings."
    )
    if bionet_active():
        payload["message"] = "Attendance imports read TimeNet.db only. Keep ZKBio collection running; the separate LAN poller is not required."
    return payload


@app.get("/api/device/status")
def device_status(user: dict = Depends(current_user)):
    result = _device_payload(user)
    with closing(connect()) as con:
        pending = [dict(row) for row in con.execute("""SELECT e.employee_code,e.display_name
          FROM employees e LEFT JOIN employee_profiles p ON p.employee_code=e.employee_code
          WHERE p.employee_code IS NULL AND e.name_source IN ('device_discovered','device','bionet')
            AND NOT EXISTS (SELECT 1 FROM employee_directory_archive a WHERE a.employee_code=e.employee_code)
          ORDER BY e.updated_at DESC,e.employee_code LIMIT 50""")]
        count = con.execute("""SELECT COUNT(*) FROM employees e LEFT JOIN employee_profiles p ON p.employee_code=e.employee_code
          WHERE p.employee_code IS NULL AND e.name_source IN ('device_discovered','device','bionet')
            AND NOT EXISTS (SELECT 1 FROM employee_directory_archive a WHERE a.employee_code=e.employee_code)""").fetchone()[0]
    result["pending_registrations"] = pending
    result["pending_registration_count"] = count
    return result


@app.post("/api/device/sync")
def device_sync(request: Request, user: dict = Depends(require_admin)):
    """Copy new rows from the connector SQLite file. Does not open the K14."""
    require_csrf(request)
    result = run_sync(actor_id=user["id"], manual=True)
    if result["outcome"] != "success":
        raise HTTPException(409, result["error_message"] or "Connector sync failed.")
    return result


@app.post("/api/device/probe")
def device_probe(request: Request, user: dict = Depends(require_admin)):
    require_csrf(request)
    try:
        return tcp_probe()
    except ValueError as exc:
        raise HTTPException(409, safe_error(str(exc))) from exc


@app.get("/api/activities/monitor")
def monitor_official_activities(
    month: str,
    q: str = "",
    category: Literal["All", "AJA", "Travel Order"] = "All",
    user: dict = Depends(current_user),
):
    """Read-only listing of K14 scans whose work codes have been classified.

    A device work-code event identifies an observed scan, NOT a validated
    approval or a complete start/end interval. Even for TO references, work-hour
    credit is not calculated by this query.
    """
    if not re.fullmatch(r"\d{4}-\d{2}", month):
        raise HTTPException(400, "Month must be YYYY-MM.")
    try:
        start = dt.date.fromisoformat(month + "-01")
    except ValueError as exc:
        raise HTTPException(400, "Invalid month.") from exc
    if not 2000 <= start.year <= 2100:
        raise HTTPException(400, "Unsupported year.")
    end = start + dt.timedelta(days=calendar.monthrange(start.year, start.month)[1])
    search = q.strip()
    if len(search) > 80 or any(ord(c) < 32 for c in search):
        raise HTTPException(400, "Invalid search term.")
    with closing(connect()) as con:
        signals = [dict(r) for r in con.execute(
            """SELECT p.id,p.employee_code,COALESCE(e.display_name,'') AS display_name,
                      w.activity_type AS category,p.happened_at,p.device_id,p.work_code,w.label,w.direction
               FROM active_punches p
               JOIN work_codes w ON w.device_id=p.device_id AND w.work_code=p.work_code
               LEFT JOIN employees e ON e.employee_code=p.employee_code
               WHERE w.activity_type IN ('AJA','Travel Order')
                 AND p.happened_at >= ? AND p.happened_at < ?
                 AND (?='All' OR w.activity_type=?)
                 AND (?='' OR instr(lower(p.employee_code),lower(?))>0
                            OR instr(lower(COALESCE(e.display_name,'')),lower(?))>0)
               ORDER BY p.happened_at DESC,p.id DESC LIMIT 500""",
            (start.isoformat(), end.isoformat(), category, category, search, search, search),
        ).fetchall()]
        # Enrich existing linked K14 punches without inserting more attendance rows.
        candidates = [dict(r) for r in con.execute(
            """SELECT p.id,p.employee_code,COALESCE(e.display_name,'') AS display_name,
                      p.happened_at,p.device_id,p.work_code,w.label AS work_label,
                      w.activity_type,w.direction AS work_direction,1 AS k14_state_pending
               FROM active_punches p LEFT JOIN employees e ON e.employee_code=p.employee_code
               LEFT JOIN work_codes w ON w.device_id=p.device_id AND w.work_code=p.work_code
               WHERE p.happened_at>=? AND p.happened_at<? AND p.happened_at>='2026-11-24'
                 AND (EXISTS(SELECT 1 FROM k14_sync_events k WHERE k.punch_id=p.id
                     AND k.device_ip='192.168.254.201')
                     OR EXISTS(SELECT 1 FROM bionet_attendance_evidence b WHERE b.punch_id=p.id))
                 AND (?='' OR instr(lower(p.employee_code),lower(?))>0
                            OR instr(lower(COALESCE(e.display_name,'')),lower(?))>0)
               ORDER BY p.happened_at DESC,p.id DESC LIMIT 10001""",
            (start.isoformat(),end.isoformat(),search,search,search))]
        if len(candidates)<=10000:
            apply_evidence(con,candidates)
            reconcile_workcodes(con,candidates)
            by_id = {r["id"]:r for r in signals}
            for scan in candidates:
                if scan.get("work_code_conflict"):
                    by_id.pop(scan["id"],None)
                elif scan.get("work_code_origin")=="bionet":
                    by_id.pop(scan["id"],None)
                    if scan["activity_type"] in ("AJA","Travel Order") and category in ("All",scan["activity_type"]):
                        by_id[scan["id"]] = {**scan,"category":scan["activity_type"],
                            "label":scan["work_label"],"direction":scan["work_direction"]}
            signals = sorted(by_id.values(), key=lambda x:(x["happened_at"],x["id"]), reverse=True)[:500]
    items = [{
        "id": r["id"],
        "employee_code": r["employee_code"],
        "display_name": r["display_name"],
        "category": r["category"],
        "happened_at": r["happened_at"],
        "device_id": r["device_id"],
        "work_code": r["work_code"],
        "label": r["label"],
        "direction": r["direction"],
        "verified_by_hr": False,
        "note": "Device event only; classification does not prove approval, departure/return, or TO coverage.",
    } for r in signals]
    items.sort(key=lambda r: (r["happened_at"], r["id"]), reverse=True)
    return {
        "month": month, "items": items[:800],
        "summary": {
            "employees": len({r["employee_code"] for r in items}),
            "aja": sum(r["category"] == "AJA" for r in items),
            "travel_orders": sum(r["category"] == "Travel Order" for r in items),
            "device_signals": len(signals),
        },
        "note": "These are actual K14 scan events classified using locally labeled work codes; "
                "codes must be verified against device configuration. "
                "Travel Orders without office scans are NOT detectable from this list; "
                "official TO coverage requires approved office records for DTR treatment.",
    }



# HR monitoring reads the employee's original filing; unsigned applications
# are deliberately not written into activity_records or attendance reviews.
def admin_aja_event_version(filing):
    """Only new employee submission, completion or cancellation request changes the inbox event."""
    phase = "plan" if filing.get("is_plan") else "completed"
    cancellation = filing.get("cancellation_request") or {}
    void=filing.get("void_request") or {}
    return f"void:{void['id']}" if void else f"{phase}:{cancellation.get('id', 0)}"


def admin_aja_inbox_metadata(filing, seen_version=None):
    version = admin_aja_event_version(filing)
    # There is no pre-deployment view history. Existing decided filings
    # default to read; existing actionable/unreviewed submissions to unread.
    if seen_version is None:
        unread = (filing["status"] in ("pending_authorization", "awaiting_signatures", "cancellation_pending", "void_pending")
                  or (filing["status"] == "awaiting_completion"
                      and (filing.get("authorization") or {}).get("decision") == "pending"))
    else:
        unread = version != seen_version
    return {"event_version": version, "unread": unread}


@app.get("/api/admin/aja/filings")
def admin_aja_filings(user: dict = Depends(require_admin)):
    sweep_filing_cancellations()
    with closing(connect()) as con:
        rows = con.execute("""SELECT id,reference,employee_code,employee_name,position,department,
            origin,destination,purpose,status,filed_at FROM aja_filings f
            WHERE NOT EXISTS (SELECT 1 FROM aja_filing_deletions x WHERE x.filing_id=f.id)
            ORDER BY f.id DESC""").fetchall()
        completed = [filing_metadata(con, row) | {
            key: row[key] for key in ("employee_code", "position", "department")
        } for row in rows]
        seen = {row["reference"]: row["event_version"] for row in con.execute("SELECT reference,event_version FROM aja_hr_seen")}
        filings = sorted(completed+pending_plans(con),key=lambda f:f["filed_at"],reverse=True)
        archived = {r["reference"]: r["event_version"] for r in con.execute("SELECT reference,event_version FROM aja_hr_archive")}
        # Employee archive metadata is deliberately overwritten by independent HR state.
        return {"filings": [f | admin_aja_inbox_metadata(f, seen.get(f["reference"])) | {
            "archived": hr_aja_archive_allowed(f) and archived.get(f["reference"]) == admin_aja_event_version(f),
            "can_archive": hr_aja_archive_allowed(f)} for f in filings]}


def admin_aja_active_filing(con, reference):
    row = con.execute("""SELECT f.* FROM aja_filings f WHERE f.reference=?
        AND NOT EXISTS (SELECT 1 FROM aja_filing_deletions x WHERE x.filing_id=f.id)""",
        (reference,)).fetchone()
    if row is None:
        raise HTTPException(404, "AJA filing not found or deleted.")
    return row



def hr_aja_archive_allowed(filing):
    return filing["status"] in ("approved", "cancelled", "plan_cancelled",
                                 "authorization_denied", "disapproved", "returned", "voided")


def hr_aja_document_archived(con, filing):
    if not hr_aja_archive_allowed(filing):
        return False
    row = con.execute("SELECT event_version FROM aja_hr_archive WHERE reference=?",
                      (filing["reference"],)).fetchone()
    return bool(row and row["event_version"] == admin_aja_event_version(filing))


class AdminAjaArchiveInput(BaseModel):
    model_config = {"extra": "forbid"}
    archived: bool = Field(strict=True)


@app.post("/api/admin/aja/filings/{reference}/archive")
def admin_aja_archive(reference: str, payload: AdminAjaArchiveInput, request: Request,
                      user: dict = Depends(require_admin)):
    require_csrf(request)
    with closing(connect()) as con, con:
        con.execute("BEGIN IMMEDIATE")
        plan = open_plan(con, reference)
        filing = plan_metadata(con, plan) if plan else filing_metadata(con, admin_aja_active_filing(con, reference))
        version = admin_aja_event_version(filing)
        if payload.archived:
            if not hr_aja_archive_allowed(filing):
                raise HTTPException(409, "Resolve pending filing actions before archiving.")
            con.execute("""INSERT INTO aja_hr_archive(reference,event_version,archived_by) VALUES(?,?,?)
                ON CONFLICT(reference) DO UPDATE SET event_version=excluded.event_version,
                archived_by=excluded.archived_by,archived_at=CURRENT_TIMESTAMP""",
                (reference, version, user["id"]))
        else:
            con.execute("DELETE FROM aja_hr_archive WHERE reference=?", (reference,))
        return {"archived": payload.archived}


@app.get("/api/admin/travel/orders")
def admin_travel_orders(response: Response, user: dict = Depends(require_admin)):
    sweep_filing_cancellations()
    response.headers["Cache-Control"] = "no-store"
    with closing(connect()) as con:
        return {"orders": [travel_order_metadata(row,con) | {"unread": bool(row["unread"]), "archived": bool(row["hr_archived"])} for row in con.execute(
            """SELECT t.*, EXISTS (SELECT 1 FROM travel_hr_archive a WHERE a.order_id=t.id) AS hr_archived,
                ((t.status='pending' OR (t.status='approved' AND EXISTS(SELECT 1 FROM travel_cancellation_requests c WHERE c.order_id=t.id AND c.decision='pending')) OR EXISTS(SELECT 1 FROM filing_void_requests v WHERE v.kind='travel' AND v.reference=t.reference AND v.decision='pending')) AND NOT EXISTS
                (SELECT 1 FROM filing_hr_seen s WHERE s.kind='travel' AND s.reference=t.reference)) AS unread
                FROM travel_orders t ORDER BY t.id DESC""")]}


@app.post("/api/admin/travel/orders/{reference}/archive")
def admin_travel_archive(reference: str, payload: AdminAjaArchiveInput, request: Request,
                         user: dict = Depends(require_admin)):
    """HR-only organization; never changes employee archive, status or attendance."""
    require_csrf(request)
    with closing(connect()) as con, con:
        con.execute("BEGIN IMMEDIATE")
        row = con.execute("SELECT id,status FROM travel_orders WHERE reference=?", (reference,)).fetchone()
        if row is None:
            raise HTTPException(404, "Travel Order not found.")
        if payload.archived:
            if con.execute("SELECT 1 FROM filing_void_requests WHERE kind='travel' AND reference=? AND decision='pending'",(reference,)).fetchone():
                raise HTTPException(409,"Resolve the pending void request before archiving.")
            if row["status"]=="approved" and con.execute("SELECT 1 FROM travel_cancellation_requests WHERE order_id=? AND decision='pending'",(row["id"],)).fetchone():
                raise HTTPException(409,"Resolve the pending cancellation request before archiving.")
            if row["status"] not in ("approved", "disapproved", "cancelled"):
                raise HTTPException(409, "Resolve pending verification before archiving.")
            con.execute("INSERT OR IGNORE INTO travel_hr_archive(order_id,archived_by) VALUES(?,?)",
                        (row["id"], user["id"]))
        else:
            con.execute("DELETE FROM travel_hr_archive WHERE order_id=?", (row["id"],))
        return {"archived": payload.archived}


@app.post("/api/admin/filings/{kind}/{reference}/seen")
def admin_filing_seen(kind: Literal["travel", "leave"], reference: str, request: Request,
                      user: dict = Depends(require_admin)):
    require_csrf(request)
    table = "travel_orders" if kind == "travel" else "leave_applications"
    with closing(connect()) as con, con:
        if con.execute(f"SELECT 1 FROM {table} WHERE reference=?", (reference,)).fetchone() is None:
            raise HTTPException(404, "Filing not found.")
        con.execute("""INSERT INTO filing_hr_seen(kind,reference,seen_by) VALUES(?,?,?)
            ON CONFLICT(kind,reference) DO UPDATE SET seen_by=excluded.seen_by,seen_at=CURRENT_TIMESTAMP""",
            (kind, reference, user["id"]))
    return {"unread": False}


class AdminTravelReviewInput(BaseModel):
    model_config = {"extra": "forbid"}
    decision: Literal["approved", "disapproved"]
    issued_order_verified: bool = Field(default=False, strict=True)


@app.post("/api/admin/travel/orders/{reference}/review")
def admin_travel_review(reference: str, payload: AdminTravelReviewInput, request: Request,
                        user: dict = Depends(require_admin)):
    require_csrf(request)
    if payload.decision == "approved" and not payload.issued_order_verified:
        raise HTTPException(400, "Confirm the issued Travel Order first.")
    with closing(connect()) as con, con:
        con.execute("BEGIN IMMEDIATE")
        row = con.execute("SELECT * FROM travel_orders WHERE reference=?", (reference,)).fetchone()
        if row is None:
            raise HTTPException(404, "Travel Order not found.")
        if row["status"] != "pending":
            raise HTTPException(409, "Travel Order has already been resolved.")
        con.execute("""UPDATE travel_orders SET status=?,reviewed_by=?,reviewed_at=CURRENT_TIMESTAMP
            WHERE id=?""", (payload.decision, user["id"], row["id"]))
        return {"order": travel_order_metadata(con.execute(
            "SELECT * FROM travel_orders WHERE id=?", (row["id"],)).fetchone(),con)}


@app.get("/api/admin/aja/filings/{reference}/document")
def admin_aja_document(reference: str, user: dict = Depends(require_admin)):
    sweep_filing_cancellations()
    with closing(connect()) as con:
        planned = open_plan(con, reference)
        if planned:
            data = render_plan_preview(con, planned)
            data["filing"]["event_version"] = admin_aja_event_version(data["filing"])
            data["filing"]["hr_archived"] = hr_aja_document_archived(con, data["filing"])
            return data
        row = admin_aja_active_filing(con, reference)
        metadata = filing_metadata(con, row) | {
            key: row[key] for key in ("employee_code", "position", "department")
        }
        pdf = row["pdf"]
        metadata["event_version"] = admin_aja_event_version(metadata)
        metadata["hr_archived"] = hr_aja_document_archived(con, metadata)
    return {"filing": metadata, "previews": render_saved_pdf(pdf, include_pdf=False, scale=2.0)["previews"]}



class AdminAjaSeenInput(BaseModel):
    model_config = {"extra": "forbid"}
    event_version: str = Field(pattern=r"^(plan|completed|void):[0-9]+$", max_length=40)


@app.post("/api/admin/aja/filings/{reference}/seen")
def admin_aja_seen(reference: str, payload: AdminAjaSeenInput, request: Request,
                   user: dict = Depends(require_admin)):
    require_csrf(request)
    with closing(connect()) as con, con:
        con.execute("BEGIN IMMEDIATE")
        plan = open_plan(con, reference)
        filing = plan_metadata(con, plan) if plan else filing_metadata(con, admin_aja_active_filing(con, reference))
        version = admin_aja_event_version(filing)
        if payload.event_version != version:
            # A newer employee event must not be marked read by an older preview.
            seen = con.execute("SELECT event_version FROM aja_hr_seen WHERE reference=?", (reference,)).fetchone()
            return admin_aja_inbox_metadata(filing, seen["event_version"] if seen else None)
        con.execute("""INSERT INTO aja_hr_seen(reference,event_version,seen_by) VALUES(?,?,?)
            ON CONFLICT(reference) DO UPDATE SET event_version=excluded.event_version,
            seen_by=excluded.seen_by,seen_at=CURRENT_TIMESTAMP""", (reference, version, user["id"]))
        return {"event_version": version, "unread": False}


class AdminAjaAuthorizationInput(BaseModel):
    model_config = {"extra": "forbid"}
    decision: Literal["authorized", "denied"]
    remarks: str = Field(default="",max_length=600)
    permission_verified: bool = Field(default=False,strict=True)


@app.post("/api/admin/aja/filings/{reference}/authorization")
def admin_aja_authorization(reference: str, payload: AdminAjaAuthorizationInput, request: Request,
                            user: dict = Depends(require_admin)):
    require_csrf(request)
    if not payload.permission_verified:
        raise HTTPException(400, "Confirm the authorized official's decision first.")
    with closing(connect()) as con, con:
        con.execute("BEGIN IMMEDIATE")
        row = open_plan(con,reference)
        if not row or not plan_metadata(con,row)["can_authorize"]:
            raise HTTPException(409, "This plan is not awaiting an authorization decision.")
        con.execute("""INSERT INTO aja_plan_authorizations(plan_id,decision,remarks,recorded_by)
                       VALUES(?,?,?,?)""", (row["id"],payload.decision,payload.remarks.strip() or "Authorized official's decision confirmed by HR.",user["id"]))
        return {"filing":plan_metadata(con,row)}


class AdminAjaReviewInput(BaseModel):
    decision: Literal["approved", "disapproved"]
    remarks: str = Field(default="", max_length=600)
    authorized_decision_verified: bool = Field(default=False, strict=True)
    prior_permission_verified: bool = Field(default=False, strict=True)

    @model_validator(mode="after")
    def validate_review(self):
        self.remarks = self.remarks.strip()
        if self.decision in ("approved", "disapproved") and not self.authorized_decision_verified:
            raise ValueError("Verify the authorized decision on the physical document first.")
        return self


@app.post("/api/admin/aja/filings/{reference}/review")
def admin_aja_review(reference: str, payload: AdminAjaReviewInput, request: Request,
                     user: dict = Depends(require_admin)):
    require_csrf(request)
    with closing(connect()) as con, con:
        con.execute("BEGIN IMMEDIATE")
        row = admin_aja_active_filing(con, reference)
        if row["status"] != "awaiting_signatures" or con.execute(
            "SELECT 1 FROM aja_filing_reviews WHERE filing_id=?", (row["id"],)).fetchone():
            raise HTTPException(409, "This filing has already been reviewed. Reopen the filing for its latest status.")
        current = filing_metadata(con,row)
        if current["status"] != "awaiting_signatures":
            raise HTTPException(409, "Resolve the pending cancellation before verifying.")
        plan = con.execute("SELECT id FROM aja_plans WHERE completed_filing_id=?", (row["id"],)).fetchone()
        if plan and payload.decision == "approved":
            if not payload.prior_permission_verified:
                raise HTTPException(400, "Confirm prior permission and the completed signed documents.")
            if current["authorization"]["decision"] == "denied":
                raise HTTPException(409, "The original authorization was denied. Contact the authorized official.")
            if current["authorization"]["decision"] == "pending":
                con.execute("""INSERT INTO aja_plan_authorizations(plan_id,decision,remarks,recorded_by)
                               VALUES(?,?,?,?)""", (plan["id"],"authorized",
                               "Prior permission confirmed during final signed document verification.",user["id"]))
        con.execute("""INSERT INTO aja_filing_reviews(filing_id,decision,remarks,
            authorized_decision_verified,reviewed_by,original_fingerprint) VALUES(?,?,?,?,?,?)""",
            (row["id"], payload.decision, payload.remarks,
             int(payload.authorized_decision_verified and payload.decision != "returned"),
             user["id"], row["fingerprint"]))
        if payload.decision in ("returned", "disapproved"):
            # Keep the original application and hash for audit; allow a new corrected filing.
            con.execute("UPDATE aja_filings SET fingerprint=? WHERE id=?",
                        ("reviewed:" + reference + ":" + row["fingerprint"], row["id"]))
        # Verified approval is not proof of actual work performed. Do not post
        # scheduled departure/return as attendance or automatically credit DTR.
        return {"filing": filing_metadata(con, row)}


class AdminAjaCancellationInput(BaseModel):
    model_config = {"extra": "forbid"}
    request_id: int = Field(gt=0, strict=True)
    decision: Literal["confirmed", "declined"]
    verified_no_activity: bool = Field(default=False, strict=True)

    @model_validator(mode="after")
    def check_confirmation(self):
        if self.decision == "confirmed" and not self.verified_no_activity:
            raise ValueError("Confirm that the entire official business did not proceed.")
        return self


@app.post("/api/admin/aja/filings/{reference}/cancellation-review")
def admin_aja_cancellation_review(reference: str, payload: AdminAjaCancellationInput,
                                   request: Request, user: dict = Depends(require_admin)):
    require_csrf(request)
    sweep_filing_cancellations()
    with closing(connect()) as con, con:
        con.execute("BEGIN IMMEDIATE")
        plan = open_plan(con,reference)
        if plan:
            metadata = plan_metadata(con,plan)
            pending = metadata.get("cancellation_request") or {}
            if metadata["status"] != "cancellation_pending" or pending.get("id") != payload.request_id:
                raise HTTPException(409, "This cancellation request is no longer pending.")
            con.execute("""UPDATE aja_plan_cancellation_requests SET decision=?,decided_by=?,decided_at=CURRENT_TIMESTAMP
                           WHERE id=? AND plan_id=? AND decision='pending'""",
                        (payload.decision,user["id"],payload.request_id,plan["id"]))
            if payload.decision == "confirmed":
                con.execute("UPDATE aja_plans SET cancelled_at=CURRENT_TIMESTAMP,cancellation_reason=? WHERE id=?",
                            (pending["reason"],plan["id"]))
                plan = open_plan(con,reference)
            return {"filing":plan_metadata(con,plan)}
        row = admin_aja_active_filing(con, reference)
        metadata = filing_metadata(con, row)
        pending = metadata.get("cancellation_request", {})
        if metadata["status"] != "cancellation_pending" or pending.get("id") != payload.request_id:
            raise HTTPException(409, "This cancellation request is no longer pending. Reopen the filing.")
        saved = con.execute("""SELECT requested_by FROM aja_cancellation_requests
            WHERE id=? AND filing_id=? AND decision='pending'""",
            (payload.request_id, row["id"])).fetchone()
        if not saved:
            raise HTTPException(409, "This cancellation request is no longer pending.")
        con.execute("""UPDATE aja_cancellation_requests SET decision=?,decided_by=?,decided_at=CURRENT_TIMESTAMP
            WHERE id=? AND decision='pending'""", (payload.decision, user["id"], payload.request_id))
        if payload.decision == "confirmed":
            con.execute("""INSERT INTO aja_filing_cancellations(filing_id,cancelled_by,original_fingerprint)
                VALUES(?,?,?)""", (row["id"], saved["requested_by"], row["fingerprint"]))
            con.execute("UPDATE aja_filings SET fingerprint=? WHERE id=?",
                        ("cancelled:" + reference + ":" + row["fingerprint"], row["id"]))
        # Neither confirmation nor denial rewrites attendance or the original approval.
        return {"filing": filing_metadata(con, row)}


@app.post("/api/admin/travel/orders/{reference}/cancellation-review")
def admin_travel_cancellation_review(reference: str, payload: AdminAjaCancellationInput,
                                      request: Request, user: dict = Depends(require_admin)):
    require_csrf(request)
    sweep_filing_cancellations()
    with closing(connect()) as con, con:
        con.execute("BEGIN IMMEDIATE")
        row=con.execute("SELECT * FROM travel_orders WHERE reference=?",(reference,)).fetchone()
        if row is None:
            raise HTTPException(404,"Travel Order not found.")
        meta=travel_order_metadata(row,con)
        pending=meta.get("cancellation_request") or {}
        if meta["status"]!="cancellation_pending" or pending.get("id")!=payload.request_id:
            raise HTTPException(409,"This cancellation request is no longer pending.")
        con.execute("""UPDATE travel_cancellation_requests SET decision=?,decided_by=?,decided_at=CURRENT_TIMESTAMP
            WHERE id=? AND order_id=? AND decision='pending'""",
            (payload.decision,user["id"],payload.request_id,row["id"]))
        if payload.decision=="confirmed":
            con.execute("UPDATE travel_orders SET status='cancelled',cancelled_at=CURRENT_TIMESTAMP WHERE id=?",(row["id"],))
        return {"order":travel_order_metadata(con.execute("SELECT * FROM travel_orders WHERE id=?",(row["id"],)).fetchone(),con)}


from app.leave_credits import CreditInput, CreditUndoInput, admin_credits, record_credit, undo_credit, JulyVerification, july_preview, verify_july
from app.forced_leave import ForcedCertification, record_forced

@app.get("/api/leave/credits")
def admin_leave_credits(response: Response, employee_code: str | None = None, year: int | None = None, user=Depends(require_admin)):
    response.headers["Cache-Control"] = "no-store"
    if year is not None and not 2000<=year<=2100:
        raise HTTPException(422,"Invalid credit year.")
    return admin_credits(employee_code,year)

@app.post("/api/leave/credits")
def admin_record_leave_credit(payload: CreditInput,request: Request,response: Response,user=Depends(require_admin)):
    require_csrf(request)
    response.headers["Cache-Control"] = "no-store"
    return record_credit(payload,user["id"])

@app.get("/api/leave/credits/july")
def admin_july_preview(response: Response,user=Depends(require_admin)):
    response.headers["Cache-Control"]="no-store"
    return july_preview()

@app.post("/api/leave/credits/july")
def admin_verify_july(payload: JulyVerification,request: Request,response: Response,user=Depends(require_admin)):
    require_csrf(request)
    response.headers["Cache-Control"]="no-store"
    return verify_july(payload,user["id"])

@app.post("/api/leave/credits/undo")
def admin_undo_leave_credit(payload: CreditUndoInput,request: Request,response: Response,user=Depends(require_admin)):
    require_csrf(request)
    response.headers["Cache-Control"]="no-store"
    return undo_credit(payload,user["id"])

@app.post("/api/leave/forced-certifications")
def admin_record_forced_leave(payload: ForcedCertification,request: Request,response: Response,user=Depends(require_admin)):
    require_csrf(request)
    response.headers["Cache-Control"]="no-store"
    return record_forced(payload,user["id"])

@app.get("/api/leave/applications")
def admin_leave_list(response: Response,user=Depends(require_admin)):
    response.headers["Cache-Control"] = "no-store"
    result = list_leaves()
    with closing(connect()) as con:
        seen = {row["reference"] for row in con.execute("SELECT reference FROM filing_hr_seen WHERE kind='leave'")}
    for row in result["applications"]:
        row["unread"] = (row["status"] == "pending" or row.get("cancellation_requested",False) or row.get("void_requested",False)) and row["reference"] not in seen
    return result

@app.get("/api/leave/adjustment-report")
def admin_leave_adjustment_report(start: dt.date,end: dt.date,response: Response,
                                  preview: bool=False,print_ready: bool=False,
                                  version: str="",user=Depends(require_admin)):
    import hashlib
    pdf=build_leave_adjustment_report(start,end)
    filename=f"Leave Adjustment Report - {start} to {end}.pdf"
    response.headers["Cache-Control"]="no-store"
    digest=hashlib.sha256(pdf).hexdigest()
    if print_ready:
        if version!=digest:
            raise HTTPException(409,"The report changed. Reopen the preview before printing.")
        return {"previews":render_saved_pdf(pdf,include_pdf=False,scale=300/72)["previews"],"version":digest}
    if preview:
        return {**render_saved_pdf(pdf,include_pdf=True,scale=2.0),"version":digest,"filename":filename}
    return Response(content=pdf,media_type="application/pdf",headers={
        "Cache-Control":"no-store","Content-Disposition":f'inline; filename="{filename}"'})

@app.get("/api/leave/applications/{reference}")
def admin_leave_detail(reference: str,response: Response,user=Depends(require_admin)):
    response.headers["Cache-Control"] = "no-store"
    return get_leave(reference)

@app.get("/api/leave/applications/{reference}/document")
def admin_leave_document(reference: str,response: Response,user=Depends(require_admin)):
    response.headers["Cache-Control"] = "no-store"
    row=get_leave(reference)
    pdf,warnings=build_leave_pdf(row)
    return {"previews": render_saved_pdf(pdf, include_pdf=False, scale=2.0)["previews"], "warnings": warnings, "filing":row}


@app.post("/api/leave/applications/{reference}/archive")
def admin_leave_archive(reference: str,payload: LeaveArchiveInput,request: Request,response: Response,user=Depends(require_admin)):
    require_csrf(request)
    response.headers["Cache-Control"] = "no-store"
    return set_leave_archive(reference,payload.archived,user["id"])

@app.post("/api/leave/applications/{reference}/review")
def admin_leave_review(reference: str,payload: LeaveReview,request: Request,response: Response,user=Depends(require_admin)):
    require_csrf(request)
    response.headers["Cache-Control"] = "no-store"
    return review_leave(reference,payload,user["id"])


@app.post("/api/admin/filings/{kind}/{reference}/review-void")
def admin_review_void(kind: Kind, reference: str, payload: VoidDecisionInput, request: Request, user=Depends(require_admin)):
    require_csrf(request)
    return review_void(kind,reference,payload,user["id"])
