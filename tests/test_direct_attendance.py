"""Synthetic fast-device reader tests, with no LAN or vendor DB access."""
import datetime as dt
import os
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch, Mock, MagicMock

from app.db import connect, initialize
from app.device_access import authorized_ids
from app.k14_poller import read_device_names
from app.k14_roster_bridge import ReaderFailure
from app import k14_sync, bionet_attendance
from app.profiles import RegistrationInput, save_profile, list_profiles
from app.live_attendance import live_status


class DirectAttendanceTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        reader = root / "reader.exe"
        reader.touch()
        env = patch.dict(os.environ, {
            "DATABASE_PATH": str(root / "db.sqlite3"),
            "NCSC_ATTENDANCE_SOURCE": "bionet",
            "K14_ROSTER_SOURCE": "device",
            "K14_ROSTER_DISCOVERY_ENABLED": "true",
            "K14_DIRECT_ATTENDANCE_ENABLED": "true",
            "K14_ROSTER_EXCLUDED_IDS": "99",
            "K14_HOST": "192.168.254.201",
            "K14_PORT": "4370",
            "K14_POLLER_PYTHON": str(reader),
            "MANUAL_DTR_SYNC_ENABLED": "false",
        })
        env.start()
        self.addCleanup(env.stop)
        self.state = patch.object(k14_sync,"_LIVE_DEVICE",{
            "count":None,"since":None,"last_full":None,"authorized":None,
            "last_success_at":None,"last_error":False,"retry_after":0})
        self.state.start()
        self.addCleanup(self.state.stop)
        initialize()
        with closing(connect()) as con, con:
            self.actor=con.execute("INSERT INTO users(username,password_hash,role) VALUES('qa','fake','admin')").lastrowid

    def register(self, code):
        p=RegistrationInput(employee_code=code,first_name="Sample",middle_name="A.",last_name="Person",
                employment_type="OJT",department="QA",device_enrollment_confirmed=True)
        save_profile(code,p,self.actor,True)

    def test_new_id_even_when_prior_identity_archived_and_placeholder_exists(self):
        self.register("21")
        with closing(connect()) as con,con:
            con.execute("INSERT INTO employees(employee_code) VALUES('22')")
        snap={"ids":["22","99"],"rows":[["22","SPERSON"],["99","EXCLUDED"]],"complete":True,
              "live":{"count":0,"rows":[],"read":True,"error":False}}
        def frames(*args):
            yield {"phase":"roster","snapshot":snap}
            yield {"phase":"attendance","live":snap["live"]}
            yield {"phase":"done"}
        with patch.object(k14_sync._ROSTER_BRIDGE,"exchange",side_effect=frames):
            self.assertEqual(k14_sync.sync_direct_roster(),2)
        rows=list_profiles("","All","All",1,50)["items"]
        self.assertEqual([(p["employee_code"],p["profile_complete"]) for p in rows],[("22",False)])
        with closing(connect()) as con:
            self.assertNotIn("22",authorized_ids(con))
            self.assertNotIn("21",authorized_ids(con))
            self.assertIsNotNone(con.execute("SELECT 1 FROM employee_directory_archive WHERE employee_code='21'").fetchone())

    def test_roster_remains_discoverable_after_attendance_timeout(self):
        roster={"rows":[["22","SPERSON"]],"ids":["22"],"complete":True}
        def frames(*args):
            yield {"phase":"roster","snapshot":roster}
            # This executes before the simulated slow log download ends.
            # The website must already expose the new pending registration.
            with closing(connect()) as con:
                self.assertEqual(con.execute("SELECT display_name FROM employees WHERE employee_code='22'").fetchone()[0],"SPERSON")
            self.assertIsNotNone(k14_sync._ROSTER_STATUS["last_read_ms"])
            self.assertFalse(k14_sync._ROSTER_STATUS["last_error"])
            raise ReaderFailure("Device read timed out.")
        with patch.object(k14_sync._ROSTER_BRIDGE,"exchange",side_effect=frames):
            self.assertEqual(k14_sync.sync_direct_roster(),1)
        self.assertTrue(k14_sync._LIVE_DEVICE["last_error"])
        self.assertEqual(list_profiles("","All","All",1,50)["items"][0]["employee_code"],"22")

    def test_roster_timeout_before_first_frame_is_visible_and_non_destructive(self):
        self.register("21")
        def frames(*args):
            raise ReaderFailure("Device read timed out.")
            yield
        with patch.object(k14_sync._ROSTER_BRIDGE,"exchange",side_effect=frames):
            with self.assertRaises(ReaderFailure):
                k14_sync.sync_direct_roster()
        self.assertTrue(k14_sync._ROSTER_STATUS["last_error"])
        self.assertEqual(k14_sync._ROSTER_STATUS["error_reason"],"Device read timed out.")
        self.assertEqual(list_profiles("","All","All",1,50)["items"][0]["employee_code"],"21")

    def test_count_gating_filters_old_and_unapproved_records(self):
        stamp=dt.datetime(2026,12,21,14,55,1)
        users=[SimpleNamespace(user_id="22",name="SPERSON"),SimpleNamespace(user_id="23",name="OTHER")]
        logs=[SimpleNamespace(user_id="22",timestamp=stamp,status=1,punch=5),
              SimpleNamespace(user_id="23",timestamp=stamp,status=1,punch=5),
              SimpleNamespace(user_id="22",timestamp=stamp-dt.timedelta(days=1),status=1,punch=0),
              SimpleNamespace(user_id="22",timestamp=None,status=1,punch=0)]
        conn=SimpleNamespace(get_users=lambda:users,users=2,records=4,get_attendance=Mock(return_value=logs),disconnect=lambda:None)
        options={"allowed":["22"],"since":"2026-12-21 14:55:00","previous_count":2,"force":False}
        with patch.dict(sys.modules,{"zk":SimpleNamespace(ZK=lambda *a,**kw:SimpleNamespace(connect=lambda:conn))}):
            first=read_device_names("192.168.254.201",4370,False,None,snapshot=True,live_options=options)
            self.assertEqual(first["live"]["rows"],[("22","2026-12-21 14:55:01","1","5")])
            options["previous_count"]=4
            second=read_device_names("192.168.254.201",4370,False,None,snapshot=True,live_options=options)
            self.assertFalse(second["live"]["read"])
            self.assertEqual(conn.get_attendance.call_count,1)
            conn.records=5
            self.assertTrue(read_device_names("192.168.254.201",4370,False,None,snapshot=True,live_options=options)["live"]["error"])

    def test_scan_is_committed_before_disconnect_without_vendor_mutex(self):
        self.register("22")
        now=dt.datetime.now(dt.timezone(dt.timedelta(hours=8))).replace(tzinfo=None,microsecond=0).isoformat(sep=" ")
        roster={"rows":[["22","SPERSON"]],"ids":["22"],"complete":True}
        observation={"read":True,"error":False,"count":1,"rows":[["22",now,"1","5"]],"read_ms":35}
        def frames(*args):
            yield {"phase":"roster","snapshot":roster}
            yield {"phase":"attendance","live":observation}
            with closing(connect()) as con:
                self.assertEqual(con.execute("SELECT happened_at FROM punches").fetchone()[0],now)
            self.assertEqual(k14_sync._LIVE_DEVICE["last_observed_scan"],now)
            # Commit must survive a disconnect that never finishes.
            raise ReaderFailure("Device read timed out.")
        # The vendor may still be reading its SQLite source; direct writes
        # must not acquire the vendor mutex.
        with patch.object(k14_sync,"_LOCK",MagicMock(**{"__enter__.side_effect":AssertionError("Vendor mutex acquired")}),create=True):
            with patch.object(k14_sync._ROSTER_BRIDGE,"exchange",side_effect=frames):
                k14_sync.sync_direct_roster()
        self.assertFalse(k14_sync._LIVE_DEVICE["last_error"])
        self.assertEqual(k14_sync._LIVE_DEVICE["count"],1)
        self.assertEqual(k14_sync._LIVE_DEVICE["last_download_ms"],35)

    def test_restart_current_day_and_authorization_change_force_recheck(self):
        self.register("22")
        # Simulate an older approved employee who scanned before restart.
        with closing(connect()) as con,con:
            con.execute("UPDATE k14_authorizations SET updated_at=datetime('now','-2 days') WHERE employee_code='22'")
        options=k14_sync._live_options()
        self.assertTrue(options["force"])
        self.assertTrue(options["since"].endswith("00:00:00"))
        self.assertLess(options["cutoffs"]["22"],options["since"])
        k14_sync._import_live_observation("192.168.254.201",{"read":True,"error":False,"count":0,"rows":[]},options)
        self.assertFalse(k14_sync._live_options()["force"])
        with closing(connect()) as con,con:
            con.execute("UPDATE k14_authorizations SET updated_at=datetime('now','-1 day') WHERE employee_code='22'")
        self.assertTrue(k14_sync._live_options()["force"])

    def test_incomplete_snapshot_retries_without_advancing_cursor(self):
        k14_sync._LIVE_DEVICE["count"]=3
        k14_sync._import_live_observation("192.168.254.201",{"error":True,"retry_fast":True},{})
        self.assertEqual(k14_sync._LIVE_DEVICE["count"],3)
        self.assertTrue(k14_sync._LIVE_DEVICE["last_error"])
        self.assertFalse(k14_sync._live_options()["defer"])

    def test_failed_write_does_not_advance_count(self):
        self.register("22")
        now=dt.datetime.now(dt.timezone(dt.timedelta(hours=8))).replace(tzinfo=None,microsecond=0).isoformat(sep=" ")
        options={"allowed":["22"],"since":now}
        result={"read":True,"error":False,"count":4,"rows":[["22",now,"1","5"]]}
        k14_sync._LIVE_DEVICE["count"]=3
        with patch.object(k14_sync,"write_website",side_effect=OSError("simulated write failure")):
            with self.assertRaises(OSError):
                k14_sync._import_live_observation("192.168.254.201",result,options)
        self.assertEqual(k14_sync._LIVE_DEVICE["count"],3)
        k14_sync._import_live_observation("192.168.254.201",result,options)
        self.assertEqual(k14_sync._LIVE_DEVICE["count"],4)
        with closing(connect()) as con:
            self.assertEqual(con.execute("SELECT COUNT(*) FROM punches").fetchone()[0],1)

    def test_vendor_first_conflicting_state_is_flagged_immediately(self):
        self.register("22")
        now=dt.datetime.now(dt.timezone(dt.timedelta(hours=8))).replace(tzinfo=None,microsecond=0).isoformat(sep=" ")
        with patch("app.bionet_attendance.source_records",return_value=[("22",now,"1","5","1","0")]):
            bionet_attendance.import_records(None,now)
        k14_sync._import_live_observation("192.168.254.201",{"read":True,"error":False,"count":1,
            "rows":[["22",now,"1","0"]]}, {"allowed":["22"],"since":now})
        with closing(connect()) as con:
            self.assertEqual(con.execute("SELECT COUNT(*) FROM punches").fetchone()[0],1)
            self.assertEqual(con.execute("SELECT conflict FROM bionet_attendance_evidence").fetchone()[0],1)

    def test_provisional_scan_has_visible_timestamp_without_claiming_presence(self):
        now=dt.datetime(2026,12,21,14,55,2)
        day={"date":"2026-12-21","scans":[{"source":"k14_live","happened_at":"2026-12-21 14:55:01","work_code_pending":True}]}
        result=live_status(day,now)
        self.assertEqual(result["status"],"review")
        self.assertEqual(result["at"],"2026-12-21 14:55:01")
        self.assertEqual(result["last_update"],"Scan received")

    def test_direct_and_vendor_same_punch_merge_without_duplicates(self):
        self.register("22")
        now=dt.datetime.now(dt.timezone(dt.timedelta(hours=8))).replace(tzinfo=None,microsecond=0).isoformat(sep=" ")
        options={"allowed":["22","23"],"since":now}
        result={"read":True,"error":False,"count":2,"rows":[["22",now,"1","5"],["23",now,"1","5"]]}
        # An ID in an earlier device request is not enough: website verifies
        # current authorization again before inserting.
        k14_sync._import_live_observation("192.168.254.201",result,options)
        with closing(connect()) as con:
            rows=con.execute("SELECT * FROM punches").fetchall()
            self.assertEqual(len(rows),1)
            self.assertEqual(rows[0]["source"],"k14_live")
            self.assertEqual(rows[0]["work_code"],"")
            punch_id=rows[0]["id"]
        with patch("app.bionet_attendance.source_records",return_value=[("22",now,"1","5","1","0")]):
            report=bionet_attendance.import_records(None,now)
            self.assertEqual(report["records_inserted"],0)
        k14_sync._import_live_observation("192.168.254.201",result,options)
        with closing(connect()) as con:
            self.assertEqual(con.execute("SELECT COUNT(*) FROM punches").fetchone()[0],1)
            self.assertEqual(con.execute("SELECT workcode FROM bionet_attendance_evidence WHERE punch_id=?",(punch_id,)).fetchone()[0],"0")
            scan={"id":punch_id,"employee_code":"22","work_code":"","work_code_pending":True}
            bionet_attendance.apply_evidence(con,[scan])
            self.assertFalse(scan["work_code_pending"])
            self.assertEqual(scan["verified_slot"],"pm_in")

if __name__ == "__main__":
    unittest.main()
