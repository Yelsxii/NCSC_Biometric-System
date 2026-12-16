"""Read-only payroll staging. No macros, payroll posting or external links."""
from __future__ import annotations

import calendar
import hashlib
import io
import re
import zipfile
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

from openpyxl import load_workbook
from openpyxl.utils import get_column_letter

MAX_PAYROLL_BYTES = 8 * 1024 * 1024
CENT = Decimal("0.01")
ZERO = Decimal("0.00")

def norm(value):
    return re.sub(r"[^a-z0-9]", "", str(value or "").lower())

def money(value, cell, optional=False):
    if value is None or value == "":
        if optional:
            return ZERO
        raise ValueError(f"Missing numeric value or formula cache at {cell}.")
    if isinstance(value, bool) or not isinstance(value, (int, float, Decimal)):
        raise ValueError(f"Invalid numeric value at {cell}.")
    try:
        d = Decimal(str(value))
        if not d.is_finite() or abs(d) > Decimal("1000000000"):
            raise ValueError(f"Invalid monetary amount at {cell}.")
        return d.quantize(CENT, rounding=ROUND_HALF_UP)
    except InvalidOperation as exc:
        raise ValueError(f"Invalid monetary amount at {cell}.") from exc

def integer(value, low, high):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return int(value) if low <= value <= high and int(value) == value else None

def preview_payroll(raw: bytes, month: str, *, archive_review: bool = False):
    if len(raw) > MAX_PAYROLL_BYTES:
        raise ValueError("Payroll workbook exceeds 8 MB.")
    if not re.fullmatch(r"20[0-9]{2}-(0[1-9]|1[0-2])", month):
        raise ValueError("Select a valid payroll month.")
    try:
        with zipfile.ZipFile(io.BytesIO(raw)) as archive:
            entries = archive.infolist()
            if len(entries) > 3000 or sum(i.file_size for i in entries) > 64 * 1024 * 1024:
                raise ValueError("Workbook expands beyond the safe import limit.")
            if any(i.flag_bits & 1 for i in entries):
                raise ValueError("Encrypted workbooks are not supported.")
        wb = load_workbook(io.BytesIO(raw), read_only=True, data_only=True, keep_links=False, keep_vba=False)
    except (zipfile.BadZipFile, OSError, KeyError, ValueError) as exc:
        raise ValueError("Cannot read the workbook. Use an unencrypted XLSX or XLSM file within the import limit.") from exc
    try:
        formulas = load_workbook(io.BytesIO(raw), read_only=True, data_only=False, keep_links=False, keep_vba=False)
        try:
            return _inspect(wb, formulas, raw, month, archive_review=archive_review)
        finally:
            formulas.close()
    finally:
        wb.close()

