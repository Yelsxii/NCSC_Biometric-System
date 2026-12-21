import datetime as dt
from app.live_attendance import live_status

DATE = "2026-11-25"
def at(clock):
    return dt.datetime.fromisoformat(DATE + " " + clock)
def punch(i, clock, **fields):
    return {"id": i, "happened_at": DATE + " " + clock, **fields}
def day(scans=(), activities=(), **fields):
    return {"date": DATE, "scans": list(scans), "activities": list(activities), **fields}

def test_verified_in_and_out():
    d = day([punch(1,"07:30:00",verified_slot="am_in"),punch(2,"12:00:00",verified_slot="am_out"),
             punch(3,"13:00:00",verified_slot="pm_in")])
    assert live_status(d,at("10:00:00"))["status"]=="in"
    assert live_status(d,at("12:30:00"))["status"]=="out"
    assert live_status(d,at("14:00:00"))["status"]=="in"

def test_aja_current_then_return():
    d = day([punch(1,"07:30:00",verified_slot="am_in"),
             punch(2,"09:30:00",activity_type="AJA",work_direction="OUT"),
             punch(3,"10:45:00",activity_type="AJA",work_direction="IN")])
    assert live_status(d,at("10:00:00"))["status"]=="aja"
    assert live_status(d,at("11:00:00"))["status"]=="in"

def test_travel_coverage_expires():
    d = day([punch(1,"07:30:00",verified_slot="am_in")],
            [{"category":"Travel Order","start_at":DATE+" 09:00:00","end_at":DATE+" 11:00:00"}])
    assert live_status(d,at("08:00:00"))["status"]=="in"
    assert live_status(d,at("10:00:00"))["status"]=="travel"
    assert live_status(d,at("12:00:00"))["status"]=="in"

def test_unknown_and_no_entry():
    assert live_status(day([punch(1,"07:30:00")]),at("10:00:00"))["status"]=="review"
    assert live_status(day(),at("10:00:00"))["status"]=="missing"
    assert live_status(day(is_weekend=True),at("10:00:00"))["status"]=="offday"
    assert live_status(day(),at("10:00:00"),"08:00")["label"]=="No entry after start time"
    assert live_status(day(),at("07:00:00"),"08:00")["label"]=="Awaiting time in"


def test_last_update_uses_verified_attendance_action():
    d = day([punch(1,"07:30:00",verified_slot="am_in"),
             punch(2,"12:00:00",verified_slot="am_out"),
             punch(3,"13:00:00",verified_slot="pm_in"),
             punch(4,"17:00:00",verified_slot="pm_out")])
    for now, label, status in (("10:00:00","AM IN","in"),("12:30:00","AM OUT","out"),
                               ("14:00:00","PM IN","in"),("18:00:00","PM OUT","out")):
        result = live_status(d,at(now))
        assert result["last_update"] == label
        assert result["status"] == status
        assert result["at"] is not None

def test_last_update_aja_and_unknown():
    d = day([punch(1,"09:30:00",activity_type="AJA",work_direction="OUT"),
             punch(2,"10:45:00",activity_type="AJA",work_direction="IN")])
    assert live_status(d,at("10:00:00"))["last_update"] == "AJA OUT"
    assert live_status(d,at("11:00:00"))["last_update"] == "AJA IN"
    assert live_status(day([punch(1,"07:30:00")]),at("10:00:00"))["last_update"] == "For review"
    assert live_status(day(),at("10:00:00"))["last_update"] is None

def test_last_update_conflicting_slots_not_guessed():
    d = day([punch(1,"07:30:00",verified_slot="am_in"),
             punch(2,"07:30:00",verified_slot="pm_in")])
    assert live_status(d,at("10:00:00"))["last_update"] == "For review"

def test_last_update_documented_slot_is_not_live_presence():
    d = day(display_slots={"am_in": {"happened_at": DATE+" 07:30:00", "origin":"manual_sheet"}})
    result = live_status(d,at("10:00:00"))
    assert result["last_update"] == "AM IN"
    assert result["status"] == "review"

def test_last_update_travel_without_fabricated_time():
    result = live_status(day(review={"activity_type":"Travel Order"}),at("10:00:00"))
    assert result["last_update"] == "Travel Order"
    assert result["at"] is None


def test_documented_leave_is_a_live_status_without_fabricated_punch():
    for label in ("MANDATORY FORCED LEAVE", "SICK LEAVE", "WELLNESS LEAVE", "VACATION LEAVE", "CTO", "COMPENSATORY TIME OFF"):
        d = day(leave_status=label, manual_source={"notes": [label]})
        result = live_status(d, at("10:00:00"))
        assert result["status"] == "leave"
        assert result["label"] == label
        assert result["at"] is None and result["last_update"] is None


def test_documented_special_order_is_not_generic_review():
    for label in ("SO No. RO 1 2026-12-01", "S.O. NUMBER 123", "SPECIAL ORDER 123"):
        d = day(documented_status=label, manual_source={"notes": [label]})
        result = live_status(d, at("10:00:00"))
        assert result["status"] == "special_order"
        assert result["label"] == "Special Order"
        assert label in result["reason"]
        assert result["at"] is None and result["last_update"] is None


def test_unresolved_notes_are_not_promoted_to_full_day_live_status():
    note = "MANDATORY FORCED LEAVE"
    base = {"manual_source": {"notes": [note]}, "leave_status": note}
    for fields in ({"remark_issues": ["Source conflict"]}, {"source_conflicts": ["order"]},
                   {"is_future": True}, {"date": "2026-11-26"},
                   {"documented_status": "SPECIAL ORDER 123"}, {"has_attendance_entries": True}):
        d = {**day(**base), **fields}
        assert live_status(d, at("10:00:00"))["status"] == "review"
    assert live_status(day(manual_source={"notes": ["ABSENT"]}, documented_status="ABSENT"), at("10:00:00"))["status"] == "review"
    assert live_status(day(manual_source={"notes": ["Unknown note"]}), at("10:00:00"))["status"] == "review"
    assert live_status(day(is_weekend=True, **base), at("10:00:00"))["status"] == "offday"
    d = day([punch(1,"07:30:00",verified_slot="am_in")], **base)
    assert live_status(d,at("10:00:00"))["status"] == "in"

def test_portal_filing_live_is_distinct_from_punches():
    record = dict(state="scheduled",actual=False,departure="09:00",return_time="11:00")
    d = day(aja_filing_records=[record])
    assert live_status(d,at("10:00:00"))["label"]=="Scheduled AJA"
    assert live_status(d,at("12:00:00"))["label"]=="AJA Awaiting Completion"
    record = dict(record,state="verified",actual=True)
    d = day(aja_filing_records=[record])
    result = live_status(d,at("12:00:00"))
    assert result["label"]=="AJA Completed" and result["at"] is None
    d = day([punch(1,"11:30:00",verified_slot="pm_in")],aja_filing_records=[record])
    assert live_status(d,at("12:00:00"))["status"]=="in"
    assert live_status(day(aja_filing_records=[dict(record,state="pending_authorization",actual=False)]),at("10:00:00"))["status"]=="missing"
