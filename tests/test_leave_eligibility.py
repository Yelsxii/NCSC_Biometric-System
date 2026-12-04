"""Employment-category rules for the NCSC leave filing pilot."""
import sqlite3
import unittest
from datetime import date
from fastapi import HTTPException
from pydantic import ValidationError
from app.leave_management import allowed_leave_types, check_filing_eligibility, LeaveInput
from app.leave_computation import compute_period, validate_new_request

class LeaveEligibilityTests(unittest.TestCase):
    def test_category_policy(self):
        self.assertIn("Vacation Leave",allowed_leave_types("Permanent"))
        self.assertIn("Wellness Leave",allowed_leave_types("Permanent"))
        self.assertEqual(allowed_leave_types("COS"),["Wellness Leave"])
        for category in ("GIP","OJT",None,""):
            self.assertEqual(allowed_leave_types(category),[])

    def test_server_category_guard(self):
        with sqlite3.connect(":memory:") as con:
            con.execute("CREATE TABLE employee_profiles(employee_code TEXT, employment_type TEXT)")
            con.executemany("INSERT INTO employee_profiles VALUES (?,?)",[("1","COS"),("2","GIP"),("3","OJT"),("4","Permanent")])
            self.assertEqual(check_filing_eligibility(con,"1","Wellness Leave"),"COS")
            for code,kind in [("1","Vacation Leave"),("1","Others"),("2","Wellness Leave"),("3","Sick Leave"),("missing","Wellness Leave")]:
                with self.assertRaises(HTTPException) as exc:
                    check_filing_eligibility(con,code,kind)
                self.assertEqual(exc.exception.status_code,403)

    def test_wellness_form_mapping_and_commutation(self):
        args=dict(start_date="2026-12-14",end_date="2026-12-16")
        request=LeaveInput(leave_type="Others",details="Wellness Leave",**args)
        self.assertEqual(request.leave_type,"Wellness Leave")
        with self.assertRaises(ValidationError):
            LeaveInput(leave_type="Wellness Leave",commutation="requested",**args)

    def test_wellness_duration(self):
        start=date(2026,12,14)
        for end,valid in [(date(2026,12,16),True),(date(2026,12,17),False)]:
            calc=compute_period("Wellness Leave",start,end)
            if valid:
                validate_new_request("Wellness Leave",start,end,"full",calc,filed_on=date(2026,12,4))
            else:
                with self.assertRaises(ValueError):
                    validate_new_request("Wellness Leave",start,end,"full",calc,filed_on=date(2026,12,4))
if __name__=="__main__":
    unittest.main()
