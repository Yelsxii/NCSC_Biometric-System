"""Synthetic registration and backup tests; never contact real hardware/Sheets."""
import json
import os
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from app.db import connect, initialize
from app.device_access import authorized_ids
from app.dtr_sources import resolve_day
from app.k14_poller import read_device_names
from app.k14_sync import roster_interval, sync_direct_roster
from app.manual_dtr import (_LIVE_REQUEST, _STOP, _WAKE, _poll_source,
                            request_live_source_refresh, sync_registered_profile)
from app.profiles import ProfileUpdateInput, RegistrationInput, save_profile


class RegistrationBackfillTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.path = Path(self.temp.name)
        self.source = self.path / "manual.json"
        self.reader = self.path / "reader.exe"
        self.reader.touch()
        env = patch.dict(os.environ, {
            "DATABASE_PATH": str(self.path / "test.sqlite3"),
            "MANUAL_DTR_SOURCE_PATH": str(self.source),
            "MANUAL_DTR_SYNC_ENABLED": "true",
            "MANUAL_DTR_GOOGLE_SHEET_ID": "",
            "K14_ROSTER_DISCOVERY_ENABLED": "true",
            "K14_ROSTER_SOURCE": "device",
            "K14_ROSTER_EXCLUDED_IDS": "99",
            "K14_HOST": "192.168.254.201",
            "K14_PORT": "4370",
            "K14_POLLER_PYTHON": str(self.reader),
            "K14_ROSTER_INTERVAL_SECONDS": "1",
        })
        env.start()
        self.addCleanup(env.stop)
        for event in (_STOP, _WAKE, _LIVE_REQUEST):
            event.clear()
            self.addCleanup(event.clear)
        initialize()
        with closing(connect()) as con, con:
            self.actor = con.execute("INSERT INTO users(username,password_hash,role) VALUES('qa','fake','admin')").lastrowid

    def write_source(self, name="Sample A. Employee", clock="08:00"):
        self.source.write_text(json.dumps({
            "format": "ncsc-manual-dtr-v1",
            "source": {"id": "synthetic", "title": "Synthetic manual DTR"},
            "people": [{"key": "example", "name": name, "sheet": "SYNTHETIC",
                        "rows": [{"row": 7, "values": ["2025-09-03", "Wednesday", clock, "12:00", "13:00", "17:00"]}]}]
        }), encoding="utf-8")

    def register(self, code="025", **changes):
        fields = dict(employee_code=code,first_name="Sample",middle_name="A.",last_name="Employee",
                      employment_type="COS",department="Test",device_enrollment_confirmed=True)
        fields.update(changes)
        return save_profile(code, RegistrationInput(**fields), self.actor, True)

    def local_rows(self):
        with closing(connect()) as con:
            return [dict(row) for row in con.execute("SELECT * FROM manual_dtr_entries ORDER BY id")]

    def test_discovery_then_completion_immediately_imports_backup(self):
        self.write_source()
        with patch("app.k14_sync.subprocess.run", return_value=SimpleNamespace(stdout=json.dumps([["025", "SEMPLOYEE"], ["99", "Excluded"]]))) as runner:
            self.assertEqual(sync_direct_roster(), 1)
            self.assertEqual(sync_direct_roster(), 0)
            self.assertEqual(runner.call_args.kwargs["timeout"], 12)
        with closing(connect()) as con:
            self.assertNotIn("025", authorized_ids(con))
            self.assertIsNone(con.execute("SELECT 1 FROM employees WHERE employee_code='99'").fetchone())
        self.assertEqual(self.local_rows(), [])
        with patch.dict(os.environ, {"MANUAL_DTR_GOOGLE_SHEET_ID": "synthetic-sheet-id"}):
            saved = self.register()
        self.assertTrue(saved["profile_complete"])
        self.assertEqual(saved["manual_dtr_sync"]["new_days"], 1)
        self.assertTrue(saved["manual_dtr_sync"]["live_refresh_requested"])
        self.assertTrue(_WAKE.is_set() and _LIVE_REQUEST.is_set())
        self.assertEqual(self.local_rows()[0]["employee_code"], "025")
        self.assertEqual(sync_registered_profile("025", self.actor)["new_days"], 0)
        with closing(connect()) as con:
            self.assertIn("025", authorized_ids(con))
            self.assertEqual(con.execute("SELECT COUNT(*) FROM punches").fetchone()[0], 0)
        # The backup fills empty slots, but a real biometric entry wins.
        manual = self.local_rows()[0]
        day = {"date":"2025-09-03","is_future":False,"is_weekend":False,
               "calendar":{"holiday_name":"","version":0},"tone":"entry",
               "slots":dict.fromkeys(("am_in","am_out","pm_in","pm_out")),
               "review":{"undertime_minutes":None,"approved_times":{}},
               "activities":[],"display_activities":[],
               "scans":[{"id":1,"happened_at":"2025-09-03 08:03:07","verified_slot":"am_in","work_code":"0"}]}
        resolve_day(day, {"data":json.loads(manual["normalized_json"]),"name":manual["source_name"],
                          "sheet":manual["sheet_key"],"row":manual["source_row"]})
        self.assertEqual(day["display_slots"]["am_in"]["origin"], "biometric")
        self.assertEqual(day["display_slots"]["am_in"]["happened_at"], "2025-09-03 08:03:07")
        self.assertEqual(day["display_slots"]["pm_out"]["origin"], "manual_sheet")

    def test_corrected_identity_gets_immediate_backup_without_fuzzy_match(self):
        self.write_source()
        saved = self.register(first_name="Different")
        self.assertEqual(saved["manual_dtr_sync"]["status"], "no_match")
        self.assertEqual(self.local_rows(), [])
        values = dict(first_name="Sample",middle_name="A.",last_name="Employee",employment_type="COS",
                      department="Test",device_enrollment_confirmed=True,version=1)
        saved = save_profile("025", ProfileUpdateInput(**values), self.actor, False)
        self.assertEqual(saved["manual_dtr_sync"]["new_days"], 1)
        self.write_source(clock="09:00")
        self.assertEqual(sync_registered_profile("025",self.actor)["conflict_days"], 1)
        self.assertEqual(json.loads(self.local_rows()[0]["normalized_json"])["times"]["am_in"],"08:00:00")

    def test_ambiguous_match_does_not_receive_backup(self):
        self.write_source()
        with closing(connect()) as con, con:
            con.execute("INSERT INTO employees(employee_code,display_name,name_source) VALUES('026','Sample A. Employee','manual')")
        self.assertEqual(self.register()["manual_dtr_sync"]["status"], "no_match")
        self.assertEqual(self.local_rows(), [])

    def test_unavailable_and_disabled_source_do_not_break_registration(self):
        self.assertEqual(self.register()["manual_dtr_sync"]["status"], "unavailable")
        self.write_source()
        with patch.dict(os.environ, {"MANUAL_DTR_SYNC_ENABLED":"false"}):
            self.assertEqual(self.register(code="026")["manual_dtr_sync"]["status"], "disabled")
            self.assertFalse(request_live_source_refresh())
        self.assertEqual(self.local_rows(), [])

    def test_queued_live_refresh_runs_again_without_waiting_fifteen_minutes(self):
        with patch.dict(os.environ, {"MANUAL_DTR_GOOGLE_SHEET_ID":"synthetic-sheet-id"}):
            calls = []
            def refresh():
                calls.append(1)
                if len(calls) == 1:
                    request_live_source_refresh()
                else:
                    _STOP.set()
                    _WAKE.set()
                return {"applied":True,"matched_employees":1,"refresh":{"held_conflicting_rows":0},"database_import":{"new_days":1}}
            with patch("app.manual_dtr.sync_local_source"), patch("app.refresh_manual_dtr.refresh_live_source",side_effect=refresh):
                _poll_source()
            self.assertEqual(len(calls),2)

    def test_one_second_roster_configuration_and_read_only_reader(self):
        self.assertEqual(roster_interval(), 1)
        with patch.dict(os.environ, {"K14_ROSTER_INTERVAL_SECONDS":"bad"}):
            self.assertEqual(roster_interval(), 1)
        with patch.dict(os.environ, {"K14_ROSTER_INTERVAL_SECONDS":"5"}):
            self.assertEqual(roster_interval(), 5)
        connection = SimpleNamespace(get_users=lambda:[SimpleNamespace(user_id="025",name="SEMPLOYEE")],disconnect=lambda:None)
        called = {}
        def device(*args, **kwargs):
            called.update(kwargs)
            return SimpleNamespace(connect=lambda:connection)
        with patch.dict(sys.modules, {"zk":SimpleNamespace(ZK=device)}):
            self.assertEqual(read_device_names("192.168.254.201",4370,False,None,timeout=5,skip_ping=True),[("025","SEMPLOYEE")])
        self.assertEqual(called["timeout"],5)
        self.assertTrue(called["ommit_ping"])


if __name__ == "__main__":
    unittest.main()
