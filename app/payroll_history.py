"""Read-only archive of explicitly installed, local historical payroll workbooks."""
import os
import re
import hashlib
import copy
from collections import OrderedDict
from concurrent.futures import Future
from threading import Lock
from time import monotonic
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


# Cache only the validated workbook/evidence result in server memory. Salary
# history is attached by the caller on every request, never cached here.
_CACHE_LIMIT = 4
_CACHE_TTL = 300
_cache = OrderedDict()
_inflight = {}
_cache_lock = Lock()


def _evidence_fingerprint(month, archive_dir):
    """Hash the actual optional evidence, not just filenames or timestamps."""
    root = Path(archive_dir)
    try:
        directory = root / (month + "-payslips")
        if directory.exists() or directory.is_symlink():
            if directory.is_symlink() or not directory.is_dir() or directory.resolve().parent != root.resolve():
                return None
            files = sorted(p for p in directory.iterdir() if p.suffix.lower() == ".pdf")
            if len(files) > 100:
                return None
            digest = hashlib.sha256(b"pdfs")
            total = 0
            for path in files:
                if path.is_symlink() or not path.is_file() or path.resolve().parent != directory.resolve():
                    return None
                with path.open("rb") as stream:
                    raw = stream.read(4 * 1024 * 1024 + 1)
                total += len(raw)
                if len(raw) > 4 * 1024 * 1024 or total > 64 * 1024 * 1024:
                    return None
                digest.update(path.name.encode("utf-8"))
                digest.update(b"\0")
                digest.update(hashlib.sha256(raw).digest())
            return digest.hexdigest()
        path = root / (month + ".payslips.json")
        if path.exists() or path.is_symlink():
            if path.is_symlink() or not path.is_file() or path.resolve().parent != root.resolve():
                return None
            with path.open("rb") as stream:
                raw = stream.read(2049)
            return ("receipt", hashlib.sha256(raw).hexdigest()) if len(raw) <= 2048 else None
        return ("no external evidence",)
    except (OSError, RuntimeError, UnicodeError):
        return None


def preview_archive(raw, month, archive_dir):
    """Reuse an exact validated archive snapshot; fail closed on unsafe evidence."""
    if not re.fullmatch(r"20[0-9]{2}-(0[1-9]|1[0-2])", month) or len(raw) > MAX_PAYROLL_BYTES:
        return preview_payroll(raw, month, archive_review=True, archive_dir=archive_dir)
    fingerprint = _evidence_fingerprint(month, archive_dir)
    if fingerprint is None:
        return preview_payroll(raw, month, archive_review=True, archive_dir=archive_dir)
    key = (str(Path(archive_dir).resolve()), month, hashlib.sha256(raw).hexdigest(), fingerprint)
    def build():
        result = preview_payroll(raw, month, archive_review=True, archive_dir=archive_dir)
        if _evidence_fingerprint(month, archive_dir) != fingerprint:
            raise ValueError("Payroll evidence changed while opening. Reopen the monthly register.")
        return result
    return _cached_snapshot(key, build)


def _cached_snapshot(key, build):
    with _cache_lock:
        now = monotonic()
        for expired in [entry for entry, (until, _) in _cache.items() if until <= now]:
            del _cache[expired]
        hit = _cache.get(key)
        if hit is not None:
            _cache.move_to_end(key)
            return copy.deepcopy(hit[1])
        # Concurrent archive warm-up, register opening, and payslip requests
        # for the same source share the same validation job.
        waiting = _inflight.get(key)
        owner = waiting is None
        if owner:
            waiting = _inflight[key] = Future()
    if not owner:
        return copy.deepcopy(waiting.result())
    try:
        result = build()
        with _cache_lock:
            _cache[key] = (monotonic() + _CACHE_TTL, result)
            _cache.move_to_end(key)
            while len(_cache) > _CACHE_LIMIT:
                _cache.popitem(last=False)
        waiting.set_result(result)
        return copy.deepcopy(result)
    except Exception as exc:
        waiting.set_exception(exc)
        raise
    finally:
        with _cache_lock:
            _inflight.pop(key, None)


def warm_archive(source_id):
    """Best-effort warm-up of one regular month after the archive list loads."""
    try:
        path = archive_file(source_id)
        if path is None or "-special" in source_id:
            return
        with path.open("rb") as stream:
            raw = stream.read(MAX_PAYROLL_BYTES + 1)
        preview_archive(raw, source_id[:7], path.parent)
    except Exception:
        # Report unreadable files through the normal authorized preview route.
        pass


def _register_snapshot(data):
    """Match every source cell used by preparation, not just aggregate totals."""
    return (
        data["source_period"], data["period_heading_count"],
        [{key: row[key] for key in ("source_row", "employee_no", "name", "position",
                                   "sg", "step", "sg_cell", "step_cell", "legacy_sg",
                                   "workbook_items")} for row in data["rows"]],
    )


def import_preview(raw, month):
    """Validate the exact workbook; reuse matching, corroborated local history read-only."""
    root = archive_root()
    if len(raw) > MAX_PAYROLL_BYTES or not re.fullmatch(r"20[0-9]{2}-(0[1-9]|1[0-2])", month):
        return preview_payroll(raw, month)
    # Strict uploads contain no external evidence. Cache only their parsed
    # values by content digest; never cache the separately attached salary
    # history or any reference workbook/evidence reconciliation.
    key = ("strict upload", month, hashlib.sha256(raw).hexdigest())
    fresh = _cached_snapshot(key, lambda: preview_payroll(raw, month))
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
        reference = preview_archive(reference_raw, month, root)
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
