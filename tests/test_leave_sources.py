import unittest
from openpyxl import Workbook
from app.leave_sources import parse_tracker, name_key

class LeaveSourceTests(unittest.TestCase):
    def test_exact_names_and_cancelled_status(self):
        self.assertEqual(name_key("DOE, JANE Q."), name_key("Jane Q Doe"))
        self.assertNotEqual(name_key("Jane Doe"), name_key("Jane Q Doe"))
        wb=Workbook()
        ws=wb.active
        ws.title="December Leave Tracker"
        ws.cell(5,1,1); ws.cell(5,2,"DOE, JANE Q.")
        ws.cell(5,3,"Forced Leave"); ws.cell(5,4,"Dec 20"); ws.cell(5,5,1); ws.cell(5,6,"cancelled")
        ws.cell(6,1,2); ws.cell(6,3,"Vacation Leave"); ws.cell(6,4,"Dec 21"); ws.cell(6,5,1)
        wl=wb.create_sheet("WL-COS CREDITS")
        wl.cell(3,2,"DOE, JANE Q."); wl.cell(3,3,3); wl.cell(3,4,"Feb 18-20")
        rows, wellness=parse_tracker(wb)
        self.assertEqual(len(rows),1)
        self.assertEqual(rows[0]["status"],"cancelled")
        self.assertEqual(wellness[0]["reported_times"],"3")
        self.assertEqual(wellness[0]["dates"],"Feb 18-20")

    def test_july_fractions_use_reported_utilization(self):
        from app.leave_sources import july_annual_usage
        data={"as_of":"2026-07-31","wellness_reported":"4/5","spl_reported":"2/3","forced_reported":"0/5"}
        annual=july_annual_usage(data)
        self.assertEqual(annual["wellness"],{"used":4,"entitlement":5,"remaining":1})
        self.assertEqual(annual["special_privilege"]["remaining"],1)
        self.assertEqual(annual["mandatory"]["used"],0)
        self.assertNotIn("wellness",july_annual_usage(dict(data,wellness_reported="6/5")))
        self.assertEqual(july_annual_usage(dict(data,as_of="2025-07-31")),{})

    def test_july_matching_requires_unique_identity_and_date(self):
        from app.leave_sources import matched_baseline
        roster=[{"employee_code":"1","display_name":"JANE Q. DOE"}]
        rows=[{"name":"Doe, Jane Quinn","as_of":"2026-07-31","vacation":"14.881"}]
        self.assertEqual(matched_baseline(roster,rows,"1")["vacation"],"14.881")
        self.assertIsNone(matched_baseline(roster+[{"employee_code":"2","display_name":"Jane Quinn Doe"}],rows,"1"))
        self.assertIsNone(matched_baseline(roster,rows+rows,"1"))
        self.assertIsNone(matched_baseline(roster,[dict(rows[0],as_of="2026-08-01")],"1"))
    def test_exact_july_identity_wins_over_initials_collision(self):
        from app.leave_sources import matched_baseline
        roster=[{"employee_code":"1","display_name":"Jane Q Doe"},
                {"employee_code":"2","display_name":"Jane Quinn Doe"}]
        rows=[{"name":"Doe Jane Q","as_of":"2026-07-31","vacation":"14.881"}]
        self.assertEqual(matched_baseline(roster,rows,"1")["vacation"],"14.881")
        self.assertIsNone(matched_baseline(roster,rows,"2"))
        self.assertIsNone(matched_baseline(roster+[dict(roster[0],employee_code="3")],rows,"1"))
        self.assertIsNone(matched_baseline(roster,rows+rows,"1"))

    def test_source_owner_and_cos_tracker_initials(self):
        from app.leave_sources import source_name_owner, matched_source_rows, cos_wellness_summary
        roster=[{"employee_code":"1","display_name":"Jane Q Doe"},
                {"employee_code":"2","display_name":"Other R Person"}]
        rows=[{"name":"Doe, Jane Quinn","reported_times":"4"},
              {"name":"Other Rose Person","reported_times":"0"}]
        self.assertEqual(source_name_owner(roster,rows[0]["name"]),"1")
        self.assertEqual(cos_wellness_summary(matched_source_rows(roster,rows,"1"))["remaining"],1)
        self.assertEqual(cos_wellness_summary(matched_source_rows(roster,rows,"2"))["remaining"],5)
        ambiguous=roster+[{"employee_code":"3","display_name":"Jane Quinn Doe"}]
        self.assertEqual(source_name_owner(ambiguous,rows[0]["name"]),"3")
        self.assertEqual(matched_source_rows(ambiguous,rows,"1"),[])
        self.assertIsNone(source_name_owner(roster+[dict(roster[0],employee_code="4")],"Jane Q Doe"))

    def test_explicit_local_alias_matches_only_unique_profile(self):
        from unittest.mock import patch
        from app.leave_sources import source_name_owner, matched_baseline
        roster=[{"employee_code":"1","display_name":"Jane Q Doe"}]
        alias={"profile":"Jane Q Doe","aliases":["Dowe, Jane Quinn","Dowe, Jane Q."]}
        row={"name":"Dowe, Jane Quinn","as_of":"2026-07-31","vacation":"14.881"}
        with patch("app.leave_sources.identity_aliases",return_value=[alias]):
            self.assertEqual(source_name_owner(roster,row["name"]),"1")
            self.assertEqual(matched_baseline(roster,[row],"1")["vacation"],"14.881")
            duplicate=dict(row,name="Dowe, Jane Q.")
            self.assertEqual(matched_baseline(roster,[row,duplicate],"1")["vacation"],"14.881")
            self.assertIsNone(matched_baseline(roster,[row,dict(duplicate,vacation="15")],"1"))
            self.assertIsNone(source_name_owner(roster+[dict(roster[0],employee_code="2")],row["name"]))
            self.assertIsNone(source_name_owner(roster+[{"employee_code":"2","display_name":"Jane Quinn Dowe"}],row["name"]))
            self.assertIsNone(source_name_owner(roster,"Dowe, Other Quinn"))
    def test_relative_baseline_path_uses_project_root(self):
        import tempfile, json, os
        from pathlib import Path
        from unittest.mock import patch
        from app.leave_sources import baseline_rows, snapshot_path
        with tempfile.TemporaryDirectory() as folder:
            root=Path(folder)
            (root/"data").mkdir()
            (root/"data"/"leave-baseline.json").write_text(json.dumps([{"name":"TEST PERSON"}]),encoding="utf-8")
            with patch("app.leave_sources.PROJECT_ROOT",root), patch.dict(os.environ,{"LEAVE_BASELINE_PATH":"data/leave-baseline.json","LEAVE_TRACKER_SNAPSHOT_PATH":"data/leave-tracker-2026.json"}):
                self.assertEqual(baseline_rows(),[{"name":"TEST PERSON"}])
                self.assertEqual(snapshot_path(),root/"data"/"leave-tracker-2026.json")

    def test_cos_tracker_remaining_is_reported_not_certified(self):
        from app.leave_sources import cos_wellness_summary
        self.assertEqual(cos_wellness_summary([{"reported_times":"4"}])["remaining"],1)
        self.assertEqual(cos_wellness_summary([{"reported_times":"5","annual_entitlement":"5","reported_remaining":"0"}])["remaining"],0)
        self.assertIsNone(cos_wellness_summary([{"reported_times":"4","annual_entitlement":"5","reported_remaining":"2"}]))
        self.assertIsNone(cos_wellness_summary([{"reported_times":"6"}]))
        self.assertIsNone(cos_wellness_summary([{"reported_times":"4"},{"reported_times":"3"}]))
        self.assertTrue(cos_wellness_summary([{"reported_times":"3"}])["includes_planned"])

    def test_snapshot_is_local_and_not_overwritten(self):
        import tempfile
        from pathlib import Path
        from unittest.mock import patch
        from app.leave_sources import local_snapshot, save_snapshot, capture_once
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "history.json"
            with patch.dict("os.environ", {"LEAVE_TRACKER_SNAPSHOT_PATH": str(path)}):
                self.assertIsNone(local_snapshot())
                save_snapshot(path, [{"name":"TEST PERSON"}], [])
                self.assertEqual(local_snapshot()["tracker"], [{"name":"TEST PERSON"}])
                with self.assertRaises(FileExistsError):
                    save_snapshot(path, [], [])
                with patch("urllib.request.urlopen", side_effect=AssertionError("unexpected network")):
                    self.assertFalse(capture_once("unused"))
                    self.assertEqual(local_snapshot()["tracker"], [{"name":"TEST PERSON"}])
