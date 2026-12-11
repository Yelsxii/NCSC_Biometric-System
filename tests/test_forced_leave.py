"""Regression coverage for FL compliance; no live employee data."""
import json
import sqlite3
import unittest
from datetime import date
from app.forced_leave import forced_summary, apply_forced_quote, qualifying_days, ForcedCertification
from app.leave_computation import compute_period, validate_new_request

class MandatoryLeaveTests(unittest.TestCase):
    def setUp(self):
        self.con=sqlite3.connect(":memory:")
        self.con.row_factory=sqlite3.Row
        self.con.executescript("""
        CREATE TABLE leave_forced_certifications(id INTEGER PRIMARY KEY,employee_code TEXT,credit_year INT,
          as_of TEXT,used_units INT,protected_units INT,obligation TEXT,closed INT,forfeited_units INT,
          reference TEXT,recorded_at TEXT,vl_entry_id INT);
        CREATE TABLE leave_credit_entries(employee_code TEXT,bucket TEXT,credit_year INT,balance_units INT,as_of TEXT,id INT);
        CREATE TABLE leave_applications(reference TEXT,employee_code TEXT,leave_type TEXT,start_date TEXT,end_date TEXT,session TEXT,status TEXT,updated_at TEXT);
        CREATE TABLE leave_computations(reference TEXT,calculation_json TEXT);
        CREATE TABLE leave_application_events(reference TEXT,action TEXT);
        """)
    def tearDown(self):
        self.con.close()
    def calc(self,days=2):
        return {"working_days":days,"fl_schedule_uncertain":False,"warnings":[]}
    def certify(self):
        self.con.execute("INSERT INTO leave_forced_certifications VALUES (1,'1',2026,'2026-07-31',2000,0,'required',0,0,'TEST','2026-08-01 00:00:00',NULL)")
    def test_unknown_history_not_zero(self):
        self.assertIsNone(forced_summary(self.con,"1",2026)["used"])
    def test_vl_counts_and_no_self_double_count(self):
        self.certify()
        self.con.execute("INSERT INTO leave_applications VALUES ('V','1','Vacation Leave','2026-12-14','2026-12-15','full','pending','2026-08-02 00:00:00')")
        self.con.execute("INSERT INTO leave_computations VALUES (?,?)",("V",json.dumps(self.calc())))
        summary=forced_summary(self.con,"1",2026)
        self.assertEqual(summary["used"],2)
        self.assertEqual(summary["scheduled"],2)
        self.assertEqual(forced_summary(self.con,"1",2026,"V")["scheduled"],0)
        calc=apply_forced_quote(self.con,"1","Mandatory/Forced Leave",date(2026,12,16),date(2026,12,17),"full",self.calc())
        self.assertTrue(any("exceed" in w for w in calc["warnings"]))
        self.assertEqual(calc["mandatory_preview"]["projected"],5)
    def test_projection_respects_protected_days(self):
        self.certify()
        self.con.execute("UPDATE leave_forced_certifications SET protected_units=1000")
        calc=apply_forced_quote(self.con,"1","Mandatory/Forced Leave",date(2026,12,14),date(2026,12,28),"full",self.calc(10))
        self.assertEqual(calc["mandatory_preview"]["remaining"],2)
        self.assertEqual(calc["mandatory_preview"]["projected"],4)
        self.assertEqual(calc["mandatory_preview"]["used"],2)
    def test_half_day_and_legacy_not_auto_counted(self):
        self.assertIsNone(qualifying_days(self.calc(.5),"am"))
        self.assertIsNone(qualifying_days({"working_days":2},"full"))
        self.assertIsNone(qualifying_days({"working_days":2,"fl_schedule_uncertain":True},"full"))
    def test_five_not_vacation_cap(self):
        start,end=date(2026,12,14),date(2026,12,21)
        calc=compute_period("Mandatory/Forced Leave",start,end)
        result=validate_new_request("Mandatory/Forced Leave",start,end,"full",calc)
        self.assertEqual(result["working_days"],6)
        self.assertTrue(any("classification" in w for w in result["warnings"]))
        self.assertEqual(result["vl_charge_estimate"],6)
    def test_new_forced_leave_rejects_half_day_and_nonworking_endpoints(self):
        day=date(2026,12,14)
        with self.assertRaisesRegex(ValueError,"full working days"):
            validate_new_request("Mandatory/Forced Leave",day,day,"am",compute_period("Mandatory/Forced Leave",day,day,"am"))
        end=date(2026,12,25)
        with self.assertRaisesRegex(ValueError,"Select working dates"):
            validate_new_request("Mandatory/Forced Leave",day,end,"full",compute_period("Mandatory/Forced Leave",day,end))
        start,end=date(2026,12,21),date(2026,12,28)
        calc=validate_new_request("Mandatory/Forced Leave",start,end,"full",compute_period("Mandatory/Forced Leave",start,end))
        self.assertEqual(calc["working_days"],4)
        self.assertEqual(calc["chargeable_dates"],["2026-12-21","2026-12-22","2026-12-23","2026-12-28"])
    def test_cross_year_fl(self):
        start,end=date(2026,12,30),date(2027,1,4)
        with self.assertRaises(ValueError):
            validate_new_request("Mandatory/Forced Leave",start,end,"full",compute_period("Mandatory/Forced Leave",start,end))
    def test_compressed_charge_separate_from_days(self):
        rule={"id":1,"kind":"schedule","codes":[],"start_at":"2026-12-14 00:00:00","end_at":"2026-12-19 00:00:00","reference":"TEST",
              "config":{"weekdays":[0,1,2,3],"work_start":"07:00","break_start":"12:00","break_end":"13:00","work_end":"18:00"}}
        start=end=date(2026,12,14)
        calc=compute_period("Mandatory/Forced Leave",start,end,work_rules=[rule],employee_code="1")
        self.assertEqual(calc["working_days"],1)
        self.assertEqual(calc["vl_charge_estimate"],1.25)
        self.assertEqual(qualifying_days(calc,"full"),1)
    def test_protected_cap(self):
        with self.assertRaises(ValueError):
            ForcedCertification(employee_code="1",year=2026,as_of=date(2026,7,31),used=4,protected=2,reference="TEST")

if __name__=="__main__":
    unittest.main()
