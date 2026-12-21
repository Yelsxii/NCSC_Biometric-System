"""Focused work-calendar tests; run with python -m unittest discover -s tests."""
import unittest
from datetime import date, datetime
from app.work_calendar import ArrangementInput, interval, work_plan, apply_day, duration
from app.leave_computation import compute_period
from app.live_attendance import live_status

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
        self.assertEqual(day["display_remark"],"Attendance gap for review")
        self.assertFalse(day.get("work_offday",False))

    def test_maternity_keeps_calendar_duration(self):
        r=rule("suspension","2026-12-07 00:00:00","2026-12-08 00:00:00")
        p=compute_period("Maternity Leave",DAY,date(2026,12,9),overrides={str(DAY):"", "2026-12-08":"","2026-12-09":""},work_rules=[r],employee_code="1")
        self.assertEqual(p["calendar_days"],3)
        self.assertEqual(p["summary_days"],3)
        self.assertEqual(p["working_days"],2)

    def live_day(self, rules, when, code="1", holiday="", scans=None):
        d = when.date()
        plan = work_plan(rules, code, d, bool(holiday))
        day = {"date":d.isoformat(), "is_future":False,
               "is_weekend":d.weekday()>=5, "calendar":{"holiday_name":holiday},
               "monitoring":{}, "scans":scans or [], "has_attendance_entries":bool(scans)}
        apply_day(day, plan)
        return day

    def test_wfh_requires_duty_even_when_order_includes_non_working_dates(self):
        wfh = rule("wfh","2026-12-07 00:00:00",weekdays=list(range(7)))
        schedule = rule("schedule","2026-12-07 00:00:00",codes=["1"],weekdays=[0,1,2,5])
        for rules, stamp, holiday, expected in (
            ([wfh],"2026-12-08 10:00:00","QA holiday","offday"),
            ([wfh],"2026-12-12 10:00:00","","offday"),
            ([wfh,schedule],"2026-12-10 10:00:00","","offday"),
            ([wfh,schedule],"2026-12-12 10:00:00","","review"),
            ([wfh],"2026-12-07 10:00:00","","review"),
        ):
            with self.subTest(stamp=stamp,expected=expected):
                now = datetime.fromisoformat(stamp)
                day = self.live_day(rules,now,holiday=holiday)
                self.assertEqual(day["work_plan"]["wfh"],expected=="review")
                result = live_status(day,now,"08:00")
                self.assertEqual(result["status"],expected)
                self.assertIsNone(result["at"])
                if expected=="review":
                    self.assertEqual(result["label"],"WFH for verification")

    def test_holiday_wfh_preserves_actual_punch(self):
        now = datetime.fromisoformat("2026-12-08 10:00:00")
        wfh = rule("wfh","2026-12-07 00:00:00",weekdays=list(range(7)))
        punch = {"id":1,"happened_at":"2026-12-08 09:00:00","verified_slot":"am_in"}
        day = self.live_day([wfh],now,holiday="QA holiday",scans=[punch])
        result = live_status(day,now,"08:00")
        self.assertEqual(result["status"],"in")
        self.assertEqual(result["last_update"],"AM IN")
        self.assertEqual(day["scans"],[punch])

    def test_modified_arrival_uses_employee_schedule_and_end_boundary(self):
        schedule = rule("schedule","2026-12-07 00:00:00","2026-12-08 00:00:00",
                        codes=["1"],work_start="09:00",work_end="18:00")
        for stamp, code, cutoff, expected in (
            ("2026-12-07 08:30:00","1","08:00","Awaiting time in"),
            ("2026-12-07 09:00:00","1","08:00","Awaiting time in"),
            ("2026-12-07 09:01:00","1","","No entry after start time"),
            ("2026-12-07 08:30:00","2","08:00","No entry after start time"),
            ("2026-12-08 08:30:00","1","08:00","No entry after start time"),
        ):
            with self.subTest(stamp=stamp,code=code):
                now = datetime.fromisoformat(stamp)
                result = live_status(self.live_day([schedule],now,code),now,cutoff)
                self.assertEqual(result["label"],expected)
                self.assertEqual(result["status"],"missing")
                self.assertIsNone(result["at"])

    def test_earlier_modified_arrival_and_morning_suspension(self):
        early = rule("schedule","2026-12-07 00:00:00",work_start="07:00")
        morning = rule("suspension","2026-12-07 00:00:00","2026-12-07 10:00:00")
        for rules,stamp,expected in (
            ([early],"2026-12-07 07:30:00","No entry after start time"),
            ([morning],"2026-12-07 09:00:00","Work suspended"),
            ([morning],"2026-12-07 10:00:00","Awaiting time in"),
            ([morning],"2026-12-07 10:01:00","No entry after start time"),
        ):
            with self.subTest(stamp=stamp):
                now = datetime.fromisoformat(stamp)
                self.assertEqual(live_status(self.live_day(rules,now),now,"08:00")["label"],expected)

if __name__=="__main__":
    unittest.main()
