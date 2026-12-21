"""SQLite schema and connections.

Imported attendance timestamps and employee IDs stay as first recorded.
A connector-created row may receive USB export fields once for that same
timestamp; the connector's raw values remain in k14_sync_events.
"""
from __future__ import annotations
import os
import sqlite3
import threading
import uuid
from contextlib import closing
from datetime import datetime
from pathlib import Path

from app.device_access import LEGACY_ALLOWED_IDS

_INITIALIZE_LOCK = threading.Lock()


def database_path() -> Path:
    return Path(os.getenv("DATABASE_PATH", "data/ncsc.sqlite3")).expanduser()


def connect() -> sqlite3.Connection:
    p = database_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    con = sqlite3.connect(p, timeout=30, check_same_thread=False)
    con.row_factory = sqlite3.Row
    con.execute("PRAGMA foreign_keys=ON")
    con.execute("PRAGMA busy_timeout=30000")
    return con


SCHEMA = """
CREATE TABLE IF NOT EXISTS users (
 id INTEGER PRIMARY KEY AUTOINCREMENT,
 username TEXT NOT NULL UNIQUE,
 password_hash TEXT NOT NULL,
 role TEXT NOT NULL CHECK(role IN ('admin','reviewer')),
 created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS payroll_salary_changes (
 employee_key TEXT NOT NULL,
 effective TEXT NOT NULL,
 sg INTEGER NOT NULL CHECK(sg BETWEEN 1 AND 33),
 step INTEGER NOT NULL CHECK(step BETWEEN 1 AND 8 AND (sg<33 OR step<=2)),
 reference TEXT NOT NULL CHECK(length(trim(reference)) BETWEEN 1 AND 150),
 recorded_by INTEGER NOT NULL REFERENCES users(id),
 recorded_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
 PRIMARY KEY(employee_key,effective)
);
CREATE TABLE IF NOT EXISTS import_batches (
 id INTEGER PRIMARY KEY AUTOINCREMENT,
 file_sha256 TEXT NOT NULL UNIQUE,
 original_name TEXT NOT NULL,
 total_records INTEGER NOT NULL,
 inserted_records INTEGER NOT NULL,
 imported_by INTEGER NOT NULL REFERENCES users(id),
 imported_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS punches (
 id INTEGER PRIMARY KEY AUTOINCREMENT,
 employee_code TEXT NOT NULL,
 happened_at TEXT NOT NULL,
 device_id TEXT NOT NULL,
 status_code TEXT NOT NULL,
 verification_code TEXT NOT NULL,
 work_code TEXT NOT NULL,
 imported_batch_id INTEGER NOT NULL REFERENCES import_batches(id),
 source TEXT NOT NULL DEFAULT 'usb',
 created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
 UNIQUE(employee_code,happened_at,device_id,status_code,verification_code,work_code)
);
CREATE INDEX IF NOT EXISTS idx_punch_date ON punches(happened_at);
CREATE INDEX IF NOT EXISTS idx_punch_employee ON punches(employee_code,happened_at);
CREATE INDEX IF NOT EXISTS idx_punch_work_code ON punches(device_id,work_code);
-- Keep source rows intact. An audited void excludes the exact employee/second
-- even if a later import provides another representation of that same scan.
CREATE TABLE IF NOT EXISTS punch_voids (
 employee_code TEXT NOT NULL,
 happened_at TEXT NOT NULL,
 punch_id INTEGER NOT NULL UNIQUE REFERENCES punches(id),
 reason TEXT NOT NULL CHECK(length(trim(reason))>0),
 voided_by INTEGER NOT NULL REFERENCES users(id),
 voided_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
 PRIMARY KEY(employee_code,happened_at)
);
CREATE VIEW IF NOT EXISTS active_punches AS
 SELECT p.* FROM punches p WHERE NOT EXISTS (
 SELECT 1 FROM punch_voids v WHERE v.employee_code=p.employee_code AND v.happened_at=p.happened_at
 );
CREATE TABLE IF NOT EXISTS k14_sync_events (
 id INTEGER PRIMARY KEY AUTOINCREMENT,
 device_ip TEXT NOT NULL,
 employee_id TEXT NOT NULL,
 punch_time_local TEXT NOT NULL,
 device_status TEXT NOT NULL,
 device_punch_type TEXT NOT NULL,
 received_at_utc TEXT NOT NULL,
 punch_id INTEGER REFERENCES punches(id),
 link_reason TEXT NOT NULL CHECK(link_reason IN ('inserted','matched_existing_timestamp')),
 synced_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
 UNIQUE(device_ip, employee_id, punch_time_local, device_status, device_punch_type)
);
CREATE INDEX IF NOT EXISTS idx_k14_sync_employee ON k14_sync_events(employee_id, punch_time_local);
CREATE TABLE IF NOT EXISTS bionet_attendance_evidence (
 punch_id INTEGER PRIMARY KEY REFERENCES punches(id),
 terminal_id TEXT NOT NULL,
 workstate TEXT NOT NULL,
 punch_type TEXT NOT NULL,
 workcode TEXT NOT NULL,
 conflict INTEGER NOT NULL DEFAULT 0 CHECK(conflict IN (0,1)),
 synced_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS k14_sync_runs (
 id INTEGER PRIMARY KEY AUTOINCREMENT,
 started_at TEXT NOT NULL,
 finished_at TEXT,
 outcome TEXT NOT NULL CHECK(outcome IN ('success','error')),
 source_name TEXT NOT NULL DEFAULT '',
 records_read INTEGER NOT NULL DEFAULT 0,
 records_inserted INTEGER NOT NULL DEFAULT 0,
 records_already_present INTEGER NOT NULL DEFAULT 0,
 records_skipped INTEGER NOT NULL DEFAULT 0,
 error_message TEXT NOT NULL DEFAULT '',
 actor_id INTEGER REFERENCES users(id)
);
CREATE TABLE IF NOT EXISTS employees (
 employee_code TEXT PRIMARY KEY,
 display_name TEXT NOT NULL DEFAULT '',
 department TEXT NOT NULL DEFAULT '',
 name_source TEXT NOT NULL DEFAULT 'scan',
 updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS employee_portal_accounts (
 id INTEGER PRIMARY KEY AUTOINCREMENT,
 employee_code TEXT NOT NULL UNIQUE REFERENCES employees(employee_code),
 username TEXT NOT NULL UNIQUE,
 password_hash TEXT NOT NULL,
 enabled INTEGER NOT NULL DEFAULT 1 CHECK(enabled IN (0,1)),
 created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE IF NOT EXISTS leave_applications (
 id INTEGER PRIMARY KEY AUTOINCREMENT,
 reference TEXT NOT NULL UNIQUE,
 employee_code TEXT NOT NULL REFERENCES employees(employee_code),
 employee_name TEXT NOT NULL,
 position TEXT NOT NULL,
 department TEXT NOT NULL,
 leave_type TEXT NOT NULL,
 start_date TEXT NOT NULL,
 end_date TEXT NOT NULL,
 session TEXT NOT NULL CHECK(session IN ('full','am','pm')),
 detail_option TEXT NOT NULL DEFAULT '',
 details TEXT NOT NULL DEFAULT '',
 commutation TEXT NOT NULL CHECK(commutation IN ('not_requested','requested')),
 estimated_weekdays REAL NOT NULL,
 status TEXT NOT NULL DEFAULT 'pending' CHECK(status IN ('pending','recommended','returned','approval_recorded','disapproval_recorded','cancelled','deferred')),
 review_note TEXT NOT NULL DEFAULT '',
 decision_reference TEXT NOT NULL DEFAULT '',
 filed_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
 updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS idx_leave_employee_period ON leave_applications(employee_code,start_date,end_date);
CREATE TABLE IF NOT EXISTS leave_credit_entries (
 id INTEGER PRIMARY KEY AUTOINCREMENT,
 employee_code TEXT NOT NULL REFERENCES employees(employee_code),
 bucket TEXT NOT NULL CHECK(bucket IN ('vacation','sick','wellness','special_privilege','solo_parent','emergency')),
 credit_year INTEGER NOT NULL DEFAULT 0,
 balance_units INTEGER NOT NULL CHECK(balance_units>=0),
 as_of TEXT NOT NULL,
 reference TEXT NOT NULL,
 recorded_by INTEGER NOT NULL REFERENCES users(id),
 recorded_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS idx_leave_credit_entries ON leave_credit_entries(employee_code,bucket,credit_year,id);
CREATE TABLE IF NOT EXISTS leave_credit_reversals (
 entry_id INTEGER PRIMARY KEY REFERENCES leave_credit_entries(id),
 reversed_by INTEGER NOT NULL REFERENCES users(id),
 reason TEXT NOT NULL,
 reversed_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS leave_forced_certifications (
 id INTEGER PRIMARY KEY AUTOINCREMENT,
 employee_code TEXT NOT NULL REFERENCES employees(employee_code),
 credit_year INTEGER NOT NULL,
 as_of TEXT NOT NULL,
 used_units INTEGER NOT NULL CHECK(used_units BETWEEN 0 AND 5000),
 protected_units INTEGER NOT NULL CHECK(protected_units BETWEEN 0 AND 5000),
 obligation TEXT NOT NULL CHECK(obligation IN ('required','optional','monetization','separated','unverified')),
 closed INTEGER NOT NULL CHECK(closed IN (0,1)),
 forfeited_units INTEGER NOT NULL CHECK(forfeited_units>=0),
 reference TEXT NOT NULL,
 recorded_by INTEGER NOT NULL REFERENCES users(id),
 recorded_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
 vl_entry_id INTEGER REFERENCES leave_credit_entries(id),
 CHECK(used_units+protected_units<=5000)
);
CREATE INDEX IF NOT EXISTS idx_leave_forced_year ON leave_forced_certifications(employee_code,credit_year,id);
CREATE TABLE IF NOT EXISTS leave_forced_reviews (
 id INTEGER PRIMARY KEY AUTOINCREMENT,
 reference TEXT NOT NULL REFERENCES leave_applications(reference),
 action TEXT NOT NULL,
 calculation_json TEXT NOT NULL,
 recorded_by INTEGER NOT NULL REFERENCES users(id),
 recorded_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS leave_computations (
 reference TEXT PRIMARY KEY REFERENCES leave_applications(reference),
 calculation_json TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS leave_application_events (
 id INTEGER PRIMARY KEY AUTOINCREMENT,
 reference TEXT NOT NULL REFERENCES leave_applications(reference),
 actor_kind TEXT NOT NULL CHECK(actor_kind IN ('employee','hr')),
 actor_id INTEGER NOT NULL,
 action TEXT NOT NULL,
 note TEXT NOT NULL DEFAULT '',
 decision_reference TEXT NOT NULL DEFAULT '',
 created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);

-- System cancellations must not be attributed to an HR user.
CREATE TABLE IF NOT EXISTS leave_auto_cancellations (
 reference TEXT PRIMARY KEY REFERENCES leave_applications(reference),
 request_event_id INTEGER NOT NULL UNIQUE REFERENCES leave_application_events(id),
 cancelled_at TEXT NOT NULL,
 note TEXT NOT NULL
);

CREATE TABLE IF NOT EXISTS travel_orders (
 id INTEGER PRIMARY KEY AUTOINCREMENT,
 reference TEXT NOT NULL UNIQUE,
 employee_code TEXT NOT NULL REFERENCES employees(employee_code),
 employee_name TEXT NOT NULL,
 position TEXT NOT NULL,
 department TEXT NOT NULL,
 order_number TEXT NOT NULL,
 start_date TEXT NOT NULL,
 end_date TEXT NOT NULL,
 destination TEXT NOT NULL,
 purpose TEXT NOT NULL,
 filed_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
 status TEXT NOT NULL DEFAULT 'pending' CHECK(status IN ('pending','approved','disapproved','cancelled')),
 reviewed_by INTEGER REFERENCES users(id),
 reviewed_at TEXT,
 cancelled_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_travel_orders_employee ON travel_orders(employee_code,id DESC);
CREATE TABLE IF NOT EXISTS travel_cancellation_requests (
 id INTEGER PRIMARY KEY AUTOINCREMENT,
 order_id INTEGER NOT NULL REFERENCES travel_orders(id),
 requested_by INTEGER NOT NULL REFERENCES employee_portal_accounts(id),
 reason TEXT NOT NULL CHECK(length(trim(reason)) BETWEEN 1 AND 600),
 requested_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
 decision TEXT NOT NULL DEFAULT 'pending' CHECK(decision IN ('pending','confirmed','declined')),
 decided_by INTEGER REFERENCES users(id),
 decided_at TEXT
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_travel_pending_cancel ON travel_cancellation_requests(order_id) WHERE decision='pending';
-- The original employee request and HR decision history remain intact.
-- A system decision is recorded separately, never under an invented HR actor.
CREATE TABLE IF NOT EXISTS filing_auto_cancellations (
 kind TEXT NOT NULL CHECK(kind IN ('aja','aja_plan','travel')),
 reference TEXT NOT NULL,
 request_id INTEGER NOT NULL,
 cancelled_at TEXT NOT NULL,
 note TEXT NOT NULL,
 PRIMARY KEY(kind,reference),
 UNIQUE(kind,request_id)
);

CREATE TABLE IF NOT EXISTS travel_employee_archive (
 order_id INTEGER PRIMARY KEY REFERENCES travel_orders(id),
 archived_by INTEGER NOT NULL REFERENCES users(id),
 archived_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS travel_hr_archive (
 order_id INTEGER PRIMARY KEY REFERENCES travel_orders(id),
 archived_by INTEGER NOT NULL REFERENCES users(id),
 archived_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS aja_hr_archive (
 reference TEXT PRIMARY KEY,
 event_version TEXT NOT NULL,
 archived_by INTEGER NOT NULL REFERENCES users(id),
 archived_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS aja_filings (
 id INTEGER PRIMARY KEY AUTOINCREMENT,
 employee_code TEXT NOT NULL REFERENCES employees(employee_code),
 reference TEXT NOT NULL UNIQUE,
 fingerprint TEXT NOT NULL,
 employee_name TEXT NOT NULL,
 position TEXT NOT NULL,
 department TEXT NOT NULL,
 origin TEXT NOT NULL,
 destination TEXT NOT NULL,
 purpose TEXT NOT NULL,
 status TEXT NOT NULL DEFAULT 'awaiting_signatures' CHECK(status IN ('awaiting_signatures')),
 pdf BLOB NOT NULL,
 filed_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
 UNIQUE(employee_code,fingerprint)
);
-- Planned AJA is separate from the immutable completed official document.
CREATE TABLE IF NOT EXISTS aja_plans (
 id INTEGER PRIMARY KEY AUTOINCREMENT,
 reference TEXT NOT NULL UNIQUE,
 employee_code TEXT NOT NULL REFERENCES employees(employee_code),
 employee_name TEXT NOT NULL,
 position TEXT NOT NULL,
 department TEXT NOT NULL,
 origin TEXT NOT NULL,
 destination TEXT NOT NULL,
 purpose TEXT NOT NULL,
 schedule_json TEXT NOT NULL,
 filed_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
 completed_filing_id INTEGER UNIQUE REFERENCES aja_filings(id),
 completion_json TEXT,
 cancelled_at TEXT,
 cancellation_reason TEXT
);
CREATE INDEX IF NOT EXISTS idx_aja_plans_employee ON aja_plans(employee_code,id DESC);
CREATE TABLE IF NOT EXISTS aja_plan_authorizations (
 plan_id INTEGER PRIMARY KEY REFERENCES aja_plans(id),
 decision TEXT NOT NULL CHECK(decision IN ('authorized','denied')),
 remarks TEXT NOT NULL CHECK(length(trim(remarks))>0),
 recorded_by INTEGER NOT NULL REFERENCES users(id),
 recorded_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS aja_plan_cancellation_requests (
 id INTEGER PRIMARY KEY AUTOINCREMENT,
 plan_id INTEGER NOT NULL REFERENCES aja_plans(id),
 requested_by INTEGER NOT NULL REFERENCES employee_portal_accounts(id),
 reason TEXT NOT NULL CHECK(length(trim(reason)) BETWEEN 1 AND 600),
 requested_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
 decision TEXT NOT NULL DEFAULT 'pending' CHECK(decision IN ('pending','confirmed','declined')),
 decided_by INTEGER REFERENCES users(id),
 decided_at TEXT
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_aja_plan_pending_cancel ON aja_plan_cancellation_requests(plan_id) WHERE decision='pending';
CREATE TABLE IF NOT EXISTS aja_plan_archive (
 plan_id INTEGER PRIMARY KEY REFERENCES aja_plans(id),
 archived_by INTEGER NOT NULL REFERENCES employee_portal_accounts(id),
 archived_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS aja_plan_scan_links (
 punch_id INTEGER PRIMARY KEY REFERENCES punches(id),
 filing_id INTEGER NOT NULL REFERENCES aja_filings(id)
);
CREATE TABLE IF NOT EXISTS aja_filing_days (
 filing_id INTEGER NOT NULL REFERENCES aja_filings(id),
 business_date TEXT NOT NULL,
 departure TEXT NOT NULL,
 return_time TEXT NOT NULL,
 PRIMARY KEY(filing_id,business_date),
 CHECK(return_time>departure)
);
CREATE INDEX IF NOT EXISTS idx_aja_filings_employee ON aja_filings(employee_code,id DESC);
CREATE TABLE IF NOT EXISTS aja_filing_reviews (
 filing_id INTEGER PRIMARY KEY REFERENCES aja_filings(id),
 decision TEXT NOT NULL CHECK(decision IN ('approved','returned','disapproved')),
 remarks TEXT NOT NULL DEFAULT '',
 authorized_decision_verified INTEGER NOT NULL CHECK(authorized_decision_verified IN (0,1)),
 reviewed_by INTEGER NOT NULL REFERENCES users(id),
 reviewed_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
 original_fingerprint TEXT NOT NULL,
 CHECK(decision='returned' OR authorized_decision_verified=1),
 CHECK(decision<>'returned' OR length(trim(remarks))>0)
);
CREATE TABLE IF NOT EXISTS aja_filing_cancellations (
 filing_id INTEGER PRIMARY KEY REFERENCES aja_filings(id),
 cancelled_by INTEGER NOT NULL REFERENCES employee_portal_accounts(id),
 cancelled_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
 original_fingerprint TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS aja_cancellation_requests (
 id INTEGER PRIMARY KEY AUTOINCREMENT,
 filing_id INTEGER NOT NULL REFERENCES aja_filings(id),
 requested_by INTEGER NOT NULL REFERENCES employee_portal_accounts(id),
 reason TEXT NOT NULL CHECK(length(trim(reason)) BETWEEN 1 AND 600),
 requested_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
 decision TEXT NOT NULL DEFAULT 'pending' CHECK(decision IN ('pending','confirmed','declined')),
 decided_by INTEGER REFERENCES users(id),
 decided_at TEXT,
 CHECK((decision='pending' AND decided_by IS NULL AND decided_at IS NULL)
       OR (decision<>'pending' AND decided_by IS NOT NULL AND decided_at IS NOT NULL))
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_aja_pending_cancellation
 ON aja_cancellation_requests(filing_id) WHERE decision='pending';
-- Personal list organization only: HR history and attendance are unaffected.
CREATE TABLE IF NOT EXISTS aja_employee_filing_archive (
 filing_id INTEGER PRIMARY KEY REFERENCES aja_filings(id),
 archived_by INTEGER NOT NULL REFERENCES employee_portal_accounts(id),
 archived_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
-- Shared HR inbox state; opening a filing never changes its official decision.
CREATE TABLE IF NOT EXISTS aja_hr_seen (
 reference TEXT PRIMARY KEY,
 event_version TEXT NOT NULL,
 seen_by INTEGER NOT NULL REFERENCES users(id),
 seen_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS filing_void_requests (
 id INTEGER PRIMARY KEY AUTOINCREMENT,
 kind TEXT NOT NULL CHECK(kind IN ('leave','aja','travel')),
 reference TEXT NOT NULL,
 employee_code TEXT NOT NULL REFERENCES employees(employee_code),
 requested_by INTEGER NOT NULL REFERENCES employee_portal_accounts(id),
 reason TEXT NOT NULL CHECK(length(trim(reason)) BETWEEN 3 AND 500),
 decision TEXT NOT NULL DEFAULT 'pending' CHECK(decision IN ('pending','approved','declined')),
 requested_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
 decided_by INTEGER REFERENCES users(id),
 decided_at TEXT
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_void_open ON filing_void_requests(kind,reference) WHERE decision IN ('pending','approved');
CREATE TABLE IF NOT EXISTS filing_hr_seen (
 kind TEXT NOT NULL CHECK(kind IN ('travel','leave')),
 reference TEXT NOT NULL,
 seen_by INTEGER NOT NULL REFERENCES users(id),
 seen_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
 PRIMARY KEY(kind,reference)
);
CREATE TABLE IF NOT EXISTS aja_filing_deletions (
 filing_id INTEGER PRIMARY KEY REFERENCES aja_filings(id),
 original_fingerprint TEXT NOT NULL,
 deleted_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS internship_programs (
 employee_code TEXT PRIMARY KEY REFERENCES employees(employee_code),
 required_minutes INTEGER NOT NULL CHECK(required_minutes>0),
 start_date TEXT NOT NULL, target_date TEXT,
 daily_limit_minutes INTEGER NOT NULL CHECK(daily_limit_minutes BETWEEN 60 AND 1440),
 include_overtime INTEGER NOT NULL DEFAULT 0 CHECK(include_overtime IN (0,1)),
 updated_by INTEGER NOT NULL REFERENCES users(id), updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS offset_credits (
 employee_code TEXT NOT NULL REFERENCES employees(employee_code), earned_date TEXT NOT NULL,
 minutes INTEGER NOT NULL CHECK(minutes>0), evidence TEXT NOT NULL, policy_json TEXT NOT NULL,
 reference TEXT NOT NULL, approved_by INTEGER NOT NULL REFERENCES users(id),
 approved_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP, PRIMARY KEY(employee_code,earned_date)
);
CREATE TABLE IF NOT EXISTS offset_transactions (
 id INTEGER PRIMARY KEY AUTOINCREMENT, employee_code TEXT NOT NULL REFERENCES employees(employee_code),
 offset_date TEXT NOT NULL, minutes INTEGER NOT NULL CHECK(minutes>0),
 state TEXT NOT NULL CHECK(state IN ('reserved','used','released')), reference TEXT NOT NULL,
 decision_reference TEXT NOT NULL DEFAULT '', created_by INTEGER NOT NULL REFERENCES users(id),
 updated_by INTEGER REFERENCES users(id), created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
 updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_offset_open_date ON offset_transactions(employee_code,offset_date) WHERE state IN ('reserved','used');
CREATE TABLE IF NOT EXISTS offset_allocations (
 transaction_id INTEGER NOT NULL REFERENCES offset_transactions(id), employee_code TEXT NOT NULL,
 earned_date TEXT NOT NULL, minutes INTEGER NOT NULL CHECK(minutes>0),
 PRIMARY KEY(transaction_id,earned_date), FOREIGN KEY(employee_code,earned_date) REFERENCES offset_credits(employee_code,earned_date)
);
CREATE TABLE IF NOT EXISTS attendance_refresh_revision (
 id INTEGER PRIMARY KEY CHECK(id=1), version INTEGER NOT NULL DEFAULT 0
);
INSERT OR IGNORE INTO attendance_refresh_revision(id,version) VALUES(1,0);
CREATE TABLE IF NOT EXISTS employee_profiles (
 employee_code TEXT PRIMARY KEY REFERENCES employees(employee_code),
 first_name TEXT NOT NULL,
 middle_name TEXT NOT NULL DEFAULT '',
 last_name TEXT NOT NULL,
 suffix TEXT NOT NULL DEFAULT '',
 employment_type TEXT NOT NULL CHECK(employment_type IN ('COS','Permanent','GIP','OJT')),
 position TEXT NOT NULL DEFAULT '',
 version INTEGER NOT NULL DEFAULT 1,
 registered_by INTEGER NOT NULL REFERENCES users(id),
 registered_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
 updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS discovered_name_parts (
 employee_code TEXT PRIMARY KEY REFERENCES employees(employee_code),
 display_name TEXT NOT NULL,
 first_name TEXT NOT NULL DEFAULT '',
 last_name TEXT NOT NULL DEFAULT ''
);
CREATE TABLE IF NOT EXISTS employee_directory_archive (
 employee_code TEXT PRIMARY KEY REFERENCES employees(employee_code),
 archived_by INTEGER NOT NULL REFERENCES users(id),
 archived_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
-- System-detected device removals are separate from manual HR archives.
CREATE TABLE IF NOT EXISTS k14_roster_removals (
 employee_code TEXT PRIMARY KEY REFERENCES employees(employee_code),
 device_ip TEXT NOT NULL,
 removed_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
 returned_at TEXT
);
-- Reusable ID tombstone contains no former employee identity or attendance.
CREATE TABLE IF NOT EXISTS k14_id_lifecycle (
 employee_code TEXT PRIMARY KEY,
 not_before TEXT NOT NULL,
 waiting_for_absence INTEGER NOT NULL CHECK(waiting_for_absence IN (0,1)),
 generation INTEGER NOT NULL DEFAULT 1
);
CREATE TABLE IF NOT EXISTS k14_roster_seen (
 employee_code TEXT NOT NULL,
 device_ip TEXT NOT NULL,
 PRIMARY KEY(employee_code,device_ip)
);
CREATE TABLE IF NOT EXISTS k14_authorizations (
 employee_code TEXT PRIMARY KEY,
 sync_authorized INTEGER NOT NULL DEFAULT 0 CHECK(sync_authorized IN (0,1)),
 updated_by INTEGER REFERENCES users(id),
 updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS work_codes (
 device_id TEXT NOT NULL,
 work_code TEXT NOT NULL,
 label TEXT NOT NULL DEFAULT '',
 activity_type TEXT NOT NULL DEFAULT 'Unclassified',
 direction TEXT NOT NULL DEFAULT 'Unspecified' CHECK(direction IN ('Unspecified','IN','OUT')),
 updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
 PRIMARY KEY(device_id,work_code)
);
CREATE TABLE IF NOT EXISTS attendance_day_reviews (
 employee_code TEXT NOT NULL REFERENCES employees(employee_code),
 attendance_date TEXT NOT NULL,
 am_in INTEGER REFERENCES punches(id),
 am_out INTEGER REFERENCES punches(id),
 pm_in INTEGER REFERENCES punches(id),
 pm_out INTEGER REFERENCES punches(id),
 undertime_minutes INTEGER CHECK(undertime_minutes BETWEEN 0 AND 1440),
 activity_type TEXT NOT NULL DEFAULT '',
 activity_reference TEXT NOT NULL DEFAULT '',
 remark TEXT NOT NULL DEFAULT '',
 approved_times TEXT NOT NULL DEFAULT '{}',
 official_activity TEXT,
 version INTEGER NOT NULL DEFAULT 1,
 reviewed_by INTEGER NOT NULL REFERENCES users(id),
 reviewed_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
 PRIMARY KEY(employee_code,attendance_date)
);
CREATE TABLE IF NOT EXISTS work_arrangements (
 id INTEGER PRIMARY KEY AUTOINCREMENT,
 kind TEXT NOT NULL CHECK(kind IN ('suspension','schedule','wfh')),
 start_at TEXT NOT NULL,
 end_at TEXT,
 employee_codes TEXT NOT NULL DEFAULT '[]',
 configuration TEXT NOT NULL,
 reference TEXT NOT NULL,
 remarks TEXT NOT NULL DEFAULT '',
 created_by INTEGER NOT NULL REFERENCES users(id),
 created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
 CHECK(end_at IS NULL OR end_at>start_at)
);
CREATE INDEX IF NOT EXISTS idx_work_arrangements_period ON work_arrangements(start_at,end_at);
CREATE TABLE IF NOT EXISTS wfh_requests (
 id INTEGER PRIMARY KEY AUTOINCREMENT,
 employee_code TEXT NOT NULL REFERENCES employees(employee_code) ON DELETE CASCADE,
 account_id INTEGER REFERENCES employee_portal_accounts(id) ON DELETE SET NULL,
 start_date TEXT NOT NULL,
 end_date TEXT NOT NULL,
 reason TEXT NOT NULL,
 status TEXT NOT NULL DEFAULT 'pending' CHECK(status IN ('pending','approved','declined','cancelled')),
 arrangement_id INTEGER REFERENCES work_arrangements(id) ON DELETE SET NULL,
 reviewed_by INTEGER REFERENCES users(id),
 review_note TEXT NOT NULL DEFAULT '',
 reviewed_at TEXT,
 created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE INDEX IF NOT EXISTS idx_wfh_request_arrangement ON wfh_requests(arrangement_id,status);
CREATE INDEX IF NOT EXISTS idx_wfh_request_employee ON wfh_requests(employee_code,start_date,end_date);
CREATE TABLE IF NOT EXISTS wfh_request_days (
 request_id INTEGER NOT NULL REFERENCES wfh_requests(id) ON DELETE CASCADE,
 attendance_date TEXT NOT NULL,
 PRIMARY KEY(request_id,attendance_date)
);
-- WFH cancellation uses the same pending/confirmed/declined lifecycle as other filings.
-- System decisions are explicit and never attributed to an HR user.
CREATE TABLE IF NOT EXISTS wfh_cancellation_requests (
 id INTEGER PRIMARY KEY AUTOINCREMENT,
 request_id INTEGER NOT NULL REFERENCES wfh_requests(id) ON DELETE CASCADE,
 requested_by INTEGER REFERENCES employee_portal_accounts(id) ON DELETE SET NULL,
 reason TEXT NOT NULL CHECK(length(trim(reason)) BETWEEN 1 AND 600),
 requested_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
 decision TEXT NOT NULL DEFAULT 'pending' CHECK(decision IN ('pending','confirmed','declined','auto_cancelled')),
 decided_by INTEGER REFERENCES users(id),
 decided_at TEXT,
 decision_note TEXT NOT NULL DEFAULT ''
);
CREATE UNIQUE INDEX IF NOT EXISTS idx_wfh_pending_cancel ON wfh_cancellation_requests(request_id) WHERE decision='pending';
CREATE TABLE IF NOT EXISTS remote_attendance_events (
 punch_id INTEGER PRIMARY KEY REFERENCES punches(id) ON DELETE CASCADE,
 employee_code TEXT NOT NULL REFERENCES employees(employee_code) ON DELETE CASCADE,
 account_id INTEGER REFERENCES employee_portal_accounts(id) ON DELETE SET NULL,
 arrangement_id INTEGER REFERENCES work_arrangements(id) ON DELETE SET NULL,
 attendance_date TEXT NOT NULL,
 slot TEXT NOT NULL CHECK(slot IN ('am_in','am_out','pm_in','pm_out')),
 UNIQUE(employee_code,attendance_date,slot)
);
CREATE TABLE IF NOT EXISTS attendance_calendar (
 attendance_date TEXT PRIMARY KEY,
 holiday_name TEXT NOT NULL DEFAULT '',
 version INTEGER NOT NULL DEFAULT 1,
 updated_by INTEGER NOT NULL REFERENCES users(id),
 updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS holiday_sync_dates (
 day TEXT PRIMARY KEY,
 name TEXT NOT NULL,
 source_url TEXT NOT NULL,
 proclamation TEXT NOT NULL,
 confirmed_by INTEGER REFERENCES users(id),
 created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS holiday_sync_years (
 year INTEGER PRIMARY KEY,
 source_url TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS holiday_sync_candidates (
 id TEXT PRIMARY KEY,
 proclamation TEXT NOT NULL,
 title TEXT NOT NULL,
 scope TEXT NOT NULL CHECK(scope IN ('national','local')),
 dates_json TEXT NOT NULL,
 source_url TEXT NOT NULL,
 official_url TEXT NOT NULL DEFAULT '',
 target_year INTEGER,
 state TEXT NOT NULL CHECK(state IN ('known','review','applied','dismissed')),
 reason TEXT NOT NULL,
 updated_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
CREATE TABLE IF NOT EXISTS holiday_sync_status (
 id INTEGER PRIMARY KEY CHECK(id=1),
 last_attempt TEXT NOT NULL,
 last_success TEXT,
 state TEXT NOT NULL,
 message TEXT NOT NULL
);
CREATE TABLE IF NOT EXISTS manual_dtr_imports (
 id INTEGER PRIMARY KEY AUTOINCREMENT,
 file_sha256 TEXT NOT NULL,
 mapping_sha256 TEXT NOT NULL,
 source_title TEXT NOT NULL,
 imported_by INTEGER NOT NULL REFERENCES users(id),
 imported_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
 UNIQUE(file_sha256,mapping_sha256)
);
CREATE TABLE IF NOT EXISTS manual_dtr_entries (
 id INTEGER PRIMARY KEY AUTOINCREMENT,
 employee_code TEXT NOT NULL REFERENCES employees(employee_code),
 attendance_date TEXT NOT NULL,
 source_id TEXT NOT NULL,
 sheet_key TEXT NOT NULL,
 source_row INTEGER NOT NULL,
 source_name TEXT NOT NULL,
 normalized_json TEXT NOT NULL,
 original_json TEXT NOT NULL,
 imported_batch_id INTEGER NOT NULL REFERENCES manual_dtr_imports(id),
 UNIQUE(employee_code,attendance_date),
 UNIQUE(source_id,sheet_key,source_row)
);
CREATE TABLE IF NOT EXISTS fieldwork (
 id INTEGER PRIMARY KEY AUTOINCREMENT,
 employee_code TEXT NOT NULL,
 category TEXT NOT NULL CHECK(category IN ('AJA','Fieldwork','Official Business')),
 location TEXT NOT NULL,
 reason TEXT NOT NULL,
 start_at TEXT NOT NULL,
 end_at TEXT NOT NULL,
 status TEXT NOT NULL DEFAULT 'pending' CHECK(status IN ('pending','approved','rejected')),
 created_by INTEGER NOT NULL REFERENCES users(id),
 reviewed_by INTEGER REFERENCES users(id),
 reviewed_at TEXT,
 created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
 CHECK(end_at > start_at)
);
CREATE INDEX IF NOT EXISTS idx_fieldwork_status ON fieldwork(status, start_at);
CREATE TABLE IF NOT EXISTS activity_records (
 id INTEGER PRIMARY KEY AUTOINCREMENT,
 employee_code TEXT NOT NULL,
 category TEXT NOT NULL CHECK(category IN ('AJA','Fieldwork','Official Business','Travel Order')),
 reference TEXT NOT NULL DEFAULT '',
 purpose TEXT NOT NULL DEFAULT '',
 start_at TEXT NOT NULL,
 end_at TEXT NOT NULL,
 status TEXT NOT NULL DEFAULT 'recorded' CHECK(status IN ('recorded','voided')),
 recorded_by INTEGER NOT NULL REFERENCES users(id),
 created_at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP,
 voided_by INTEGER REFERENCES users(id),
 voided_at TEXT,
 void_reason TEXT NOT NULL DEFAULT '',
 CHECK(end_at > start_at)
);
CREATE INDEX IF NOT EXISTS idx_activity_employee ON activity_records(employee_code,start_at,end_at);
CREATE UNIQUE INDEX IF NOT EXISTS idx_activity_duplicate ON activity_records
 (employee_code,category,start_at,end_at,reference,purpose) WHERE status='recorded';
CREATE TABLE IF NOT EXISTS audit_events (
 id INTEGER PRIMARY KEY AUTOINCREMENT,
 actor_id INTEGER NOT NULL REFERENCES users(id),
 action TEXT NOT NULL,
 entity TEXT NOT NULL,
 entity_id INTEGER NOT NULL,
 details TEXT NOT NULL DEFAULT '',
 at TEXT NOT NULL DEFAULT CURRENT_TIMESTAMP
);
"""


