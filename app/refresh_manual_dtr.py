"""Refresh the private local manual-DTR snapshot from an authorized XLSX export.

Run from the project root with the website stopped. Preview by default.
No source workbook, employee records, or Google credentials belong in Git.
"""
from __future__ import annotations

import argparse
import datetime as dt
import hashlib
import json
import os
from pathlib import Path
import shutil
import tempfile
import re
import urllib.request
from contextlib import closing

from dotenv import load_dotenv

from app.manual_dtr import (
    SLOT_KEYS, automatic_mapping, date_value, identity, local_source_path,
    parse_package, preview_package, sync_local_source, raw_source_enabled, future_schedule_note,
)


def cell_value(value):
    if isinstance(value, dt.datetime):
        from openpyxl.utils.datetime import to_excel
        return to_excel(value)
    if isinstance(value, dt.date):
        return value.isoformat()
    if isinstance(value, dt.time):
        return (value.hour * 3600 + value.minute * 60 + value.second
                + value.microsecond / 1_000_000) / 86400
    if isinstance(value, dt.timedelta):
        return value.total_seconds() / 86400
    return value


def row_date(value, epoch):
    if isinstance(value, dt.datetime):
        return value.date().isoformat()
    if isinstance(value, dt.date):
        return value.isoformat()
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        from openpyxl.utils.datetime import from_excel
        converted = from_excel(value, epoch)
        if isinstance(converted, dt.datetime):
            return converted.date().isoformat()
    return date_value(value)


def read_person(sheet, epoch, today):
    """Only individual DTR tabs with the expected field layout, never print forms."""
    head = list(sheet.iter_rows(min_row=1, max_row=6, max_col=15, values_only=True))
    if len(head) != 6 or str(head[2][0] or "").strip().upper().rstrip(":") != "NAME":
        return None
    name = " ".join(str(head[2][1] or "").split())
    labels = ["".join(str(v or "").upper().split()) for v in head[5][:6]]
    expected = ["DATE", "DAY", "AMTIME-IN", "AMTIME-OUT", "PMTIME-IN", "PMTIME-OUT"]
    normalized = [s.replace("-", "") for s in labels]
    required = [s.replace("-", "") for s in expected]
    # Some genuine individual DTR tabs have a blank A6 rather than DATE.
    # Accept only the exact remaining five headings and the DTR title;
    # actual source dates must still pass row_date() below.
    blank_date_header = (
        normalized[0] == ""
        and str(head[0][0] or "").strip().upper() == "DAILY TIME RECORDS"
        and normalized[1:] == required[1:]
    )
    if not name or (normalized != required and not blank_date_header):
        return None
    rows = []
    scheduled = []
    for index, raw in enumerate(sheet.iter_rows(min_row=7, max_col=15, values_only=True), 7):
        if not any(v is not None and v != "" for v in raw[2:6] + raw[12:15]):
            continue
        try:
            day = row_date(raw[0], epoch)
        except (ValueError, TypeError, OverflowError):
            continue
        if day > today:
            note = future_schedule_note(raw)
            if note:
                # Store only the documented schedule note, not future clock or formula values.
                scheduled.append({'row': index, 'values': [day, str(raw[1] or ''), note]})
            continue
        values = [day, *[cell_value(v) for v in raw[1:]]]
        rows.append({"row": index, "values": values})
    if blank_date_header and not rows and not scheduled:
        return None
    key = "xlsx-" + hashlib.sha256(sheet.title.encode("utf-8")).hexdigest()[:24]
    result = {"key": key, "name": name, "sheet": sheet.title, "rows": rows}
    if scheduled:
        result["scheduled_rows"] = scheduled
    return result


