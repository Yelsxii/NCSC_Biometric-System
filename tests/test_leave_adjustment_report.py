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


def test_report_build_cache_refreshes_rows_and_assets(monkeypatch,tmp_path):
    import app.leave_adjustment_report as report
    template=tmp_path/"blank.pdf"
    regular=tmp_path/"GOTHIC.TTF"
    bold=tmp_path/"GOTHICB.TTF"
    for path in (template,regular,bold): path.write_bytes(b"synthetic")
    monkeypatch.setenv("LEAVE_REPORT_GOTHIC_FONT",str(regular))
    monkeypatch.setenv("LEAVE_REPORT_GOTHIC_BOLD_FONT",str(bold))
    class Connection:
        def close(self): pass
    monkeypatch.setattr(report,"connect",Connection)
    state=[{"employee":"Test employee","days":1}]
    monkeypatch.setattr(report,"report_rows",lambda con,start,end:list(state))
    from functools import lru_cache
    calls=[]
    @lru_cache(maxsize=16)
    def render(start,end,snapshot,assets):
        calls.append((snapshot,assets))
        return str(len(calls)).encode()
    monkeypatch.setattr(report,"_cached_report",render)
    start=end=date(2026,12,9)
    assert report.build_report(start,end,tmp_path)==b"1"
    assert report.build_report(start,end,tmp_path)==b"1"
    state[0]["days"]=2
    assert report.build_report(start,end,tmp_path)==b"2"
    template.write_bytes(b"changed asset")
    assert report.build_report(start,end,tmp_path)==b"3"
    assert len(calls)==3


def test_vawc_adjustment_report_is_neutral_and_only_lists_affected_dates():
    con=sqlite3.connect(":memory:")
    con.row_factory=sqlite3.Row
    con.executescript("""
        CREATE TABLE leave_applications(id INTEGER PRIMARY KEY, reference TEXT, employee_name TEXT, leave_type TEXT, start_date TEXT, end_date TEXT, session TEXT);
        CREATE TABLE leave_computations(reference TEXT, calculation_json TEXT);
        CREATE TABLE leave_application_events(id INTEGER PRIMARY KEY, reference TEXT, action TEXT, created_at TEXT);
    """)
    calc=dict(mode="working",working_days_provisional=False,working_days=3,
              chargeable_dates=["2026-12-14","2026-12-15","2026-12-16"],
              verified_utilization_dates=["2026-12-14","2026-12-15"],
              vawc_entitlement_verified=True)
    for ref,actions in [("A",["record_approved","utilization_confirmed"]),
                        ("B",["record_approved","utilization_confirmed","utilization_voided"]),
                        ("C",["record_approved","deferred"])]:
        con.execute("INSERT INTO leave_applications(reference,employee_name,leave_type,start_date,end_date,session) VALUES(?,?,'10-Day VAWC Leave','2026-12-14','2026-12-16','full')",(ref,"Fictional "+ref))
        con.execute("INSERT INTO leave_computations VALUES(?,?)",(ref,json.dumps(calc)))
        for action in actions:
            con.execute("INSERT INTO leave_application_events(reference,action,created_at) VALUES(?,?,'2026-12-20 12:00:00')",(ref,action))
    rows=report_rows(con,date(2026,12,1),date(2026,12,31))
    assert [r["type"] for r in rows]==["Leave"]*3
    assert [r["days"] for r in rows]==[1,3,3]
    assert rows[0]["dates"]=="Dec 16, 2026"
    assert rows[1]["dates"]=="Dec 14-16, 2026"
    con.execute("UPDATE leave_application_events SET created_at='2026-11-30 01:00:00' WHERE reference='B' AND action='utilization_confirmed'")
    rows=report_rows(con,date(2026,12,1),date(2026,12,31))
    assert rows[1]["days"]==2
    assert rows[1]["dates"]=="Dec 14-15, 2026"
    earlier=report_rows(con,date(2026,11,1),date(2026,11,30))
    assert len(earlier)==1 and earlier[0]["type"]=="Leave" and earlier[0]["days"]==1
    assert "VAWC" not in json.dumps(rows)
    con.close()
