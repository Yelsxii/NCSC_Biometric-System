"""Deterministic holiday synchronization tests. No live network calls."""
from contextlib import closing
from datetime import date

from app.db import connect
from app.holiday_sync import annual_dates, index_rows, one_day, save_candidate, status_view
from app.leave_computation import compute_from_calendar

def record(day, name="Special non-working day", scope="national", identifier="test-1"):
    return {"id":identifier,"proclamation":"Proclamation No. 9999, s. 2027",
            "title":"Test declaration","scope":scope,"dates":{day:name},
            "source_url":"https://lawphil.net/executive/proc/proc2027/proc_9999_2027.html","target_year":None}

def test_single_date_and_geographic_scope():
    assert one_day("Declaring Monday, 20 March 2028, a Regular Holiday Throughout the Country, in Observance of Eid'l Fitr")==("2028-03-20","Eid'l Fitr",True)
    assert one_day("Declaring Monday, 20 March 2028, a Special (Non-Working) Day in the Province of La Union")==("2028-03-20","Special non-working day",False)
    assert one_day("Declaring Monday, 20 March 2028, a Special (Working) Day Throughout the Country") is None
    assert one_day("Declaring Tuesday, 20 March 2028, a Regular Holiday Throughout the Country") is None
    assert one_day("Declaring 20-21 March 2028 as Special (Non-Working) Days Throughout the Country") is None
    html="<table><tr><td>Proclamation No. 9999</td><td>March 1, 2028</td><td>Declaring Monday, 20 March 2028, a Regular Holiday Throughout the Country</td></tr></table>"
    assert one_day(index_rows(html)["9999"])[2] is True

def annual_fixture():
    return """<html><body>PROCLAMATION NO. 9999
    DECLARING THE REGULAR HOLIDAYS AND SPECIAL (NON-WORKING) DAYS FOR THE YEAR 2028
    Section 1. A. Regular Holidays
    New Year's Day - 1 January
    Maundy Thursday - 13 April
    Good Friday - 14 April
    Araw ng Kagitingan - 9 April
    Labor Day - 1 May
    Independence Day - 12 June
    National Heroes Day - 28 August
    Bonifacio Day - 30 November
    Christmas Day - 25 December
    Rizal Day - 30 December
    B. Special (Non-Working) Days
    Ninoy Aquino Day - 21 August
    All Saints' Day - 1 November
    Immaculate Conception - 8 December
    Last Day of the Year - 31 December
    C. Special (Working) Day
    EDSA Anniversary - 25 February
    D. Additional Special (Non-Working) Days
    Chinese New Year - 26 January
    Black Saturday - 15 April
    All Souls' Day - 2 November
    Christmas Eve - 24 December
    Section 2. Separate proclamations will be issued for movable holidays.</body></html>"""

def test_annual_list_requires_complete_explicit_classification():
    dates=annual_dates(annual_fixture(),2028,"9999")
    assert len(dates)==18
    assert dates["2028-01-01"]=="New Year's Day"
    assert "2028-02-25" not in dates
    assert annual_dates(annual_fixture().replace("D. Additional Special (Non-Working) Days",""),2028,"9999") is None
    assert annual_dates(annual_fixture().replace("Christmas Day - 25 December",""),2028,"9999") is None
    assert annual_dates(annual_fixture(),2028,"9998") is None

def test_sync_persistence_review_and_calendar_precedence(admin):
    with closing(connect()) as con,con:
        today=date(2026,12,11)
        national=record("2026-12-14")
        save_candidate(con,national,True,today)
        save_candidate(con,national,True,today)
        local=record("2026-12-15",scope="local",identifier="test-2")
        save_candidate(con,local,True,today)
        save_candidate(con,record("2026-12-16",identifier="test-3"),False,today)
        save_candidate(con,record("2026-12-10",identifier="test-4"),True,today)
        assert con.execute("SELECT count(*) FROM holiday_sync_dates").fetchone()[0]==1
        assert {r["id"] for r in status_view(con)["review"]}=={"test-2","test-3","test-4"}
        calc=compute_from_calendar(con,"Sick Leave",date(2026,12,14),date(2026,12,15),"full")
        assert calc["working_days"]==1
        assert calc["excluded_holidays"]==["2026-12-14"]
        actor=con.execute("SELECT id FROM users WHERE role='admin'").fetchone()[0]
        con.execute("INSERT INTO attendance_calendar(attendance_date,holiday_name,updated_by) VALUES(?,?,?)",("2026-12-14","",actor))
        calc=compute_from_calendar(con,"Sick Leave",date(2026,12,14),date(2026,12,15),"full")
        assert calc["working_days"]==2

def test_announced_future_year_is_not_final_certification(admin):
    with closing(connect()) as con,con:
        dates=annual_dates(annual_fixture(),2028,"9999")
        item=record("2028-01-01",identifier="annual")
        item["dates"]=dates
        item["target_year"]=2028
        save_candidate(con,item,True,date(2026,12,11))
        calc=compute_from_calendar(con,"Vacation Leave",date(2028,2,25),date(2028,2,25),"full")
        assert calc["working_days"]==1
        assert calc["working_days_provisional"]
        assert con.execute("SELECT 1 FROM holiday_sync_years WHERE year=2028").fetchone()
