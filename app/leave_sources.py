"""Read-only local leave evidence; never posts or certifies credit deductions."""
import json
import os
import re
import unicodedata
from datetime import datetime, timezone, timedelta
from pathlib import Path

DEFAULT_SNAPSHOT = "data/leave-tracker-2026.json"
MAX_BYTES = 10 * 1024 * 1024
PROJECT_ROOT = Path(__file__).resolve().parent.parent

def project_data_path(value):
    path = Path(os.path.expandvars(value)).expanduser()
    return path if path.is_absolute() else PROJECT_ROOT / path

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
    for row in sheet.iter_rows(min_row=3, max_row=min(sheet.max_row, 500), max_col=6, values_only=True):
        name, count, dates = cell(row,1), cell(row,2), cell(row,3)
        if len(name_key(name)) >= 2 and (count or dates):
            wellness.append({"name":name,"reported_times":count,"dates":dates,
                             "annual_entitlement":cell(row,4),"reported_remaining":cell(row,5)})
    return tracker, wellness

def snapshot_path():
    return project_data_path(os.getenv("LEAVE_TRACKER_SNAPSHOT_PATH") or DEFAULT_SNAPSHOT)

def local_snapshot():
    """Read the fixed historical reference only; no network on the web server."""
    path = snapshot_path()
    try:
        if not path.is_file() or path.stat().st_size > MAX_BYTES:
            return None
        data = json.loads(path.read_text(encoding="utf-8-sig"))
        if not isinstance(data, dict) or data.get("year") != 2026:
            return None
        if not all(isinstance(data.get(k), list) for k in ("tracker", "wellness")):
            return None
        if not all(isinstance(row, dict) for k in ("tracker", "wellness") for row in data[k]):
            return None
        return data
    except (OSError, ValueError, TypeError):
        return None

