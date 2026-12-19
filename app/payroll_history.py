"""Read-only archive of explicitly installed, local historical payroll workbooks."""
import os
import re
from pathlib import Path

from app.db import database_path
from app.payroll_preview import MAX_PAYROLL_BYTES, preview_payroll

SOURCE = re.compile(r"20\d{2}-(?:0[1-9]|1[0-2])(?:-special)?\.(?:xlsx|xlsm)")


def archive_root():
    return Path(os.getenv("PAYROLL_ARCHIVE_DIR") or database_path().parent / "payroll-history").expanduser()


def archive_file(source_id):
    if not SOURCE.fullmatch(source_id):
        return None
    path = archive_root() / source_id
    try:
        if path.is_symlink() or not path.is_file() or path.stat().st_size > MAX_PAYROLL_BYTES:
            return None
        if path.resolve().parent != archive_root().resolve():
            return None
        return path
    except OSError:
        return None


def archive_items():
    root = archive_root()
    if not root.is_dir():
        return []
    items = []
    for path in sorted(root.iterdir(), reverse=True):
        if archive_file(path.name) is not None:
            items.append({"id": path.name, "month": path.name[:7], "special": "-special" in path.name})
    return items


def _register_snapshot(data):
    """Match every source cell used by preparation, not just aggregate totals."""
    return (
        data["source_period"], data["period_heading_count"],
        [{key: row[key] for key in ("source_row", "employee_no", "name", "position",
                                   "sg", "step", "sg_cell", "step_cell", "legacy_sg",
                                   "workbook_items")} for row in data["rows"]],
    )


def import_preview(raw, month):
    """Fresh validation first; reuse matching, corroborated local history read-only."""
    root = archive_root()
    fresh = preview_payroll(raw, month)
    if fresh["unresolved_amounts"] or fresh["calculation_differences"]:
        return fresh
    # Do not guess which register is authoritative if there are multiple copies.
    paths = [path for suffix in (".xlsx", ".xlsm")
             if (path := archive_file(month + suffix)) is not None]
    if len(paths) != 1:
        return fresh
    try:
        path = paths[0]
        with path.open("rb") as stream:
            reference_raw = stream.read(MAX_PAYROLL_BYTES + 1)
        reference = preview_payroll(reference_raw, month, archive_review=True, archive_dir=root)
        if (reference["period_evidence"] and not reference["warnings"]
                and not reference["unresolved_amounts"] and not reference["calculation_differences"]
                and _register_snapshot(fresh) == _register_snapshot(reference)):
            # The strict import already validated every value; source fields are
            # identical. Keep the actual uploaded file's digest for PDF requests.
            return {**reference, "sha256": fresh["sha256"], "stored": False}
    except Exception:
        # An unreadable optional reference must not relax or block fresh validation.
        pass
    return fresh
