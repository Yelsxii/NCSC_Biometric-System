"""Seven-day cancellation of otherwise unused AJA, Travel Order and WFH filings.

The employee's request remains intact; a separate system decision records
the cancellation without impersonating an HR reviewer or rewriting evidence.
"""
from contextlib import closing
from datetime import date, datetime, timedelta, timezone
import json
import logging
import os
import re
import threading

from app.db import connect
from app.activity_mapping import sheet_aja_evidence, is_aja_note

GRACE = timedelta(days=7)
_stop = threading.Event()
_worker = None


def enabled():
    return os.getenv("NCSC_AUTO_CANCEL_AFTER_7_DAYS", "true").strip().lower() in ("true", "1", "yes")


def utc_time(value):
    stamp = datetime.fromisoformat(value)
    return stamp.replace(tzinfo=timezone.utc) if stamp.tzinfo is None else stamp.astimezone(timezone.utc)


def request_metadata(con, kind, reference, request):
    if request is None:
        return None
    result = dict(request)
    auto = con.execute("SELECT * FROM filing_auto_cancellations WHERE kind=? AND reference=? AND request_id=?",
                       (kind, reference, result["id"])).fetchone()
    if auto:
        result.update(decision="auto_cancelled", decided_at=auto["cancelled_at"],
                      auto_cancelled_at=auto["cancelled_at"])
    elif result["decision"] == "pending" and enabled():
        result["deadline"] = (utc_time(result["requested_at"]) + GRACE).isoformat()
    return result


def _reference_key(value):
    return re.sub(r"[^A-Z0-9]", "", str(value or "").upper())


def _activity_kind(value):
    """Classify explicit activity labels only, never a generic event name."""
    text = str(value or "").strip()
    if re.search(r"\b(?:NO|NOT|WITHOUT)\s+(?:AJA|TRAVEL ORDER|OFFICIAL BUSINESS)\b", text, re.I):
        return None
    if re.search(r"\bTRAVEL ORDER\b|\bT\.?O\.?\s*(?:NO\.?|#)|\bRO\s*1\s+\d{4}[- ]", text, re.I):
        return "travel"
    if is_aja_note(text) or re.search(r"\bOFFICIAL BUSINESS\b", text, re.I):
        return "aja"
    return None


def _clock(value):
    if not value:
        return None
    # Inputs are either stored local timestamps or validated local clocks.
    return value[-8:] if len(value) >= 19 else value + ":00" if len(value) == 5 else value


def _overlaps(window, start=None, end=None):
    if not window or not window[0] or not window[1] or not (start and end):
        # Unplaced or incomplete official activity cannot safely be declared
        # unrelated based on the expected time alone.
        return True
    return _clock(start) < _clock(window[1]) and _clock(end) > _clock(window[0])


def _point_in_window(window, timestamp):
    return not window or not all(window) or _clock(window[0]) <= _clock(timestamp) <= _clock(window[1])


def _filing_scope(con, employee_code, reference, order_number):
    own = {_reference_key(x) for x in (reference, order_number) if x}
    known = set()
    for table in ("aja_plans", "aja_filings", "travel_orders"):
        fields = "reference,order_number" if table == "travel_orders" else "reference"
        for row in con.execute(f"SELECT {fields} FROM {table} WHERE employee_code=?", (employee_code,)):
            known.update(_reference_key(x) for x in row if x)
    return own, known - own


def _reference_match(value, own, other):
    key = _reference_key(value)
    if not key:
        return None
    # Match an explicit known filing identifier, not arbitrary similar text.
    def matches(keys):
        return any(x == key or (len(x) >= 10 and x in key) for x in keys)
    if matches(own):
        return True
    if matches(other):
        return False
    return None


def _relevant(kind, category, details, own, other, window=None, start=None, end=None):
    ref = _reference_match(details, own, other)
    if ref is not None:
        return ref
    return _activity_kind(category) == kind and _overlaps(window, start, end)


