"""Read-only payroll staging. No macros, payroll posting or external links."""
from __future__ import annotations

import calendar
import hashlib
import io
import re
import zipfile
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP

from openpyxl import load_workbook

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

def preview_payroll(raw: bytes, month: str):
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
            return _inspect(wb, formulas, raw, month)
        finally:
            formulas.close()
    finally:
        wb.close()

def _inspect(wb, formulas, raw, month):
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
            if a[c] is None and fcells[c].data_type=="f":
                raise ValueError(f"Missing cached formula result at row {r}, column {c+1}. Save a recalculated workbook.")
            return money(a[c],f"row {r}, column {c+1}",optional)
        earnings=[amount(c,c!=basic) for c in range(basic,gross)]
        deductions=[amount(c,True) for c in range(gross+1,ded)]
        vals={key:amount(c) for key,c in (("gross",gross),("deductions",ded),("net",net),("first",first),("second",second),("due",due))}
        refund_amount=amount(refund,True)
        if any(x<0 for x in deductions) or earnings[0]<0:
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
        for key,calculated in (("gross",sum(earnings,ZERO)),("deductions",sum(deductions,ZERO)),("net",vals["gross"]+refund_amount-vals["deductions"]),("first",(vals["net"]/2).quantize(CENT,rounding=ROUND_HALF_UP)),("second",vals["net"]-vals["first"]),("due",vals["first"]+vals["second"])):
            if vals[key]!=calculated:
                issues.append(f"{key.title()} differs from workbook arithmetic.")
        if vals["due"]!=vals["net"]:
            issues.append("Cutoffs do not equal net salary.")
        result.append({"source_row":r,"employee_no":code,"name":a[name].strip(),"position":a[pos].strip(),"sg":grade,"step":st,"basic":str(earnings[0]),"earnings":[str(x) for x in earnings],"deduction_items":[{"column":gross+2+i,"label":str(rows[h][gross+1+i]).strip(),"amount":str(x)} for i,x in enumerate(deductions)],"refund":str(refund_amount),**{k:str(v) for k,v in vals.items()},"issues":issues})
    if not result or total is None:
        raise ValueError("No complete employee register with a TOTAL row was found.")
    a,fcells,r=total
    for key,c in (("gross",gross),("deductions",ded),("net",net),("first",first),("second",second),("due",due)):
        expected_total=sum((Decimal(x[key]) for x in result),ZERO)
        if money(a[c],f"total row {r}, column {c+1}")!=expected_total:
            warnings.append(f"Register {key} total differs from employee row totals.")
    return {"month":month,"source_period":source_periods[0] if source_periods else None,"sha256":hashlib.sha256(raw).hexdigest(),"rows":result,"warnings":warnings,"review_count":sum(bool(x["issues"]) for x in result),"status":"preview_only","statutory_validation":"not_performed","stored":False}
