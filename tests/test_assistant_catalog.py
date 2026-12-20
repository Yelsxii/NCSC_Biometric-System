"""ARIA domain adapter and aggregation tests, entirely fictional records."""
import datetime as dt
import os
import tempfile
import unittest
from contextlib import closing
from unittest.mock import patch
from fastapi import HTTPException
from app.db import connect, initialize
from app.assistant_catalog import CATALOG, SystemQuery, execute_query

USER={"id":1,"role":"admin","username":"test"}
START=dt.date(2026,12,1)
END=dt.date(2026,12,20)

class CatalogTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.env=patch.dict(os.environ,{"DATABASE_PATH":self.temp.name+"/test.sqlite3"})
        self.env.start()
        initialize()
        with closing(connect()) as con,con:
            con.execute("INSERT INTO users(id,username,password_hash,role) VALUES(1,'test','test','admin')")
            con.executemany("INSERT INTO employees(employee_code,display_name,department,name_source) VALUES(?,?,?,?)",
                [("01","Example, Juan","Operations","manual"),("02","Example, Maria","Administrative","manual"),("03","Pending Name","Operations","device_discovered")])
            con.executemany("INSERT INTO employee_profiles(employee_code,first_name,last_name,employment_type,position,registered_by) VALUES(?,?,?,?,?,1)",
                [("01","Juan","Example","Permanent","Officer"),("02","Maria","Example","OJT","Intern")])
    def tearDown(self):
        self.env.stop();self.temp.cleanup()
    def run_query(self,dataset,**kwargs):
        return execute_query(SystemQuery(dataset=dataset,**kwargs),None,START,END,USER)["answer"]
    def test_directory_live_filter(self):
        self.assertIn("**Total: 2**",self.run_query("directory",operation="count"))
        self.assertIn("Maria",self.run_query("directory",filters=[{"field":"employment_type","value":"OJT"}]))
        self.assertIn("Pending Name",self.run_query("directory",filters=[{"field":"profile_status","value":"pending"}]))
    def test_rank_aggregation_order_and_missing(self):
        fake=[{"employee":"A","overtime":3600},{"employee":"B","overtime":7200},{"employee":"A","overtime":1800},{"employee":"C","overtime":None}]
        with patch("app.assistant_catalog._read",return_value=fake):
            low=self.run_query("attendance",operation="sum",metric="overtime",group_by="employee",limit=1)
            high=self.run_query("attendance",operation="sum",metric="overtime",group_by="employee",descending=True,limit=1)
            self.assertIn("A: 1h 30m",low);self.assertIn("B: 2h 00m",high)
            self.assertIn("Total: 3h 30m",self.run_query("attendance",operation="sum",metric="overtime"))
            self.assertIn("Total: 3",self.run_query("attendance",operation="count_distinct",metric="employee"))
    def test_record_dates_and_table_are_consistently_formatted(self):
        from app.aria_format import date_label, date_range
        self.assertEqual(date_label("2026-12-20"),"December 20, 2026")
        self.assertEqual(date_label("2026-12"),"December 2026")
        self.assertEqual(date_range("2026-12-01","2026-12-20"),"December 1, 2026 – December 20, 2026")
        records=[{"employee":"Example, Juan","date":"2026-12-01","overtime":3600},{"employee":"Example, Maria","date":"2026-12-02","overtime":7200}]
        with patch("app.assistant_catalog._read",return_value=records):
            reply=self.run_query("attendance",fields=["employee","date","overtime"])
            self.assertIn("| Employee | Date | Overtime |",reply)
            self.assertIn("| Example, Juan | December 1, 2026 | 1h 00m |",reply)
            self.assertIn("**Period:** December 1, 2026 – December 20, 2026",reply)
            self.assertNotIn("2026-12-01",reply)
    def test_complete_list_does_not_default_to_twelve_rows(self):
        records=[{"employee":"Example","date":(START+dt.timedelta(days=i)).isoformat(),"overtime":60} for i in range(30)]
        with patch("app.assistant_catalog._read",return_value=records):
            reply=self.run_query("attendance",fields=["date","overtime"])
            self.assertEqual(sum(line.startswith("| ") for line in reply.splitlines()),32)
            self.assertIn("**Total records:** 30",reply)
            self.assertNotIn("Showing",reply)
            self.assertIn("Showing the requested 10 of 30",self.run_query("attendance",fields=["date","overtime"],limit=10))
    def test_filter_nonexistent_fields_admin_and_query_limits(self):
        with self.assertRaises(HTTPException):
            self.run_query("directory",fields=["password_hash"])
        with self.assertRaises(HTTPException):
            execute_query(SystemQuery(dataset="directory"),None,START,END,{"role":"reviewer"})
        with self.assertRaises(HTTPException):
            self.run_query("attendance",operation="sum",metric="employee")
    def test_actual_sql_adapters(self):
        # Empty tables are valid and must not fail with schema errors.
        for dataset in ("offset_credits","offset_transactions","leave","aja","travel","activities","holidays","work_arrangements","sync_history","work_codes","imports","internship","leave_credits"):
            with self.subTest(dataset=dataset):
                self.assertTrue(self.run_query(dataset))
    def test_attendance_adapter_uses_same_resolved_data(self):
        day={"date":"2026-12-01","monitoring":{"complete":True,"total_seconds":32400,"overtime_seconds":3600,"undertime_seconds":0},
             "work_plan":{"required_minutes":480,"required":[(480,720),(780,1020)]},"has_attendance_entries":True,
             "display_slots":{"am_in":{"happened_at":"2026-12-01 08:15:00"}}}
        with patch("app.assistant_catalog.read_days",return_value=[day]),patch("app.assistant_catalog.today",return_value=END):
            answer=execute_query(SystemQuery(dataset="attendance",operation="sum",metric="overtime"),"01",START,END,USER)["answer"]
            self.assertIn("1h 00m",answer)
            self.assertIn("15m",execute_query(SystemQuery(dataset="attendance",fields=["arrival_after_start"]),"01",START,END,USER)["answer"])
