"""Compare full-month historical registers with local payslips, without changing the source."""
import calendar
import hashlib
import io
import json
import re
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path

FIELDS = ("basic", "gross", "deductions", "net")
MONTHS = "January February March April May June July August September October November December".split()


def period_key(value):
    """Require both dates, the full month and the year. Reject partial periods."""
    match = re.fullmatch(
        r"\s*(?:for\s+the\s+period\s*:?\s*)?([a-z]+)\s+0?1\s*(?:[-–—]|to)\s*([0-9]{2}),?\s+(20[0-9]{2})\s*",
        str(value), re.I)
    if not match or match[1].title() not in MONTHS:
        return None
    month = MONTHS.index(match[1].title()) + 1
    if int(match[2]) != calendar.monthrange(int(match[3]), month)[1]:
        return None
    return f"{match[3]}-{month:02}"


def identity(value):
    return re.sub(r"\s+", "", value).casefold() if isinstance(value, str) else ""


def amount(value):
    if isinstance(value, bool) or not isinstance(value, (int, float, Decimal)):
        return None
    return str(Decimal(str(value)).quantize(Decimal(".01"), rounding=ROUND_HALF_UP))


def signature(month, records):
    """One digest per complete set. No per-employee hashes, values or names in the receipt."""
    if not records or not month:
        return None
    pairs = [(identity(r["employee_no"]), *[r[k] for k in FIELDS]) for r in records]
    if len({p[0] for p in pairs}) != len(pairs) or any(not p[0] or None in p for p in pairs):
        return None
    return hashlib.sha256(json.dumps([month, sorted(pairs)], separators=(",", ":")).encode()).hexdigest()


def tab_records(wb, month):
    records = []
    found_slips = False
    if len(wb.worksheets) > 300:
        return None
    for sheet in wb.worksheets:
        cells = list(sheet.iter_rows(min_row=1, max_row=43, max_col=9, values_only=True))
        if len(cells) < 11 or str(cells[10][4]).strip().upper().rstrip(":") != "PAY PERIOD":
            continue
        found_slips = True
        recorded = period_key(cells[10][6])
        if not recorded:
            return None
        if recorded != month:  # An export can also contain prior-month tabs.
            continue
        if len(cells) < 43:
            return None
        record = {"employee_no": cells[7][6]}
        for key, line in zip((*FIELDS, "first", "second"), (16, 21, 38, 41, 42, 43)):
            record[key] = amount(cells[line-1][8])
        # Labels are display evidence, separate from the amounts used for the period digest.
        record["loan_lines"] = [(cells[i][4], amount(cells[i][8])) for i in (29, 30)]
        records.append(record)
    return None if found_slips and not records else records


def parse_slip(text):
    """Accept the single-page NCSC payslip layout. Never use the filename as proof."""
    def one(pattern, source=text):
        hits = re.findall(pattern, source, flags=re.I | re.M)
        if len(hits) != 1:
            raise ValueError("Expected one payslip field.")
        return hits[0].strip()

    def line(label):
        return one(r"^[ \t]*" + label + r"[ \t]*:?[ \t]*([^\r\n]+)$")

    money_pattern = r"₱?[ \t]*([0-9]{1,3}(?:,[0-9]{3})+\.[0-9]{2}|[0-9]+\.[0-9]{2})"
    record = {"employee_no": line("EMPLOYEE NO"), "month": period_key(line("PAY PERIOD"))}
    for key, label in (("basic", "Basic Salary"), ("gross", "Gross Compensations"),
                       ("deductions", "Total Deductions"), ("first", "1st Half Pay"), ("second", "2nd Half Pay")):
        record[key] = one("^" + money_pattern + "$", line(label)).replace(",", "")
    net = one(r"^[ \t]*NET SALARY[ \t]*\n([\s\S]*?)^[ \t]*1st Half Pay")
    record["net"] = one("₱" + money_pattern, net).replace(",", "")
    return record


def read_pdf(raw):
    from pypdf import PdfReader
    pdf = PdfReader(io.BytesIO(raw))
    if pdf.is_encrypted or len(pdf.pages) != 1:
        raise ValueError("Expected one unencrypted payslip page.")
    return parse_slip(pdf.pages[0].extract_text(extraction_mode="layout"))


def receipt(records):
    months = {r["month"] for r in records}
    if len(months) != 1:
        raise ValueError("Mixed or missing pay periods.")
    month = months.pop()
    digest = signature(month, records)
    if not digest:
        raise ValueError("Incomplete or ambiguous payslips.")
    gaps = sum(Decimal(r["first"]) + Decimal(r["second"]) != Decimal(r["net"]) for r in records)
    return {"version": 1, "month": month, "count": len(records), "digest": digest, "cutoff_gaps": gaps}


def archive_tabs(wb, month):
    """Look up optional payslip lines by staff number, never by worksheet order."""
    try:
        slips = tab_records(wb, month)
        by_id = {}
        for slip in slips or []:
            key = identity(slip["employee_no"])
            by_id[key] = None if key in by_id else slip["loan_lines"]
        return slips, by_id
    except Exception:
        return None, {}


def corroboration(tabs, month, rows, archive_dir=None):
    """An explicit local PDF set takes precedence. Bad or partial evidence never clears a warning."""
    expected = signature(month, rows)
    if not expected:
        return None
    try:
        if archive_dir is not None:
            root = Path(archive_dir)
            directory = root / (month + "-payslips")
            if directory.exists():
                if directory.is_symlink() or directory.resolve().parent != root.resolve():
                    return None
                pdfs = [p for p in directory.iterdir() if p.suffix.lower() == ".pdf"]
                if len(pdfs) != len(rows) or len(pdfs) > 100:
                    return None
                records = []
                size = 0
                for path in pdfs:
                    if path.is_symlink() or not path.is_file() or path.resolve().parent != directory.resolve():
                        return None
                    with path.open("rb") as stream:
                        raw = stream.read(4*1024*1024 + 1)
                    size += len(raw)
                    if len(raw) > 4*1024*1024 or size > 64*1024*1024:
                        return None
                    records.append(read_pdf(raw))
                proof = receipt(records)
                if proof["digest"] != expected:
                    return None
                return {"source": "local PDFs", "count": len(rows), "cutoff_gaps": proof["cutoff_gaps"]}
        records = tabs
        if records is None:
            return None
        if records:
            if signature(month, records) != expected:
                return None
            gaps = sum(None in (r["first"], r["second"]) or
                       Decimal(r["first"])+Decimal(r["second"]) != Decimal(r["net"]) for r in records)
            return {"source": "payslip tabs", "count": len(rows), "cutoff_gaps": gaps}
        if archive_dir is not None:
            path = root / (month + ".payslips.json")
            if not path.is_file() or path.is_symlink() or path.resolve().parent != root.resolve() or path.stat().st_size > 2048:
                return None
            proof = json.loads(path.read_text(encoding="utf-8"))
            gaps = proof["cutoff_gaps"]
            if (proof["version"] == 1 and proof["month"] == month and proof["count"] == len(rows)
                    and proof["digest"] == expected and type(gaps) is int and 0 <= gaps <= len(rows)):
                return {"source": "previously checked PDFs", "count": len(rows), "cutoff_gaps": gaps}
    except Exception:
        # The register stays readable if an optional file is unavailable or malformed.
        return None
    return None
