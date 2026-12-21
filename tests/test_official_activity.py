"""Official activity credit: real SQLite persistence and source resolution."""
import datetime as dt
import os
import tempfile
import unittest
from contextlib import closing
from unittest.mock import patch

from fastapi import HTTPException
from pydantic import ValidationError

from app.attendance import (DayReviewInput, OfficialActivityInput, save_day_review, decorate_days,
                            apply_official_activity, official_activity_conflict)
from app.db import connect, initialize
from app.dtr_sources import present_day
from app.work_calendar import apply_day, work_plan


DATE = "2026-11-04"
ACTIVITY = {"name":"General Assembly","document":"Attendance Sheet","reference":"QA-01","credited_minutes":480}


class OfficialActivityTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.env = patch.dict(os.environ, {"DATABASE_PATH": self.tmp.name+"/workspace.sqlite3"})
        self.env.start()
        self.addCleanup(self.env.stop)
        initialize()
        with closing(connect()) as con, con:
            self.actor = con.execute("INSERT INTO users(username,password_hash,role) VALUES('qa','fake','admin')").lastrowid
            con.execute("INSERT INTO employees(employee_code,display_name) VALUES('QA001','Sample Employee')")

    def save(self, version, **fields):
        return save_day_review("QA001", DATE, DayReviewInput(version=version, **fields), self.actor)

    def resolve(self, scans=(), **extra):
        day={"date":DATE,"day":"Wed","scans":list(scans),"activities":[],"travel_order":False}
        decorate_days("QA001",[day])
        day["aja_periods"]=[]
        present_day(day)
        apply_day(day,work_plan([],"QA001",dt.date.fromisoformat(DATE)),True)
        day.update(extra)
        apply_official_activity(day)
        return day

    def test_save_reopen_update_remove_preserves_punch_data_and_audit(self):
        self.assertEqual(self.save(0, official_activity=ACTIVITY)["version"], 1)
        day=self.resolve()
        self.assertEqual(day["official_activity"],ACTIVITY)
        self.assertEqual(day["review"]["official_activity"],ACTIVITY)
        self.assertEqual(day["display_remark"],ACTIVITY["name"])
        self.assertEqual(day["monitoring"]["total_seconds"],28800)
        self.assertEqual(day["monitoring"]["undertime_seconds"],0)
        self.assertIsNone(day["monitoring"]["overtime_seconds"])
        self.assertFalse(any(day["display_slots"].values()))
        self.assertFalse(day["has_attendance_entries"])
        self.assertFalse(official_activity_conflict(day))
        with self.assertRaises(HTTPException) as exc:
            self.save(0,official_activity=ACTIVITY)
        self.assertEqual(exc.exception.status_code,409)
        self.save(1)  # Older editor omission does not delete activity.
        self.assertEqual(self.resolve()["official_activity"],ACTIVITY)
        self.save(2,official_activity={**ACTIVITY,"credited_minutes":390})
        day=self.resolve()
        self.assertEqual(day["monitoring"]["total_seconds"],23400)
        self.assertEqual(day["monitoring"]["undertime_seconds"],5400)
        self.save(3,official_activity=None)
        day=self.resolve()
        self.assertNotIn("official_activity",day)
        self.assertIsNone(day["review"]["official_activity"])
        self.assertIsNone(day["monitoring"]["total_seconds"])
        with closing(connect()) as con:
            self.assertEqual(con.execute("SELECT COUNT(*) FROM punches").fetchone()[0],0)
            self.assertEqual(con.execute("SELECT COUNT(*) FROM audit_events WHERE entity='attendance_day'").fetchone()[0],4)

    def test_invalid_inputs_and_no_combined_approved_times(self):
        for invalid in ({"credited_minutes":0},{"credited_minutes":1441},{"name":" "},{"document":""}):
            with self.assertRaises(ValidationError):
                OfficialActivityInput(**{**ACTIVITY,**invalid})
        with self.assertRaises(HTTPException):
            self.save(0,official_activity=ACTIVITY,approved_times={"am_in":"08:00"})
        with self.assertRaises(HTTPException):
            save_day_review("QA001","2099-01-01",DayReviewInput(version=0,official_activity=ACTIVITY),self.actor)
        self.assertEqual(self.save(0,official_activity=ACTIVITY)["version"],1)

    def test_later_scan_or_leave_holds_credit(self):
        self.save(0,official_activity=ACTIVITY)
        scan={"id":1,"happened_at":DATE+" 08:00:00","activity_type":"","work_label":"","verified_slot":"am_in"}
        for day in (self.resolve(scans=[scan]),self.resolve(leave_status="SICK LEAVE"),
                    self.resolve(solo_parent_leave_records=[{"session":"am"}])):
            self.assertEqual(day["review"]["official_activity"],ACTIVITY)
            self.assertTrue(official_activity_conflict(day))
            self.assertNotIn("official_activity",day)
            self.assertEqual(day["display_remark"],"Official activity conflict")
            self.assertIsNone(day["monitoring"]["total_seconds"])
            self.assertIsNone(day["monitoring"]["overtime_seconds"])
        # An incoming source row remains stored even when the credit is cleared.
        with closing(connect()) as con, con:
            batch=con.execute("INSERT INTO import_batches(file_sha256,original_name,total_records,inserted_records,imported_by) VALUES('qa','qa.dat',1,1,?)",(self.actor,)).lastrowid
            con.execute("INSERT INTO punches(employee_code,happened_at,device_id,status_code,verification_code,work_code,imported_batch_id) VALUES('QA001',?,'1','0','1','0',?)",(scan["happened_at"],batch))
        with self.assertRaises(HTTPException) as exc:
            self.save(1,official_activity=ACTIVITY)
        self.assertEqual(exc.exception.status_code,409)
        self.save(1,official_activity=None)
        with closing(connect()) as con:
            self.assertEqual(con.execute("SELECT happened_at FROM punches").fetchone()[0],scan["happened_at"])

    def test_idempotent_additive_migration(self):
        with closing(connect()) as con,con:
            con.execute("DROP TRIGGER IF EXISTS refresh_attendance_day_reviews_update")
            con.execute("ALTER TABLE attendance_day_reviews DROP COLUMN official_activity")
        self.save_pre_migration_review()
        initialize()
        day=self.resolve()
        self.assertEqual(day["review"]["version"],1)
        self.assertIsNone(day["review"]["official_activity"])
        self.assertEqual(day["review"]["remark"],"Existing HR review")
        initialize()
        self.assertEqual(self.resolve()["review"]["version"],1)

    def save_pre_migration_review(self):
        with closing(connect()) as con, con:
            con.execute("INSERT INTO attendance_day_reviews(employee_code,attendance_date,remark,reviewed_by) VALUES('QA001',?,'Existing HR review',?)",(DATE,self.actor))