def initialize() -> None:
    with _INITIALIZE_LOCK, closing(connect()) as con, con:
        # Preserve a recoverable snapshot before additive workflow migrations
        # on a populated database. No original attendance rows are rewritten.
        tables = {row[0] for row in con.execute("SELECT name FROM sqlite_master WHERE type='table'")}
        phase = ("profiles" if "employee_profiles" not in tables else
                 "attendance" if "attendance_day_reviews" not in tables else
                 "activity-directions" if "work_codes" in tables and
                 "direction" not in {row[1] for row in con.execute("PRAGMA table_info(work_codes)")} else
                 "manual-dtr" if "manual_dtr_entries" not in tables else
                 "approved-times" if "approved_times" not in {row[1] for row in con.execute("PRAGMA table_info(attendance_day_reviews)")} else
                 "official-activities" if "official_activity" not in {row[1] for row in con.execute("PRAGMA table_info(attendance_day_reviews)")} else
                 "bionet-evidence" if "bionet_attendance_evidence" not in tables else
                 "aja-filing" if "aja_filings" not in tables else
                 "aja-deletions" if "aja_filing_deletions" not in tables else
                 "aja-reviews" if "aja_filing_reviews" not in tables else
                 "punch-voids" if "punch_voids" not in tables else
                 "aja-cancellations" if "aja_filing_cancellations" not in tables else
                 "aja-cancellation-requests" if "aja_cancellation_requests" not in tables else
                 "aja-employee-archive" if "aja_employee_filing_archive" not in tables else
                 "aja-plans" if "aja_plans" not in tables else
                 "aja-plan-authorization" if "aja_plan_authorizations" not in tables or "aja_plan_cancellation_requests" not in tables or "aja_plan_archive" not in tables else
                 "aja-hr-inbox" if "aja_hr_seen" not in tables else
                 "travel-orders-and-hr-archive" if "travel_orders" not in tables or "aja_hr_archive" not in tables else
                 "travel-employee-archive" if "travel_employee_archive" not in tables else
                 "travel-hr-archive" if "travel_hr_archive" not in tables else
                 "leave-applications" if "leave_applications" not in tables else
                 "filing-hr-inbox" if "filing_hr_seen" not in tables else
                 "leave-computation" if "leave_computations" not in tables else
                 "work-calendar" if "work_arrangements" not in tables else
                 "leave-credits" if "leave_credit_entries" not in tables else
                 "mandatory-leave" if "leave_forced_certifications" not in tables or "leave_forced_reviews" not in tables else
                 "filing-void" if "filing_void_requests" not in tables else
                 "holiday-sync" if "holiday_sync_dates" not in tables else
                 "payroll-salary" if "payroll_salary_changes" not in tables else
                 "attendance-insights" if "internship_programs" not in tables else
                 "k14-roster-removals" if "k14_roster_removals" not in tables else
                 "wfh-cancellations" if "wfh_cancellation_requests" not in tables else None)
        old_review_schema = con.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name='aja_filing_reviews'").fetchone()
        relax_review = bool(old_review_schema and "CHECK(decision='approved' OR length(trim(remarks))>0)" in old_review_schema[0])
        if relax_review and not phase:
            phase = "aja-verification"
        leave_schema = con.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name='leave_applications'").fetchone()
        expand_leave = bool(leave_schema and "'deferred'" not in leave_schema[0])
        if expand_leave and not phase:
            phase = "leave-deferred"
        if phase and "punches" in tables:
            if relax_review or expand_leave or con.execute("SELECT COUNT(*) FROM punches").fetchone()[0]:
                folder = database_path().parent / "backups"
                folder.mkdir(parents=True, exist_ok=True)
                name = f"before-{phase}-{datetime.now():%Y%m%d-%H%M%S}-{uuid.uuid4().hex[:6]}.sqlite3"
                with closing(sqlite3.connect(folder / name)) as backup:
                    con.backup(backup)
        con.executescript(SCHEMA)
        # Retire only the obsolete assistant's saved transcripts. Free the pages
        # for reuse and leave all personnel and attendance tables untouched.
        if "aria_conversations" in tables:
            secure_delete = con.execute("PRAGMA secure_delete").fetchone()[0]
            con.execute("PRAGMA secure_delete=ON")
            try:
                con.execute("DROP TABLE IF EXISTS aria_conversations")
            finally:
                con.execute(f"PRAGMA secure_delete={secure_delete}")
        if relax_review:
            # Rebuild only the review table, preserving historical decisions,
            # original timestamps and remarks. The transaction rolls back on error.
            con.execute("BEGIN IMMEDIATE")
            current_sql = con.execute("SELECT sql FROM sqlite_master WHERE name='aja_filing_reviews' AND type='table'").fetchone()[0]
            if "CHECK(decision='approved' OR length(trim(remarks))>0)" in current_sql:
                con.execute("ALTER TABLE aja_filing_reviews RENAME TO aja_filing_reviews_legacy")
                definition = SCHEMA.split("CREATE TABLE IF NOT EXISTS aja_filing_reviews (", 1)[1].split(";", 1)[0]
                con.execute("CREATE TABLE aja_filing_reviews (" + definition)
                con.execute("""INSERT INTO aja_filing_reviews(filing_id,decision,remarks,authorized_decision_verified,
                    reviewed_by,reviewed_at,original_fingerprint)
                    SELECT filing_id,decision,remarks,authorized_decision_verified,reviewed_by,reviewed_at,original_fingerprint
                    FROM aja_filing_reviews_legacy""")
                con.execute("DROP TABLE aja_filing_reviews_legacy")
        if expand_leave:
            migrate_leave_deferred(con)
        migrate(con)
        con.executemany(
            "INSERT OR IGNORE INTO k14_authorizations(employee_code,sync_authorized) SELECT ?,1 WHERE NOT EXISTS (SELECT 1 FROM k14_id_lifecycle WHERE employee_code=?)",
            [(code,code) for code in sorted(LEGACY_ALLOWED_IDS)],
        )
        register_scan_metadata(con)
        install_attendance_revision_triggers(con)