def _sheet_evidence(data, kind, own, other, window):
    # Assess structured entries and individual notes separately. A note for
    # another filing must not hide an independent note for this one.
    structured = sheet_aja_evidence({**data, "notes": []})
    if structured:
        purpose = structured.get("purpose")
        label = "Travel Order" if _activity_kind(purpose) == "travel" else "AJA"
        if _relevant(kind,label,purpose,own,other,window,structured.get("start"),structured.get("end")):
            return True
    for note in data.get("notes", []):
        if _activity_kind(note) == "aja" and is_aja_note(note):
            activity = sheet_aja_evidence({**data, "aja": None, "notes": [note]})
            if activity and _relevant(kind,"AJA",note,own,other,window,activity.get("start"),activity.get("end")):
                return True
        elif _relevant(kind,note,note,own,other,window):
            return True
    return False


def _scan_evidence(con, employee_code, day, end, kind, reference, window):
    from app.bionet_roster import OFFICE_CODE_ROLES
    # Vendor evidence has precedence over an older local work-code label.
    # A punch linked to another completed filing belongs to that filing.
    rows = con.execute("""SELECT p.happened_at,p.work_code,w.activity_type,w.direction,
            b.punch_id AS vendor_id,b.workcode,b.conflict,f.reference AS linked_reference
        FROM active_punches p
        LEFT JOIN work_codes w ON w.device_id=p.device_id AND w.work_code=p.work_code
        LEFT JOIN bionet_attendance_evidence b ON b.punch_id=p.id
        LEFT JOIN aja_plan_scan_links l ON l.punch_id=p.id
        LEFT JOIN aja_filings f ON f.id=l.filing_id
        WHERE p.employee_code=? AND p.happened_at>=? AND p.happened_at<?
        ORDER BY p.happened_at,p.id""",(employee_code,day,end))
    events = []
    for scan in rows:
        if scan["linked_reference"]:
            if scan["linked_reference"] == reference:
                return True
            continue
        category, direction = scan["activity_type"], scan["direction"]
        if scan["vendor_id"] is not None:
            role = OFFICE_CODE_ROLES.get(scan["workcode"])
            if not scan["conflict"] and role:
                _, category, direction = role
            elif role and role[1] == "Regular" and category in (None, "", "Regular", "Unclassified"):
                # Conflicting regular slot metadata is not evidence of AJA.
                continue
            elif (role and _activity_kind(role[1]) == kind) or _activity_kind(category) == kind or _point_in_window(window, scan["happened_at"]):
                # Unresolved potentially official evidence within the filing
                # window stays with HR; do not infer an actual time.
                return True
            else:
                continue
        elif category in (None, "", "Unclassified"):
            # Empty/default regular codes are not evidence of official work.
            if scan["work_code"] not in ("", "0", "3") and _point_in_window(window, scan["happened_at"]):
                return True
            continue
        if _activity_kind(category) == kind:
            events.append((direction, scan["happened_at"]))
    if not events:
        return False
    if kind == "travel":
        return True
    # AJA OUT -> AJA IN. A missing endpoint remains a possible actual
    # activity, so preserve it for employee completion or HR decision.
    pending = None
    for direction, stamp in events:
        if direction == "OUT":
            if pending is not None:
                return True
            pending = stamp
        elif direction == "IN" and pending and pending < stamp:
            if _overlaps(window, pending, stamp):
                return True
            pending = None
        else:
            return True
    return pending is not None


