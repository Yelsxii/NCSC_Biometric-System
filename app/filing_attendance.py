"""Read-through filing evidence; never materialize plans as punches or payroll credit."""
import json
import datetime as dt
from collections import defaultdict


def filing_days(con, employee_code, start, end, today):
    """Return date-specific portal records, excluding cancelled/denied/deleted ones.

    Archive is personal organization only. Pending cancellations remain visible
    with their own label but are not eligible for live coverage.
    """
    records = defaultdict(list)
    for row in con.execute("""
        SELECT p.reference,p.schedule_json,a.decision,
            EXISTS(SELECT 1 FROM aja_plan_cancellation_requests c
                   WHERE c.plan_id=p.id AND c.decision='pending') AS pending
        FROM aja_plans p LEFT JOIN aja_plan_authorizations a ON a.plan_id=p.id
        WHERE p.employee_code=? AND p.completed_filing_id IS NULL
          AND p.cancelled_at IS NULL AND COALESCE(a.decision,'pending')<>'denied'
        """, (employee_code,)):
        for day in json.loads(row["schedule_json"]):
            date = day["date"]
            if not start <= date < end:
                continue
            state = ("cancellation_pending" if row["pending"] else
                     "pending_authorization" if row["decision"] != "authorized" else
                     "scheduled" if date >= today else "awaiting_completion")
            records[date].append(dict(reference=row["reference"], state=state,
                departure=day.get("departure",""), return_time=day.get("return_time",""),
                actual=False))
    for row in con.execute("""
        SELECT f.reference,d.business_date,d.departure,d.return_time,r.decision,
            p.id AS plan_id,
            EXISTS(SELECT 1 FROM aja_cancellation_requests c
                   WHERE c.filing_id=f.id AND c.decision='pending') AS pending
        FROM aja_filing_days d JOIN aja_filings f ON f.id=d.filing_id
        LEFT JOIN aja_filing_reviews r ON r.filing_id=f.id
        LEFT JOIN aja_plans p ON p.completed_filing_id=f.id
        WHERE f.employee_code=? AND d.business_date>=? AND d.business_date<?
          AND COALESCE(r.decision,'pending') NOT IN ('returned','disapproved')
          AND NOT EXISTS(SELECT 1 FROM aja_filing_deletions x WHERE x.filing_id=f.id)
          AND NOT EXISTS(SELECT 1 FROM aja_filing_cancellations x WHERE x.filing_id=f.id)
          AND NOT EXISTS(SELECT 1 FROM filing_void_requests v WHERE v.kind='aja' AND v.reference=f.reference AND v.decision='approved')
        """, (employee_code,start,end)):
        date = row["business_date"]
        actual = row["plan_id"] is not None and row["decision"] == "approved" and not row["pending"] and date <= today
        state = ("cancellation_pending" if row["pending"] else "verified" if actual else
                 "document_verified" if row["decision"]=="approved" else "awaiting_verification")
        records[date].append(dict(reference=row["reference"], state=state,
            departure=row["departure"],return_time=row["return_time"],actual=actual))
    return dict(records)


def filing_live(day, now):
    """Fallback when no stronger actual live evidence or full-day status exists."""
    if day["date"] != now.date().isoformat() or day.get("is_future") or day.get("remark_issues") or day.get("source_conflicts"):
        return None
    if day.get("leave_status") or day.get("documented_status") or day.get("travel_order"):
        return None
    records = day.get("aja_filing_records", [])
    if len(records) != 1:
        return None
    record = records[0]
    state = record["state"]
    clock = now.strftime("%H:%M")
    start,end = record["departure"],record["return_time"]
    if state == "verified" and record["actual"] and start and end and end <= clock:
        return ("aja_completed","AJA Completed","Verified completed AJA; not a live office punch.")
    if state == "scheduled":
        if end and end <= clock:
            return ("aja_scheduled","AJA Awaiting Completion","Authorized plan ended; actual times still need completion.")
        if not start or start <= clock:
            return ("aja_scheduled","Scheduled AJA","Authorized official business schedule; actual activity not confirmed.")
        return ("aja_scheduled","Scheduled AJA","Authorized official business later today.")
    if state == "awaiting_verification":
        return ("aja_scheduled","AJA Awaiting Verification","Employee submitted completion; HR verification pending.")
    if state == "document_verified":
        return ("aja_scheduled","AJA Document Verified","Verified document, without separate actual-time completion evidence.")
    if state == "cancellation_pending":
        return ("aja_scheduled","AJA Cancellation Pending","Cancellation request awaiting HR decision.")
    return None
