"""Synthetic records only; no employee database needed."""
import json
import sqlite3
from datetime import date
from app.leave_adjustment_report import affected_dates, date_ranges, report_rows

def test_dates_and_half_day():
    row={"start_date":"2026-12-04","end_date":"2026-12-08","session":"full","leave_type":"Sick Leave"}
    calc={"mode":"working","working_days_provisional":False,"working_days":2,
          "chargeable_dates":["2026-12-04","2026-12-07"],"verified_utilization_dates":["2026-12-04"]}
    assert affected_dates(row,calc,"utilization_confirmed")==["2026-12-07"]
    assert affected_dates(row,calc,"utilization_voided")==["2026-12-04","2026-12-07"]
    assert affected_dates(row,dict(calc,working_days_provisional=True),"deferred") is None
    assert date_ranges(["2026-12-04","2026-12-07","2026-12-08"])=="Dec 4, 2026; Dec 7-8, 2026"
    assert date_ranges(["2026-12-07"],"am")=="Dec 7, 2026 (AM)"

def test_report_final_corrections_only_and_no_double_count():
    con=sqlite3.connect(":memory:")
    con.row_factory=sqlite3.Row
    con.executescript("""
    CREATE TABLE leave_applications(id INTEGER PRIMARY KEY, reference TEXT, employee_name TEXT, leave_type TEXT, start_date TEXT, end_date TEXT, session TEXT);
    CREATE TABLE leave_computations(reference TEXT, calculation_json TEXT);
    CREATE TABLE leave_application_events(id INTEGER PRIMARY KEY, reference TEXT, action TEXT, created_at TEXT);
    """)
    calc={"mode":"working","working_days_provisional":False,"working_days":3,
          "chargeable_dates":["2026-12-14","2026-12-15","2026-12-16"],"verified_utilization_dates":["2026-12-14","2026-12-15"]}
    for ref,actions in [("A",["record_approved","deferred"]),("B",["cancelled"]),
                        ("C",["record_approved","cancellation_requested"]),
                        ("D",["record_approved","utilization_confirmed","utilization_voided"]),
                        ("E",["record_approved","utilization_confirmed"])]:
        con.execute("INSERT INTO leave_applications(reference,employee_name,leave_type,start_date,end_date,session) VALUES(?,?,'Sick Leave','2026-12-14','2026-12-16','full')",(ref,"Employee "+ref))
        con.execute("INSERT INTO leave_computations VALUES(?,?)",(ref,json.dumps(calc)))
        for action in actions:
            con.execute("INSERT INTO leave_application_events(reference,action,created_at) VALUES(?,?,'2026-12-20 12:00:00')",(ref,action))
    rows=report_rows(con,date(2026,12,1),date(2026,12,31))
    assert [r["employee"] for r in rows]==["Employee A","Employee D","Employee E"]
    assert [r["days"] for r in rows]==[3,3,1]
    assert rows[-1]["dates"]=="Dec 16, 2026"
    con.close()