def activity_evidence_reason(con, employee_code, days, *, kind="aja", reference="", order_number="", windows=None):
    """Find evidence relevant to this filing, not all activities on its date.

    Explicit filing references override expected times. Unlinked complete
    intervals are compared with the planned window. Incomplete official scans
    and ambiguous matching evidence still require review; regular scans,
    unrelated events and activity name annotations do not hold cancellation.
    """
    from app.dtr_reconciliation import local_reconciliation
    kind = "travel" if kind == "travel" else "aja"
    own, other = _filing_scope(con, employee_code, reference, order_number)
    person = con.execute("SELECT display_name FROM employees WHERE employee_code=?", (employee_code,)).fetchone()
    for day in days:
        window = (windows or {}).get(day)
        end = (date.fromisoformat(day) + timedelta(days=1)).isoformat()
        for row in con.execute("""SELECT category,reference,purpose,start_at,end_at FROM activity_records
            WHERE employee_code=? AND status='recorded' AND start_at<? AND end_at>?""",
            (employee_code,end,day+" 00:00:00")):
            # Cross-midnight/multi-day records cannot be ruled out by clock
            # comparison, but a differently referenced filing can.
            bounds = (row["start_at"],row["end_at"]) if row["start_at"][:10]==row["end_at"][:10] else (None,None)
            if _relevant(kind,row["category"]," ".join((row["reference"],row["purpose"])),own,other,window,*bounds):
                return f"{day}: recorded official activity"
        for row in con.execute("""SELECT category,reason,start_at,end_at FROM fieldwork
            WHERE employee_code=? AND status='approved' AND start_at<? AND end_at>?""",
            (employee_code,end,day+" 00:00:00")):
            bounds = (row["start_at"],row["end_at"]) if row["start_at"][:10]==row["end_at"][:10] else (None,None)
            if _relevant(kind,row["category"],row["reason"],own,other,window,*bounds):
                return f"{day}: approved fieldwork"
        review = con.execute("SELECT activity_type,activity_reference,approved_times,official_activity FROM attendance_day_reviews WHERE employee_code=? AND attendance_date=?",
                             (employee_code,day)).fetchone()
        if review:
            approved = json.loads(review["approved_times"])
            out, back = approved.get("aja_out"), approved.get("aja_in")
            aja_ref = review["activity_reference"] if _activity_kind(review["activity_type"]) == "aja" else ""
            if kind == "aja" and (out or back) and _relevant(kind,"AJA",aja_ref,own,other,window,out,back):
                return f"{day}: manually recorded AJA time"
            if _relevant(kind,review["activity_type"],review["activity_reference"],own,other,window,out,back):
                return f"{day}: attendance activity reference"
            if review["official_activity"]:
                activity = json.loads(review["official_activity"])
                if activity and _relevant(kind,activity.get("name")," ".join(str(activity.get(k) or "") for k in ("reference","document","name")),own,other,window):
                    return f"{day}: matching official activity annotation"
        if _scan_evidence(con,employee_code,day,end,kind,reference,window):
            return f"{day}: relevant or unresolved official work-code scan"
        source=con.execute("SELECT normalized_json FROM manual_dtr_entries WHERE employee_code=? AND attendance_date=?",
                           (employee_code,day)).fetchone()
        if source and _sheet_evidence(json.loads(source["normalized_json"]),kind,own,other,window):
            return f"{day}: relevant manual DTR activity"
        if person:
            local=local_reconciliation(employee_code,person["display_name"],day,day).get(day)
            if local and _sheet_evidence(local["data"],kind,own,other,window):
                return f"{day}: relevant reconciled DTR activity"
    return None


def has_activity_evidence(con, employee_code, days, **scope):
    return bool(activity_evidence_reason(con, employee_code, days, **scope))


def filing_activity_evidence(con, kind, row):
    """Read-only diagnostic and the exact evidence check used by the sweep."""
    if kind == "aja":
        schedule = [dict(r) for r in con.execute(
            "SELECT business_date AS date,departure,return_time FROM aja_filing_days WHERE filing_id=?",(row["id"],))]
    elif kind == "aja_plan":
        schedule = json.loads(row["schedule_json"])
    elif kind == "travel":
        first,last=date.fromisoformat(row["start_date"]),date.fromisoformat(row["end_date"])
        schedule=[{"date":(first+timedelta(days=i)).isoformat()} for i in range((last-first).days+1)]
    else:
        raise ValueError("Unknown filing type.")
    if not schedule:
        return "No valid activity dates"
    return activity_evidence_reason(con,row["employee_code"],[d["date"] for d in schedule],
        kind=kind,reference=row["reference"],order_number=row["order_number"] if kind=="travel" else "",
        windows={d["date"]:(d.get("departure"),d.get("return_time")) for d in schedule} if kind!="travel" else None)


