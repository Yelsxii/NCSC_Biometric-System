"""Seven-day cancellation is idempotent and preserves recorded activity."""
import json
import tempfile
import unittest
from contextlib import closing
from datetime import datetime, timezone, timedelta
from unittest.mock import patch

from app.db import connect, initialize
from app.filing_cancellation import sweep_filing_cancellations, filing_activity_evidence
from app.employee_portal import (filing_metadata, plan_metadata, travel_order_metadata,
    employee_travel_request_cancellation, LateAjaCancellationInput)
from app.filing_attendance import filing_days
from fastapi import HTTPException, Response

REQUESTED = "2026-12-04 02:00:00"
DEADLINE = datetime(2026, 12, 11, 2, tzinfo=timezone.utc)
DAY = "2026-12-04"


class FilingCancellationTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.env = patch.dict("os.environ", {
            "DATABASE_PATH": self.tmp.name + "/test.sqlite3",
            "NCSC_AUTO_CANCEL_AFTER_7_DAYS": "true", "LOCALAPPDATA": self.tmp.name,
            "MANUAL_DTR_SOURCE_PATH": self.tmp.name + "/manual-dtr.json"})
        self.env.start()
        self.addCleanup(self.tmp.cleanup)
        self.addCleanup(self.env.stop)
        initialize()
        with closing(connect()) as con, con:
            con.execute("INSERT INTO users(id,username,password_hash,role) VALUES(1,'hr','test','admin')")
            con.execute("INSERT INTO employees(employee_code,display_name) VALUES('E','Test Employee')")
            con.execute("INSERT INTO employee_portal_accounts(id,employee_code,username,password_hash) VALUES(1,'E','employee','test')")

    def ajo(self, con, ref="A", when=REQUESTED, request=True):
        fid=con.execute("""INSERT INTO aja_filings(employee_code,reference,fingerprint,employee_name,
            position,department,origin,destination,purpose,pdf)
            VALUES('E',?,?,'Test Employee','Staff','Division','Office','Venue','Meeting',?)""",
            (ref,ref,b"original-pdf")).lastrowid
        con.execute("INSERT INTO aja_filing_days VALUES(?,?,?,?)",(fid,DAY,"09:00","10:00"))
        con.execute("""INSERT INTO aja_filing_reviews(filing_id,decision,authorized_decision_verified,
            reviewed_by,original_fingerprint) VALUES(?,'approved',1,1,?)""",(fid,ref))
        if request:
            con.execute("""INSERT INTO aja_cancellation_requests(filing_id,requested_by,reason,requested_at)
                VALUES(?,1,'Activity did not proceed',?)""",(fid,when))
        return fid

    def plan(self,con,ref="P",when=REQUESTED,completed=None):
        pid=con.execute("""INSERT INTO aja_plans(reference,employee_code,employee_name,position,
            department,origin,destination,purpose,schedule_json,completed_filing_id)
            VALUES(?,'E','Test Employee','Staff','Division','Office','Venue','Meeting',?,?)""",
            (ref,json.dumps([{"date":DAY,"departure":"09:00","return_time":"10:00"}]),completed)).lastrowid
        con.execute("""INSERT INTO aja_plan_authorizations(plan_id,decision,remarks,recorded_by)
            VALUES(?,'authorized','Approved',1)""",(pid,))
        con.execute("""INSERT INTO aja_plan_cancellation_requests(plan_id,requested_by,reason,requested_at)
            VALUES(?,1,'Activity did not proceed',?)""",(pid,when))
        return pid

    def travel(self,con,ref="T",when=REQUESTED,request=True):
        tid=con.execute("""INSERT INTO travel_orders(reference,employee_code,employee_name,position,
            department,order_number,start_date,end_date,destination,purpose,status,reviewed_by)
            VALUES(?,'E','Test Employee','Staff','Division',?,?,?,'Venue','Meeting','approved',1)""",
            (ref,ref,DAY,DAY)).lastrowid
        if request:
            con.execute("""INSERT INTO travel_cancellation_requests(order_id,requested_by,reason,requested_at)
                VALUES(?,1,'Activity did not proceed',?)""",(tid,when))
        return tid

    def test_exact_deadline_all_forms_and_no_duplicate_decision(self):
        with closing(connect()) as con, con:
            self.ajo(con); self.plan(con); self.travel(con)
        self.assertEqual(sweep_filing_cancellations(DEADLINE-timedelta(seconds=1)),0)
        self.assertEqual(sweep_filing_cancellations(DEADLINE),3)
        self.assertEqual(sweep_filing_cancellations(DEADLINE+timedelta(days=10)),0)
        with closing(connect()) as con:
            rows=[filing_metadata(con,con.execute("SELECT * FROM aja_filings").fetchone()),
                  plan_metadata(con,con.execute("SELECT * FROM aja_plans").fetchone()),
                  travel_order_metadata(con.execute("SELECT * FROM travel_orders").fetchone(),con)]
            for meta in rows:
                self.assertEqual(meta["status"],"cancelled")
                self.assertEqual(meta["cancellation_request"]["decision"],"auto_cancelled")
                self.assertEqual(meta["cancellation_request"]["auto_cancelled_at"],DEADLINE.isoformat())
            self.assertEqual(con.execute("SELECT COUNT(*) FROM filing_auto_cancellations").fetchone()[0],3)
            self.assertEqual(con.execute("SELECT pdf FROM aja_filings").fetchone()[0],b"original-pdf")
            self.assertEqual(con.execute("SELECT decision FROM aja_filing_reviews").fetchone()[0],"approved")
            self.assertIsNone(con.execute("SELECT decided_by FROM travel_cancellation_requests").fetchone()[0])
            self.assertEqual(filing_days(con,"E",DAY,"2026-12-05","2026-12-21"),{})

    def test_hold_matching_category_but_not_unrelated_module(self):
        with closing(connect()) as con, con:
            self.ajo(con); self.plan(con); self.travel(con)
            con.execute("""INSERT INTO activity_records(employee_code,category,start_at,end_at,recorded_by)
                VALUES('E','Official Business','2026-12-04 09:00:00','2026-12-04 10:00:00',1)""")
        self.assertEqual(sweep_filing_cancellations(DEADLINE+timedelta(days=10)),1)
        with closing(connect()) as con:
            self.assertEqual(con.execute("SELECT COUNT(*) FROM activity_records").fetchone()[0],1)
            self.assertEqual(con.execute("SELECT reference FROM filing_auto_cancellations").fetchone()[0],"T")

    def test_hold_completed_plan_void_and_no_request(self):
        with closing(connect()) as con, con:
            actual=self.ajo(con,"actual")
            self.plan(con,"actual-plan",completed=actual)
            self.travel(con,"void")
            con.execute("""INSERT INTO filing_void_requests(kind,reference,employee_code,requested_by,reason)
                VALUES('travel','void','E',1,'Separate void review')""")
            self.travel(con,"no-request",request=False)
            declined=self.travel(con,"declined")
            con.execute("UPDATE travel_cancellation_requests SET decision='declined',decided_by=1 WHERE order_id=?",(declined,))
        self.assertEqual(sweep_filing_cancellations(DEADLINE+timedelta(days=10)),0)

    def test_hold_biometric_official_but_not_regular_punches(self):
        with closing(connect()) as con, con:
            self.travel(con)
            con.execute("INSERT INTO import_batches(file_sha256,original_name,total_records,inserted_records,imported_by) VALUES('x','test',1,1,1)")
            pid=con.execute("""INSERT INTO punches(employee_code,happened_at,device_id,status_code,
                verification_code,work_code,imported_batch_id) VALUES('E','2026-12-04 09:00:00','D','0','0','5',1)""").lastrowid
            con.execute("INSERT INTO bionet_attendance_evidence(punch_id,terminal_id,workstate,punch_type,workcode) VALUES(?,'D','0','0','5')",(pid,))
        self.assertEqual(sweep_filing_cancellations(DEADLINE),0)
        with closing(connect()) as con, con:
            con.execute("UPDATE bionet_attendance_evidence SET workcode='0'")
            con.execute("UPDATE punches SET work_code='0'")
        self.assertEqual(sweep_filing_cancellations(DEADLINE),1)
        with closing(connect()) as con:
            self.assertEqual(con.execute("SELECT COUNT(*) FROM punches").fetchone()[0],1)

    def test_hold_manual_dtr_official_note(self):
        with closing(connect()) as con, con:
            self.ajo(con)
            con.execute("INSERT INTO manual_dtr_imports(file_sha256,mapping_sha256,source_title,imported_by) VALUES('x','m','test',1)")
            con.execute("""INSERT INTO manual_dtr_entries(employee_code,attendance_date,source_id,sheet_key,
                source_row,source_name,normalized_json,original_json,imported_batch_id)
                VALUES('E',?,'s','k',1,'test',?,'{}',1)""",(DAY,json.dumps({"notes":["Official Business"]})))
        self.assertEqual(sweep_filing_cancellations(DEADLINE),0)

    def test_disabled_and_unreadable_evidence(self):
        with closing(connect()) as con, con:
            self.travel(con)
        with patch.dict("os.environ",{"NCSC_AUTO_CANCEL_AFTER_7_DAYS":"false"}):
            self.assertEqual(sweep_filing_cancellations(DEADLINE),0)
        with patch("app.dtr_reconciliation.local_reconciliation",side_effect=ValueError("invalid file")):
            self.assertEqual(sweep_filing_cancellations(DEADLINE),0)

    def test_travel_request_owner_and_idempotency(self):
        with closing(connect()) as con, con:
            self.travel(con,request=False)
        payload=LateAjaCancellationInput(reason="Meeting did not proceed")
        with patch("app.employee_portal.check_csrf"):
            with self.assertRaises(HTTPException) as cm:
                employee_travel_request_cancellation("T",payload,None,Response(),{"employee_code":"other","id":1})
            self.assertEqual(cm.exception.status_code,404)
            user={"employee_code":"E","id":1}
            a=employee_travel_request_cancellation("T",payload,None,Response(),user)["order"]
            b=employee_travel_request_cancellation("T",payload,None,Response(),user)["order"]
        self.assertEqual(a["status"],"cancellation_pending")
        self.assertEqual(a["cancellation_request"],b["cancellation_request"])
        self.assertIn("deadline",a["cancellation_request"])
        with closing(connect()) as con:
            self.assertEqual(con.execute("SELECT COUNT(*) FROM travel_cancellation_requests").fetchone()[0],1)


    def test_other_activity_annotation_and_regular_vendor_scans_do_not_block(self):
        with closing(connect()) as con, con:
            self.ajo(con); self.plan(con); self.travel(con)
            con.execute("""INSERT INTO attendance_day_reviews(employee_code,attendance_date,approved_times,official_activity,reviewed_by)
                VALUES('E',?,?,?,1)""",(DAY,json.dumps({"am_in":"08:00:00","pm_out":"17:00:00"}),
                json.dumps({"name":"General Assembly","credited_minutes":None})))
            con.execute("INSERT INTO import_batches(file_sha256,original_name,total_records,inserted_records,imported_by) VALUES('x','test',1,1,1)")
            pid=con.execute("""INSERT INTO punches(employee_code,happened_at,device_id,status_code,
                verification_code,work_code,imported_batch_id) VALUES('E','2026-12-04 09:00:00','D','0','0','7',1)""").lastrowid
            # The direct source is authoritative over stale USB mapping.
            con.execute("INSERT INTO work_codes(device_id,work_code,activity_type,direction) VALUES('D','7','AJA','OUT')")
            con.execute("INSERT INTO bionet_attendance_evidence(punch_id,terminal_id,workstate,punch_type,workcode) VALUES(?,'D','0','0','3')",(pid,))
        self.assertEqual(sweep_filing_cancellations(DEADLINE),3)
        with closing(connect()) as con:
            self.assertEqual(con.execute("SELECT COUNT(*) FROM attendance_day_reviews").fetchone()[0],1)
            self.assertEqual(con.execute("SELECT COUNT(*) FROM punches").fetchone()[0],1)

    def test_different_filing_reference_and_nonoverlapping_activity(self):
        with closing(connect()) as con, con:
            self.plan(con,"AJA-CANCEL-ME")
            self.ajo(con,"AJA-OTHER-ONE",request=False)
            self.travel(con,"TO-CANCEL-ME")
            self.travel(con,"TO-OTHER-ONE",request=False)
            con.executemany("""INSERT INTO activity_records(employee_code,category,reference,start_at,end_at,recorded_by)
                VALUES('E',?,?,?,?,1)""",[
                  ("AJA","AJA-OTHER-ONE",DAY+" 09:15:00",DAY+" 09:45:00"),
                  ("AJA","",DAY+" 14:00:00",DAY+" 15:00:00"),
                  ("Travel Order","TO-OTHER-ONE",DAY+" 08:00:00",DAY+" 17:00:00")])
        self.assertEqual(sweep_filing_cancellations(DEADLINE),2)
        with closing(connect()) as con:
            self.assertEqual(con.execute("SELECT status FROM travel_orders WHERE reference='TO-OTHER-ONE'").fetchone()[0],"approved")
            self.assertEqual(con.execute("SELECT COUNT(*) FROM activity_records").fetchone()[0],3)

    def test_reference_match_holds_even_when_actual_time_differs(self):
        with closing(connect()) as con, con:
            self.plan(con,"AJA-CANCEL-ME")
            con.execute("""INSERT INTO activity_records(employee_code,category,reference,start_at,end_at,recorded_by)
                VALUES('E','AJA','AJA-CANCEL-ME',?,?,1)""",(DAY+" 14:00:00",DAY+" 15:00:00"))
            row=con.execute("SELECT * FROM aja_plans").fetchone()
            self.assertIn("recorded official activity",filing_activity_evidence(con,"aja_plan",row))
        self.assertEqual(sweep_filing_cancellations(DEADLINE),0)

    def _punch(self,con,time,code):
        con.execute("INSERT OR IGNORE INTO import_batches(file_sha256,original_name,total_records,inserted_records,imported_by) VALUES('x','test',1,1,1)")
        pid=con.execute("""INSERT INTO punches(employee_code,happened_at,device_id,status_code,
            verification_code,work_code,imported_batch_id) VALUES('E',?,'D','0','0',?,1)""",(DAY+" "+time,code)).lastrowid
        con.execute("INSERT INTO bionet_attendance_evidence(punch_id,terminal_id,workstate,punch_type,workcode) VALUES(?,'D','0','0',?)",(pid,code))
        return pid

    def test_incomplete_aja_scan_protects_request_but_not_travel(self):
        with closing(connect()) as con, con:
            self.plan(con); self.travel(con)
            self._punch(con,"09:00:00","1")
        self.assertEqual(sweep_filing_cancellations(DEADLINE),1)
        with closing(connect()) as con:
            self.assertEqual(con.execute("SELECT reference FROM filing_auto_cancellations").fetchone()[0],"T")
            self.assertIsNone(con.execute("SELECT cancelled_at FROM aja_plans").fetchone()[0])
        # The employee's actual return is not invented by the cancellation worker.
        with closing(connect()) as con, con:
            self._punch(con,"10:00:00","2")
        self.assertEqual(sweep_filing_cancellations(DEADLINE),0)

    def test_linked_aja_scan_pair_belongs_to_other_completed_filing(self):
        with closing(connect()) as con, con:
            self.plan(con)
            actual=self.ajo(con,"AJA-OTHER",request=False)
            for clock,code in (("09:00:00","1"),("10:00:00","2")):
                pid=self._punch(con,clock,code)
                con.execute("INSERT INTO aja_plan_scan_links(punch_id,filing_id) VALUES(?,?)",(pid,actual))
        self.assertEqual(sweep_filing_cancellations(DEADLINE),1)
        with closing(connect()) as con:
            self.assertEqual(con.execute("SELECT COUNT(*) FROM aja_plan_scan_links").fetchone()[0],2)

    def test_manually_adjusted_aja_times_are_evidence_of_activity(self):
        with closing(connect()) as con, con:
            self.plan(con); self.travel(con)
            con.execute("""INSERT INTO attendance_day_reviews(employee_code,attendance_date,approved_times,reviewed_by)
                VALUES('E',?,?,1)""",(DAY,json.dumps({"aja_out":"09:00:00","aja_in":"10:00:00"})))
        self.assertEqual(sweep_filing_cancellations(DEADLINE),1)
        with closing(connect()) as con:
            self.assertEqual(con.execute("SELECT reference FROM filing_auto_cancellations").fetchone()[0],"T")

    def test_timed_manual_dtr_aja_outside_filing_window(self):
        with closing(connect()) as con, con:
            self.plan(con)
            con.execute("INSERT INTO manual_dtr_imports(file_sha256,mapping_sha256,source_title,imported_by) VALUES('x','m','test',1)")
            con.execute("""INSERT INTO manual_dtr_entries(employee_code,attendance_date,source_id,sheet_key,
                source_row,source_name,normalized_json,original_json,imported_batch_id)
                VALUES('E',?,'s','k',1,'test',?,'{}',1)""",(DAY,json.dumps({"notes":[],"aja":{"start":"14:00:00","end":"15:00:00","purpose":"Other meeting"}})))
        self.assertEqual(sweep_filing_cancellations(DEADLINE),1)

    def test_leave_prestart_rule_is_filing_specific(self):
        from app.leave_management import sweep_leave_cancellations, _AUTO_CANCEL_MARKER
        with closing(connect()) as con, con:
            for ref,day,kind,marker in (
                ("L-eligible","2026-12-20","Vacation Leave",True),
                ("L-used","2026-12-20","Vacation Leave",True),
                ("L-started",DAY,"Vacation Leave",True),
                ("L-adopt","2026-12-20","Adoption Leave",True),
                ("L-void","2026-12-20","Vacation Leave",True),
                ("L-legacy","2026-12-20","Vacation Leave",False)):
                con.execute("""INSERT INTO leave_applications(reference,employee_code,employee_name,position,department,
                    leave_type,start_date,end_date,session,commutation,estimated_weekdays,status)
                    VALUES(?,'E','Test','Staff','Division',?,?,?,'full','not_requested',1,'approval_recorded')""",
                    (ref,kind,day,day))
                con.execute("""INSERT INTO leave_application_events(reference,actor_kind,actor_id,action,created_at,note)
                    VALUES(?,'employee',1,'cancellation_requested',?,?)""",(ref,REQUESTED,_AUTO_CANCEL_MARKER if marker else ""))
            con.execute("""INSERT INTO filing_void_requests(kind,reference,employee_code,requested_by,reason)
                VALUES('leave','L-void','E',1,'Separate void review')""")
            con.execute("""INSERT INTO leave_credit_entries(employee_code,bucket,balance_units,as_of,reference,recorded_by)
                VALUES('E','vacation',1000,?,'L-used',1)""",(DAY,))
            con.execute("""INSERT INTO activity_records(employee_code,category,start_at,end_at,recorded_by)
                VALUES('E','AJA','2026-12-20 09:00:00','2026-12-20 10:00:00',1)""")
        with patch.dict("os.environ",{"LEAVE_AUTO_CANCEL_AFTER_7_DAYS":"true"}):
            self.assertEqual(sweep_leave_cancellations(DEADLINE),1)
        with closing(connect()) as con:
            self.assertEqual(con.execute("SELECT reference FROM leave_auto_cancellations").fetchone()[0],"L-eligible")
            self.assertEqual(con.execute("SELECT COUNT(*) FROM leave_credit_entries").fetchone()[0],1)
            self.assertEqual(con.execute("SELECT COUNT(*) FROM activity_records").fetchone()[0],1)


    def test_dtr_resolves_complete_or_hr_edited_aja_without_missing_scan_review(self):
        from app.activity_mapping import dtr_aja_periods
        event={"id":1,"happened_at":DAY+" 09:00:00","activity_type":"AJA","work_direction":"OUT"}
        day={"scans":[event],"review":{"approved_times":{}}}
        self.assertTrue(dtr_aja_periods(day)[0]["review"])
        day["review"]["approved_times"]["aja_in"]="10:00:00"
        period=dtr_aja_periods(day)[0]
        self.assertFalse(period["review"])
        self.assertEqual(period["in"]["origin"],"hr_approved")
        day["scans"].append({"id":2,"happened_at":DAY+" 10:05:00","activity_type":"AJA","work_direction":"IN"})
        day["review"]["approved_times"]={}
        self.assertFalse(dtr_aja_periods(day)[0]["review"])

    def test_multiple_sheet_notes_do_not_hide_matching_reference(self):
        with closing(connect()) as con, con:
            self.plan(con,"AJA-CANCEL-ME")
            self.ajo(con,"AJA-OTHER-ONE",request=False)
            con.execute("INSERT INTO manual_dtr_imports(file_sha256,mapping_sha256,source_title,imported_by) VALUES('x','m','test',1)")
            con.execute("""INSERT INTO manual_dtr_entries(employee_code,attendance_date,source_id,sheet_key,
                source_row,source_name,normalized_json,original_json,imported_batch_id)
                VALUES('E',?,'s','k',1,'test',?,'{}',1)""",(DAY,json.dumps({"notes":["AJA-OTHER-ONE", "AJA-CANCEL-ME"]})))
        self.assertEqual(sweep_filing_cancellations(DEADLINE),0)
