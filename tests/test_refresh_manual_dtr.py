"""Synthetic regression cases for refreshing an existing private DTR snapshot."""
from app.refresh_manual_dtr import safe_merge, parsed_person

SOURCE = {"id": "fixture", "title": "Synthetic DTR"}


def row(number, date, times):
    return {"row": number, "values": [date, "", *times]}


def person(rows):
    return {"key": "fixture", "name": "Example Person", "sheet": "EXAMPLE", "rows": rows}


def test_filling_a_canonical_row_does_not_leave_conflicting_old_duplicates():
    a = row(7, "2026-11-06", ["08:00", None, None, None])
    b = {**a, "row": 8}
    new = row(7, "2026-11-06", ["08:00", "12:00", "13:00", "17:00"])
    merged, held = safe_merge(SOURCE, person([a, b]), person([new]))
    assert held == 0
    assert merged["rows"] == [new]
    parsed = parsed_person(SOURCE, merged)["rows"]
    assert parsed[0]["source_row"] == 7
    assert parsed[0]["data"]["times"]["pm_out"] == "17:00:00"


def test_conflicting_date_does_not_block_other_new_dates():
    a = row(7, "2026-11-06", ["08:00", None, None, None])
    conflict = row(7, "2026-11-06", ["09:00", "12:00", "13:00", "17:00"])
    valid = row(10, "2026-11-09", ["08:00", "12:00", "13:00", "17:00"])
    merged, held = safe_merge(SOURCE, person([a]), person([conflict, valid]))
    assert held == 1
    assert merged["rows"] == [a, valid]


def test_moved_source_date_with_changes_is_held():
    a = row(7, "2026-11-06", ["08:00", None, None, None])
    moved = row(8, "2026-11-06", ["08:00", "12:00", "13:00", "17:00"])
    merged, held = safe_merge(SOURCE, person([a]), person([moved]))
    assert held == 1
    assert merged["rows"] == [a]


def test_skipped_old_invalid_row_cannot_reintroduce_duplicate_date():
    old = row(7, "2026-11-06", ["08:00", "07:00", None, None])
    new = row(8, "2026-11-06", ["08:00", "12:00", "13:00", "17:00"])
    other = row(9, "2026-11-09", ["08:00", "12:00", "13:00", "17:00"])
    merged, held = safe_merge(SOURCE, person([old]), person([new, other]))
    assert held == 1
    assert merged["rows"] == [old, other]
    assert len(parsed_person(SOURCE, merged)["rows"]) == 1

def test_individual_dtr_with_blank_date_header_is_read():
    from app.refresh_manual_dtr import read_person

    class Sheet:
        title = "SYNTHETIC_DTR"

        def iter_rows(self, min_row, max_col, values_only, max_row=None):
            if min_row == 1:
                rows = [
                    ["DAILY TIME RECORDS"],
                    [],
                    ["NAME:", "Synthetic Employee"],
                    ["MONTH:", "November 2026"],
                    [],
                    [" ", "DAY", "AM TIME-IN", "AM TIME-OUT", "PM TIME-IN", "PM TIME-OUT"],
                ]
            else:
                rows = [["2026-11-27", "Friday", "08:00", "12:00", "13:00", "17:00"]]
            return iter(tuple(row + [None] * (max_col - len(row))) for row in rows)

    person = read_person(Sheet(), None, "2026-12-01")
    assert person["name"] == "Synthetic Employee"
    assert person["rows"][0]["row"] == 7
    assert parsed_person(SOURCE, person)["rows"][0]["data"]["times"]["pm_out"] == "17:00:00"

def test_apply_imports_database_without_waiting_for_worker(admin, tmp_path, monkeypatch):
    import json
    from contextlib import closing
    from openpyxl import Workbook
    from app.db import connect
    from app.refresh_manual_dtr import refresh_snapshot, audit_recent

    with closing(connect()) as con, con:
        con.execute("INSERT INTO employees(employee_code,display_name,name_source) VALUES('001','Example Person','device')")
    target = tmp_path / "manual.json"
    target.write_text(json.dumps({"format": "ncsc-manual-dtr-v1", "source": SOURCE,
        "people": [person([row(7, "2026-11-06", ["08:00", None, None, None])])]}), encoding="utf-8")
    monkeypatch.setenv("MANUAL_DTR_SOURCE_PATH", str(target))
    monkeypatch.setenv("MANUAL_DTR_SYNC_ENABLED", "true")
    book = Workbook()
    sheet = book.active
    sheet.title = "EXAMPLE"
    sheet["A1"] = "DAILY TIME RECORDS"
    sheet["A3"] = "NAME:"
    sheet["B3"] = "Example Person"
    for i, label in enumerate(("DATE", "DAY", "AM TIME-IN", "AM TIME-OUT", "PM TIME-IN", "PM TIME-OUT"), 1):
        sheet.cell(row=6, column=i, value=label)
    for i, value in enumerate(("2026-11-06", "Friday", "08:00", "12:00", "13:00", "17:00"), 1):
        sheet.cell(row=7, column=i, value=value)
    workbook = tmp_path / "fixture.xlsx"
    book.save(workbook)
    book.close()
    preview = refresh_snapshot(workbook)
    assert preview["database_preview"]["new"] == 1 and not preview["applied"]
    applied = refresh_snapshot(workbook, apply=True)
    assert applied["applied"] and applied["database_after"]["new"] == 0
    with closing(connect()) as con:
        saved = json.loads(con.execute("SELECT normalized_json FROM manual_dtr_entries WHERE employee_code='001'").fetchone()[0])
        assert saved["times"]["pm_out"] == "17:00:00"
    assert refresh_snapshot(workbook, apply=True)["database_after"]["new"] == 0


def test_live_export_setting_cannot_accept_arbitrary_url(monkeypatch):
    import pytest
    from app.refresh_manual_dtr import live_workbook
    monkeypatch.setenv("MANUAL_DTR_GOOGLE_SHEET_ID", "https://example.invalid/file")
    with pytest.raises(ValueError, match="authorized Google Sheet ID"):
        live_workbook()

def test_live_export_accepts_real_xlsx_and_rejects_login_html(monkeypatch):
    from io import BytesIO
    from openpyxl import Workbook, load_workbook
    import pytest
    from app.refresh_manual_dtr import live_workbook

    monkeypatch.setenv("MANUAL_DTR_GOOGLE_SHEET_ID", "synthetic_sheet_identifier_123456")
    buffer = BytesIO()
    book = Workbook()
    book.active["A1"] = "Synthetic DTR"
    book.save(buffer)
    book.close()
    payload = buffer.getvalue()
    monkeypatch.setattr("app.refresh_manual_dtr.urllib.request.urlopen",
                        lambda *args, **kwargs: BytesIO(payload))
    result = load_workbook(live_workbook(), read_only=True)
    try:
        assert result.active["A1"].value == "Synthetic DTR"
    finally:
        result.close()
    monkeypatch.setattr("app.refresh_manual_dtr.urllib.request.urlopen",
                        lambda *args, **kwargs: BytesIO(b"<html>Sign in</html>"))
    with pytest.raises(ValueError, match="did not return an XLSX workbook"):
        live_workbook()

