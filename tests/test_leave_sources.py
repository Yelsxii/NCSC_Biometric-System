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