def encoded(packet):
    return json.dumps(packet, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


def parsed_person(source, person):
    return parse_package(encoded({"format": "ncsc-manual-dtr-v1", "source": source,
                                 "people": [person]}))["groups"][0]


def raw_date(row):
    try:
        return date_value(row["values"][0])
    except (ValueError, TypeError, OverflowError, KeyError, IndexError):
        return None


def raw_values(row):
    values = row["values"]
    return values + [None] * (15 - len(values))


def safe_merge(source, old, new):
    """Preserve old source identity and historical values; isolate conflicting dates."""
    prior = parsed_person(source, old)
    incoming = parsed_person(source, new)
    by_date = {r["date"]: r for r in prior["rows"]}
    old_raw = {r["row"]: r for r in old["rows"]}
    # A malformed old row-number collision must never be silently discarded.
    if len(old_raw) != len(old["rows"]):
        return old, len(incoming["rows"])
    conflicts = 0
    for r in incoming["rows"]:
        day, number = r["date"], r["source_row"]
        previous = by_date.get(day)
        same_date = [item for item in old_raw.values() if raw_date(item) == day]
        if previous:
            before, after = previous["data"], r["data"]
            if before == after:
                continue
            if previous["source_row"] != number:
                conflicts += 1
                continue
            if any(before["times"].get(k) and before["times"][k] != after["times"].get(k)
                   for k in SLOT_KEYS) or not set(before["notes"]).issubset(after["notes"]):
                conflicts += 1
                continue
            if any(before.get(k) not in (None, "") and before[k] != after.get(k)
                   for k in ("aja", "reported_total", "reported_ut", "reported_ot", "reported_status")):
                conflicts += 1
                continue
        if number in old_raw and raw_date(old_raw[number]) != day:
            conflicts += 1
            continue
        # The parser permits identical duplicate rows in the old snapshot. If
        # only the canonical row is updated, those duplicates would turn into
        # conflicting dates. Remove only exact duplicates of that old canonical
        # record; keep its original row number for database provenance.
        redundant = set()
        if previous:
            redundant = {item["row"] for item in same_date
                         if item["row"] != number and
                         raw_values(item) == raw_values(previous["original"])}
        proposed = [item for item in same_date
                    if item["row"] != number and item["row"] not in redundant]
        proposed.append(r["original"])
        proposed.sort(key=lambda item: item["row"])
        # Validate this single date before changing the snapshot. Old raw rows
        # that were skipped by the parser can otherwise reintroduce a collision.
        try:
            checked = parsed_person(source, {**old, "rows": proposed})
        except ValueError:
            conflicts += 1
            continue
        if len(checked["rows"]) != 1 or checked["rows"][0]["source_row"] != number or checked["rows"][0]["data"] != r["data"]:
            conflicts += 1
            continue
        for duplicate in redundant:
            old_raw.pop(duplicate)
        old_raw[number] = r["original"]
    merged = {**old, "rows": sorted(old_raw.values(), key=lambda item: item["row"])}
    # Final per-tab guard: leave the original untouched if any remaining
    # historical anomaly prevents the combined package from parsing.
    try:
        parsed_person(source, merged)
    except ValueError:
        return old, len(incoming["rows"])
    return merged, conflicts


def refresh_snapshot(workbook_path, apply=False):
    """Preview or install an XLSX without changing raw punches or HR reviews."""
    from openpyxl import load_workbook
    if apply and not raw_source_enabled():
        raise ValueError("Manual DTR backfill is disabled.")
    target = local_source_path()
    raw = target.read_bytes()
    old = json.loads(raw.decode("utf-8-sig"))
    parse_package(raw)
    source = old["source"]
    today = dt.datetime.now(dt.timezone(dt.timedelta(hours=8))).date().isoformat()
    workbook = load_workbook(workbook_path, read_only=True, data_only=True)
    candidates = []
    try:
        for sheet in workbook.worksheets:
            if sheet.sheet_state != "visible":
                continue
            person = read_person(sheet, workbook.epoch, today)
            if person:
                candidates.append(person)
    finally:
        workbook.close()
    if not candidates:
        raise ValueError("No individual DTR tabs with the expected header were found.")
    candidate_packet = {"format": "ncsc-manual-dtr-v1", "source": source, "people": []}
    bad_tabs = 0
    for p in candidates:
        try:
            parsed_person(source, p)
            candidate_packet["people"].append(p)
        except ValueError:
            bad_tabs += 1
    if not candidate_packet["people"]:
        raise ValueError("No valid individual DTR tabs found.")
    candidates_parsed = parse_package(encoded(candidate_packet))
    mapping = automatic_mapping(candidates_parsed)
    old_people = list(old["people"])
    counts = {"matched_tabs": len(mapping), "new_tabs": 0, "updated_tabs": 0,
              "unmatched_tabs": len(candidates) - bad_tabs - len(mapping),
              "invalid_tabs": bad_tabs, "held_conflicting_rows": 0, "held_tabs": []}
    for person in candidate_packet["people"]:
        if person["key"] not in mapping:
            continue
        matches = [i for i, p in enumerate(old_people)
                   if p.get("sheet") == person["sheet"] and identity(p["name"]) == identity(person["name"])]
        if not matches:
            matches = [i for i, p in enumerate(old_people)
                       if identity(p["name"]) == identity(person["name"])]
            if matches:
                # Do not silently assign a source row to another or renamed tab.
                counts["held_conflicting_rows"] += len(person["rows"])
                continue
            # A different name on an existing source tab is never auto-assigned.
            if any(p.get("sheet") == person["sheet"] for p in old_people):
                counts["held_conflicting_rows"] += len(person["rows"])
                continue
            old_people.append(person)
            counts["new_tabs"] += 1
            continue
        if len(matches) != 1:
            counts["held_conflicting_rows"] += len(person["rows"])
            continue
        i = matches[0]
        merged, conflicts = safe_merge(source, old_people[i], person)
        # A successful, identity-matched Sheet refresh replaces only its upcoming
        # schedule list. Removed/changed plans must not survive as stale attendance.
        merged = {**merged}
        merged.pop('scheduled_rows', None)
        if person.get('scheduled_rows'):
            merged['scheduled_rows'] = person['scheduled_rows']
        old_people[i] = merged
        counts["held_conflicting_rows"] += conflicts
        if conflicts:
            counts["held_tabs"].append({"sheet": person["sheet"], "rows": conflicts})
        counts["updated_tabs"] += 1
    counts["scheduled_days"] = sum(len(p.get("scheduled_rows", [])) for p in old_people)
    new = {**old, "people": old_people}
    data = encoded(new)
    packet = parse_package(data)
    final_mapping = automatic_mapping(packet)
    result = preview_package(packet, final_mapping, fill_missing=True)
    report = {"refresh": counts, "database_preview": result["counts"],
              "matched_employees": len(set(final_mapping.values())),
              "snapshot_changed": data != raw, "applied": False}
    if not apply:
        return report
    if not mapping:
        raise ValueError("No exact employee matches; source left unchanged.")
    if target.read_bytes() != raw:
        raise ValueError("Snapshot changed during the refresh; rerun the preview.")
    if data != raw:
        stamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S-%f")
        backup = target.with_name(target.name + "." + stamp + ".bak")
        shutil.copy2(target, backup)
        fd, tmp = tempfile.mkstemp(prefix=".manual-dtr-", suffix=".tmp", dir=target.parent)
        try:
            with os.fdopen(fd, "wb") as stream:
                stream.write(data)
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(tmp, target)
        finally:
            if os.path.exists(tmp):
                os.unlink(tmp)
    # Reconcile synchronously, even if the snapshot had already been installed.
    # A successful snapshot write alone does not prove database import.
    report["database_import"] = sync_local_source(skip_roster=True)
    report["database_after"] = preview_package(packet, final_mapping, fill_missing=True)["counts"]
    report["applied"] = (report["database_import"]["available"]
                         and report["database_after"]["new"] == 0
                         and report["database_after"]["filled"] == 0)
    return report


def audit_recent(workbook_path, days=14):
    """Compare live Sheet slots against both original and effective manual evidence."""
    from openpyxl import load_workbook
    from app.db import connect
    from app.dtr_reconciliation import local_reconciliation
    target = local_source_path()
    source = json.loads(target.read_bytes().decode("utf-8-sig"))["source"]
    today = dt.datetime.now(dt.timezone(dt.timedelta(hours=8))).date()
    start = (today - dt.timedelta(days=days - 1)).isoformat()
    workbook = load_workbook(workbook_path, read_only=True, data_only=True)
    groups = []
    invalid_tabs = 0
    try:
        for sheet in workbook.worksheets:
            if sheet.sheet_state != "visible":
                continue
            person = read_person(sheet, workbook.epoch, today.isoformat())
            if not person:
                continue
            try:
                groups.append(parsed_person(source, person))
            except ValueError:
                invalid_tabs += 1
    finally:
        workbook.close()
    mapping = automatic_mapping({"groups": groups})
    results = {}
    with closing(connect()) as con:
        registry = con.execute("SELECT employee_code, display_name FROM employees ORDER BY employee_code").fetchall()
        names = {row["employee_code"]: row["display_name"] for row in registry}
        reconciled = {}
        for group in groups:
            code = mapping.get(group["key"])
            if not code:
                continue
            entry = results.setdefault(code, {"employee_code": code, "name": group["name"],
                "sheet_slots": 0, "stored_equal_slots": 0, "missing_slots": [],
                "different_slots": [], "missing_documented_days": [], "invalid_source_rows": 0,
                "effective_equal_slots": 0, "original_missing_slots": [],
                "original_different_slots": [], "reviewed_reconciliation_dates": []})
            entry["invalid_source_rows"] += group["warnings"]
            stored = {row["attendance_date"]: json.loads(row["normalized_json"])
                      for row in con.execute("SELECT attendance_date, normalized_json FROM manual_dtr_entries WHERE employee_code=? AND attendance_date>=?", (code, start))}
            if code not in reconciled:
                reconciled[code] = local_reconciliation(code, names.get(code, ""))
            reviewed = reconciled[code]
            for row in group["rows"]:
                day = row["date"]
                if day < start:
                    continue
                original = stored.get(day, {})
                # Match decorate_days(): the locally reviewed row is read-through
                # evidence and supersedes the original manual row for display.
                # This does not assert anything about final biometric/HR slots.
                current = reviewed[day]["data"] if day in reviewed else original
                if day in reviewed and day not in entry["reviewed_reconciliation_dates"]:
                    entry["reviewed_reconciliation_dates"].append(day)
                for slot, value in row["data"]["times"].items():
                    if not value:
                        continue
                    entry["sheet_slots"] += 1
                    saved = original.get("times", {}).get(slot)
                    effective = current.get("times", {}).get(slot)
                    if saved == value:
                        entry["stored_equal_slots"] += 1
                    elif not saved:
                        entry["original_missing_slots"].append({"date": day, "slot": slot})
                    else:
                        entry["original_different_slots"].append({"date": day, "slot": slot})
                    if effective == value:
                        entry["effective_equal_slots"] += 1
                    elif not effective:
                        entry["missing_slots"].append({"date": day, "slot": slot})
                    else:
                        entry["different_slots"].append({"date": day, "slot": slot})
                if row["data"]["notes"] and not current:
                    entry["missing_documented_days"].append(day)
    return {"from": start, "to": today.isoformat(), "comparison": "effective manual evidence (reviewed reconciliation takes precedence); original stored differences reported separately; final biometric and HR display not audited", "matched_employees": len(results),
            "registered_employees": len(registry), "invalid_tabs": invalid_tabs,
            "unmatched_employees": [dict(r) for r in registry if r["employee_code"] not in results],
            "employees": list(results.values())}


MAX_WORKBOOK_BYTES = 40 * 1024 * 1024


def live_workbook():
    """Read an already-authorized Google export into memory; never publish a sheet."""
    from io import BytesIO
    sheet_id = os.getenv("MANUAL_DTR_GOOGLE_SHEET_ID", "").strip()
    if not re.fullmatch(r"[A-Za-z0-9_-]{20,150}", sheet_id):
        raise ValueError("Configure an authorized Google Sheet ID first.")
    url = "https://docs.google.com/spreadsheets/d/" + sheet_id + "/export?format=xlsx"
    request = urllib.request.Request(url, headers={"User-Agent": "NCSC-local-DTR-backfill/1.0"})
    with urllib.request.urlopen(request, timeout=30) as response:
        content = response.read(MAX_WORKBOOK_BYTES + 1)
    if len(content) > MAX_WORKBOOK_BYTES:
        raise ValueError("Google workbook exceeds the local export limit.")
    # XLSX is an Open XML ZIP archive. Validate the real container rather than
    # comparing a mistakenly double-escaped ZIP signature.
    from zipfile import ZipFile, BadZipFile
    stream = BytesIO(content)
    try:
        with ZipFile(stream) as archive:
            members = set(archive.namelist())
            if not {"[Content_Types].xml", "xl/workbook.xml"}.issubset(members):
                raise BadZipFile("Not an XLSX workbook")
    except BadZipFile:
        raise ValueError("Google did not return an XLSX workbook. Check authorized read access.") from None
    stream.seek(0)
    return stream


def refresh_live_source():
    if not raw_source_enabled():
        raise ValueError("Manual DTR backfill is disabled.")
    return refresh_snapshot(live_workbook(), apply=True)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("workbook", type=Path, nargs="?", help="Private Google Sheets XLSX export")
    parser.add_argument("--live", action="store_true", help="Read configured Google Sheet export")
    parser.add_argument("--apply", action="store_true", help="Install and reconcile validated records")
    parser.add_argument("--audit", action="store_true", help="Read-only comparison of recent Sheet vs saved records")
    parser.add_argument("--days", type=int, default=14, help="Audit date window (1-366)")
    args = parser.parse_args()
    load_dotenv()
    if bool(args.workbook) == args.live or (args.audit and args.apply):
        parser.error("Choose one workbook or --live, and either --audit or --apply.")
    if not 1 <= args.days <= 366:
        parser.error("--days must be between 1 and 366.")
    try:
        workbook = live_workbook() if args.live else args.workbook
        report = audit_recent(workbook, args.days) if args.audit else refresh_snapshot(workbook, args.apply)
    except ImportError:
        raise SystemExit("Install the local XLSX reader: python -m pip install openpyxl")
    except (ValueError, OSError) as exc:
        raise SystemExit(str(exc))
    print(json.dumps(report, indent=2, ensure_ascii=False))
    if args.apply and not report["applied"]:
        raise SystemExit("Database reconciliation incomplete. Check database_import and database_after.")
    if not args.apply and not args.audit:
        print("Preview only. Rerun with --apply to install and reconcile the snapshot.")


if __name__ == "__main__":
    main()
