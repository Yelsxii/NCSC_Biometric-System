"""Focused work-calendar tests; run with python -m unittest discover -s tests."""
import unittest
from datetime import date
from app.work_calendar import ArrangementInput, interval, work_plan, apply_day, duration
from app.leave_computation import compute_period

DAY = date(2026,12,7)

def rule(kind, start, end=None, codes=None, **config):
    return {"id":1,"kind":kind,"start_at":start,"end_at":end,"codes":codes or [],"reference":"TEST ORDER",
            "config":{"weekdays":[0,1,2,3,4],"work_start":"08:00","break_start":"12:00","break_end":"13:00","work_end":"17:00",**config}}

class CalendarTests(unittest.TestCase):
    def test_exact_cutoffs(self):
        for start,required in [("08:00",0),("10:30",150),("11:45",225),("12:30",240),("14:15",315),("15:45",405),("16:30",450)]:
            with self.subTest(start=start):
                r=rule("suspension",f"{DAY} {start}:00",f"{DAY} 17:00:00")
                p=work_plan([r],"1",DAY)
                self.assertEqual(p["required_minutes"],required)
                self.assertEqual(p["suspended_minutes"],480-required)

    def test_continuous_multiday_and_overlap(self):
        a=rule("suspension","2026-12-07 10:00:00","2026-12-09 14:00:00")
        b=rule("suspension","2026-12-07 11:00:00","2026-12-07 15:00:00")
        self.assertEqual(work_plan([a,b],"1",DAY)["required_minutes"],120)
        self.assertEqual(work_plan([a],"1",date(2026,12,8))["required_minutes"],0)
        self.assertEqual(work_plan([a],"1",date(2026,12,9))["required_minutes"],180)

    def test_scoped_schedule_and_weekend(self):
        r=rule("schedule","2026-12-07 00:00:00","2026-12-14 00:00:00",["1"],weekdays=[0,1,2,5],work_start="07:00",work_end="19:00")
        self.assertEqual(work_plan([r],"1",DAY)["required_minutes"],660)
        self.assertEqual(work_plan([r],"2",DAY)["required_minutes"],480)
        self.assertEqual(work_plan([r],"1",date(2026,12,11))["required_minutes"],0)
        self.assertEqual(work_plan([r],"1",date(2026,12,12))["required_minutes"],660)

    def test_full_day_interval(self):
        p=ArrangementInput(kind="suspension",start_date=DAY,end_date=DAY,reference="TEST")
        a,b=interval(p)
        self.assertEqual((b-a).total_seconds(),86400)

    def test_gap_does_not_imply_suspension(self):
        day={"date":"2026-12-07","is_future":False,"monitoring":{"undertime_seconds":480*60},"review":{"version":0},"has_attendance_entries":False}
        apply_day(day,work_plan([],"1",DAY),True)
        self.assertIsNone(day["monitoring"]["undertime_seconds"])
        self.assertIn("verification",day["display_remark"])
        self.assertFalse(day.get("work_offday",False))

    def test_maternity_keeps_calendar_duration(self):
        r=rule("suspension","2026-12-07 00:00:00","2026-12-08 00:00:00")
        p=compute_period("Maternity Leave",DAY,date(2026,12,9),overrides={str(DAY):"", "2026-12-08":"","2026-12-09":""},work_rules=[r],employee_code="1")
        self.assertEqual(p["calendar_days"],3)
        self.assertEqual(p["summary_days"],3)
        self.assertEqual(p["working_days"],2)

if __name__=="__main__":
    unittest.main()
