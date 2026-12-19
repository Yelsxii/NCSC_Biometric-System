"""Vacation leave rules: conditional guidance, not automatic entitlement."""
import unittest
from datetime import date
from pydantic import ValidationError
from app.leave_computation import compute_period, validate_new_request
from app.leave_management import LeaveInput

class VacationLeaveTests(unittest.TestCase):
    def quote(self,start,end,location="Within the Philippines",filed=date(2026,12,4)):
        calc=compute_period("Vacation Leave",start,end)
        return validate_new_request("Vacation Leave",start,end,"full",calc,location,filed_on=filed)

    def test_ordinary_domestic(self):
        calc=self.quote(date(2026,12,14),date(2026,12,16))
        self.assertEqual(calc["working_days"],3)
        self.assertFalse(calc["warnings"])

    def test_short_notice_is_advisory(self):
        calc=self.quote(date(2026,12,7),date(2026,12,7))
        self.assertTrue(any("five days" in w for w in calc["warnings"]))
        self.assertEqual(calc["working_days"],1)

    def test_foreign_travel(self):
        calc=self.quote(date(2026,12,14),date(2026,12,16),"Abroad")
        self.assertTrue(any("travel authority" in w for w in calc["warnings"]))
        with self.assertRaises(ValidationError):
            LeaveInput(leave_type="Vacation Leave",start_date="2026-12-14",end_date="2026-12-16",detail_option="Abroad",details=" ")
        LeaveInput(leave_type="Vacation Leave",start_date="2026-12-14",end_date="2026-12-16",detail_option="Abroad",details="Japan")
        with self.assertRaises(ValidationError):
            LeaveInput(leave_type="Vacation Leave",start_date="2026-12-14",end_date="2026-12-16",detail_option="Within the Philippines")
        LeaveInput(leave_type="Vacation Leave",start_date="2026-12-14",end_date="2026-12-16",detail_option="Within the Philippines",details="Test Town")

    def test_clearance_threshold(self):
        start=date(2026,12,14)
        for end,required in [(date(2027,1,11),False),(date(2027,1,12),True)]:
            calc=self.quote(start,end)
            self.assertEqual(any("Submit clearance" in w for w in calc["warnings"]),required)

if __name__=="__main__":
    unittest.main()
