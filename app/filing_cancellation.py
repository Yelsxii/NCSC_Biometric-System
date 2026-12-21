"""Seven-day cancellation of otherwise unused AJA and Travel Order filings.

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


def _sheet_activity(data):
    return bool(sheet_aja_evidence(data) or any(
        is_aja_note(note) or re.search(r"\b(?:TRAVEL ORDER|OFFICIAL BUSINESS|FIELDWORK)\b|\bT\.?O\.?\s*(?:NO\.?|#)", str(note), re.I)
        for note in data.get("notes", [])))


def has_activity_evidence(con, employee_code, days):
    """Conservative same-day hold on recorded or unresolved official activity.
    Ordinary AM/PM attendance alone does not prove official business occurred.
    """
    from app.dtr_reconciliation import local_reconciliation
    person = con.execute("SELECT display_name FROM employees WHERE employee_code=?", (employee_code,)).fetchone()
    for day in days:
        end = (date.fromisoformat(day) + timedelta(days=1)).isoformat()
        if con.execute("""SELECT 1 FROM activity_records WHERE employee_code=? AND status='recorded'
            AND start_at<? AND end_at>? LIMIT 1""",(employee_code,end,day+" 00:00:00")).fetchone():
            return True
        if con.execute("""SELECT 1 FROM fieldwork WHERE employee_code=? AND status='approved'
            AND start_at<? AND end_at>? LIMIT 1""",(employee_code,end,day+" 00:00:00")).fetchone():
            return True
        review = con.execute("SELECT activity_type,approved_times,official_activity FROM attendance_day_reviews WHERE employee_code=? AND attendance_date=?",
                             (employee_code,day)).fetchone()
        if review and (review["activity_type"] or review["official_activity"] or
                       any(k.startswith("aja_") for k in json.loads(review["approved_times"]))):
            return True
        if con.execute("""SELECT 1 FROM active_punches p
            LEFT JOIN work_codes w ON w.device_id=p.device_id AND w.work_code=p.work_code
            LEFT JOIN bionet_attendance_evidence b ON b.punch_id=p.id
            LEFT JOIN aja_plan_scan_links l ON l.punch_id=p.id
            WHERE p.employee_code=? AND p.happened_at>=? AND p.happened_at<?
            AND (l.punch_id IS NOT NULL OR w.activity_type IN ('AJA','Fieldwork','Official Business','Travel Order')
                OR b.conflict=1 OR b.workcode NOT IN ('0','3')
                OR (b.punch_id IS NULL AND p.work_code NOT IN ('','0','3') AND COALESCE(w.activity_type,'')<>'Regular'))
            LIMIT 1""",(employee_code,day,end)).fetchone():
            return True
        source=con.execute("SELECT normalized_json FROM manual_dtr_entries WHERE employee_code=? AND attendance_date=?",
                           (employee_code,day)).fetchone()
        if source and _sheet_activity(json.loads(source["normalized_json"])):
            return True
        if person:
            local=local_reconciliation(employee_code,person["display_name"],day,day).get(day)
            if local and _sheet_activity(local["data"]):
                return True
    return False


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
                if kind=="aja":
                    days=[r[0] for r in con.execute("SELECT business_date FROM aja_filing_days WHERE filing_id=?",(row["id"],))]
                elif kind=="aja_plan":
                    days=[d["date"] for d in json.loads(row["schedule_json"])]
                else:
                    first,last=date.fromisoformat(row["start_date"]),date.fromisoformat(row["end_date"])
                    days=[(first+timedelta(days=i)).isoformat() for i in range((last-first).days+1)]
                try:
                    if not days or has_activity_evidence(con,row["employee_code"],days):
                        continue
                except (ValueError, OSError, KeyError, TypeError):
                    # Unreadable evidence is not evidence of non-utilization.
                    continue
                con.execute("INSERT INTO filing_auto_cancellations(kind,reference,request_id,cancelled_at,note) VALUES(?,?,?,?,?)",
                            (kind,ref,row["request_id"],stamp,"Cancellation request pending for seven days; no recorded official activity evidence."))
                if kind=="aja":
                    con.execute("INSERT INTO aja_filing_cancellations(filing_id,cancelled_by,cancelled_at,original_fingerprint) VALUES(?,?,?,?)",
                                (row["id"],row["requested_by"],stamp,row["fingerprint"]))
                    con.execute("UPDATE aja_filings SET fingerprint=? WHERE id=?",("cancelled:"+ref+":"+row["fingerprint"],row["id"]))
                elif kind=="aja_plan":
                    con.execute("UPDATE aja_plans SET cancelled_at=?,cancellation_reason=? WHERE id=?",(stamp,row["reason"],row["id"]))
                else:
                    con.execute("UPDATE travel_orders SET status='cancelled',cancelled_at=? WHERE id=?",(stamp,row["id"]))
                count+=1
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
