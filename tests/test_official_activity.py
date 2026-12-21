"""Official activity credit: real SQLite persistence and source resolution."""
import datetime as dt
import json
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
from app.attendance_insights import verified_day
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

    def seed_legacy(self):
        # Model an already saved record from the retired independent-hours UI.
        with closing(connect()) as con,con:
            con.execute("INSERT INTO attendance_day_reviews(employee_code,attendance_date,official_activity,reviewed_by) VALUES('QA001',?,?,?)",
                        (DATE,json.dumps(ACTIVITY),self.actor))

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
        self.seed_legacy()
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
        self.assertEqual(self.save(1), {"ok":True,"version":1,"changed":False})  # Omission preserves activity.
        self.assertEqual(self.resolve()["official_activity"],ACTIVITY)
        with self.assertRaises(HTTPException):
            self.save(1,official_activity={**ACTIVITY,"credited_minutes":390})
        self.assertEqual(self.resolve()["monitoring"]["total_seconds"],28800)
        self.save(1,official_activity=None)
        day=self.resolve()
        self.assertNotIn("official_activity",day)
        self.assertIsNone(day["review"]["official_activity"])
        self.assertIsNone(day["monitoring"]["total_seconds"])
        with closing(connect()) as con:
            self.assertEqual(con.execute("SELECT COUNT(*) FROM punches").fetchone()[0],0)
            self.assertEqual(con.execute("SELECT COUNT(*) FROM audit_events WHERE entity='attendance_day'").fetchone()[0],1)

    def test_empty_save_preserves_gap_without_creating_review_or_audit(self):
        self.assertEqual(self.resolve()["display_remark"],"Attendance gap · for verification")
        result = self.save(0,approved_times={},official_activity=None)
        self.assertEqual(result,{"ok":True,"version":0,"changed":False})
        day = self.resolve()
        self.assertEqual(day["display_remark"],"Attendance gap · for verification")
        with closing(connect()) as con:
            self.assertEqual(con.execute("SELECT COUNT(*) FROM attendance_day_reviews").fetchone()[0],0)
            self.assertEqual(con.execute("SELECT COUNT(*) FROM audit_events WHERE entity='attendance_day'").fetchone()[0],0)

    def test_existing_empty_review_keeps_gap_without_rewriting_history(self):
        with closing(connect()) as con, con:
            con.execute("INSERT INTO attendance_day_reviews(employee_code,attendance_date,reviewed_by) VALUES('QA001',?,?)",
                        (DATE,self.actor))
            original = tuple(con.execute("SELECT * FROM attendance_day_reviews").fetchone())
        self.assertEqual(self.resolve()["display_remark"],"Attendance gap · for verification")
        self.assertEqual(self.save(1,approved_times={},official_activity=None)["changed"],False)
        with closing(connect()) as con:
            self.assertEqual(tuple(con.execute("SELECT * FROM attendance_day_reviews").fetchone()),original)
        times = {"am_in":"08:00","am_out":"12:00","pm_in":"13:00","pm_out":"17:00"}
        self.assertEqual(self.save(1,approved_times=times)["version"],2)
        self.assertEqual(self.resolve()["monitoring"]["total_seconds"],28800)
        self.assertNotIn("verification",self.resolve()["display_remark"])
        # Same clocks in canonical or shortened format do not create a new revision.
        self.assertEqual(self.save(2,approved_times={k:v+":00" for k,v in times.items()}),
                         {"ok":True,"version":2,"changed":False})
        self.assertEqual(self.save(2,approved_times={})["version"],3)
        self.assertEqual(self.resolve()["display_remark"],"Attendance gap · for verification")
        with closing(connect()) as con:
            self.assertEqual(con.execute("SELECT COUNT(*) FROM audit_events WHERE entity='attendance_day'").fetchone()[0],2)

    def test_invalid_inputs_and_no_combined_approved_times(self):
        for invalid in ({"credited_minutes":0},{"credited_minutes":1441},{"name":" "},{"document":""}):
            with self.assertRaises(ValidationError):
                OfficialActivityInput(**{**ACTIVITY,**invalid})
        with self.assertRaises(HTTPException):
            self.save(0,official_activity=ACTIVITY,approved_times={"am_in":"08:00"})
        with self.assertRaises(HTTPException):
            save_day_review("QA001","2099-01-01",DayReviewInput(version=0,official_activity=ACTIVITY),self.actor)
        with self.assertRaises(HTTPException):
            self.save(0,official_activity=ACTIVITY)
        self.assertEqual(self.save(0,official_activity={"name":"General Assembly"})["version"],1)

    def test_later_scan_or_leave_holds_credit(self):
        self.seed_legacy()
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

    def test_timed_activity_normal_calculation_and_legacy_conversion(self):
        times={"am_in":"08:00","am_out":"12:00","pm_in":"13:00","pm_out":"17:00"}
        self.seed_legacy()
        # Merely annotating old credit does not change its hours or create clocks.
        self.save(1,official_activity={**ACTIVITY,"name":"Year-End Activity"})
        self.assertEqual(self.resolve()["monitoring"]["total_seconds"],28800)
        self.assertFalse(any(self.resolve()["display_slots"].values()))
        with self.assertRaises(HTTPException):
            self.save(2,official_activity={"name":"Year-End Activity"},approved_times={"am_in":"08:00"})
        self.save(2,official_activity={"name":"Year-End Activity"},approved_times=times)
        day=self.resolve()
        self.assertNotIn("official_activity",day)  # No standalone credit to add.
        self.assertTrue(verified_day(day))
        self.assertEqual(day["official_activity_name"],"Year-End Activity")
        self.assertEqual(day["display_remark"],"Year-End Activity")
        self.assertEqual(day["monitoring"]["total_seconds"],28800)
        self.assertEqual(day["monitoring"]["undertime_seconds"],0)
        self.assertEqual(day["monitoring"]["overtime_seconds"],0)
        self.assertTrue(all(day["display_slots"].values()))
        with closing(connect()) as con:
            self.assertEqual(con.execute("SELECT COUNT(*) FROM punches").fetchone()[0],0)
        # Reopening and updating the actual clocks recalculates normally.
        self.save(3,official_activity={"name":"Year-End Activity"},approved_times={**times,"pm_out":"16:00"})
        day=self.resolve()
        self.assertEqual(day["monitoring"]["total_seconds"],25200)
        self.assertEqual(day["monitoring"]["undertime_seconds"],3600)
        self.assertEqual(day["display_remark"],"Year-End Activity")
        self.save(4,official_activity=None)
        self.assertEqual(self.resolve()["display_remark"],"Undertime")
        self.assertEqual(self.resolve()["monitoring"]["total_seconds"],25200)

    def test_new_activity_label_without_times_does_not_grant_credit(self):
        self.save(0,official_activity={"name":"Special Order"})
        day=self.resolve()
        self.assertEqual(day["review"]["official_activity"]["name"],"Special Order")
        self.assertIn("No entry",day["display_remark"])
        self.assertIsNone(day["monitoring"]["total_seconds"])
        self.assertNotIn("official_activity", day)
        self.save(1,official_activity={"name":"Special Order"},approved_times={"am_in":"08:00","am_out":"12:00","pm_in":"13:00","pm_out":"17:00"})
        day=self.resolve()
        self.assertEqual(day["display_remark"],"Special Order")
        self.assertEqual(day["monitoring"]["total_seconds"],28800)
        self.assertTrue(all(day["display_slots"].values()))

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
