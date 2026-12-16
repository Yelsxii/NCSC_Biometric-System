"""Read-only archive of explicitly installed, local historical payroll workbooks."""
import os
import re
from pathlib import Path

from app.db import database_path
from app.payroll_preview import MAX_PAYROLL_BYTES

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