def install_attendance_revision_triggers(con):
    # A 1-second browser check reads one row, not the whole punches table.
    tables = ("punches","employees","employee_profiles","employee_directory_archive","k14_roster_removals",
              "k14_sync_events","bionet_attendance_evidence","punch_voids","k14_authorizations",
              "attendance_day_reviews","attendance_calendar","manual_dtr_entries","work_codes",
              "work_arrangements","internship_programs","filing_auto_cancellations")
    for table in tables:
        fields=[r[1] for r in con.execute(f"PRAGMA table_info({table})")]
        for action in ("INSERT","UPDATE","DELETE"):
            # Ignore actual no-op updates, including old source reconciliation.
            when = " WHEN " + " OR ".join(f'OLD."{field}" IS NOT NEW."{field}"' for field in fields) if action == "UPDATE" else ""
            con.execute(f"CREATE TRIGGER IF NOT EXISTS refresh_{table}_{action.lower()} AFTER {action} ON {table}{when} "
                        "BEGIN UPDATE attendance_refresh_revision SET version=version+1 WHERE id=1; END")


def migrate_leave_deferred(con: sqlite3.Connection) -> None:
    """Expand the status constraint without changing references or audit rows."""
    # SQLite cannot alter a CHECK constraint. Disable FK enforcement only on
    # this private migration connection, outside a transaction; validate
    # references before committing. Never rename the original parent first.
    con.commit()
    con.execute("PRAGMA foreign_keys=OFF")
    try:
        con.execute("BEGIN IMMEDIATE")
        old_sql=con.execute("SELECT sql FROM sqlite_master WHERE type='table' AND name='leave_applications'").fetchone()[0]
        if "'deferred'" not in old_sql:
            seq=con.execute("SELECT seq FROM sqlite_sequence WHERE name='leave_applications'").fetchone()
            definition=SCHEMA.split("CREATE TABLE IF NOT EXISTS leave_applications (",1)[1].split(";",1)[0]
            con.execute("CREATE TABLE leave_applications_new ("+definition)
            columns=[r[1] for r in con.execute("PRAGMA table_info(leave_applications)")]
            names=",".join('"'+name+'"' for name in columns)
            con.execute(f"INSERT INTO leave_applications_new({names}) SELECT {names} FROM leave_applications")
            con.execute("DROP TABLE leave_applications")
            con.execute("ALTER TABLE leave_applications_new RENAME TO leave_applications")
            con.execute("CREATE INDEX idx_leave_employee_period ON leave_applications(employee_code,start_date,end_date)")
            if seq:
                con.execute("INSERT INTO sqlite_sequence(name,seq) SELECT 'leave_applications',? WHERE NOT EXISTS (SELECT 1 FROM sqlite_sequence WHERE name='leave_applications')",(seq[0],))
                con.execute("UPDATE sqlite_sequence SET seq=max(seq,?) WHERE name='leave_applications'",(seq[0],))
            if con.execute("PRAGMA foreign_key_check").fetchone():
                raise sqlite3.IntegrityError("Leave status migration would leave invalid foreign keys")
        con.commit()
    except BaseException:
        con.rollback()
        raise
    finally:
        con.execute("PRAGMA foreign_keys=ON")


