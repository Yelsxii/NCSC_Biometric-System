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
