"""Approve a single verified correction from the live manual DTR source.

Preview by default. Stop the website and obtain HR authorization before --apply.
Only the selected manual source record is changed; no biometric or HR edits.
"""
import argparse
import datetime as dt
import hashlib
import json
import os
import shutil
import tempfile
from contextlib import closing
from pathlib import Path

from dotenv import load_dotenv
from openpyxl import load_workbook

from app.db import connect
from app.manual_dtr import (
    SLOT_KEYS, automatic_mapping, identity, local_source_path, mapping_hash,
    parse_package, raw_source_enabled,
)
from app.refresh_manual_dtr import encoded, live_workbook, parsed_person, read_person, raw_values


def one(items, label):
    if len(items) != 1:
        raise ValueError("Expected one unambiguous " + label + ".")
    return items[0]


def atomic_write(target, data):
    fd, tmp = tempfile.mkstemp(prefix=".manual-correction-", dir=target.parent)
    try:
        with os.fdopen(fd, "wb") as stream:
            stream.write(data)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(tmp, target)
    finally:
        if os.path.exists(tmp):
            os.unlink(tmp)


def correct(employee_code, date, slot, old_time, new_time, apply=False):
    if not raw_source_enabled():
        raise ValueError("Manual DTR backfill is disabled.")
    day = date.isoformat()
    target = local_source_path()
    original = target.read_bytes()
    packet = parse_package(original)
    raw = json.loads(original.decode("utf-8-sig"))
    mapping = automatic_mapping(packet)
    book = load_workbook(live_workbook(), read_only=True, data_only=True)
    try:
        group = one([g for g in packet["groups"] if mapping.get(g["key"]) == employee_code
                     and g["sheet"] in book.sheetnames
                     and any(r["date"] == day for r in g["rows"])], "existing source tab/date")
        existing = one([r for r in group["rows"] if r["date"] == day], "snapshot row")
        person = read_person(book[group["sheet"]], book.epoch, day)
        if not person or identity(person["name"]) != identity(group["name"]):
            raise ValueError("Live source employee identity does not match.")
        latest = one([r for r in parsed_person(raw["source"], person)["rows"] if r["date"] == day], "live source row")
    finally:
        book.close()
    before, after = existing["data"], latest["data"]
    if existing["source_row"] != latest["source_row"]:
        raise ValueError("Source row moved; review provenance before correcting.")
    if before["times"].get(slot) != old_time or after["times"].get(slot) != new_time or old_time == new_time:
        raise ValueError("Expected old/new values do not match the source. No change made.")
    if any(before["times"].get(k) != after["times"].get(k) for k in SLOT_KEYS if k != slot):
        raise ValueError("Other time slots also changed; review the entire row.")
    if any(before.get(k) != after.get(k) for k in ("notes", "aja")):
        raise ValueError("Attendance notes or AJA also changed; review the entire row.")
    raw_group = one([g for g in raw["people"] if g["key"] == group["key"]], "raw source tab")
    raw_group["rows"] = [r for r in raw_group["rows"]
                         if r["row"] != existing["source_row"]
                         and raw_values(r) != raw_values(existing["original"])]
    raw_group["rows"].append(latest["original"])
    raw_group["rows"].sort(key=lambda r: r["row"])
    updated = encoded(raw)
    parse_package(updated)
    report = {"employee_code": employee_code, "date": day, "slot": slot,
              "old": old_time, "new": new_time, "applied": False}
    with closing(connect()) as con:
        con.execute("BEGIN IMMEDIATE")
        try:
            saved = one(con.execute("SELECT * FROM manual_dtr_entries WHERE employee_code=? AND attendance_date=?",
                                   (employee_code, day)).fetchall(), "saved manual row")
            if (saved["source_id"] != packet["id"] or saved["sheet_key"] != group["key"]
                    or saved["source_row"] != existing["source_row"]
                    or json.loads(saved["normalized_json"]) != before):
                raise ValueError("Database and snapshot differ; no correction made.")
            if con.execute("SELECT 1 FROM punches WHERE employee_code=? AND happened_at>=? AND happened_at<? LIMIT 1",
                           (employee_code, day, (date + dt.timedelta(days=1)).isoformat())).fetchone():
                raise ValueError("Biometric punches exist on this date; use HR review instead.")
            if not apply:
                con.rollback()
                return report
            if target.read_bytes() != original:
                raise ValueError("Snapshot changed; retry with website stopped.")
            actor = con.execute("SELECT id FROM users WHERE role='admin' ORDER BY id LIMIT 1").fetchone()
            if not actor:
                raise ValueError("An administrator account is required for source attribution.")
            batch_hash = hashlib.sha256(updated).hexdigest()
            map_hash = mapping_hash({group["key"]: employee_code})
            con.execute("INSERT OR IGNORE INTO manual_dtr_imports(file_sha256,mapping_sha256,source_title,imported_by) VALUES(?,?,?,?)",
                        (batch_hash, map_hash, packet["title"], actor["id"]))
            batch = con.execute("SELECT id FROM manual_dtr_imports WHERE file_sha256=? AND mapping_sha256=?",
                                (batch_hash, map_hash)).fetchone()[0]
            con.execute("INSERT INTO audit_events(actor_id,action,entity,entity_id,details) VALUES(?,?,?,?,?)",
                        (actor["id"], "verified_source_correction", "manual_dtr", saved["id"],
                         json.dumps({"before": dict(saved), "after": after, "new_batch": batch})))
            con.execute("UPDATE manual_dtr_entries SET normalized_json=?,original_json=?,imported_batch_id=? WHERE id=?",
                        (json.dumps(after, sort_keys=True, separators=(",", ":")),
                         json.dumps(latest["original"], ensure_ascii=False), batch, saved["id"]))
            backup = target.with_name(target.name + "." + dt.datetime.now().strftime("%Y%m%d-%H%M%S-%f") + ".bak")
            shutil.copy2(target, backup)
            atomic_write(target, updated)
            try:
                con.commit()
            except Exception:
                atomic_write(target, original)
                raise
        except Exception:
            con.rollback()
            raise
    report["applied"] = True
    report["snapshot_backup_created"] = True
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("employee_code")
    parser.add_argument("date", type=dt.date.fromisoformat)
    parser.add_argument("slot", choices=SLOT_KEYS)
    parser.add_argument("--old", required=True)
    parser.add_argument("--new", required=True)
    parser.add_argument("--apply", action="store_true")
    args = parser.parse_args()
    load_dotenv(Path.cwd() / ".env")
    try:
        report = correct(args.employee_code, args.date, args.slot, args.old, args.new, args.apply)
    except (ValueError, OSError) as exc:
        raise SystemExit(str(exc))
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
