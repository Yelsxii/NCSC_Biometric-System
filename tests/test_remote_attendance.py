import os
import tempfile
import unittest
from datetime import datetime,date,timezone,timedelta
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
    def test_nonconsecutive_dates_authorize_only_selected_days(self):
        selected=[date(2026,12,21),date(2026,12,23)]
        req=remote.file_request(self.user,remote.RequestInput(dates=selected,reason="Report"))
        available=remote.request_calendar(self.user,"2026-12")["days"]
        self.assertFalse(available["2026-12-21"]["allowed"])
        self.assertTrue(available["2026-12-22"]["allowed"])
        self.assertFalse(available["2026-12-20"]["allowed"])
        self.assertFalse(available["2026-12-25"]["allowed"])
        self.assertFalse(available["2026-12-26"]["allowed"])
        remote.review(req["id"],remote.ReviewInput(action="approved"),1)
        self.assertTrue(remote.status(self.user)["authorized"])
        self.when=self.when.replace(day=22)
        self.assertFalse(remote.status(self.user)["authorized"])
        # A separate request may be filed for a date between the selected dates.
        remote.file_request(self.user,remote.RequestInput(dates=[self.when.date()],reason="Other work"))
        self.when=self.when.replace(day=23)
        self.assertTrue(remote.status(self.user)["authorized"])
        with db.connect() as con:
            rows=remote.requests(con,"1")
            self.assertEqual(next(r for r in rows if r["id"]==req["id"])["dates"],["2026-12-21","2026-12-23"])
    def _file_wfh(self, approve=False):
        req=remote.file_request(self.user,remote.RequestInput(dates=[date(2026,12,21),date(2026,12,23)],reason="Report"))["id"]
        if approve:
            remote.review(req,remote.ReviewInput(action="approved"),1)
        return req
    def _request_cancel(self,req):
        remote.request_cancellation(self.user,req,remote.CancellationInput(reason="Cancelled activity"))
        with db.connect() as con:
            con.execute("UPDATE wfh_cancellation_requests SET requested_at='2026-12-21 00:00:00' WHERE request_id=? AND decision='pending'",(req,))
            row=next(r for r in remote.requests(con,"1") if r["id"]==req)
        self.assertEqual(row["status"],"cancellation_pending")
        self.assertFalse(row["can_cancel"])
        self.assertFalse(row["can_request_cancel"])
        return row["cancellation_request"]["id"]
    def test_pending_cancel_releases_dates_and_retains_history(self):
        req=self._file_wfh()
        with self.assertRaises(HTTPException):
            remote.cancel({"id":2,"employee_code":"2"},req)
        remote.cancel(self.user,req)
        with db.connect() as con:
            row=remote.requests(con,"1")[0]
            self.assertEqual(row["status"],"cancelled")
            self.assertEqual(row["cancellation_request"]["decision"],"confirmed")
            self.assertEqual(row["dates"],["2026-12-21","2026-12-23"])
        self.assertTrue(remote.request_calendar(self.user,"2026-12")["days"]["2026-12-21"]["allowed"])
        self._file_wfh()
    def test_hr_cancellation_requires_confirmation_and_preserves_authorization_history(self):
        req=self._file_wfh(True)
        with db.connect() as con:
            self.assertTrue(remote.requests(con,"1")[0]["can_request_cancel"])
        cancellation=self._request_cancel(req)
        self.assertTrue(remote.status(self.user)["authorized"])
        with self.assertRaises(HTTPException):
            remote.review_cancellation(req,remote.CancellationReviewInput(request_id=cancellation,decision="confirmed"),1)
        remote.review_cancellation(req,remote.CancellationReviewInput(request_id=cancellation,decision="confirmed",verified_no_activity=True),1)
        self.assertFalse(remote.status(self.user)["authorized"])
        with db.connect() as con:
            row=con.execute("SELECT status,arrangement_id,reviewed_by FROM wfh_requests WHERE id=?",(req,)).fetchone()
            self.assertEqual(row["status"],"cancelled")
            self.assertEqual(row["reviewed_by"],1)
            self.assertTrue(con.execute("SELECT 1 FROM work_arrangements WHERE id=?",(row["arrangement_id"],)).fetchone())
    def test_declined_cancellation_stays_approved(self):
        req=self._file_wfh(True)
        cancellation=self._request_cancel(req)
        remote.review_cancellation(req,remote.CancellationReviewInput(request_id=cancellation,decision="declined",note="Activity proceeded"),1)
        self.assertTrue(remote.status(self.user)["authorized"])
        with db.connect() as con:
            row=remote.requests(con,"1")[0]
            self.assertEqual(row["status"],"approved")
            self.assertEqual(row["cancellation_request"]["decision"],"declined")
    def test_shared_seven_day_sweep(self):
        from app.filing_cancellation import sweep_filing_cancellations
        req=self._file_wfh(True)
        self._request_cancel(req)
        then=datetime(2026,12,21,tzinfo=timezone.utc)
        with patch("app.filing_cancellation.enabled",return_value=True):
            self.assertEqual(sweep_filing_cancellations(then+timedelta(days=6,hours=23)),0)
            self.assertEqual(sweep_filing_cancellations(then+timedelta(days=7)),1)
            self.assertEqual(sweep_filing_cancellations(then+timedelta(days=8)),0)
        self.assertFalse(remote.status(self.user)["authorized"])
        with db.connect() as con:
            self.assertEqual(remote.requests(con,"1")[0]["cancellation_request"]["decision"],"auto_cancelled")
            self.assertEqual(con.execute("SELECT count(*) FROM punches").fetchone()[0],0)
    def test_attendance_after_cancellation_request_blocks_auto_and_hr_cancellation(self):
        from app.filing_cancellation import sweep_filing_cancellations
        req=self._file_wfh(True)
        cancellation=self._request_cancel(req)
        self.take("am_in")
        with patch("app.filing_cancellation.enabled",return_value=True):
            self.assertEqual(sweep_filing_cancellations(datetime(2026,12,29,tzinfo=timezone.utc)),0)
        with self.assertRaises(HTTPException):
            remote.review_cancellation(req,remote.CancellationReviewInput(request_id=cancellation,decision="confirmed",verified_no_activity=True),1)
        with db.connect() as con:
            self.assertEqual(remote.requests(con,"1")[0]["status"],"cancellation_pending")
            self.assertEqual(con.execute("SELECT count(*) FROM punches").fetchone()[0],1)
        self.assertTrue(remote.status(self.user)["authorized"])
    def test_recorded_attendance_prevents_new_cancellation(self):
        req=self._file_wfh(True)
        self.take("am_in")
        with self.assertRaises(HTTPException):
            remote.request_cancellation(self.user,req,remote.CancellationInput(reason="Unused"))
        with db.connect() as con:
            self.assertFalse(remote.requests(con,"1")[0]["can_request_cancel"])
    def test_calendar_excludes_individual_filings_without_disabling_remote_attendance(self):
        req=self._file_wfh(True)
        # An official arrangement remains visible even when it applies to only
        # selected employees; provenance, not employee count, separates it.
        official=wc.save_arrangement(wc.ArrangementInput(kind="wfh",start_date=date(2026,12,22),end_date=date(2026,12,22),reference="OFFICE ORDER",employees=["2"]),1)["id"]
        data=wc.calendar_data("2026-12")
        self.assertEqual([r["id"] for r in data["arrangements"]],[official])
        self.assertEqual([r["id"] for r in data["monthly"]["arrangements"]],[official])
        first=remote.attendance_overview(self.user)
        second=remote.attendance_overview({"id":2,"employee_code":"2"})
        self.assertTrue(first["authorized"])
        self.assertEqual(first["upcoming_dates"],["2026-12-23"])
        self.assertFalse(second["authorized"])
        self.assertEqual(second["upcoming_dates"],["2026-12-22"])
        self.take("am_in")
        overview=remote.attendance_overview(self.user)
        self.assertEqual(overview["history"],[{"date":"2026-12-21","entries":{"am_in":"2026-12-21 08:00:00"}}])
        self.assertEqual(remote.attendance_overview({"id":2,"employee_code":"2"})["history"],[])
    def test_official_all_employee_order_and_suspension_supersede_authorization(self):
        wc.save_arrangement(wc.ArrangementInput(kind="wfh",start_date=date(2026,12,21),end_date=date(2026,12,29),reference="ALL"),1)
        wc.save_arrangement(wc.ArrangementInput(kind="suspension",start_date=date(2026,12,23),end_date=date(2026,12,23),reference="SUSPENSION"),1)
        for user in (self.user,{"id":2,"employee_code":"2"}):
            result=remote.attendance_overview(user)
            self.assertTrue(result["authorized"])
            self.assertIn("am_in",result["allowed_slots"])
            self.assertNotIn("2026-12-23",result["upcoming_dates"])
            self.assertNotIn("2026-12-25",result["upcoming_dates"])
            self.assertNotIn("2026-12-26",result["upcoming_dates"])
            self.assertIn("2026-12-29",result["upcoming_dates"])
            self.assertEqual(result["history"],[])
    def test_unavailable_day_rejected_by_server(self):
        for day in (20,25,26):
            with self.assertRaises(HTTPException):
                remote.file_request(self.user,remote.RequestInput(dates=[date(2026,12,day)],reason="Report"))
        self.arrange("suspension")
        self.assertFalse(remote.request_calendar(self.user,"2026-12")["days"]["2026-12-21"]["allowed"])
        with self.assertRaises(HTTPException):
            remote.file_request(self.user,remote.RequestInput(dates=[self.when.date()],reason="Report"))
    def test_remote_time_window_preserves_actual_punches_and_required_hours(self):
        self.arrange("wfh")
        self.when=self.when.replace(hour=6,minute=59)
        self.assertEqual(remote.status(self.user)["allowed_slots"],[])
        with self.assertRaises(HTTPException):self.take("am_in")
        self.when=self.when.replace(hour=7,minute=0);self.take("am_in")
        self.when=self.when.replace(hour=12);self.take("am_out")
        self.when=self.when.replace(hour=13);self.take("pm_in")
        self.when=self.when.replace(hour=17,minute=0);self.take("pm_out")
        self.when=self.when.replace(minute=1)
        data=remote.attendance_overview(self.user)
        self.assertFalse(data["recording_window_open"])
        self.assertEqual(data["allowed_slots"],[])
        self.assertEqual(data["entries"]["am_in"],"2026-12-21 07:00:00")
        self.assertEqual(data["entries"]["pm_out"],"2026-12-21 17:00:00")
        self.assertEqual(wc.duration(data["required"]),480)
    def test_nonconsecutive_suspension_with_daily_time_preserves_other_dates(self):
        self.arrange("wfh")
        wc.save_arrangement(wc.ArrangementInput(kind="suspension",start_date=date(2026,12,21),end_date=date(2026,12,23),selected_dates=[date(2026,12,21),date(2026,12,23)],suspension_coverage="specific",start_time="14:00",end_time="17:00",reference="TEST"),1)
        with db.connect() as con:
            rules=wc.load_rules(con,"2026-12-21","2026-12-24")
        self.assertEqual(wc.work_plan(rules,"1",date(2026,12,21))["required_minutes"],300)
        self.assertEqual(wc.work_plan(rules,"1",date(2026,12,22))["required_minutes"],480)
        self.assertEqual(wc.work_plan(rules,"1",date(2026,12,23))["required_minutes"],300)
        self.take("am_in");self.when=self.when.replace(hour=12);self.take("am_out")
        self.when=self.when.replace(hour=13);self.take("pm_in")
        self.when=self.when.replace(hour=14);self.take("pm_out")
        self.assertEqual(remote.status(self.user)["entries"]["pm_out"],"2026-12-21 14:00:00")
        self.assertEqual(remote.status(self.user)["suspended"],[[840,1020]])
    def test_selected_modified_schedules_can_share_date_envelope_not_actual_days(self):
        for days in ([21,23],[22,24]):
            wc.save_arrangement(wc.ArrangementInput(kind="schedule",start_date=date(2026,12,days[0]),end_date=date(2026,12,days[-1]),selected_dates=[date(2026,12,d) for d in days],reference="TEST",work_start="07:00"),1)
        with self.assertRaises(HTTPException):
            wc.save_arrangement(wc.ArrangementInput(kind="schedule",start_date=date(2026,12,23),end_date=date(2026,12,23),reference="OVERLAP"),1)
    def test_daily_specific_range_and_legacy_continuous_range(self):
        common=dict(kind="suspension",start_date=date(2026,12,21),end_date=date(2026,12,23),suspension_coverage="specific",start_time="14:00",end_time="17:00",reference="TEST")
        daily=wc.save_arrangement(wc.ArrangementInput(**common,repeat_daily=True,employees=["1"]),1)
        continuous=wc.save_arrangement(wc.ArrangementInput(**common,employees=["2"]),1)
        with db.connect() as con:
            rules=wc.load_rules(con,"2026-12-21","2026-12-24")
        self.assertEqual(wc.work_plan(rules,"1",date(2026,12,22))["required_minutes"],300)
        self.assertEqual(wc.work_plan(rules,"2",date(2026,12,22))["required_minutes"],0)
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
