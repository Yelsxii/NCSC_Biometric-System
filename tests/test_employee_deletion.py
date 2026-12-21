"""Use disposable databases; no device, payroll files or office records."""
import os
import tempfile
import unittest
from contextlib import closing
from unittest.mock import patch

from app.db import connect, initialize
from app.employee_deletion import deletion_token, delete_confirmed, purge_employee, import_boundaries, fresh_scan
from app.device_access import authorized_ids
from app import k14_sync, bionet_attendance
from app.ingestion import insert_punches
from app.parser import Punch
from app.manual_dtr import row_state
from app.profiles import RegistrationInput, save_profile, list_profiles

HOST = "192.168.254.201"
OLD = "2026-12-01 08:00:00"
NEW = "2026-12-21 11:00:01"
CUT = "2026-12-21 11:00:00"


class EmployeeDeletionTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        env = patch.dict(os.environ, {"DATABASE_PATH":tmp.name+"/db.sqlite3",
            "K14_ROSTER_DISCOVERY_ENABLED":"true","K14_ROSTER_SOURCE":"device",
            "K14_PERMANENT_DELETE_ENABLED":"true","K14_HOST":HOST,
            "MANUAL_DTR_SYNC_ENABLED":"false"})
        env.start()
        self.addCleanup(env.stop)
        for target, val in (("_PURGE_CANDIDATES",None),("_ROSTER_BULK_REMOVAL",None)):
            p = patch.object(k14_sync,target,val);p.start();self.addCleanup(p.stop)
        p = patch("app.employee_deletion.local_stamp",return_value=CUT);p.start();self.addCleanup(p.stop)
        p = patch("app.k14_sync.local_stamp",return_value=CUT);p.start();self.addCleanup(p.stop)
        initialize()
        with closing(connect()) as con, con:
            self.actor = con.execute("INSERT INTO users(username,password_hash,role) VALUES('hr','test','admin')").lastrowid
            self.batch = con.execute("INSERT INTO import_batches(file_sha256,original_name,total_records,inserted_records,imported_by) VALUES('test','test',2,2,?)",(self.actor,)).lastrowid
        self.register("20","Oldperson")
        self.register("21","Otherperson")
        with closing(connect()) as con, con:
            for code in ("20","21"):
                pid = con.execute("INSERT INTO punches(employee_code,happened_at,device_id,status_code,verification_code,work_code,imported_batch_id) VALUES(?,?,'1','1','1','0',?)",(code,OLD,self.batch)).lastrowid
                con.execute("INSERT INTO bionet_attendance_evidence(punch_id,terminal_id,workstate,punch_type,workcode) VALUES(?,'1','1','1','0')",(pid,))
                con.execute("INSERT INTO attendance_day_reviews(employee_code,attendance_date,am_in,reviewed_by) VALUES(?,'2026-12-01',?,?)",(code,pid,self.actor))
                account=con.execute("INSERT INTO employee_portal_accounts(employee_code,username,password_hash) VALUES(?,?,'test')",(code,"user"+code)).lastrowid
                ref="leave-"+code
                con.execute("""INSERT INTO leave_applications(reference,employee_code,employee_name,position,department,leave_type,start_date,end_date,session,commutation,estimated_weekdays)
                VALUES(?,?,?,'position','department','Vacation Leave','2026-12-02','2026-12-02','full','not_requested',1)""",(ref,code,"Name"+code))
                event=con.execute("INSERT INTO leave_application_events(reference,actor_kind,actor_id,action) VALUES(?,'employee',?,'requested')",(ref,account)).lastrowid
                con.execute("INSERT INTO leave_auto_cancellations(reference,request_event_id,cancelled_at,note) VALUES(?,?,?,'test')",(ref,event,OLD))
                order=con.execute("""INSERT INTO travel_orders(reference,employee_code,employee_name,position,department,order_number,start_date,end_date,destination,purpose)
                VALUES(?,?,?,'position','department','1','2026-12-01','2026-12-01','city','test')""",("travel-"+code,code,"Name"+code)).lastrowid
                con.execute("INSERT INTO travel_cancellation_requests(order_id,requested_by,reason) VALUES(?,?,'test')",(order,account))
                filing=con.execute("""INSERT INTO aja_filings(employee_code,reference,fingerprint,employee_name,position,department,origin,destination,purpose,pdf)
                VALUES(?,?,?,?,'position','department','office','city','test',X'00')""",(code,"aja-"+code,"fingerprint"+code,"Name"+code)).lastrowid
                plan=con.execute("""INSERT INTO aja_plans(reference,employee_code,employee_name,position,department,origin,destination,purpose,schedule_json,completed_filing_id)
                VALUES(?,?,?,'position','department','office','city','test','[]',?)""",("plan-"+code,code,"Name"+code,filing)).lastrowid
                con.execute("INSERT INTO aja_plan_scan_links(punch_id,filing_id) VALUES(?,?)",(pid,filing))
                con.execute("INSERT INTO aja_plan_cancellation_requests(plan_id,requested_by,reason) VALUES(?,?,'test')",(plan,account))
                con.execute("INSERT INTO internship_programs(employee_code,required_minutes,start_date,daily_limit_minutes,updated_by) VALUES(?,100,'2026-12-01',480,?)",(code,self.actor))
            con.execute("INSERT INTO work_arrangements(kind,start_at,employee_codes,configuration,reference,remarks,created_by) VALUES('schedule',?,'[\"20\",\"21\"]','{\"employees\":[\"20\",\"21\"]}','test','',?)",(OLD,self.actor))
            con.execute("INSERT INTO work_arrangements(kind,start_at,employee_codes,configuration,reference,remarks,created_by) VALUES('schedule',?,'[\"20\"]','{\"employees\":[\"20\"]}','test','',?)",(OLD,self.actor))

    def register(self,code,name):
        return save_profile(code,RegistrationInput(employee_code=code,first_name=name,middle_name="A",last_name="Person",employment_type="OJT",department="Office",device_enrollment_confirmed=True),self.actor,True)

    def test_manual_confirmed_purge_and_id_reuse(self):
        with closing(connect()) as con, con:
            con.execute("INSERT INTO employee_directory_archive(employee_code,archived_by) VALUES('20',?)",(self.actor,))
            con.execute("INSERT INTO k14_roster_removals(employee_code,device_ip,returned_at) VALUES('20',?,CURRENT_TIMESTAMP)",(HOST,))
            token=deletion_token(con,"20")
        with self.assertRaises(ValueError):
            delete_confirmed("20","bad-token",self.actor)
        self.assertTrue(delete_confirmed("20",token,self.actor))
        with closing(connect()) as con, con:
            for table in ("employees","employee_profiles","punches","attendance_day_reviews","employee_portal_accounts","leave_applications","travel_orders","aja_filings","aja_plans","internship_programs","k14_authorizations"):
                self.assertEqual([r[0] for r in con.execute(f"SELECT employee_code FROM {table} WHERE employee_code IN ('20','21')")],["21"],table)
            self.assertEqual(con.execute("PRAGMA foreign_key_check").fetchall(),[])
            self.assertEqual(con.execute("SELECT employee_codes FROM work_arrangements").fetchone()[0],'["21"]')
            self.assertFalse(fresh_scan(import_boundaries(con),"20",NEW))
            self.assertEqual(k14_sync.import_discovered_roster(con,[dict(device_ip=HOST,employee_id="20",display_name="Fresh Person")],HOST),0)
            self.assertEqual(k14_sync.import_discovered_roster(con,[dict(device_ip=HOST,employee_id="20",display_name="Fresh Person")],HOST,complete_device=True),1)
        self.assertEqual(self.register("20","Freshperson")["version"],1000001)
        with closing(connect()) as con, con:
            self.assertFalse(fresh_scan(import_boundaries(con),"20",OLD))
            self.assertTrue(fresh_scan(import_boundaries(con),"20",NEW))
            self.assertEqual(insert_punches(con,[Punch("20",OLD,"1","1","1","0"),Punch("20",NEW,"1","1","1","0")],self.batch),1)
            self.assertEqual(row_state(con,{}, {}, {"date":"2026-12-21"}, "20"),"conflict")
            self.assertEqual([r[0] for r in con.execute("SELECT happened_at FROM punches WHERE employee_code='20'")],[NEW])
        with patch("app.bionet_attendance.source_records",return_value=[("20",OLD,"1","1","1","0")]):
            self.assertEqual(bionet_attendance.import_records(None,NEW)["records_inserted"],0)
        with self.assertRaises(ValueError):
            delete_confirmed("20",token,self.actor)

    def test_device_removal_needs_two_complete_observations(self):
        with closing(connect()) as con, con:
            self.assertEqual(k14_sync.reconcile_removed_device_users(con,HOST,{"20","21"},set()),0)
            self.assertEqual(k14_sync.reconcile_removed_device_users(con,HOST,{"21"},set()),0)
            self.assertIsNotNone(deletion_token(con,"20"))
            self.assertEqual(k14_sync.reconcile_removed_device_users(con,HOST,{"21"},set()),1)
            self.assertIsNone(deletion_token(con,"20"))
            self.assertIsNotNone(deletion_token(con,"21"))

    def test_manual_active_purge_waits_for_absence(self):
        with closing(connect()) as con, con:
            self.assertTrue(purge_employee(con,"20",self.actor))
            row=dict(device_ip=HOST,employee_id="20",display_name="Old Alias")
            self.assertEqual(k14_sync.import_discovered_roster(con,[row],HOST,complete_device=True),0)
            k14_sync.reconcile_removed_device_users(con,HOST,{"21"},set())
            self.assertEqual(k14_sync.import_discovered_roster(con,[row],HOST,complete_device=True),1)

    def test_bulk_empty_does_not_purge(self):
        with closing(connect()) as con, con:
            k14_sync.reconcile_removed_device_users(con,HOST,{"20","21"},set())
            for _ in range(3):
                k14_sync.reconcile_removed_device_users(con,HOST,set(),set())
            self.assertIsNotNone(deletion_token(con,"20"))
            self.assertIsNotNone(deletion_token(con,"21"))
