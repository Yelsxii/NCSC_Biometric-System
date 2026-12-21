import os
import tempfile
import unittest
from datetime import datetime,date
from unittest.mock import patch
from app import db, work_calendar as wc, remote_attendance as remote
from app.attendance_insights import verified_day
from fastapi import HTTPException

class RemoteTests(unittest.TestCase):
    def setUp(self):
        self.tmp=tempfile.TemporaryDirectory()
        self.env=patch.dict(os.environ,{"DATABASE_PATH":self.tmp.name+"/test.sqlite3"});self.env.start()
        db.initialize()
        with db.connect() as con:
            con.execute("INSERT INTO users(id,username,password_hash,role) VALUES(1,'hr','fake','admin')")
            for code in ("1","2"):
                con.execute("INSERT INTO employees(employee_code,display_name) VALUES(?,?)",(code,"Test "+code))
                con.execute("INSERT INTO employee_portal_accounts(id,employee_code,username,password_hash) VALUES(?,?,?,?)",(int(code),code,"user"+code,"fake"))
        self.user={"id":1,"employee_code":"1"}
        self.when=datetime(2026,12,21,8,0)
        self.clock=patch.object(wc,"now_local",side_effect=lambda:self.when);self.clock.start()
    def tearDown(self):
        self.clock.stop();self.env.stop();self.tmp.cleanup()
    def arrange(self,kind,**kwargs):
        return wc.save_arrangement(wc.ArrangementInput(kind=kind,start_date=self.when.date(),end_date=self.when.date(),reference="TEST",**kwargs),1)
    def take(self,slot):
        return remote.punch(self.user,remote.PunchInput(slot=slot))
    def test_approval_and_duplicate(self):
        self.assertFalse(remote.status(self.user)["authorized"])
        with self.assertRaises(HTTPException): self.take("am_in")
        req=remote.file_request(self.user,remote.RequestInput(start_date=self.when.date(),end_date=self.when.date(),reason="Report"))
        remote.review(req["id"],remote.ReviewInput(action="approved"),1)
        self.assertTrue(remote.status(self.user)["authorized"])
        self.assertFalse(remote.status({"id":2,"employee_code":"2"})["authorized"])
        self.take("am_in");self.take("am_in")
        self.when=self.when.replace(hour=12);self.take("am_out")
        self.when=self.when.replace(hour=13);self.take("pm_in")
        self.when=self.when.replace(hour=17);self.take("pm_out")
        self.assertEqual(len(remote.status(self.user)["entries"]),4)
        with db.connect() as con:
            self.assertEqual(con.execute("SELECT count(*) FROM punches").fetchone()[0],4)
    def test_partial_suspension(self):
        self.arrange("wfh");self.arrange("suspension",suspension_coverage="pm")
        self.take("am_in")
        self.when=self.when.replace(hour=12);self.take("am_out")
        self.when=self.when.replace(hour=13)
        self.assertNotIn("pm_in",remote.status(self.user)["allowed_slots"])
        with self.assertRaises(HTTPException):self.take("pm_in")
        with db.connect() as con:
            plan=wc.work_plan(wc.load_rules(con,"2026-12-21","2026-12-22"),"1",date(2026,12,21))
        self.assertEqual(plan["required_minutes"],240)
        day={"date":"2026-12-21","is_future":False,"monitoring":{},"has_attendance_entries":True,"display_slots":{
            "am_in":{"happened_at":"2026-12-21 08:00:00","origin":"remote"},
            "am_out":{"happened_at":"2026-12-21 12:00:00","origin":"remote"}}}
        wc.apply_day(day,plan)
        self.assertEqual(day["monitoring"]["total_seconds"],14400)
        self.assertTrue(verified_day(day))
    def test_morning_suspension(self):
        self.arrange("wfh");self.arrange("suspension",suspension_coverage="am")
        self.assertNotIn("am_in",remote.status(self.user)["allowed_slots"])
        self.when=self.when.replace(hour=13)
        self.take("pm_in")
        self.when=self.when.replace(hour=17)
        self.take("pm_out")
    def test_full_suspension_blocks_remote(self):
        self.arrange("wfh");self.arrange("suspension")
        self.assertFalse(remote.status(self.user)["authorized"])
        with self.assertRaises(HTTPException):self.take("am_in")

if __name__=="__main__":unittest.main()
