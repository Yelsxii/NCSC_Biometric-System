"""Synthetic device removals; never communicate with physical hardware."""
import json
import os
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from fastapi import HTTPException

from app.db import connect, initialize
from app.device_access import authorized_ids
from app.k14_poller import read_device_names
from app import k14_sync
from app.profiles import RegistrationInput, save_profile, list_profiles, set_directory_archived

class DeviceRemovalTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        root = Path(temp.name)
        reader = root / "reader.exe"
        reader.touch()
        env = patch.dict(os.environ, {
            "DATABASE_PATH": str(root / "db.sqlite3"),
            "K14_ROSTER_DISCOVERY_ENABLED": "true",
            "K14_ROSTER_SOURCE": "device",
            "K14_ROSTER_EXCLUDED_IDS": "99",
            "K14_HOST": "192.168.254.201",
            "K14_PORT": "4370",
            "K14_POLLER_PYTHON": str(reader),
            "MANUAL_DTR_SYNC_ENABLED": "false",
        })
        env.start()
        self.addCleanup(env.stop)
        k14_sync._ROSTER_BULK_REMOVAL = None
        self.addCleanup(setattr, k14_sync, "_ROSTER_BULK_REMOVAL", None)
        initialize()
        with closing(connect()) as con, con:
            self.actor = con.execute("INSERT INTO users(username,password_hash,role) VALUES('qa','fake','admin')").lastrowid

    def register(self, code):
        fields = RegistrationInput(employee_code=code,first_name="Test",middle_name="A.",last_name="Person",
                      department="QA",employment_type="OJT",device_enrollment_confirmed=True)
        return save_profile(code,fields,self.actor,True)

    def sync(self, ids, names=None, complete=True):
        result = {"ids":ids,"rows":names if names is not None else [[code,"TPERSON"] for code in ids],"complete":complete}
        with patch("app.k14_sync.subprocess.run",return_value=SimpleNamespace(stdout=json.dumps(result))):
            return k14_sync.sync_direct_roster()

    def archived(self, code):
        with closing(connect()) as con:
            return con.execute("SELECT 1 FROM employee_directory_archive WHERE employee_code=?", (code,)).fetchone() is not None

    def test_existing_deleted_profile_archived_on_first_valid_read(self):
        self.register("025")
        self.register("026")
        with closing(connect()) as con, con:
            # A non-device imported directory entry is not a deletion candidate.
            con.execute("INSERT INTO employees(employee_code,display_name,name_source) VALUES('manual','Manual Person','manual')")
            con.execute("INSERT INTO employees(employee_code,display_name,name_source) VALUES('99','Excluded Person','device_discovered')")
            rev = con.execute("SELECT version FROM attendance_refresh_revision").fetchone()[0]
            # Existing official personnel data must survive archiving.
            profile = dict(con.execute("SELECT * FROM employee_profiles WHERE employee_code='025'").fetchone())
            batch = con.execute("INSERT INTO import_batches(file_sha256,original_name,total_records,inserted_records,imported_by) VALUES('test','test.dat',1,1,?)", (self.actor,)).lastrowid
            con.execute("INSERT INTO punches(employee_code,happened_at,device_id,status_code,verification_code,work_code,imported_batch_id) VALUES('025','2026-11-03 08:00:00','1','0','1','0',?)", (batch,))
            punch = dict(con.execute("SELECT * FROM punches WHERE employee_code='025'").fetchone())
        self.assertEqual(self.sync(["026","99"]),1)
        self.assertTrue(self.archived("025"))
        self.assertFalse(self.archived("026"))
        self.assertFalse(self.archived("manual"))
        self.assertFalse(self.archived("99"))
        self.assertEqual(self.sync(["026","99"]),0)
        with closing(connect()) as con:
            self.assertNotIn("025",authorized_ids(con))
            self.assertIn("026",authorized_ids(con))
            self.assertEqual(dict(con.execute("SELECT * FROM employee_profiles WHERE employee_code='025'").fetchone()),profile)
            self.assertEqual(dict(con.execute("SELECT * FROM punches WHERE employee_code='025'").fetchone()),punch)
            self.assertGreater(con.execute("SELECT version FROM attendance_refresh_revision").fetchone()[0],rev)
            self.assertEqual(con.execute("SELECT COUNT(*) FROM audit_events WHERE action='device_removal_archived'").fetchone()[0],1)
        self.assertNotIn("025",[r["employee_code"] for r in list_profiles("","All","All",1,50)["items"]])
        self.assertIn("025",[r["employee_code"] for r in list_profiles("","All","All",1,50,True)["items"]])

    def test_pending_discovery_is_archived_and_not_recreated(self):
        self.sync(["025","026"])
        self.sync(["026"])
        self.assertTrue(self.archived("025"))
        self.sync(["025","026"])
        self.assertTrue(self.archived("025"))

    def test_partial_failed_and_name_filtered_reads_never_remove(self):
        self.register("025")
        self.register("026")
        with self.assertRaises(ValueError):
            self.sync(["026"],complete=False)
        self.assertFalse(self.archived("025"))
        with patch("app.k14_sync.subprocess.run",side_effect=OSError("offline")):
            with self.assertRaises(OSError):
                k14_sync.sync_direct_roster()
        self.assertFalse(self.archived("025"))
        # ID remains enrolled even if its name is blank or unusable.
        self.sync(["025","026"],names=[["026","TPERSON"]])
        self.assertFalse(self.archived("025"))
        # Old child response cannot prove deletion.
        with patch("app.k14_sync.subprocess.run",return_value=SimpleNamespace(stdout=json.dumps([["026","TPERSON"]]))):
            k14_sync.sync_direct_roster()
        self.assertFalse(self.archived("025"))

    def test_empty_roster_needs_two_verified_reads(self):
        self.register("025")
        self.assertEqual(self.sync([]),0)
        self.assertFalse(self.archived("025"))
        with self.assertRaises(ValueError):
            self.sync([],complete=False)
        self.assertEqual(self.sync([]),0)
        self.assertEqual(self.sync([]),1)
        self.assertTrue(self.archived("025"))

    def test_reenrollment_requires_manual_restore_and_authorization(self):
        self.register("025")
        self.register("026")
        self.sync(["026"])
        with self.assertRaises(HTTPException):
            set_directory_archived("025",False,self.actor)
        self.sync(["025","026"])
        self.assertTrue(self.archived("025"))
        with closing(connect()) as con:
            self.assertNotIn("025",authorized_ids(con))
        set_directory_archived("025",False,self.actor)
        self.assertFalse(self.archived("025"))
        with closing(connect()) as con:
            self.assertNotIn("025",authorized_ids(con))
        self.assertEqual(self.sync(["026"]),1)
        self.assertTrue(self.archived("025"))

    def test_count_verification_tracks_ids_independently_of_names(self):
        users = [SimpleNamespace(user_id="025",name=""),SimpleNamespace(user_id="026",name="TPERSON")]
        conn = SimpleNamespace(get_users=lambda:users,read_sizes=lambda:None,users=2,disconnect=lambda:None)
        with patch.dict(sys.modules,{"zk":SimpleNamespace(ZK=lambda *a,**kw:SimpleNamespace(connect=lambda:conn))}):
            roster = read_device_names("192.168.254.201",4370,False,None,snapshot=True)
            self.assertEqual(roster,{"ids":["025","026"],"rows":[("026","TPERSON")],"complete":True})
            conn.users = 3
            self.assertFalse(read_device_names("192.168.254.201",4370,False,None,snapshot=True)["complete"])
            conn.users = 2
            users[0].user_id = "026"
            self.assertFalse(read_device_names("192.168.254.201",4370,False,None,snapshot=True)["complete"])

if __name__ == "__main__":
    unittest.main()
