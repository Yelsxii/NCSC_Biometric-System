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

    def test_employee_session_exposes_filing_permissions(self):
        from app.employee_portal import employee_session_payload
        identity = dict(name="Test Employee", position="Test", department="Test",
                        employment_type="COS", allowed_leave_types=["Wellness Leave"],
                        has_leave_history=False, id=123, employee_code="123")
        response = employee_session_payload(identity,"test-token")
        self.assertEqual(response["allowed_leave_types"],["Wellness Leave"])
        self.assertEqual(response["employment_type"],"COS")
        self.assertFalse(response["has_leave_history"])
        self.assertNotIn("id",response)
        self.assertNotIn("employee_code",response)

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

    def test_optional_wellness_purpose(self):
        args=dict(leave_type="Wellness Leave",start_date="2026-12-14",end_date="2026-12-16")
        self.assertEqual(LeaveInput(**args).details,"")
        self.assertEqual(LeaveInput(**args,details="Personal wellness").details,"Personal wellness")

    def test_optional_notes_for_leaves_without_form_text_slots(self):
        args=dict(start_date="2026-12-14",end_date="2026-12-14")
        for kind in ("Mandatory/Forced Leave","Paternity Leave","Solo Parent Leave",
                     "Study Leave","Rehabilitation Privilege",
                     "Adoption Leave"):
            with self.subTest(kind=kind):
                options={"detail_option":"Completion of Master's Degree"} if kind=="Study Leave" else {}
                if kind=="Paternity Leave":
                    options.update(paternity_delivery=1,paternity_date="2026-12-14")
                if kind=="Rehabilitation Privilege":
                    options.update(rehabilitation_accident_date="2025-12-14")
                self.assertEqual(LeaveInput(leave_type=kind,**args,**options).details,"")
                self.assertEqual(LeaveInput(leave_type=kind,details="Optional note",**args,**options).details,"Optional note")
        self.assertEqual(LeaveInput(leave_type="10-Day VAWC Leave",**args).details,"")
        with self.assertRaises(ValidationError):
            LeaveInput(leave_type="10-Day VAWC Leave",details="Confidential test note",**args)
        with self.assertRaises(ValidationError):
            LeaveInput(leave_type="Solo Parent Leave",details="x"*501,**args)
        with self.assertRaises(ValidationError):
            LeaveInput(leave_type="Others",**args)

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
