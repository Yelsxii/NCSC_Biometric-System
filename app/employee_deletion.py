"""Permanent removal of one local personnel identity, with reusable K14 IDs.

External source files, shared payroll registers and database backups are not
modified. A small ID-only lifecycle marker prevents historical source replay.
"""
from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
from contextlib import closing

from app.db import connect
from app.device_access import ID_PATTERN


def automatic_enabled():
    return os.getenv("K14_PERMANENT_DELETE_ENABLED", "false").strip().lower() == "true"


def local_stamp():
    return dt.datetime.now(dt.timezone(dt.timedelta(hours=8))).strftime("%Y-%m-%d %H:%M:%S")


def lifecycle(con):
    return {r["employee_code"]: dict(r) for r in con.execute("SELECT * FROM k14_id_lifecycle")}


def import_boundaries(con):
    """Reused IDs accept punches only after removal and new HR authorization."""
    return {r["employee_code"]: (r["not_before"], bool(r["ready"]))
            for r in con.execute("""SELECT l.employee_code,l.not_before,
              (l.waiting_for_absence=0 AND EXISTS(SELECT 1 FROM employee_profiles p
                JOIN k14_authorizations a ON a.employee_code=p.employee_code
                WHERE p.employee_code=l.employee_code AND a.sync_authorized=1)) AS ready
              FROM k14_id_lifecycle l""")}


def fresh_scan(boundaries, code, stamp):
    entry = boundaries.get(code)
    return entry is None or (entry[1] and stamp > entry[0])


def deletion_token(con, code):
    """Prevent a stale dialog from deleting the next occupant of a reused ID."""
    row = con.execute("""SELECT e.*,p.registered_at,p.version,
                         COALESCE(l.generation,0) AS generation
                         FROM employees e LEFT JOIN employee_profiles p USING(employee_code)
                         LEFT JOIN k14_id_lifecycle l USING(employee_code)
                         WHERE e.employee_code=?""", (code,)).fetchone()
    return hashlib.sha256(json.dumps(dict(row),sort_keys=True).encode()).hexdigest() if row else None


