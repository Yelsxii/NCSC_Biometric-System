"""Read-only import from the local K14 connector SQLite database.

The connector (k14_auto_sync.py) is the only process that talks to the device.
This module opens that database with mode=ro, copies new punches into the
website database, and never writes back to the connector or the K14.

Verified connector table attendance_raw:
  device_ip, employee_id, punch_time_local, device_status, device_punch_type,
  received_at_utc
  PRIMARY KEY (device_ip, employee_id, punch_time_local, device_status, device_punch_type)

The optional device_user_names table stores approved ID/name metadata only.
The connector does not store a USB device number, a separate verification
mode, or a work code. Those USB fields are left blank until a USB export of
the same employee and timestamp arrives. device_status and device_punch_type
are stored raw and are not treated as time in, time out, undertime, or overtime.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import subprocess
import logging
import os
import re
import sqlite3
import sys
import threading
import time
import uuid
from contextlib import closing, contextmanager
from pathlib import Path

from app.db import connect, database_path, initialize, register_scan_metadata
from app.lan import settings
from app.device_access import LEGACY_ALLOWED_IDS, authorized_ids
from app.registry import staff_row
from app.k14_roster_bridge import RosterBridge, ReaderFailure
from app.employee_deletion import automatic_enabled, fresh_scan, import_boundaries, lifecycle, local_stamp, purge_employee

ALLOWED_IDS = LEGACY_ALLOWED_IDS  # Bootstrap only; running reads use the registry.
DEFAULT_INTERVAL_SECONDS = 1
DEFAULT_ROSTER_INTERVAL_SECONDS = 1
DEFAULT_DEVICE_POLL_SECONDS = 5
FULL_RECHECK_SECONDS = 30
LIVE_RECHECK_SECONDS = 15
REQUIRED_COLUMNS = (
    "device_ip",
    "employee_id",
    "punch_time_local",
    "device_status",
    "device_punch_type",
    "received_at_utc",
)
PRIMARY_KEY = (
    "device_ip",
    "employee_id",
    "punch_time_local",
    "device_status",
    "device_punch_type",
)
CODE = re.compile(r"^[A-Za-z0-9._-]{1,64}$")
TIMESTAMP = re.compile(r"^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}$")
_LOCK = threading.Lock()
_WORKER_LOCK = threading.Lock()
_ROSTER_LOCK = threading.Lock()
_STOP = threading.Event()
_THREAD: threading.Thread | None = None
_ROSTER_THREAD: threading.Thread | None = None
_ROSTER_STATUS = {"last_success_at": None, "last_error": False,
                  "last_attempt_at": None, "last_read_ms": None, "last_cycle_ms": None,
                  "error_reason": ""}
_ROSTER_BRIDGE = RosterBridge()
_PURGE_CANDIDATES = None
_ROSTER_BULK_REMOVAL = None  # Require repeated complete reads for a large disappearance.
_LIVE_DEVICE = {"count": None, "since": None, "last_full": None, "authorized": None,
                "last_success_at": None, "last_error": False, "retry_after": 0}

# Only application-authored messages may reach the UI or the sync history.
_SAFE_ERRORS = frozenset({
    "Automatic connector imports are turned off.",
    "Attendance connector sync is turned off.",  # Older saved attempts.
    "Set K14_CONNECTOR_DB to the connector SQLite file.",
    "K14_CONNECTOR_DB must be an absolute local file path with defined environment variables.",
    "Connector database was not found.",
    "Connector database must not be read from a personal cloud-synced folder.",
    "The connector database must stay separate from the website database.",
    "Could not open the connector database read-only.",
    "Could not read the connector attendance table.",
    "Connector database has no attendance_raw table.",
    "Connector attendance_raw primary key does not match the verified K14 pilot schema.",
    "No administrator account is available to attribute new attendance records.",
    "K14_HOST must be a literal private IPv4 address.",
    "K14_HOST must be a private, non-loopback IPv4 address.",
    "K14_PORT must be a valid TCP port.",
    "Could not read the connector database or update the website database.",
})


def safe_error(message: str) -> str:
    if message in _SAFE_ERRORS:
        return message
    prefix = "Connector attendance_raw is missing columns: "
    if message.startswith(prefix):
        missing = message[len(prefix):].split(", ")
        if missing and all(column in REQUIRED_COLUMNS for column in missing):
            return message
    return "Synchronization failed. Review the local connector settings and try again."


def enabled() -> bool:
    """Enable the automatic timer; explicit administrator reads are separate."""
    return os.getenv("K14_ATTENDANCE_SYNC_ENABLED", "false").lower() == "true"


def _interval(key: str, default: int, minimum: int) -> int:
    try:
        value = int(os.getenv(key, str(default)))
    except ValueError:
        return default
    return value if minimum <= value <= 86400 else default


def sync_interval() -> int:
    # The website reads local SQLite only. The physical device has a separate,
    # deliberately slower cadence to avoid concurrent full-log reads.
    return _interval("K14_SYNC_INTERVAL_SECONDS", DEFAULT_INTERVAL_SECONDS, 1)


def device_poll_interval() -> int:
    return _interval("K14_POLLER_INTERVAL_SECONDS", DEFAULT_DEVICE_POLL_SECONDS, 5)


def roster_interval() -> int:
    return _interval("K14_ROSTER_INTERVAL_SECONDS", DEFAULT_ROSTER_INTERVAL_SECONDS, 1)


def connector_path() -> Path:
    raw = os.getenv("K14_CONNECTOR_DB", "").strip()
    if raw:
        raw = re.sub(r"%([A-Za-z_][A-Za-z0-9_]*)%", lambda match: os.getenv(match[1], match[0]), raw)
        path = Path(os.path.expandvars(raw)).expanduser()
        if not path.is_absolute() or "%" in str(path) or "$" in str(path) or str(path).startswith(("\\\\", "//")):
            raise ValueError("K14_CONNECTOR_DB must be an absolute local file path with defined environment variables.")
        return path
    local = os.getenv("LOCALAPPDATA", "").strip()
    if not local:
        raise ValueError("Set K14_CONNECTOR_DB to the connector SQLite file.")
    return Path(local) / "NCSC-K14-Pilot" / "attendance.sqlite3"


def _stamp() -> str:
    return dt.datetime.now().replace(microsecond=0).isoformat(sep=" ")


def _cloud_synced(path: Path) -> bool:
    text = str(path).lower()
    return any(name in text for name in ("onedrive", "dropbox", "google drive", "icloud"))


@contextmanager
def _open_connector(path: Path):
    resolved = path.expanduser().resolve()
    if not resolved.is_file():
        raise ValueError("Connector database was not found.")
    if _cloud_synced(resolved):
        raise ValueError("Connector database must not be read from a personal cloud-synced folder.")
    website = database_path().expanduser().resolve()
    if resolved == website or (website.exists() and resolved.samefile(website)):
        raise ValueError("The connector database must stay separate from the website database.")
    uri = resolved.as_uri() + "?mode=ro"
    try:
        source = sqlite3.connect(uri, uri=True, timeout=30)
    except sqlite3.Error as exc:
        raise ValueError("Could not open the connector database read-only.") from exc
    source.row_factory = sqlite3.Row
    try:
        source.execute("PRAGMA query_only=ON")
        verify_schema(source)
        yield source
    except sqlite3.Error as exc:
        raise ValueError("Could not read the connector attendance table.") from exc
    finally:
        source.close()


def read_connector(path: Path) -> list[sqlite3.Row]:
    with _open_connector(path) as source:
        return list(source.execute(
            """SELECT device_ip, employee_id, punch_time_local, device_status,
                      device_punch_type, received_at_utc FROM attendance_raw"""
        ))


def read_connector_names(path: Path) -> list[sqlite3.Row]:
    """Read only optional approved device-name metadata; old pollers remain supported."""
    with _open_connector(path) as source:
        table = source.execute(
            "SELECT name FROM sqlite_master WHERE type='table' AND name='device_user_names'"
        ).fetchone()
        if not table:
            return []
        return list(source.execute(
            "SELECT device_ip,employee_id,display_name FROM device_user_names LIMIT 5001"
        ))


def import_device_names(con: sqlite3.Connection, rows: list[sqlite3.Row],
                        host: str, allowed: frozenset[str]) -> int:
    """Fill placeholder names only; never replace verified, roster or manual names."""
    if len(rows) > 5000:
        raise ValueError("Too many device names; review the connector source.")
    updated = 0
    for item in rows:
        device = str(item["device_ip"] or "").strip()
        code = str(item["employee_id"] or "").strip()
        if device != host or code not in allowed or not CODE.fullmatch(code):
            continue
        try:
            info = staff_row(code, item["display_name"])
        except ValueError:
            continue
        name = info["display_name"]
        old = con.execute(
            "SELECT e.display_name,e.name_source, "
            "EXISTS(SELECT 1 FROM employee_profiles p WHERE p.employee_code=e.employee_code) AS verified "
            "FROM employees e WHERE e.employee_code=?", (code,)
        ).fetchone()
        if old is not None and (
            old["verified"] or old["name_source"] in ("manual", "roster", "profile")
            or (old["display_name"] and old["name_source"] != "device")
        ):
            continue
        if old is not None and old["display_name"] == name:
            continue
        con.execute(
            "INSERT INTO employees(employee_code,display_name,name_source) VALUES(?,?,'device') "
            "ON CONFLICT(employee_code) DO UPDATE SET display_name=excluded.display_name,"
            "name_source='device',updated_at=CURRENT_TIMESTAMP",
            (code, name),
        )
        updated += 1
    return updated


def roster_discovery_enabled() -> bool:
    return os.getenv("K14_ROSTER_DISCOVERY_ENABLED", "false").strip().lower() == "true"


def read_discovered_roster(path: Path) -> list[sqlite3.Row]:
    if not roster_discovery_enabled():
        return []
    with _open_connector(path) as source:
        if not source.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='device_roster_discovery'").fetchone():
            return []
        return list(source.execute("SELECT device_ip,employee_id,display_name FROM device_roster_discovery LIMIT 5001"))


def import_discovered_roster(con: sqlite3.Connection, rows: list[sqlite3.Row], host: str, *, complete_device=False) -> int:
    """Discover pending profiles without authorizing scans or replacing verified names."""
    if not roster_discovery_enabled():
        return 0
    if len(rows) > 5000:
        raise ValueError("Too many device names; review the connector source.")
    changed = 0
    reuse = lifecycle(con)
    for item in rows:
        if str(item["device_ip"] or "").strip() != host or not isinstance(item["display_name"], str):
            continue
        try:
            info = staff_row(item["employee_id"], item["display_name"])
        except ValueError:
            continue
        code, name = info["employee_code"], info["display_name"]
        if code in reuse and (not complete_device or reuse[code]["waiting_for_absence"]):
            continue
        old = con.execute("SELECT display_name,name_source FROM employees WHERE employee_code=?", (code,)).fetchone()
        if old is not None and not (old["name_source"] == "device_discovered" and old["display_name"] != name
                                   or old["name_source"] == "scan" and not old["display_name"].strip()):
            continue
        if con.execute("SELECT 1 FROM employee_profiles WHERE employee_code=?", (code,)).fetchone():
            continue
        con.execute("INSERT INTO employees(employee_code,display_name,name_source) VALUES(?,?,'device_discovered') "
                    "ON CONFLICT(employee_code) DO UPDATE SET display_name=excluded.display_name,name_source='device_discovered',updated_at=CURRENT_TIMESTAMP "
                    "WHERE employees.name_source='device_discovered' OR (employees.name_source='scan' AND trim(employees.display_name)='')", (code, name))
        changed += 1
    return changed


def direct_roster_enabled() -> bool:
    """Opt in locally after the office authorizes directory discovery."""
    return roster_discovery_enabled() and os.getenv("K14_ROSTER_SOURCE", "bionet").strip().lower() == "device"



def direct_attendance_enabled() -> bool:
    from app.bionet_attendance import active
    return (active() and direct_roster_enabled()
            and os.getenv("K14_DIRECT_ATTENDANCE_ENABLED", "false").strip().lower() == "true")


def _live_options():
    now = dt.datetime.now(dt.timezone(dt.timedelta(hours=8))).replace(tzinfo=None, microsecond=0)
    # Recover today's eligible scans even after a service restart. Authorization
    # and reused-ID boundaries are checked again inside the write transaction.
    since = now.date().isoformat() + " 00:00:00"
    with closing(connect()) as con:
        allowed = sorted(authorized_ids(con))
        cutoffs = {r["employee_code"]:r["allowed_from"] for r in con.execute(
            "SELECT employee_code,strftime('%Y-%m-%d %H:%M:%S',updated_at,'+8 hours') AS allowed_from FROM k14_authorizations WHERE sync_authorized=1")
            if r["allowed_from"]}
    last_full = _LIVE_DEVICE["last_full"]
    return {"since": since, "allowed": allowed, "cutoffs": cutoffs,
            "previous_count": _LIVE_DEVICE["count"],
            "defer": time.monotonic() < _LIVE_DEVICE.get("retry_after",0),
            "force": (last_full is None or time.monotonic() - last_full >= LIVE_RECHECK_SECONDS
                      or since != _LIVE_DEVICE["since"]
                      or (allowed, cutoffs) != _LIVE_DEVICE["authorized"])}


def _import_live_observation(host, live, options):
    """Recheck permissions at write time and keep vendor evidence authoritative."""
    if isinstance(live,dict) and live.get("deferred") is True:
        return
    if not isinstance(live, dict) or live.get("error") is not False:
        delay = 0 if isinstance(live, dict) and live.get("retry_fast") is True else 5
        _LIVE_DEVICE.update(last_error=True,retry_after=time.monotonic()+delay)
        return
    count, rows = live.get("count"), live.get("rows")
    if type(count) is not int or not 0 <= count <= 100000 or not isinstance(rows, list) or len(rows) > 100000:
        _LIVE_DEVICE["last_error"] = True
        return
    if live.get("read") is True:
        received = dt.datetime.now(dt.timezone.utc).isoformat(timespec="seconds")
        ceiling = (dt.datetime.now(dt.timezone(dt.timedelta(hours=8))) + dt.timedelta(minutes=5)).strftime("%Y-%m-%d %H:%M:%S")
        prepared = []
        for row in rows:
            if not isinstance(row, list) or len(row) != 4 or not all(isinstance(x,str) for x in row):
                _LIVE_DEVICE["last_error"] = True
                return
            code, stamp, status, state = row
            allowed_from = max(options["since"],options.get("cutoffs",{}).get(code,""))
            if code not in options["allowed"] or not allowed_from <= stamp <= ceiling:
                continue
            prepared.append(dict(device_ip=host,employee_id=code,punch_time_local=stamp,
                                 device_status=status,device_punch_type=state,received_at_utc=received))
        started = time.monotonic()
        if prepared:
            # SQLite serializes writes and rechecks authorization and deduplication.
            # Do not wait for the vendor's external database read or sync mutex.
            report = write_website(prepared, None, _stamp(), "K14 live device sync", live=True)
            if report["latest_observed_scan"]:
                _LIVE_DEVICE["last_observed_scan"] = max(_LIVE_DEVICE.get("last_observed_scan") or "", report["latest_observed_scan"])
        _LIVE_DEVICE.update(count=count, last_full=time.monotonic(), since=options["since"],
                            authorized=(options["allowed"], options.get("cutoffs", {})),
                            last_download_ms=live.get("read_ms"),
                            last_commit_ms=round((time.monotonic()-started)*1000))
    elif live.get("read") is not False or count != _LIVE_DEVICE["count"]:
        _LIVE_DEVICE["last_error"] = True
        return
    _LIVE_DEVICE.update(last_success_at=_stamp(),last_error=False,retry_after=0)

def sync_direct_roster() -> int:
    global _ROSTER_BULK_REMOVAL, _PURGE_CANDIDATES
    if not _ROSTER_LOCK.acquire(blocking=False):
        return 0  # Never initiate an overlapping in-process device read.
    started = time.monotonic()
    try:
        if not direct_roster_enabled():
            return 0
        _ROSTER_STATUS["last_attempt_at"] = _stamp()
        return _read_direct_roster()
    except Exception as exc:
        # Unexpected reader or data errors also reset absence evidence and
        # surface a status; do not let the automatic discovery worker die.
        _ROSTER_BULK_REMOVAL = None
        _PURGE_CANDIDATES = None
        if isinstance(exc, ReaderFailure):
            reason = str(exc)
        elif isinstance(exc, sqlite3.Error):
            reason = "Could not commit the device roster to the local database."
        elif isinstance(exc, ValueError):
            reason = str(exc) if str(exc) in ("K14 roster reader Python unavailable.", "Invalid roster exclusion configuration.", "Invalid K14 roster response.", "K14 roster completeness could not be verified; existing records preserved.") else "Check device roster configuration."
        else:
            reason = "Device reader unavailable."
        _ROSTER_STATUS.update(last_error=True,error_reason=reason)
        if direct_attendance_enabled():
            _LIVE_DEVICE["last_error"] = True
        raise
    finally:
        _ROSTER_STATUS["last_cycle_ms"] = round((time.monotonic()-started)*1000)
        _ROSTER_LOCK.release()


def _read_direct_roster() -> int:
    """Read names/IDs via the existing isolated pyzk environment, never enroll or
    modify the terminal. New directory entries do not grant attendance access.
    """
    if not direct_roster_enabled():
        return 0
    cfg = settings()
    excluded = {x.strip() for x in os.getenv("K14_ROSTER_EXCLUDED_IDS", "").split(",") if x.strip()}
    if any(not CODE.fullmatch(x) for x in excluded):
        raise ValueError("Invalid roster exclusion configuration.")
    configured = os.getenv("K14_POLLER_PYTHON", "").strip()
    default = Path(os.getenv("USERPROFILE", str(Path.home()))) / "OneDrive/Desktop/.venv/Scripts/python.exe"
    python = Path(os.path.expandvars(configured)).expanduser() if configured else default
    if not python.is_file():
        raise ValueError("K14 roster reader Python unavailable.")
    started = time.monotonic()
    options = _live_options() if direct_attendance_enabled() else None
    changed = None
    live_received = False
    # The child emits one verified roster frame before any full-log read.
    # Commit that frame while the device session is still running; do not
    # wait for download completion or the subprocess to exit.
    frames = _ROSTER_BRIDGE.exchange(python,cfg.host,cfg.port,
        os.getenv("K14_USE_UDP", "false").strip().lower()=="true",options)
    try:
        with closing(frames):
            for frame in frames:
                if frame["phase"] == "roster":
                    changed = _publish_roster(frame["snapshot"],cfg.host,excluded)
                    _ROSTER_STATUS.update(last_success_at=_stamp(),last_error=False,error_reason="",
                                          last_read_ms=round((time.monotonic()-started)*1000))
                elif frame["phase"] == "attendance" and options is not None:
                    live_received = True
                    try:
                        _import_live_observation(cfg.host, frame.get("live"), options)
                    except (ValueError, sqlite3.Error, OSError, RuntimeError):
                        _LIVE_DEVICE.update(last_error=True,retry_after=time.monotonic()+5)
    except (ReaderFailure, OSError, subprocess.SubprocessError):
        if changed is None:
            raise
        # A successful roster read cannot become a failed one just because
        # the additional scan download or disconnect timed out afterward.
        if options is not None and not live_received:
            _LIVE_DEVICE.update(last_error=True,retry_after=time.monotonic()+5)
        return changed
    if changed is None:
        raise ReaderFailure("Device reader returned no roster.")
    if options is not None and not live_received:
        _LIVE_DEVICE.update(last_error=True,retry_after=time.monotonic()+5)
    return changed


def _publish_roster(snapshot, host, excluded):
    # Older name-only snapshots are additive evidence, never deletion evidence.
    records = snapshot.get("rows") if isinstance(snapshot, dict) else snapshot
    present = snapshot.get("ids") if isinstance(snapshot, dict) else None
    complete = (isinstance(snapshot, dict) and snapshot.get("complete") is True
                and isinstance(present, list) and len(present) <= 5000
                and all(isinstance(code, str) and CODE.fullmatch(code) for code in present)
                and len(set(present)) == len(present))
    if not isinstance(records, list) or len(records) > 5000:
        raise ValueError("Invalid K14 roster response.")
    if complete:
        complete = all(isinstance(row, list) and len(row) == 2 and row[0] in present
                       and isinstance(row[1], str) for row in records)
    prepared = {}
    conflicts = set()
    for row in records:
        if not isinstance(row, list) or len(row) != 2 or not all(isinstance(x, str) for x in row):
            continue
        code, name = row
        if code in excluded:
            continue
        try:
            item = staff_row(code, " ".join(name.replace("_", " ").split()))
        except ValueError:
            continue
        code, name = item["employee_code"], item["display_name"]
        if code in prepared and prepared[code]["display_name"] != name:
            conflicts.add(code)
        prepared[code] = dict(device_ip=host, employee_id=code, display_name=name)
    with closing(connect()) as con, con:
        con.execute("BEGIN IMMEDIATE")
        rows = [row for code, row in prepared.items() if code not in conflicts
                and not con.execute("SELECT 1 FROM employee_directory_archive WHERE employee_code=?", (code,)).fetchone()]
        changed = import_discovered_roster(con, rows, host, complete_device=complete)
        if complete:
            changed += reconcile_removed_device_users(con, host, set(present), excluded)
        # Keep the current device name separate from HR's verified legal name.
        # Clear stale vendor name suggestions for unverified direct discoveries.
        for row in rows:
            con.execute("""DELETE FROM discovered_name_parts WHERE employee_code=?
                AND EXISTS(SELECT 1 FROM employees WHERE employee_code=? AND name_source='device_discovered')""",
                (row["employee_id"], row["employee_id"]))
    if isinstance(snapshot, dict) and not complete:
        raise ValueError("K14 roster completeness could not be verified; existing records preserved.")
    return changed


def reconcile_removed_device_users(con, host, present, excluded):
    """Archive verified device-linked users absent from a count-validated roster.

    Preserve all historical records and never silently reassign a reused ID.
    Manual-only imported names without confirmed enrollment are not candidates.
    """
    global _ROSTER_BULK_REMOVAL, _PURGE_CANDIDATES
    actor = con.execute("SELECT id FROM users WHERE role='admin' ORDER BY id LIMIT 1").fetchone()
    if actor is None:
        return 0
    # A manual deletion suppresses discovery until a complete absent roster is
    # observed. Refresh the cutoff at absence to reject intervening old punches.
    for row in con.execute("SELECT employee_code FROM k14_id_lifecycle WHERE waiting_for_absence=1").fetchall():
        if row[0] not in present and row[0] not in excluded:
            con.execute("UPDATE k14_id_lifecycle SET waiting_for_absence=0,not_before=MAX(not_before,?) WHERE employee_code=?",
                        (local_stamp(),row[0]))
    # Irreversible device-driven deletion is opt-in and requires evidence of
    # previous presence plus two consecutive complete reads of the same loss.
    seen = {r[0] for r in con.execute("SELECT employee_code FROM k14_roster_seen WHERE device_ip=?", (host,))}
    active = {r[0] for r in con.execute("""SELECT employee_code FROM employees e WHERE NOT EXISTS(
        SELECT 1 FROM employee_directory_archive a WHERE a.employee_code=e.employee_code)""")}
    for code in (present - excluded) & active:
        con.execute("INSERT OR IGNORE INTO k14_roster_seen(employee_code,device_ip) VALUES(?,?)", (code,host))
    if automatic_enabled():
        missing_seen = sorted((seen & active) - present - excluded)
        # Never erase an entire roster or a suspicious bulk disappearance.
        if missing_seen and (present & seen) and len(missing_seen) == 1:
            token = (host,tuple(missing_seen))
            if _PURGE_CANDIDATES == token:
                for code in missing_seen:
                    purge_employee(con,code,actor["id"],device_absent=True)
                _PURGE_CANDIDATES = None
                return len(missing_seen)
            _PURGE_CANDIDATES = token
            return 0
        _PURGE_CANDIDATES = None
        # Previously unseen IDs and bulk removals retain the non-destructive
        # archive path below; HR can explicitly delete them from Archived.
    else:
        _PURGE_CANDIDATES = None
    # A reappearance permits HR to review and restore; it never grants access.
    for row in con.execute("SELECT employee_code,returned_at FROM k14_roster_removals WHERE device_ip=?", (host,)).fetchall():
        code = row["employee_code"]
        if code in excluded:
            continue
        if code in present and row["returned_at"] is None:
            con.execute("UPDATE k14_roster_removals SET returned_at=CURRENT_TIMESTAMP WHERE employee_code=?", (code,))
        elif code not in present and row["returned_at"] is not None:
            con.execute("UPDATE k14_roster_removals SET returned_at=NULL WHERE employee_code=?", (code,))
    candidates = con.execute("""
        SELECT e.employee_code FROM employees e
        LEFT JOIN employee_profiles p ON p.employee_code=e.employee_code
        WHERE (p.employee_code IS NOT NULL OR e.name_source IN ('device_discovered','device'))
          AND NOT EXISTS (SELECT 1 FROM k14_roster_removals r WHERE r.employee_code=e.employee_code)
    """).fetchall()
    missing = sorted(row["employee_code"] for row in candidates
                     if row["employee_code"] not in present and row["employee_code"] not in excluded)
    # An empty roster or simultaneous disappearance of most staff deserves
    # one additional identical confirmed read; normal single deletions do not.
    if missing and (not present or (len(missing) >= 3 and len(missing) * 2 >= len(candidates))):
        token = (host, tuple(missing))
        if _ROSTER_BULK_REMOVAL != token:
            _ROSTER_BULK_REMOVAL = token
            return 0
    _ROSTER_BULK_REMOVAL = None
    changed = 0
    for code in missing:
        con.execute("INSERT OR IGNORE INTO employee_directory_archive(employee_code,archived_by) VALUES(?,?)", (code, actor["id"]))
        con.execute("""INSERT INTO k14_roster_removals(employee_code,device_ip) VALUES(?,?)
            ON CONFLICT(employee_code) DO UPDATE SET device_ip=excluded.device_ip,
                removed_at=CURRENT_TIMESTAMP,returned_at=NULL""", (code, host))
        # Retired IDs must not authorize new scans, including reused IDs.
        con.execute("UPDATE k14_authorizations SET sync_authorized=0,updated_by=NULL,updated_at=CURRENT_TIMESTAMP WHERE employee_code=? AND sync_authorized=1", (code,))
        con.execute("INSERT INTO audit_events(actor_id,action,entity,entity_id,details) VALUES(?, 'device_removal_archived', 'employee_directory', 0, ?)",
                    (actor["id"], json.dumps({"employee_code": code, "source": "automatic_k14_roster", "device_ip": host})))
        changed += 1
    return changed


def connector_availability() -> dict:
    """Check local readability/schema only. This cannot prove the K14 is online."""
    from app.bionet_attendance import active, availability
    if active():
        return availability()
    try:
        with _open_connector(connector_path()):
            pass
        return {"connector_available": True, "connector_message": "Available (local file)"}
    except ValueError as exc:
        message = safe_error(str(exc))
    except (sqlite3.Error, OSError, RuntimeError):
        message = "Could not open the connector database read-only."
    return {"connector_available": False, "connector_message": message}


def verify_schema(source: sqlite3.Connection) -> None:
    info = list(source.execute("PRAGMA table_info(attendance_raw)"))
    if not info:
        raise ValueError("Connector database has no attendance_raw table.")
    names = [row[1] for row in info]
    missing = [column for column in REQUIRED_COLUMNS if column not in names]
    if missing:
        raise ValueError("Connector attendance_raw is missing columns: " + ", ".join(missing))
    primary = tuple(row[1] for row in sorted(info, key=lambda row: row[5]) if row[5])
    if primary != PRIMARY_KEY:
        raise ValueError("Connector attendance_raw primary key does not match the verified K14 pilot schema.")


def _acceptable(device_ip: str, employee_id: str, happened: str, status: str, punch_type: str, received: str, host: str, allowed: frozenset[str]) -> bool:
    if device_ip != host or employee_id not in allowed:
        return False
    if not all(CODE.fullmatch(value) for value in (device_ip, employee_id, status, punch_type)):
        return False
    if not received or len(received) > 32:
        return False
    if not TIMESTAMP.fullmatch(happened):
        return False
    try:
        moment = dt.datetime.strptime(happened, "%Y-%m-%d %H:%M:%S")
    except ValueError:
        return False
    return 2000 <= moment.year <= 2100


def _record_run(con: sqlite3.Connection, started: str, outcome: str, source_name: str,
                records_read: int, inserted: int, already: int, skipped: int,
                error_message: str, actor_id: int | None) -> str:
    finished = _stamp()
    con.execute(
        """INSERT INTO k14_sync_runs
           (started_at,finished_at,outcome,source_name,records_read,records_inserted,
            records_already_present,records_skipped,error_message,actor_id)
           VALUES(?,?,?,?,?,?,?,?,?,?)""",
        (started, finished, outcome, source_name, records_read, inserted, already, skipped,
         error_message[:500], actor_id),
    )
    return finished


def _empty(outcome: str, error_message: str, started: str, records_read: int = 0) -> dict:
    return {
        "outcome": outcome,
        "records_read": records_read,
        "records_inserted": 0,
        "records_already_present": 0,
        "records_skipped": 0,
        "error_message": error_message,
        "finished_at": _stamp() if outcome == "error" else started,
    }


def write_website(rows: list[sqlite3.Row], actor_id: int | None, started: str, source_name: str,
                  device_names: list[sqlite3.Row] | None = None,
                  discovered_names: list[sqlite3.Row] | None = None, *, live: bool = False) -> dict:
    host = settings().host
    inserted = already = skipped = 0
    latest_observed = None
    touched = set()
    with closing(connect()) as con, con:
        con.execute("BEGIN IMMEDIATE")
        allowed = authorized_ids(con)
        boundaries = import_boundaries(con)
        cutoffs = {r["employee_code"]:r["allowed_from"] for r in con.execute(
            "SELECT employee_code,strftime('%Y-%m-%d %H:%M:%S',updated_at,'+8 hours') AS allowed_from FROM k14_authorizations WHERE sync_authorized=1")
            if r["allowed_from"]} if live else {}
        batch_id = None
        admin_id = actor_id
        for row in rows:
            device_ip = "" if row["device_ip"] is None else str(row["device_ip"]).strip()
            employee_id = "" if row["employee_id"] is None else str(row["employee_id"]).strip()
            happened = "" if row["punch_time_local"] is None else str(row["punch_time_local"]).strip()
            status = "" if row["device_status"] is None else str(row["device_status"]).strip()
            punch_type = "" if row["device_punch_type"] is None else str(row["device_punch_type"]).strip()
            received = "" if row["received_at_utc"] is None else str(row["received_at_utc"]).strip()
            if not _acceptable(device_ip, employee_id, happened, status, punch_type, received, host, allowed) or not fresh_scan(boundaries, employee_id, happened) or (live and happened < cutoffs.get(employee_id,"")):
                skipped += 1
                continue
            linked = con.execute(
                """SELECT id FROM k14_sync_events
                   WHERE device_ip=? AND employee_id=? AND punch_time_local=?
                     AND device_status=? AND device_punch_type=?""",
                (device_ip, employee_id, happened, status, punch_type),
            ).fetchone()
            if linked:
                already += 1
                continue
            existing = con.execute(
                "SELECT id FROM punches WHERE employee_code=? AND happened_at=? ORDER BY id LIMIT 1",
                (employee_id, happened),
            ).fetchone()
            if existing:
                con.execute(
                    """INSERT INTO k14_sync_events
                       (device_ip,employee_id,punch_time_local,device_status,device_punch_type,
                        received_at_utc,punch_id,link_reason)
                       VALUES(?,?,?,?,?,?,?, 'matched_existing_timestamp')""",
                    (device_ip, employee_id, happened, status, punch_type, received, existing["id"]),
                )
                if live:
                    # Time.Net may have arrived first. Detect disagreement now,
                    # rather than showing a confirmed slot until its next poll.
                    con.execute("""UPDATE bionet_attendance_evidence SET conflict=1
                                   WHERE punch_id=? AND workstate<>? AND conflict=0""",
                                (existing["id"], punch_type))
                    latest_observed = max(latest_observed or happened, happened)
                already += 1
                continue
            if batch_id is None:
                if admin_id is None:
                    admin_id = con.execute(
                        "SELECT id FROM users WHERE role='admin' ORDER BY id LIMIT 1"
                    ).fetchone()
                    admin_id = None if admin_id is None else admin_id["id"]
                if admin_id is None:
                    raise ValueError("No administrator account is available to attribute new attendance records.")
                token = f"k14-sync|{started}|{uuid.uuid4().hex}"
                cur = con.execute(
                    """INSERT INTO import_batches
                       (file_sha256,original_name,total_records,inserted_records,imported_by)
                       VALUES(?,?,?,?,?)""",
                    (hashlib.sha256(token.encode()).hexdigest(), "K14 live device sync" if live else "K14 connector sync", 0, 0, admin_id),
                )
                batch_id = cur.lastrowid
            cur = con.execute(
                """INSERT OR IGNORE INTO punches
                   (employee_code,happened_at,device_id,status_code,verification_code,work_code,
                    imported_batch_id,source)
                   VALUES(?,?,?,?,?, '', ?,?)""",
                (employee_id, happened, device_ip, status, punch_type, batch_id, "k14_live" if live else "k14"),
            )
            if cur.rowcount != 1:
                found = con.execute(
                    "SELECT id FROM punches WHERE employee_code=? AND happened_at=? ORDER BY id LIMIT 1",
                    (employee_id, happened),
                ).fetchone()
                if found is None:
                    skipped += 1
                    continue
                punch_id = found["id"]
                reason = "matched_existing_timestamp"
                already += 1
            else:
                punch_id = cur.lastrowid
                reason = "inserted"
                inserted += 1
                touched.add(employee_id)
            if live:
                latest_observed = max(latest_observed or happened, happened)
            con.execute(
                """INSERT INTO k14_sync_events
                   (device_ip,employee_id,punch_time_local,device_status,device_punch_type,
                    received_at_utc,punch_id,link_reason)
                   VALUES(?,?,?,?,?,?,?,?)""",
                (device_ip, employee_id, happened, status, punch_type, received, punch_id, reason),
            )
        if batch_id is not None:
            con.execute(
                "UPDATE import_batches SET total_records=?, inserted_records=? WHERE id=?",
                (inserted, inserted, batch_id),
            )
            if actor_id is not None:
                con.execute(
                    "INSERT INTO audit_events(actor_id,action,entity,entity_id,details) VALUES(?,?,?,?,?)",
                    (actor_id, "import", "k14_sync", batch_id, f"{inserted} new connector records"),
                )
        if live:
            # Raw SDK observations have no work code; register only new IDs,
            # rather than scanning every historical punch on each download.
            con.executemany("INSERT OR IGNORE INTO employees(employee_code) VALUES(?)",
                            [(code,) for code in touched])
        else:
            register_scan_metadata(con)
        names_updated = import_device_names(con, device_names or [], host, allowed)
        discovered = import_discovered_roster(con, discovered_names or [], host)
        # A repeated count/recheck must not flood sync history with identical rows.
        finished = _stamp() if live and latest_observed is None else _record_run(
            con, started, "success", source_name, len(rows), inserted, already, skipped, "", actor_id,
        )
    return {
        "outcome": "success",
        "records_read": len(rows),
        "records_inserted": inserted,
        "records_already_present": already,
        "records_skipped": skipped,
        "names_updated": names_updated,
        "roster_discovered": discovered,
        "latest_observed_scan": latest_observed,
        "error_message": "",
        "finished_at": finished,
    }


def _remember_error(started: str, message: str, actor_id: int | None, records_read: int = 0) -> dict:
    message = safe_error(message)
    initialize()
    finished = _stamp()
    with connect() as con:
        con.execute(
            """INSERT INTO k14_sync_runs
               (started_at,finished_at,outcome,records_read,error_message,actor_id)
               VALUES(?,?, 'error', ?,?,?)""",
            (started, finished, records_read, message[:500], actor_id),
        )
    result = _empty("error", message, started, records_read)
    result["finished_at"] = finished
    return result


def run_sync(actor_id: int | None = None, *, manual: bool = False) -> dict:
    """Import locally; a direct roster read never holds the attendance lock."""
    result = _run_attendance_sync(actor_id, manual=manual)
    from app.bionet_attendance import active
    if manual and active() and direct_roster_enabled():
        try:
            result["roster_discovered"] = sync_direct_roster()
        except (ValueError, sqlite3.Error, OSError, subprocess.SubprocessError, RuntimeError):
            result["roster_discovery_warning"] = "Roster source unavailable; vendor attendance preserved."
    return result


def _run_attendance_sync(actor_id: int | None = None, *, manual: bool = False) -> dict:
    """Import from the configured local SQLite source, never from the device."""
    with _LOCK:
        started = _stamp()
        try:
            with closing(connect()) as con:
                ready=con.execute("SELECT 1 FROM sqlite_master WHERE type='table' AND name='attendance_refresh_revision'").fetchone()
            if not ready:
                initialize()
            if not manual and not enabled():
                raise ValueError("Automatic connector imports are turned off.")
            from app.bionet_attendance import active, import_records
            if active():
                # Time.Net remains the attendance source; optional direct K14
                # directory discovery is independent of vendor work-code validation.
                discovered = 0
                warning = False
                if roster_discovery_enabled() and not direct_roster_enabled():
                    try:
                        from app.bionet_roster import discover_roster
                        discovered = discover_roster()
                    except (ValueError, sqlite3.Error, OSError, subprocess.SubprocessError):
                        warning = True
                        logging.getLogger(__name__).warning("Roster discovery unavailable; existing names and attendance preserved.")
                result = import_records(actor_id, started)
                result["roster_discovered"] = discovered
                if warning:
                    result["roster_discovery_warning"] = "Roster source unavailable; vendor attendance preserved."
                return result
            path = connector_path()
            rows = read_connector(path)
            names = read_connector_names(path)
            discovered = read_discovered_roster(path)
            return write_website(rows, actor_id, started, path.name, names, discovered)
        except ValueError as exc:
            return _remember_error(started, str(exc), actor_id)
        except (sqlite3.Error, OSError, RuntimeError):
            return _remember_error(
                started,
                "Could not read the connector database or update the website database.",
                actor_id,
            )


def status_view(include_errors: bool) -> dict:
    # Startup initializes the schema. Diagnostics should only read it.
    with closing(connect()) as con:
        success = con.execute(
            """SELECT finished_at,records_inserted,records_already_present,records_skipped
               FROM k14_sync_runs WHERE outcome='success' ORDER BY id DESC LIMIT 1"""
        ).fetchone()
        latest = con.execute(
            "SELECT outcome,finished_at,error_message,records_inserted FROM k14_sync_runs ORDER BY id DESC LIMIT 1"
        ).fetchone()
        total = con.execute("SELECT COUNT(*) FROM punches").fetchone()[0]
        connector_total = con.execute("SELECT COUNT(DISTINCT punch_id) FROM k14_sync_events").fetchone()[0]
    error_text = ""
    error_at = None
    if latest and latest["outcome"] == "error":
        error_at = latest["finished_at"]
        if include_errors:
            error_text = safe_error(latest["error_message"])
        elif latest["error_message"]:
            error_text = "An administrator can review the synchronization error."
    result_label = "Not yet synchronized"
    if latest:
        if latest["outcome"] == "error":
            result_label = "Error"
        elif latest["records_inserted"] == 0:
            result_label = "Success — No new records"
        else:
            count = latest["records_inserted"]
            result_label = f"Success — {count} new record{'s' if count != 1 else ''}"
    from app.bionet_attendance import active
    availability = connector_availability()
    if not include_errors and not availability["connector_available"]:
        availability["connector_message"] = "An administrator can review the connector configuration."
    return {
        "enabled": enabled(),
        "source_mode": "bionet" if active() else "connector",
        "interval_seconds": sync_interval(),
        "roster_enabled": roster_discovery_enabled(),
        "roster_interval_seconds": roster_interval() if direct_roster_enabled() else sync_interval(),
        "roster_last_success_at": _ROSTER_STATUS["last_success_at"],
        "roster_error": _ROSTER_STATUS["last_error"],
        "roster_direct": direct_roster_enabled(),
        "roster_worker_running": bool(_ROSTER_THREAD and _ROSTER_THREAD.is_alive()),
        "roster_in_progress": _ROSTER_LOCK.locked(),
        "roster_last_attempt_at": _ROSTER_STATUS["last_attempt_at"],
        "roster_last_read_ms": _ROSTER_STATUS["last_read_ms"],
        "roster_last_cycle_ms": _ROSTER_STATUS["last_cycle_ms"],
        "roster_error_reason": _ROSTER_STATUS["error_reason"] if include_errors else "",
        "direct_attendance_enabled": direct_attendance_enabled(),
        "direct_attendance_last_success": _LIVE_DEVICE["last_success_at"],
        "direct_attendance_error": _LIVE_DEVICE["last_error"],
        "direct_attendance_last_observed_scan": _LIVE_DEVICE.get("last_observed_scan"),
        "direct_attendance_last_download_ms": _LIVE_DEVICE.get("last_download_ms"),
        "direct_attendance_last_commit_ms": _LIVE_DEVICE.get("last_commit_ms"),
        "in_progress": _LOCK.locked(),
        **availability,
        "total_imported": total,
        "total_connector_imported": connector_total,
        "latest_outcome": None if latest is None else latest["outcome"],
        "latest_result": result_label,
        "latest_finished_at": None if latest is None else latest["finished_at"],
        "last_success_at": None if success is None else success["finished_at"],
        "last_inserted": None if success is None else success["records_inserted"],
        "last_already_present": None if success is None else success["records_already_present"],
        "last_skipped": None if success is None else success["records_skipped"],
        "last_error": error_text,
        "last_error_at": error_at,
    }


def autostart_allowed() -> bool:
    if not enabled():
        return False
    if "pytest" in sys.modules or os.getenv("PYTEST_CURRENT_TEST"):
        return False
    if os.getenv("QA_PORT") or os.getenv("NCSC_DISABLE_K14_AUTOSTART", "").lower() == "true":
        return False
    return True


class _SourceWatcher:
    """Read-only SQLite change detection on one connection, including WAL commits.

    The version is meaningful only on that same connection. On replacement or
    failure reopen it; periodic full reconciliation also covers any missed events.
    """
    def __init__(self):
        self.context = self.connection = self.identity = None
        self.generation = 0

    def close(self):
        if self.context is not None:
            self.context.__exit__(None, None, None)
        self.context = self.connection = self.identity = None

    def token(self):
        from app.bionet_attendance import active
        from app.bionet_roster import open_source, source_path
        try:
            vendor = active()
            path = source_path(os.getenv("BIONET_ROSTER_DB", "")) if vendor else connector_path().resolve()
            stat = path.stat()
            identity = (vendor, path, stat.st_dev, stat.st_ino)
            if identity != self.identity:
                self.close()
                context = closing(open_source(str(path))) if vendor else _open_connector(path)
                connection = context.__enter__()
                self.context, self.connection, self.identity = context, connection, identity
                self.generation += 1
            version = self.connection.execute("PRAGMA data_version").fetchone()[0]
            with closing(connect()) as local:
                approved = authorized_ids(local)
            return self.generation, version, approved, roster_discovery_enabled(), direct_roster_enabled()
        except (ValueError, sqlite3.Error, OSError, RuntimeError):
            self.close()
            return None


def _loop() -> None:
    watcher = _SourceWatcher()
    last_token, last_full = None, float("-inf")
    try:
        while not _STOP.is_set():
            try:
                token = watcher.token()
                now = time.monotonic()
                # Avoid scanning thousands of unchanged historical rows every
                # five seconds. Recheck periodically even without a change.
                if token is None or token != last_token or now - last_full >= FULL_RECHECK_SECONDS:
                    result = run_sync(None)
                    succeeded = bool(result and result.get("outcome") == "success")
                    last_token = token if succeeded else None
                    last_full = time.monotonic() if succeeded else float("-inf")
            except (sqlite3.Error, OSError, ValueError, RuntimeError):
                last_token, last_full = None, float("-inf")
                logging.getLogger(__name__).error("Connector import could not run; it will retry on the next cycle.")
            _STOP.wait(sync_interval())
    finally:
        watcher.close()


def _direct_roster_loop() -> None:
    try:
        while not _STOP.is_set():
            started = time.monotonic()
            try:
                sync_direct_roster()
            except Exception:
                logging.getLogger(__name__).warning("Roster discovery unavailable; existing names and attendance preserved.")
            delay = roster_interval() if _ROSTER_STATUS["last_error"] else max(0.15, roster_interval() - (time.monotonic() - started))
            _STOP.wait(delay)
    finally:
        with _ROSTER_LOCK:
            try:
                _ROSTER_BRIDGE.close()
            except ReaderFailure:
                logging.getLogger(__name__).warning("Device reader still stopping.")


def start_background_sync() -> None:
    global _THREAD, _ROSTER_THREAD
    if not autostart_allowed():
        return
    from app.bionet_attendance import active
    with _WORKER_LOCK:
        _STOP.clear()
        if _THREAD is None or not _THREAD.is_alive():
            _THREAD = threading.Thread(target=_loop, name="k14-attendance-sync", daemon=True)
            _THREAD.start()
        if active() and direct_roster_enabled() and not (_ROSTER_THREAD is not None and _ROSTER_THREAD.is_alive()):
            _ROSTER_THREAD = threading.Thread(target=_direct_roster_loop, name="k14-roster-sync", daemon=True)
            _ROSTER_THREAD.start()


def stop_background_sync() -> None:
    with _WORKER_LOCK:
        _STOP.set()
        for worker in (_THREAD, _ROSTER_THREAD):
            if worker is not None:
                worker.join(timeout=5)
        if _ROSTER_LOCK.acquire(blocking=False):
            try:
                _ROSTER_BRIDGE.close()
            except ReaderFailure:
                logging.getLogger(__name__).warning("Device reader still stopping.")
            finally:
                _ROSTER_LOCK.release()