def save_snapshot(path, tracker, wellness):
    """Never replace an existing historical snapshot, even on a repeated command."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    data = {"year": 2026, "captured_at": datetime.now(timezone(timedelta(hours=8))).isoformat(timespec="seconds"),
            "tracker": tracker, "wellness": wellness}
    payload = json.dumps(data, ensure_ascii=False, indent=2)
    if len(payload.encode("utf-8")) > MAX_BYTES:
        raise ValueError("Historical snapshot exceeds size limit.")
    # Exclusive creation prevents concurrent or accidental replacement.
    with path.open("x", encoding="utf-8") as handle:
        handle.write(payload)

def capture_once(sheet_id):
    """Explicit developer-only setup command. Not called by any background worker."""
    import urllib.request
    from io import BytesIO
    from openpyxl import load_workbook
    path = snapshot_path()
    if path.exists():
        return False
    if not re.fullmatch(r"[A-Za-z0-9_-]{20,150}", sheet_id or ""):
        raise ValueError("Provide an authorized Google Sheet ID.")
    request = urllib.request.Request(
        "https://docs.google.com/spreadsheets/d/" + sheet_id + "/export?format=xlsx",
        headers={"User-Agent":"NCSC-local-leave-evidence/1.0"})
    with urllib.request.urlopen(request, timeout=20) as response:
        raw = response.read(MAX_BYTES+1)
    if len(raw) > MAX_BYTES:
        raise ValueError("Workbook exceeds size limit.")
    workbook = load_workbook(BytesIO(raw), read_only=True, data_only=True)
    try:
        tracker, wellness = parse_tracker(workbook)
    finally:
        workbook.close()
    if not tracker and not wellness:
        raise ValueError("No historical leave evidence found; no snapshot saved.")
    save_snapshot(path, tracker, wellness)
    return True

def baseline_rows():
    path = os.getenv("LEAVE_BASELINE_PATH", "").strip() or "data/leave-baseline.json"
    try:
        path = project_data_path(path)
        if not path.is_file() or path.stat().st_size > 1024*1024:
            return []
        obj = json.loads(path.read_text(encoding="utf-8-sig"))
        return obj if isinstance(obj,list) else []
    except (OSError, ValueError, TypeError):
        return []

def compatible_baseline_name(left, right):
    """Allow full middle names versus initials only, with two shared full tokens.
    Callers must require a unique match in both the roster and source."""
    from collections import Counter
    a, b = Counter(name_key(left)), Counter(name_key(right))
    common = a & b
    if sum(v for k,v in common.items() if len(k)>1) < 2:
        return False
    x, y = list((a-b).elements()), list((b-a).elements())
    if len(x)!=len(y):
        return False
    def pair(xs, ys):
        if not xs: return not ys
        first=xs[0]
        return any((first==other or (min(len(first),len(other))==1 and first[0]==other[0]))
                   and pair(xs[1:], ys[:i]+ys[i+1:]) for i,other in enumerate(ys))
    return pair(x,y)

def identity_aliases():
    """Explicit, locally maintained name mappings; personal names stay out of Git."""
    path=project_data_path(os.getenv("LEAVE_IDENTITY_ALIASES_PATH") or "data/leave-identity-aliases.json")
    try:
        if not path.is_file() or path.stat().st_size>1024*1024:
            return []
        rows=json.loads(path.read_text(encoding="utf-8-sig"))
        return rows if isinstance(rows,list) else []
    except (OSError,ValueError,TypeError):
        return []

def alias_profile_keys(name):
    key=name_key(name)
    targets=set()
    for row in identity_aliases():
        if not isinstance(row,dict) or not isinstance(row.get("aliases"),list):
            continue
        profile=name_key(row.get("profile"))
        if len(profile)>=2 and any(isinstance(alias,str) and name_key(alias)==key for alias in row["aliases"]):
            targets.add(profile)
    return targets

def source_name_owner(roster, name):
    key=name_key(name)
    if len(key)<2:
        return None
    exact=[p for p in roster if name_key(p["display_name"])==key]
    targets=alias_profile_keys(name)
    if targets:
        if len(targets)!=1:
            return None
        linked=[p for p in roster if name_key(p["display_name"]) in targets]
        if len(linked)!=1 or any(str(p["employee_code"])!=str(linked[0]["employee_code"]) for p in exact):
            return None
        return str(linked[0]["employee_code"])
    if exact:
        return str(exact[0]["employee_code"]) if len(exact)==1 else None
    matches=[p for p in roster if compatible_baseline_name(p["display_name"],name)]
    return str(matches[0]["employee_code"]) if len(matches)==1 else None

def matched_source_rows(roster, rows, code):
    matches=[r for r in rows if isinstance(r,dict) and source_name_owner(roster,r.get("name"))==str(code)]
    return matches

def matched_baseline(roster, rows, code):
    people=[r for r in roster if str(r["employee_code"])==str(code)]
    if len(people)!=1:
        return None
    employee=people[0]
    key=name_key(employee["display_name"])
    if len(key)<2 or sum(name_key(p["display_name"])==key for p in roster)!=1:
        return None
    valid=[r for r in rows if isinstance(r,dict) and r.get("as_of")=="2026-07-31"]
    # Explicit aliases may identify two copies of the same report entry.
    # Collapse only identical payloads; differing credit values remain unresolved.
    aliases=[r for r in valid if key in alias_profile_keys(r.get("name"))]
    if aliases:
        if any(source_name_owner(roster,r.get("name"))!=str(code) for r in aliases):
            return None
        matches=matched_source_rows(roster,valid,code)
        payloads=[{k:v for k,v in r.items() if k!="name"} for r in matches]
        return payloads[0] if payloads and all(p==payloads[0] for p in payloads) else None
    # Preserve previously working exact matches before trying initials.
    exact=[r for r in valid if name_key(r.get("name"))==key]
    if len(exact)>1:
        return None
    if exact:
        candidate=exact[0]
    else:
        matches=matched_source_rows(roster,valid,code)
        if len(matches)!=1:
            return None
        candidate=matches[0]
    return {k:v for k,v in candidate.items() if k!="name"}

def july_annual_usage(baseline):
    """The July report fractions are used/entitlement per HR's reporting
    convention selected for this baseline. Do not substitute DTR counts."""
    if not baseline or baseline.get("as_of") != "2026-07-31":
        return {}
    result = {}
    for bucket, field, cap in (("wellness","wellness_reported",5),
                               ("special_privilege","spl_reported",3),
                               ("mandatory","forced_reported",5)):
        m = re.fullmatch(r"\s*(\d+)\s*/\s*(\d+)\s*", str(baseline.get(field) or ""))
        if not m:
            continue
        used, total = map(int,m.groups())
        if total == cap and 0 <= used <= cap:
            result[bucket] = {"used":used,"entitlement":cap,"remaining":cap-used}
    return result

def cos_wellness_summary(rows):
    """The 2026 tracker totals include planned dates; never certify or post them."""
    if len(rows) != 1:
        return None
    row = rows[0]
    def integer(value):
        text = str(value if value is not None else "").strip()
        return int(text) if re.fullmatch(r"[0-9]+", text) else None
    used = integer(row.get("reported_times"))
    if used is None or not 0 <= used <= 5:
        return None
    cap_raw = str(row.get("annual_entitlement") if row.get("annual_entitlement") is not None else "").strip()
    left_raw = str(row.get("reported_remaining") if row.get("reported_remaining") is not None else "").strip()
    # Legacy 2026 snapshot predates storage of the last two columns. The
    # WL-COS CREDITS sheet uses 5 - reported count for the reported remainder.
    cap = integer(cap_raw) if cap_raw else 5
    remaining = integer(left_raw) if left_raw else 5 - used
    if cap != 5 or remaining is None or remaining != cap - used:
        return None
    return {"reported":used,"entitlement":cap,"remaining":remaining,"includes_planned":True}

def overview(con, code, year):
    reused = con.execute("SELECT 1 FROM k14_id_lifecycle WHERE employee_code=?", (code,)).fetchone()
    roster = con.execute("SELECT employee_code,display_name FROM employees").fetchall()
    employee = next((r for r in roster if str(r["employee_code"]) == str(code)),None)
    key = name_key(employee["display_name"]) if employee else ()
    unique = len(key)>=2 and sum(name_key(r["display_name"])==key for r in roster)==1
    state = local_snapshot()
    out = {"configured":snapshot_path().is_file(),
           "available":state is not None,"checked_at":state.get("captured_at") if state else None,
           "baseline":None,"tracker":[],"wellness":[],"cos_wellness":None,"july_annual":{},"identity_matched":False}
    if reused:
        out.update(baseline_status="unmatched",configured=False,available=False,checked_at=None)
        return out
    if year >= 2026:
        local_rows=baseline_rows()
        out["baseline"]=matched_baseline(roster,local_rows,code)
        out["baseline_status"]="matched" if out["baseline"] else "unmatched" if local_rows else "unavailable"
        if out["baseline"] and year!=2026:
            out["baseline"]={k:v for k,v in out["baseline"].items() if k in ("vacation","sick","as_of")}
    if year == 2026:
        out["july_annual"]=july_annual_usage(out["baseline"])
    if not unique or year != 2026:
        out["identity_matched"]=bool(out["baseline"])
        return out
    def matches(rows):
        return matched_source_rows(roster,rows,code)
    if state:
        out["tracker"]=[{k:v for k,v in r.items() if k!="name"} for r in matches(state["tracker"])]
        out["wellness"]=[{k:v for k,v in r.items() if k!="name"} for r in matches(state["wellness"])]
    profile = con.execute("SELECT employment_type FROM employee_profiles WHERE employee_code=?", (code,)).fetchone()
    if profile and profile[0] == "COS":
        out["cos_wellness"] = cos_wellness_summary(out["wellness"])
        out["cos_status"]="matched" if out["cos_wellness"] else "invalid_or_duplicate" if out["wellness"] else "unmatched" if state is not None else "unavailable"
    out["identity_matched"]=bool(out["baseline"] or out["tracker"] or out["wellness"])
    return out

def main():
    import argparse
    from dotenv import load_dotenv
    load_dotenv()
    parser = argparse.ArgumentParser(description="One-time local historical leave reference (no ongoing sync)")
    parser.add_argument("--capture-once", action="store_true", required=True)
    parser.add_argument("--sheet-id", default=os.getenv("LEAVE_TRACKER_GOOGLE_SHEET_ID", ""))
    args = parser.parse_args()
    try:
        created = capture_once(args.sheet_id.strip())
    except Exception:
        raise SystemExit("Unable to capture historical tracker. Check authorized read access, file format and local storage. Existing records were not overwritten.")
    print("Historical reference saved locally." if created else "Historical reference already exists; unchanged.")
    print("No automatic Google Sheet retrieval is enabled.")

if __name__ == "__main__":
    main()