def _inspect(wb, formulas, raw, month, *, archive_review=False):
    names = [n for n in wb.sheetnames if norm(n) == "payrollroi"]
    if len(names) != 1:
        raise ValueError("Expected exactly one Payroll_ROI worksheet.")
    ws = wb[names[0]]
    fs = formulas[names[0]]
    if (ws.max_row or 0) > 5000 or (ws.max_column or 0) > 150:
        raise ValueError("Payroll worksheet exceeds supported dimensions.")
    # Scan bounded header and use the header sequence, never a fixed letter mapping.
    rows = list(ws.iter_rows(min_row=1, max_row=40, max_col=100, values_only=True))
    candidates = [i for i,row in enumerate(rows) if {"name","position","employeeno","step","grossamountearned","totaldeductions","netsalary"}.issubset(set(map(norm,row)))]
    if len(candidates) != 1:
        raise ValueError("Unsupported or ambiguous payroll header.")
    h = candidates[0]
    labels = [norm(v) for v in rows[h]]
    def col(label):
        hits = [i for i,v in enumerate(labels) if v == label]
        if len(hits) != 1:
            raise ValueError(f"Missing or ambiguous payroll column: {label}.")
        return hits[0]
    name, pos, emp, step, serial = map(col, ("name","position","employeeno","step","serialno"))
    basic, gross, ded, refund, net, first, second, due = map(col, ("basicpayemployees","grossamountearned","totaldeductions","refund","netsalary","firstcutoff","secondcutoff","netamountdue"))
    sg = step+1 if labels[step+1] == "sg" else None
    if basic != step+(2 if sg is not None else 1):
        raise ValueError("Unsupported Step / SG / Basic Pay layout.")
    if labels[basic+1:gross] != ["lwop","totalsalariesandwageafterdeduction","ra","ta","pera"]:
        raise ValueError("Unsupported earnings layout; special payroll requires separate review.")
    expected = [{"birtax"},{"gsisrlip"},{"gsisloanmpl"},{"gsiscpl","gsisclp"},{"gsismpllite"},{"gsispolicy","gsiseml"},{"gsisgfal"},{"gsisgfal"},{"philhealth"},{"pagibig"},{"pagibigmp2"},{"pagibigloanmpl"},{"pagibigloancalamity"},{"pagibigloanhousing"}]
    if len(labels[gross+1:ded]) != len(expected) or any(v not in e for v,e in zip(labels[gross+1:ded],expected)):
        raise ValueError("Unsupported deduction layout; verify the source workbook.")
    if [refund,net,first,second,due] != list(range(ded+1,ded+6)):
        raise ValueError("Unsupported payroll totals or cutoff layout.")
    year, mon = map(int, month.split("-"))
    period = f"{calendar.month_name[mon]} 1-{calendar.monthrange(year,mon)[1]}, {year}"
    source_periods = [str(v).strip() for row in rows[:h] for v in row if isinstance(v,str) and "for the period" in v.lower()]
    warnings = []
    if len(source_periods) != 1 or norm(source_periods[0].split(":",1)[-1]) != norm(period):
        warnings.append("Source period differs from the selected full-month period or could not be verified. Confirm the official period.")
    result = []
    unresolved = 0
    seen = set()
    total = None
    end = min(ws.max_row or 5000, 5000)
    cached_rows = ws.iter_rows(min_row=h+2,max_row=end,max_col=due+1)
    formula_rows = fs.iter_rows(min_row=h+2,max_row=end,max_col=due+1)
    for r,(cells,fcells) in enumerate(zip(cached_rows,formula_rows),h+2):
        a=[c.value for c in cells]
        if norm(a[name]) in {"total","grandtotal"}:
            total=(a,fcells,r)
            break
        if not any(v is not None and v!="" for v in a):
            continue
        if not a[emp] or not a[name] or not a[pos] or integer(a[serial],1,10000) is None:
            raise ValueError(f"Unexpected or incomplete employee row {r}; no records imported.")
        if not isinstance(a[emp],str) or not isinstance(a[name],str) or not isinstance(a[pos],str):
            raise ValueError(f"Invalid identity fields at row {r}.")
        code=a[emp].strip()
        if not code or code.casefold() in seen:
            raise ValueError(f"Missing or duplicate employee number at row {r}.")
        seen.add(code.casefold())
        issues=[]
        def amount(c,optional=False):
            nonlocal unresolved
            try:
                if a[c] is None and fcells[c].data_type=="f":
                    raise ValueError(f"Missing cached formula result at row {r}, column {c+1}. Save a recalculated workbook.")
                return money(a[c],f"row {r}, column {c+1}",optional)
            except ValueError:
                if not archive_review:
                    raise
                unresolved += 1
                cell = f"{get_column_letter(c+1)}{r}"
                label = str(rows[h][c] or "Amount").strip()
                issues.append(f"{label} ({cell}): missing or invalid source amount. Verify the original workbook.")
                return None
        earnings=[amount(c,c!=basic) for c in range(basic,gross)]
        deductions=[amount(c,True) for c in range(gross+1,ded)]
        vals={key:amount(c) for key,c in (("gross",gross),("deductions",ded),("net",net),("first",first),("second",second),("due",due))}
        refund_amount=amount(refund,True)
        if any(x is not None and x<0 for x in deductions) or (earnings[0] is not None and earnings[0]<0):
            issues.append("Negative salary or deduction requires review.")
        if earnings[1] or earnings[2]:
            issues.append("LWOP / adjusted salary treatment requires verification.")
        if refund_amount:
            issues.append("Refund requires verification.")
        if deductions[5] or deductions[6] or deductions[7]:
            issues.append("Verify Policy/EML and duplicated GFAL classifications.")
        grade=integer(a[sg],1,33) if sg is not None else None
        st=integer(a[step],1,8)
        if grade is None or st is None:
            issues.append("Salary grade or step missing or invalid.")
        for other in [i for i,v in enumerate(labels[:step]) if v=="sg"]:
            if a[other] not in (None,"") and integer(a[other],1,33)!=grade:
                issues.append("Conflicting salary grade fields.")
        def checked_sum(values):
            return sum(values,ZERO) if all(x is not None for x in values) else None
        def known(*values):
            return all(x is not None for x in values)
        calculations = (
            ("gross", checked_sum(earnings)),
            ("deductions", checked_sum(deductions)),
            ("net", vals["gross"]+refund_amount-vals["deductions"] if known(vals["gross"],refund_amount,vals["deductions"]) else None),
            ("first", (vals["net"]/2).quantize(CENT,rounding=ROUND_HALF_UP) if known(vals["net"]) else None),
            ("second", vals["net"]-vals["first"] if known(vals["net"],vals["first"]) else None),
            ("due", checked_sum([vals["first"],vals["second"]])),
        )
        for key,calculated in calculations:
            if known(vals[key],calculated) and vals[key]!=calculated:
                issues.append(f"{key.title()} differs from workbook arithmetic.")
        if known(vals["due"],vals["net"]) and vals["due"]!=vals["net"]:
            issues.append("Cutoffs do not equal net salary.")
        def serialize(value):
            return str(value) if value is not None else None
        result.append({"source_row":r,"employee_no":code,"name":a[name].strip(),"position":a[pos].strip(),"sg":grade,"step":st,"basic":serialize(earnings[0]),"earnings":[serialize(x) for x in earnings],"deduction_items":[{"column":gross+2+i,"label":str(rows[h][gross+1+i]).strip(),"amount":serialize(x)} for i,x in enumerate(deductions)],"refund":serialize(refund_amount),**{k:serialize(v) for k,v in vals.items()},"issues":issues})
    if not result or total is None:
        raise ValueError("No complete employee register with a TOTAL row was found.")
    a,fcells,r=total
    for key,c in (("gross",gross),("deductions",ded),("net",net),("first",first),("second",second),("due",due)):
        try:
            actual_total=money(a[c],f"total row {r}, column {c+1}")
        except ValueError:
            if not archive_review:
                raise
            unresolved += 1
            warnings.append(f"Register {key} total is missing or invalid at {get_column_letter(c+1)}{r}.")
            continue
        if any(x[key] is None for x in result):
            warnings.append(f"Register {key} total cannot be reconciled because employee amounts are unresolved.")
            continue
        expected_total=sum((Decimal(x[key]) for x in result),ZERO)
        if actual_total!=expected_total:
            warnings.append(f"Register {key} total differs from employee row totals.")
    if unresolved:
        warnings.insert(0, f"{unresolved} source amount(s) require verification. Unavailable amounts are not treated as zero. Do not issue payslips from this review.")
    return {"month":month,"source_period":source_periods[0] if source_periods else None,"sha256":hashlib.sha256(raw).hexdigest(),"rows":result,"warnings":warnings,"review_count":sum(bool(x["issues"]) for x in result),"status":"preview_only","unresolved_amounts":unresolved,"statutory_validation":"not_performed","stored":False}