def purge_employee(con, code, actor, *, device_absent=False, expected_token=None):
    """Caller owns BEGIN IMMEDIATE. Foreign keys remain enabled; all or none."""
    if not ID_PATTERN.fullmatch(code):
        raise ValueError("Invalid biometric ID.")
    current = deletion_token(con, code)
    if current is None:
        return False
    if expected_token is not None and current != expected_token:
        raise ValueError("Employee changed. Reopen the confirmation and try again.")
    # A legacy device-removal row means a complete absent snapshot was already
    # observed. A returned ID may immediately be discovered as a new enrolment.
    removal = con.execute("SELECT 1 FROM k14_roster_removals WHERE employee_code=?", (code,)).fetchone()
    con.execute("PRAGMA secure_delete=ON")
    refs = {}
    for kind, table in (("leave","leave_applications"),("travel","travel_orders"),
                        ("aja","aja_filings"),("aja_plan","aja_plans")):
        refs[kind] = [r[0] for r in con.execute(f"SELECT reference FROM {table} WHERE employee_code=?", (code,))]
    # Audit entries containing a deleted employee's previous profile or DTR
    # must not expose the retired identity. Keep aggregate import audit entries.
    for entity, table in (("activity_record","activity_records"),("manual_dtr","manual_dtr_entries")):
        # manual_dtr also uses batch IDs; only row-level actions contain row data.
        action = " AND action IN ('filled_missing_slots','verified_source_correction')" if entity == "manual_dtr" else ""
        con.execute(f"DELETE FROM audit_events WHERE entity=?{action} AND entity_id IN (SELECT id FROM {table} WHERE employee_code=?)", (entity,code))
    con.execute("DELETE FROM audit_events WHERE entity='employee' AND details=?", (code,))
    for r in con.execute("SELECT id,entity,details FROM audit_events WHERE details<>''").fetchall():
        try:
            value = json.loads(r["details"])
        except (ValueError,TypeError):
            if r["entity"] == "employee" and r["details"] == code:
                con.execute("DELETE FROM audit_events WHERE id=?", (r["id"],))
            continue
        if isinstance(value,dict):
            if str(value.get("employee_code","")) == code:
                con.execute("DELETE FROM audit_events WHERE id=?", (r["id"],))
            elif isinstance(value.get("mapping"),dict) and code in value["mapping"].values():
                value["mapping"] = {k:v for k,v in value["mapping"].items() if v != code}
                con.execute("UPDATE audit_events SET details=? WHERE id=?", (json.dumps(value),r["id"]))
            elif isinstance(value.get("employees"),list) and code in value["employees"]:
                value["employees"] = [v for v in value["employees"] if v != code]
                con.execute("UPDATE audit_events SET details=? WHERE id=?", (json.dumps(value),r["id"]))
    # Remove exact references from shared inbox state, never other employees.
    for kind, values in refs.items():
        for ref in values:
            con.execute("DELETE FROM filing_auto_cancellations WHERE kind=? AND reference=?", (kind,ref))
            if kind in ("leave","travel"):
                con.execute("DELETE FROM filing_hr_seen WHERE kind=? AND reference=?", (kind,ref))
            if kind in ("aja","aja_plan"):
                for table in ("aja_hr_seen","aja_hr_archive"):
                    con.execute(f"DELETE FROM {table} WHERE reference=?", (ref,))
    # Child rows first. Each predicate identifies ownership by a parent ID.
    for table, column, parent, key in (
        ("leave_auto_cancellations","reference","leave_applications","reference"),
        ("leave_forced_reviews","reference","leave_applications","reference"),
        ("leave_computations","reference","leave_applications","reference"),
        ("leave_application_events","reference","leave_applications","reference"),
        ("leave_credit_reversals","entry_id","leave_credit_entries","id"),
        ("travel_cancellation_requests","order_id","travel_orders","id"),
        ("travel_employee_archive","order_id","travel_orders","id"),
        ("travel_hr_archive","order_id","travel_orders","id"),
        ("aja_plan_authorizations","plan_id","aja_plans","id"),
        ("aja_plan_cancellation_requests","plan_id","aja_plans","id"),
        ("aja_plan_archive","plan_id","aja_plans","id"),
        ("aja_plan_scan_links","filing_id","aja_filings","id"),
        ("aja_filing_days","filing_id","aja_filings","id"),
        ("aja_filing_reviews","filing_id","aja_filings","id"),
        ("aja_filing_cancellations","filing_id","aja_filings","id"),
        ("aja_cancellation_requests","filing_id","aja_filings","id"),
        ("aja_employee_filing_archive","filing_id","aja_filings","id"),
        ("aja_filing_deletions","filing_id","aja_filings","id"),
        ("bionet_attendance_evidence","punch_id","punches","id"),
        ("k14_sync_events","punch_id","punches","id"),
        ("punch_voids","punch_id","punches","id"),
        ("offset_allocations","transaction_id","offset_transactions","id"),
    ):
        con.execute(f"DELETE FROM {table} WHERE {column} IN (SELECT {key} FROM {parent} WHERE employee_code=?)", (code,))
    con.execute("DELETE FROM k14_sync_events WHERE employee_id=?", (code,))
    for table in (
        "filing_void_requests","leave_forced_certifications","leave_credit_entries",
        "leave_applications","travel_orders","aja_plans","aja_filings",
        "offset_allocations","offset_transactions","offset_credits","internship_programs",
        "attendance_day_reviews","punch_voids","punches","manual_dtr_entries",
        "fieldwork","activity_records","employee_portal_accounts",
        "employee_profiles","discovered_name_parts","employee_directory_archive",
        "k14_roster_removals","k14_roster_seen","k14_authorizations",
    ):
        con.execute(f"DELETE FROM {table} WHERE employee_code=?", (code,))
    # A targeted arrangement must never become office-wide when its final
    # employee is deleted (an empty codes list means all staff).
    for row in con.execute("SELECT id,employee_codes,configuration FROM work_arrangements").fetchall():
        codes = json.loads(row["employee_codes"])
        if code not in codes:
            continue
        remaining = [v for v in codes if v != code]
        if remaining:
            config = json.loads(row["configuration"])
            if isinstance(config.get("employees"),list):
                config["employees"] = remaining
            con.execute("UPDATE work_arrangements SET employee_codes=?,configuration=? WHERE id=?",
                        (json.dumps(remaining),json.dumps(config),row["id"]))
        else:
            con.execute("DELETE FROM work_arrangements WHERE id=?", (row["id"],))
    con.execute("DELETE FROM employees WHERE employee_code=?", (code,))
    # Retain only operational anti-replay data, not any name, profile or DTR.
    con.execute("""INSERT INTO k14_id_lifecycle(employee_code,not_before,waiting_for_absence,generation)
        VALUES(?,?,?,1) ON CONFLICT(employee_code) DO UPDATE SET
        not_before=MAX(k14_id_lifecycle.not_before,excluded.not_before),
        waiting_for_absence=excluded.waiting_for_absence,generation=k14_id_lifecycle.generation+1""",
        (code,local_stamp(),int(not (device_absent or removal))))
    con.execute("INSERT INTO audit_events(actor_id,action,entity,entity_id,details) VALUES(?,?,'employee_deletion',0,?)",
                (actor,"device_permanent_delete" if device_absent else "permanent_delete",json.dumps({"biometric_id":code})))
    return True


def delete_confirmed(code, token, actor):
    with closing(connect()) as con, con:
        con.execute("BEGIN IMMEDIATE")
        return purge_employee(con,code,actor,expected_token=token)
