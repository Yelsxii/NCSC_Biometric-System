"""Certified leave credits are distinct from automatically granted entitlements."""
import sqlite3
import unittest
from datetime import date
from pydantic import ValidationError
from app.leave_credits import CreditInput, eligible_buckets, credit_quote, latest, reconciliation_preview

class CreditTests(unittest.TestCase):
    def setUp(self):
        self.con=sqlite3.connect(":memory:")
        self.con.row_factory=sqlite3.Row
        self.con.executescript("""
        CREATE TABLE leave_credit_entries(id INTEGER PRIMARY KEY, employee_code TEXT,
          bucket TEXT,credit_year INTEGER,balance_units INTEGER,as_of TEXT,reference TEXT,recorded_at TEXT);
        CREATE TABLE leave_credit_reversals(entry_id INTEGER PRIMARY KEY, reversed_by INTEGER, reason TEXT, reversed_at TEXT DEFAULT CURRENT_TIMESTAMP);
        CREATE TABLE leave_applications(employee_code TEXT,leave_type TEXT,status TEXT,updated_at TEXT,start_date TEXT,end_date TEXT,reference TEXT);
        CREATE TABLE leave_application_events(reference TEXT,action TEXT,actor_kind TEXT);
        CREATE TABLE IF NOT EXISTS leave_computations(reference TEXT,calculation_json TEXT);
        """)
    def tearDown(self):
        self.con.close()
    def calc(self):
        return {"working_days":3,"warnings":[]}
    def test_mandatory_report_is_employee_and_year_scoped(self):
        from unittest.mock import patch
        from app.leave_credits import mandatory_report
        self.con.executescript("""
        CREATE TABLE employees(employee_code TEXT,display_name TEXT);
        INSERT INTO employees VALUES ('1','Jane Q Doe'),('2','Alex B Smith');
        """)
        rows=[{"name":"Doe Jane Quinn","as_of":"2026-07-31","forced_reported":"0/5"},
              {"name":"Smith Alex B","as_of":"2026-07-31","forced_reported":"3/5"}]
        with patch("app.leave_credits.baseline_rows",return_value=rows):
            self.assertEqual(mandatory_report(self.con,"1",2026),{"used":0,"entitlement":5,"remaining":5,"as_of":"2026-07-31"})
            self.assertEqual(mandatory_report(self.con,"2",2026)["remaining"],2)
            self.assertIsNone(mandatory_report(self.con,"1",2027))
            self.assertIsNone(mandatory_report(self.con,"unknown",2026))
        self.assertEqual(self.con.execute("SELECT COUNT(*) FROM leave_credit_entries").fetchone()[0],0)

    def test_categories(self):
        self.assertEqual(eligible_buckets("COS"),["wellness"])
        self.assertEqual(eligible_buckets("OJT"),[])
        self.assertIn("vacation",eligible_buckets("Permanent"))
    def test_july_batch_preserves_existing_and_is_idempotent(self):
        from unittest.mock import patch
        from app.leave_credits import july_candidates,verify_july_in_transaction,JulyVerification
        from fastapi import HTTPException
        self.con.executescript("""
        ALTER TABLE leave_credit_entries ADD COLUMN recorded_by INTEGER;
        CREATE TABLE employees(employee_code TEXT,display_name TEXT);
        CREATE TABLE employee_profiles(employee_code TEXT,employment_type TEXT);
        CREATE TABLE employee_directory_archive(employee_code TEXT);
        INSERT INTO employees VALUES ('1','Jane Q Doe');
        INSERT INTO employee_profiles VALUES ('1','Permanent');
        INSERT INTO leave_credit_entries VALUES(1,'1','vacation',0,20000,'2026-12-01','EXISTING','2026-12-01',1);
        """)
        rows=[{"name":"Doe Jane Quinn","as_of":"2026-07-31","vacation":"14.881","sick":"15.000","spl_reported":"2/3"}]
        with patch("app.leave_credits.baseline_rows",return_value=rows):
            p=july_candidates(self.con)
            self.assertEqual([r["bucket"] for r in p["pending"]],["sick","special_privilege"])
            self.assertEqual(verify_july_in_transaction(self.con,JulyVerification(token=p["token"]),1)["saved"],2)
            self.assertEqual(latest(self.con,"1","vacation",0)["balance"],20)
            self.assertEqual(latest(self.con,"1","sick",0)["balance"],15)
            self.assertEqual(latest(self.con,"1","special_privilege",2026)["balance"],1)
            self.assertEqual(july_candidates(self.con)["pending"],[])
            with self.assertRaises(HTTPException):
                verify_july_in_transaction(self.con,JulyVerification(token=p["token"]),1)
    def test_july_review_distinguishes_unlinked_and_ineligible(self):
        from unittest.mock import patch
        from app.leave_credits import july_candidates
        self.con.executescript("""
        CREATE TABLE employees(employee_code TEXT,display_name TEXT);
        CREATE TABLE employee_profiles(employee_code TEXT,employment_type TEXT);
        CREATE TABLE employee_directory_archive(employee_code TEXT);
        INSERT INTO employees VALUES ('1','Jane Q Doe'),('2','Other R Person'),('3','Alex B Smith');
        INSERT INTO employee_profiles VALUES ('1','Permanent'),('2','COS'),('3','Permanent');
        """)
        rows=[{"name":"Doe Jane Quinn","as_of":"2026-07-31","vacation":"14"},
              {"name":"Person Other Rose","as_of":"2026-07-31","vacation":"4"},
              {"name":"Unknown Name","as_of":"2026-07-31","vacation":"5"},
              {"name":"Smith Alex B","as_of":"2026-08-01","vacation":"5"}]
        with patch("app.leave_credits.baseline_rows",return_value=rows):
            p=july_candidates(self.con)
            self.assertEqual(p["unmatched"],["Alex B Smith"])
            self.assertEqual(p["source_issues"]["ineligible"][0]["name"],"Person Other Rose")
            self.assertEqual(p["source_issues"]["unmatched"],[{"name":"Unknown Name"}])
            self.assertEqual(p["source_issues"]["invalid_date"],[{"name":"Smith Alex B"}])
            self.assertEqual([r["employee_code"] for r in p["pending"]],["1"])
        self.assertEqual(self.con.execute("SELECT COUNT(*) FROM leave_credit_entries").fetchone()[0],0)
    def test_case_benefits_follow_recorded_approval_and_period(self):
        from app.leave_credits import case_benefits
        import json
        self.con.executescript("""
        DROP TABLE leave_applications;
        CREATE TABLE leave_applications(reference TEXT,employee_code TEXT,leave_type TEXT,details TEXT,start_date TEXT,end_date TEXT,status TEXT,session TEXT DEFAULT 'full');
        CREATE TABLE IF NOT EXISTS leave_computations(reference TEXT,calculation_json TEXT);
        """)
        rows=[
            ("M","1","Maternity Leave","private reason","2026-12-01","2027-03-15","approval_recorded"),
            ("P","1","Paternity Leave","","2026-12-14","2026-12-22","approval_recorded"),
            ("A","1","Others","Allocated Maternity Leave","2026-12-08","2026-12-10","pending"),
            ("C","1","Study Leave","","2026-12-01","2026-12-10","cancelled"),
            ("R","1","Rehabilitation Privilege","","2026-12-01","2026-12-10","recommended"),
            ("W","1","Others","Wellness Leave","2026-12-01","2026-12-02","approval_recorded"),
            ("X","2","Maternity Leave","","2026-12-01","2027-03-15","approval_recorded")]
        self.con.executemany("INSERT INTO leave_applications(reference,employee_code,leave_type,details,start_date,end_date,status) VALUES (?,?,?,?,?,?,?)",rows)
        self.con.execute("INSERT INTO leave_computations VALUES (?,?)",("P",json.dumps({"version":"v1","mode":"working","working_days":7,"working_days_provisional":False})))
        def groups(year,day):
            return {r["key"]:r for r in case_benefits(self.con,"1",year,through=day)}
        g=groups(2026,date(2026,12,7))
        self.assertEqual(g["maternity"]["status"],"needs_review")
        self.con.execute("INSERT INTO leave_computations VALUES (?,?)",("M",json.dumps({"maternity_verified":{"kind":"live","pay":"full"}})))
        g=groups(2026,date(2026,12,7))
        self.assertEqual(g["maternity"]["status"],"ongoing")
        self.assertEqual(len(g["maternity"]["filings"]),1)
        self.assertEqual(g["maternity"]["filings"][0]["calendar_days"],105)
        self.assertEqual(g["maternity"]["filings"][0]["elapsed_calendar_days"],7)
        self.assertNotIn("private reason",str(g))
        self.assertEqual(g["paternity"]["status"],"scheduled")
        self.assertEqual(g["paternity"]["filings"][0]["working_days"],7)
        self.assertEqual(g["allocated_maternity"]["status"],"pending")
        self.assertIsNone(g["allocated_maternity"]["filings"][0]["calendar_days"])
        self.assertEqual(g["study"]["status"],"cancelled")
        self.assertTrue(g["study"]["lifetime"])
        self.assertIsNone(g["study"]["service_obligation"])
        self.assertEqual(g["study"]["filings"][0]["status"],"cancelled")
        self.assertTrue(g["study"]["filings"][0]["historical"])
        self.assertIsNone(g["study"]["filings"][0]["calendar_days"])
        self.assertEqual(g["rehabilitation"]["status"],"recommended")
        self.assertEqual(g["other"]["status"],"as_applicable")
        self.assertEqual(g["vawc"]["annual_context"]["remaining"],10)
        self.assertFalse(g["vawc"]["annual_context"]["verified"])
        self.assertEqual(g["vawc"]["status"],"as_applicable")
        self.assertEqual(groups(2027,date(2027,3,16))["maternity"]["status"],"period_ended")
        self.con.execute("INSERT INTO leave_application_events(reference,action,actor_kind) VALUES ('M','archived','employee')")
        g=groups(2026,date(2026,12,7))
        self.assertEqual(g["maternity"]["status"],"as_applicable")
        self.assertTrue(g["maternity"]["filings"][0]["employee_archived"])
        self.con.execute("INSERT INTO leave_application_events(reference,action,actor_kind) VALUES ('M','restored','employee')")
        self.assertEqual(groups(2026,date(2026,12,7))["maternity"]["status"],"ongoing")
        self.con.execute("UPDATE leave_applications SET status='deferred' WHERE reference='M'")
        g=groups(2026,date(2026,12,7))
        self.assertEqual(g["maternity"]["status"],"as_applicable")
        self.assertEqual(g["maternity"]["filings"][0]["status"],"deferred")
        self.assertTrue(g["maternity"]["filings"][0]["historical"])
        self.assertEqual(self.con.execute("SELECT COUNT(*) FROM leave_credit_entries").fetchone()[0],0)

    def test_conditional_filing_evidence_is_employee_and_year_scoped(self):
        from app.leave_credits import conditional_leave_filings
        self.con.executemany("INSERT INTO leave_applications(employee_code,leave_type,status,updated_at,start_date,end_date) VALUES (?,?,?,?,?,?)",[
            ("1","Solo Parent Leave","approval_recorded","2026-02-01","2026-02-02","2026-02-02"),
            ("1","Solo Parent Leave","cancelled","2026-02-01","2026-02-02","2026-02-02"),
            ("2","Solo Parent Leave","approval_recorded","2026-02-01","2026-02-02","2026-02-02"),
            ("1","Special Emergency (Calamity) Leave","approval_recorded","2025-01-01","2025-01-02","2025-01-02"),
        ])
        self.assertEqual(conditional_leave_filings(self.con,"1",2026),{"solo_parent":1,"emergency":0})
        self.assertEqual(conditional_leave_filings(self.con,"1",2025),{"solo_parent":0,"emergency":1})

    def test_unknown_is_not_zero(self):
        calc=credit_quote(self.con,"1","Vacation Leave",date(2026,12,14),date(2026,12,16),self.calc())
        self.assertIsNone(calc["credit_preview"]["balance"])
        self.assertIsNone(calc["credit_preview"]["projected"])
    def test_projection_and_forced_leave_shared_bucket(self):
        self.con.execute("INSERT INTO leave_credit_entries VALUES (1,'1','vacation',0,18750,'2026-12-04','TEST','2026-12-04 01:00:00')")
        calc=credit_quote(self.con,"1","Mandatory/Forced Leave",date(2026,12,14),date(2026,12,16),self.calc())
        self.assertEqual(calc["credit_preview"]["projected"],15.75)
        self.assertEqual(latest(self.con,"1","vacation",0)["balance"],18.75)
        self.con.execute("INSERT INTO leave_applications VALUES ('1','Vacation Leave','approval_recorded','2026-12-04 02:00:00','2026-12-14','2026-12-14','V')")
        calc=credit_quote(self.con,"1","Vacation Leave",date(2026,12,14),date(2026,12,16),self.calc())
        self.assertIsNone(calc["credit_preview"]["projected"])
        self.assertTrue(calc["credit_preview"]["needs_reconciliation"])
    def test_read_only_reconciliation_preview(self):
        self.con.executescript("""
        DROP TABLE leave_applications;
        CREATE TABLE leave_applications(reference TEXT,employee_code TEXT,leave_type TEXT,status TEXT,updated_at TEXT,start_date TEXT,end_date TEXT);
        CREATE TABLE IF NOT EXISTS leave_computations(reference TEXT,calculation_json TEXT);
        INSERT INTO leave_credit_entries VALUES (1,'1','vacation',0,20000,'2026-12-01','TEST','2026-12-01 08:00:00');
        INSERT INTO leave_applications VALUES ('A','1','Mandatory/Forced Leave','approval_recorded','2026-12-02 08:00:00','2026-12-03','2026-12-03');
        INSERT INTO leave_applications VALUES ('B','1','Vacation Leave','approval_recorded','2026-12-02 09:00:00','2026-12-20','2026-12-20');
        INSERT INTO leave_computations VALUES ('A','{"vl_charge_estimate":1.25,"working_days_provisional":false,"fl_schedule_uncertain":false}');
        """)
        snap=latest(self.con,"1","vacation",0)
        preview=reconciliation_preview(self.con,"1",snap,through=date(2026,12,7))
        self.assertEqual(preview["charge"],1.25)
        self.assertEqual(preview["projected"],18.75)
        self.assertEqual(preview["scheduled"],["B"])
        self.assertEqual(latest(self.con,"1","vacation",0)["balance"],20)
        self.con.execute("UPDATE leave_applications SET updated_at='2026-12-01 08:00:00' WHERE reference='A'")
        preview=reconciliation_preview(self.con,"1",snap,through=date(2026,12,7))
        self.assertIsNone(preview["projected"])
        self.assertEqual(preview["issues"],["A"])
    def test_undo_latest_annual_credit_preserves_history(self):
        from app.leave_credits import CreditUndoInput, undo_credit_in_transaction
        self.con.execute("INSERT INTO leave_credit_entries VALUES (1,'1','special_privilege',2026,3000,'2026-12-07','TEST','2026-12-07 01:00:00')")
        undo_credit_in_transaction(self.con,CreditUndoInput(employee_code="1",year=2026,entry_id=1),1)
        self.assertIsNone(latest(self.con,"1","special_privilege",2026))
        self.assertEqual(self.con.execute("SELECT COUNT(*) FROM leave_credit_entries").fetchone()[0],1)
        self.assertEqual(self.con.execute("SELECT COUNT(*) FROM leave_credit_reversals").fetchone()[0],1)
        from fastapi import HTTPException
        with self.assertRaises(HTTPException):
            undo_credit_in_transaction(self.con,CreditUndoInput(employee_code="1",year=2026,entry_id=1),1)
    def test_optional_adjustment_reference(self):
        payload=CreditInput(employee_code="1",bucket="wellness",year=2026,balance="1",as_of=date(2026,1,1))
        self.assertEqual(payload.reference,"")
        from app.forced_leave import ForcedCertification
        cert=ForcedCertification(employee_code="1",year=2026,as_of=date(2026,1,1),used="1")
        self.assertEqual(cert.reference,"")
    def test_all_annual_balance_limits(self):
        from app.leave_credits import ANNUAL_CAP
        for bucket,limit in ANNUAL_CAP.items():
            with self.subTest(bucket=bucket):
                data=dict(employee_code="1",bucket=bucket,year=2026,as_of=date(2026,1,1))
                self.assertEqual(CreditInput(**data,balance=str(limit)).balance,limit)
                for amount in ("-0.001",str(limit+0.001)):
                    with self.assertRaises(ValidationError):
                        CreditInput(**data,balance=amount)
        for bucket in ("vacation","sick"):
            self.assertEqual(CreditInput(employee_code="1",bucket=bucket,year=0,balance="339.917",as_of=date(2026,1,1)).year,0)

    def test_wellness_cap_and_year(self):
        with self.assertRaises(ValidationError):
            CreditInput(employee_code="1",bucket="wellness",year=2026,balance="6",as_of=date(2026,1,1),reference="TEST")
        with self.assertRaises(ValidationError):
            CreditInput(employee_code="1",bucket="wellness",year=2025,balance="3",as_of=date(2026,1,1),reference="TEST")

if __name__=="__main__":
    unittest.main()
