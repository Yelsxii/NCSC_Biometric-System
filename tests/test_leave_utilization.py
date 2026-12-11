"""Verified utilization is a single atomic posting, not an approval deduction."""
import sqlite3
import unittest
from datetime import date
from unittest.mock import patch
from fastapi import HTTPException
from app.leave_credits import post_verified_utilization, latest, has_unreconciled_approval
from app.forced_leave import latest_forced

class UtilizationTests(unittest.TestCase):
    def setUp(self):
        self.con=sqlite3.connect(":memory:")
        self.con.row_factory=sqlite3.Row
        self.con.executescript("""
        CREATE TABLE leave_credit_entries(id INTEGER PRIMARY KEY,employee_code TEXT,bucket TEXT,
            credit_year INT,balance_units INT,as_of TEXT,reference TEXT,recorded_by INT,
            recorded_at TEXT DEFAULT CURRENT_TIMESTAMP);
        CREATE TABLE leave_credit_reversals(entry_id INT);
        CREATE TABLE leave_forced_certifications(id INTEGER PRIMARY KEY,employee_code TEXT,credit_year INT,
            as_of TEXT,used_units INT,protected_units INT,obligation TEXT,closed INT,forfeited_units INT,
            reference TEXT,recorded_by INT,vl_entry_id INT,recorded_at TEXT DEFAULT CURRENT_TIMESTAMP);
        CREATE TABLE leave_applications(reference TEXT,employee_code TEXT,leave_type TEXT,start_date TEXT,end_date TEXT,
            status TEXT,session TEXT,details TEXT,updated_at TEXT);
        CREATE TABLE leave_application_events(reference TEXT,action TEXT);
        CREATE TABLE leave_computations(reference TEXT PRIMARY KEY,calculation_json TEXT);
        INSERT INTO leave_credit_entries(employee_code,bucket,credit_year,balance_units,as_of,reference,recorded_by,recorded_at)
            VALUES('1','vacation',0,14881,'2026-07-31','Baseline',1,'2026-08-01 00:00:00');
        INSERT INTO leave_forced_certifications(employee_code,credit_year,as_of,used_units,protected_units,obligation,closed,forfeited_units,reference,recorded_by)
            VALUES('1',2026,'2026-07-31',0,0,'required',0,0,'Baseline',1);
        INSERT INTO leave_applications VALUES('L','1','Mandatory/Forced Leave','2026-12-09','2026-12-11','approval_recorded','full','','2026-12-07 00:00:00');
        """)
        self.calc={"version":"test","mode":"working","working_days":3,"vl_charge_estimate":3,
                   "working_days_provisional":False,"fl_schedule_uncertain":False}
        self.row=self.con.execute("SELECT * FROM leave_applications WHERE reference='L'").fetchone()
    def tearDown(self):
        self.con.close()
    def post(self):
        post_verified_utilization(self.con,self.row,self.row["leave_type"],self.calc,1)
    def test_post_only_after_end_and_once(self):
        with patch("app.leave_credits.today",return_value=date(2026,12,11)):
            with self.assertRaises(HTTPException):
                self.post()
        self.assertEqual(latest(self.con,"1","vacation",0)["balance"],14.881)
        with patch("app.leave_credits.today",return_value=date(2026,12,12)):
            with self.con:
                self.post()
                self.con.execute("INSERT INTO leave_application_events VALUES('L','utilization_confirmed')")
            self.assertEqual(latest(self.con,"1","vacation",0)["balance"],11.881)
            self.assertEqual(latest_forced(self.con,"1",2026)["used"],3)
            self.assertFalse(has_unreconciled_approval(self.con,"1","vacation",0,latest(self.con,"1","vacation",0)))
            with self.assertRaises(HTTPException):
                self.post()
        self.assertEqual(latest(self.con,"1","vacation",0)["balance"],11.881)
    def test_cancelled_never_posts(self):
        with patch("app.leave_credits.today",return_value=date(2026,12,12)):
            with self.assertRaises(HTTPException):
                post_verified_utilization(self.con,dict(self.row)|{"status":"cancelled"},self.row["leave_type"],self.calc,1)
        self.assertEqual(latest(self.con,"1","vacation",0)["balance"],14.881)
    def test_missing_forced_baseline_never_partially_posts(self):
        self.con.execute("DELETE FROM leave_forced_certifications")
        with patch("app.leave_credits.today",return_value=date(2026,12,12)):
            with self.assertRaises(HTTPException):
                self.post()
        self.assertEqual(latest(self.con,"1","vacation",0)["balance"],14.881)

if __name__=="__main__":
    unittest.main()
