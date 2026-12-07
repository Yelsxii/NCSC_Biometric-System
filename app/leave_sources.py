"""Read-only local leave evidence; never posts or certifies credit deductions."""
import json
import os
import re
import threading
import unicodedata
import urllib.request
from datetime import datetime, timezone, timedelta
from io import BytesIO
from pathlib import Path

_LOCK = threading.Lock()
_STATE = {"available": False, "checked_at": None, "tracker": [], "wellness": []}
MAX_BYTES = 10 * 1024 * 1024

def name_key(value):
    text = unicodedata.normalize("NFKD", str(value or "").upper())
    return tuple(sorted(re.findall(r"[A-Z0-9]+", text)))

def cell(row, i):
    return str(row[i]).strip() if i < len(row) and row[i] is not None else ""

def parse_tracker(workbook):
    tracker, wellness = [], []
    if "December Leave Tracker" not in workbook.sheetnames or "WL-COS CREDITS" not in workbook.sheetnames:
        raise ValueError("Unexpected leave tracker tabs.")
    sheet = workbook["December Leave Tracker"]
    for start in (0, 6):
        employee = ""
        for row in sheet.iter_rows(min_row=5, max_row=min(sheet.max_row, 500), max_col=12, values_only=True):
            number, name, kind, dates, days, remarks = [cell(row, start+i) for i in range(6)]
            if name in ("ORD", "OPS", "AFS") or kind == "TYPE OF LEAVE" or "TOTAL OF" in dates.upper() or "TOTAL OF" in days.upper():
                employee = ""
                continue
            if name and len(name_key(name)) >= 2:
                employee = name
            elif number or name:
                employee = ""
            if employee and (kind or dates or days) and kind != "TYPE OF LEAVE":
                tracker.append({"name": employee, "type": kind, "dates": dates,
                                "days_reported": days, "remarks": remarks,
                                "status": "cancelled" if "cancel" in remarks.lower()
                                else "needs_review" if not (kind and dates and days)
                                else "unverified"})
    sheet = workbook["WL-COS CREDITS"]
    for row in sheet.iter_rows(min_row=3, max_row=min(sheet.max_row, 500), max_col=4, values_only=True):
        name, count, dates = cell(row,1), cell(row,2), cell(row,3)
        if len(name_key(name)) >= 2 and (count or dates):
            wellness.append({"name":name,"reported_times":count,"dates":dates})
    return tracker, wellness

def refresh():
    sheet_id = os.getenv("LEAVE_TRACKER_GOOGLE_SHEET_ID", "").strip()
    if not sheet_id:
        return
    now = datetime.now(timezone(timedelta(hours=8))).isoformat(timespec="seconds")
    try:
        if not re.fullmatch(r"[A-Za-z0-9_-]{20,150}", sheet_id):
            raise ValueError("Invalid configured ID.")
        request = urllib.request.Request(
            "https://docs.google.com/spreadsheets/d/" + sheet_id + "/export?format=xlsx",
            headers={"User-Agent":"NCSC-local-leave-evidence/1.0"})
        with urllib.request.urlopen(request, timeout=15) as response:
            data = response.read(MAX_BYTES+1)
        if len(data) > MAX_BYTES:
            raise ValueError("Workbook too large.")
        from openpyxl import load_workbook
        workbook = load_workbook(BytesIO(data), read_only=True, data_only=True)
        try:
            tracker, wellness = parse_tracker(workbook)
        finally:
            workbook.close()
        with _LOCK:
            _STATE.update(available=True, checked_at=now, tracker=tracker, wellness=wellness)
    except Exception:
        with _LOCK:
            _STATE.update(available=False, checked_at=now)

def baseline_rows():
    path = os.getenv("LEAVE_BASELINE_PATH", "").strip()
    if not path:
        return []
    try:
        path = Path(os.path.expandvars(path)).expanduser()
        if not path.is_file() or path.stat().st_size > 1024*1024:
            return []
        obj = json.loads(path.read_text(encoding="utf-8-sig"))
        return obj if isinstance(obj,list) else []
    except (OSError, ValueError, TypeError):
        return []

def overview(con, code, year):
    roster = con.execute("SELECT employee_code,display_name FROM employees").fetchall()
    employee = next((r for r in roster if str(r["employee_code"]) == str(code)),None)
    key = name_key(employee["display_name"]) if employee else ()
    unique = len(key)>=2 and sum(name_key(r["display_name"])==key for r in roster)==1
    with _LOCK:
        state = dict(_STATE)
    out = {"configured":bool(os.getenv("LEAVE_TRACKER_GOOGLE_SHEET_ID","").strip()),
           "available":state["available"],"checked_at":state["checked_at"],
           "baseline":None,"tracker":[],"wellness":[],"identity_matched":False}
    if not unique or year != 2026:
        return out
    def matches(rows):
        return [r for r in rows if isinstance(r,dict) and name_key(r.get("name"))==key]
    baseline = matches(baseline_rows())
    if len(baseline)==1:
        out["baseline"]={k:v for k,v in baseline[0].items() if k!="name"}
    out["tracker"]=[{k:v for k,v in r.items() if k!="name"} for r in matches(state["tracker"])]
    out["wellness"]=[{k:v for k,v in r.items() if k!="name"} for r in matches(state["wellness"])]
    out["identity_matched"]=bool(out["baseline"] or out["tracker"] or out["wellness"])
    return out