def sweep_filing_cancellations(now=None):
    if not enabled():
        return 0
    now=utc_time((now or datetime.now(timezone.utc)).isoformat())
    stamp=now.isoformat()
    count=0
    with closing(connect()) as con, con:
        con.execute("BEGIN IMMEDIATE")
        groups=(
          ("aja", """SELECT f.*,c.id AS request_id,c.requested_at,c.requested_by,c.reason
             FROM aja_cancellation_requests c JOIN aja_filings f ON f.id=c.filing_id
             JOIN aja_filing_reviews r ON r.filing_id=f.id AND r.decision='approved'
             WHERE c.decision='pending' AND NOT EXISTS(SELECT 1 FROM aja_filing_cancellations x WHERE x.filing_id=f.id)
             AND NOT EXISTS(SELECT 1 FROM aja_filing_deletions x WHERE x.filing_id=f.id)
             AND NOT EXISTS(SELECT 1 FROM aja_plans p WHERE p.completed_filing_id=f.id)"""),
          ("aja_plan", """SELECT p.*,c.id AS request_id,c.requested_at,c.requested_by,c.reason
             FROM aja_plan_cancellation_requests c JOIN aja_plans p ON p.id=c.plan_id
             WHERE c.decision='pending' AND p.cancelled_at IS NULL AND p.completed_filing_id IS NULL
             AND NOT EXISTS(SELECT 1 FROM aja_plan_authorizations a WHERE a.plan_id=p.id AND a.decision='denied')"""),
          ("travel", """SELECT t.*,c.id AS request_id,c.requested_at,c.requested_by,c.reason
             FROM travel_cancellation_requests c JOIN travel_orders t ON t.id=c.order_id
             WHERE c.decision='pending' AND t.status='approved'"""),
        )
        for kind,query in groups:
            for row in con.execute(query).fetchall():
                ref=row["reference"]
                if now < utc_time(row["requested_at"])+GRACE:
                    continue
                if con.execute("SELECT 1 FROM filing_void_requests WHERE kind=? AND reference=? AND decision IN ('pending','approved')",
                               ("aja" if kind=="aja_plan" else kind,ref)).fetchone():
                    continue
                try:
                    if filing_activity_evidence(con,kind,row):
                        continue
                except (ValueError, OSError, KeyError, TypeError):
                    # Unreadable evidence is not evidence of non-utilization.
                    continue
                con.execute("INSERT INTO filing_auto_cancellations(kind,reference,request_id,cancelled_at,note) VALUES(?,?,?,?,?)",
                            (kind,ref,row["request_id"],stamp,"Cancellation request pending for seven days; no relevant recorded activity evidence."))
                if kind=="aja":
                    con.execute("INSERT INTO aja_filing_cancellations(filing_id,cancelled_by,cancelled_at,original_fingerprint) VALUES(?,?,?,?)",
                                (row["id"],row["requested_by"],stamp,row["fingerprint"]))
                    con.execute("UPDATE aja_filings SET fingerprint=? WHERE id=?",("cancelled:"+ref+":"+row["fingerprint"],row["id"]))
                elif kind=="aja_plan":
                    con.execute("UPDATE aja_plans SET cancelled_at=?,cancellation_reason=? WHERE id=?",(stamp,row["reason"],row["id"]))
                else:
                    con.execute("UPDATE travel_orders SET status='cancelled',cancelled_at=? WHERE id=?",(stamp,row["id"]))
                count+=1
        from app.remote_attendance import sweep_cancellations
        count+=sweep_cancellations(con,now,GRACE)
    return count


def start_filing_cancellation_sync():
    global _worker
    if not enabled() or (_worker and _worker.is_alive()):
        return
    _stop.clear()
    def run():
        while not _stop.is_set():
            try:
                sweep_filing_cancellations()
            except Exception:
                logging.getLogger(__name__).exception("Filing cancellation reconciliation failed")
            _stop.wait(30)
    _worker=threading.Thread(target=run,name="filing-cancellation-sync",daemon=True)
    _worker.start()


def stop_filing_cancellation_sync():
    global _worker
    _stop.set()
    if _worker:
        _worker.join(timeout=5)
    _worker=None
