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

from dotenv import load_dotenv

from app.manual_dtr import (
    SLOT_KEYS, automatic_mapping, date_value, identity, local_source_path,
    parse_package, preview_package,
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
    if not name or [s.replace("-", "") for s in labels] != [s.replace("-", "") for s in expected]:
        return None
    rows = []
    for index, raw in enumerate(sheet.iter_rows(min_row=7, max_col=15, values_only=True), 7):
        if not any(v is not None and v != "" for v in raw[2:6] + raw[12:15]):
            continue
        try:
            day = row_date(raw[0], epoch)
        except (ValueError, TypeError, OverflowError):
            continue
        if day > today:
            continue
        values = [day, *[cell_value(v) for v in raw[1:]]]
        rows.append({"row": index, "values": values})
    key = "xlsx-" + hashlib.sha256(sheet.title.encode("utf-8")).hexdigest()[:24]
    return {"key": key, "name": name, "sheet": sheet.title, "rows": rows}


def encoded(packet):
    return json.dumps(packet, ensure_ascii=False, separators=(",", ":")).encode("utf-8")


def parsed_person(source, person):
    return parse_package(encoded({"format": "ncsc-manual-dtr-v1", "source": source,
                                 "people": [person]}))["groups"][0]


def safe_merge(source, old, new):
    """Preserve old source identity and historical values; refuse moved/conflicting rows."""
    prior = parsed_person(source, old)
    incoming = parsed_person(source, new)
    by_date = {r["date"]: r for r in prior["rows"]}
    old_raw = {r["row"]: r for r in old["rows"]}
    conflicts = 0
    for r in incoming["rows"]:
        previous = by_date.get(r["date"])
        if previous:
            before, after = previous["data"], r["data"]
            if previous["source_row"] != r["source_row"]:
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
        elif r["source_row"] in old_raw:
            existing = old_raw[r["source_row"]]
            try:
                existing_date = date_value(existing["values"][0])
            except (ValueError, TypeError, OverflowError):
                conflicts += 1
                continue
            if existing_date != r["date"]:
                conflicts += 1
                continue
        old_raw[r["source_row"]] = r["original"]
    return {**old, "rows": sorted(old_raw.values(), key=lambda r: r["row"])}, conflicts


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("workbook", type=Path, help="Private Google Sheets XLSX export")
    parser.add_argument("--apply", action="store_true", help="Install validated snapshot after backup")
    args = parser.parse_args()
    try:
        from openpyxl import load_workbook
    except ImportError:
        raise SystemExit("Install the local XLSX reader: python -m pip install openpyxl")
    load_dotenv()
    target = local_source_path()
    raw = target.read_bytes()
    old = json.loads(raw.decode("utf-8-sig"))
    parse_package(raw)
    source = old["source"]
    today = dt.datetime.now(dt.timezone(dt.timedelta(hours=8))).date().isoformat()
    workbook = load_workbook(args.workbook, read_only=True, data_only=True)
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
        raise SystemExit("No individual DTR tabs with the expected header were found.")
    candidate_packet = {"format": "ncsc-manual-dtr-v1", "source": source, "people": []}
    bad_tabs = 0
    for p in candidates:
        try:
            parsed_person(source, p)
            candidate_packet["people"].append(p)
        except ValueError:
            bad_tabs += 1
    if not candidate_packet["people"]:
        raise SystemExit("No valid individual DTR tabs found.")
    candidates_parsed = parse_package(encoded(candidate_packet))
    mapping = automatic_mapping(candidates_parsed)
    old_people = list(old["people"])
    counts = {"matched_tabs": len(mapping), "new_tabs": 0, "updated_tabs": 0,
              "unmatched_tabs": len(candidates) - bad_tabs - len(mapping),
              "invalid_tabs": bad_tabs, "held_conflicting_rows": 0}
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
        old_people[i] = merged
        counts["held_conflicting_rows"] += conflicts
        counts["updated_tabs"] += 1
    new = {**old, "people": old_people}
    data = encoded(new)
    packet = parse_package(data)
    final_mapping = automatic_mapping(packet)
    result = preview_package(packet, final_mapping, fill_missing=True)
    print(json.dumps({"refresh": counts, "database_preview": result["counts"],
                      "matched_employees": len(set(final_mapping.values())),
                      "snapshot_changed": data != raw, "applied": False}, indent=2))
    if not args.apply:
        print("Preview only. Rerun with --apply to install the snapshot.")
        return
    if not mapping:
        raise SystemExit("No exact employee matches; source left unchanged.")
    if data == raw:
        print("Source already current; no replacement needed.")
        return
    if target.read_bytes() != raw:
        raise SystemExit("Snapshot changed during the refresh; rerun the preview.")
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
    print("Validated snapshot installed. Previous snapshot backed up.")
    print("Start the website to reconcile new and missing slots; original punches and HR edits are unchanged.")


if __name__ == "__main__":
    main()