def migrate(con: sqlite3.Connection) -> None:
    """Add columns and sync tables without rewriting existing attendance rows."""
    columns = {row[1] for row in con.execute("PRAGMA table_info(punches)")}
    if "source" not in columns:
        con.execute("ALTER TABLE punches ADD COLUMN source TEXT NOT NULL DEFAULT 'usb'")
    review_columns = {row[1] for row in con.execute("PRAGMA table_info(attendance_day_reviews)")}
    if "approved_times" not in review_columns:
        con.execute("ALTER TABLE attendance_day_reviews ADD COLUMN approved_times TEXT NOT NULL DEFAULT '{}'") 
    if "official_activity" not in review_columns:
        con.execute("ALTER TABLE attendance_day_reviews ADD COLUMN official_activity TEXT")
        con.execute("DROP TRIGGER IF EXISTS refresh_attendance_day_reviews_update")
    work_columns = {row[1] for row in con.execute("PRAGMA table_info(work_codes)")}
    if "direction" not in work_columns:
        # Existing mappings remain Unspecified; no historic scan is reinterpreted.
        con.execute("ALTER TABLE work_codes ADD COLUMN direction TEXT NOT NULL DEFAULT 'Unspecified' "
                    "CHECK(direction IN ('Unspecified','IN','OUT'))")


def register_scan_metadata(con: sqlite3.Connection) -> None:
    """Register IDs/codes seen in logs without inventing names or code meanings."""
    con.execute("INSERT OR IGNORE INTO employees(employee_code) SELECT DISTINCT employee_code FROM punches")
    con.execute("INSERT OR IGNORE INTO employees(employee_code) SELECT DISTINCT employee_code FROM activity_records WHERE status='recorded'")
    con.execute(
        "INSERT OR IGNORE INTO work_codes(device_id,work_code) "
        "SELECT DISTINCT device_id,work_code FROM punches WHERE work_code<>''"
    )
