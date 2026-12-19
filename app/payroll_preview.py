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

from app.payroll_rates import salary_check
from app.payroll_evidence import archive_tabs, corroboration, period_key, identity, signature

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

def preview_payroll(raw: bytes, month: str, *, archive_review: bool = False, archive_dir=None):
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
            return _inspect(wb, formulas, raw, month, archive_review=archive_review, archive_dir=archive_dir)
        finally:
            formulas.close()
    finally:
        wb.close()

def _inspect(wb, formulas, raw, month, *, archive_review=False, archive_dir=None):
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
    # The established register columns must remain in order. Accounting may add
    # deduction columns between them; keep each new heading and its source cell.
    # Never treat an empty header as a new deduction or shift the totals silently.
    deduction_columns = list(range(gross+1, ded))
    known_columns = {}
    new_columns = []
    new_labels = set()
    next_known = 0
    for c in deduction_columns:
        heading = rows[h][c]
        if not isinstance(heading, str) or not heading.strip() or len(heading.strip()) > 100 or re.search(r"[\x00-\x1f]", heading):
            raise ValueError("Invalid deduction heading; verify the source workbook.")
        label = labels[c]
        if not label or label in {"grossamountearned", "totaldeductions", "refund", "netsalary",
                                  "firstcutoff", "secondcutoff", "netamountdue"}:
            raise ValueError("Unsupported deduction layout; verify the source workbook.")
        if next_known < len(expected) and label in expected[next_known]:
            known_columns[next_known] = c
            next_known += 1
        elif any(label in group for group in expected):
            raise ValueError("Unsupported deduction order or duplicate column; verify the source workbook.")
        else:
            if label in new_labels:
                raise ValueError("Duplicate new deduction heading; give each new column a distinct name in the approved workbook.")
            new_labels.add(label)
            new_columns.append(c)
    if next_known != len(expected):
        raise ValueError("Unsupported deduction layout; verify the source workbook.")
    new_column_set = set(new_columns)
    if [refund,net,first,second,due] != list(range(ded+1,ded+6)):
        raise ValueError("Unsupported payroll totals or cutoff layout.")
    year, mon = map(int, month.split("-"))
    period = f"{calendar.month_name[mon]} 1-{calendar.monthrange(year,mon)[1]}, {year}"
    headings = [(f"{get_column_letter(col)}{line}", value.strip())
                for line, row in enumerate(rows[:h], 1) for col, value in enumerate(row, 1)
                if isinstance(value, str) and re.match(r"^\s*for\s+the\s+period\b", value, re.I)]
    source_period = headings[0][1] if headings else None
    warnings = []
    notes = []
    period_warning = None
    if len(headings) > 1:
        refs = ", ".join(cell for cell, _ in headings[:5])
        if len(headings) > 5:
            refs += f" and {len(headings)-5} more"
        warnings.append(f"Multiple period references ({refs}). Check the approved register for {calendar.month_name[mon]} {year}.")
    elif not headings:
        warnings.append(f"Period heading missing. Verify the selected month against the approved register for {calendar.month_name[mon]} {year}.")
    elif period_key(source_period) != month:
        period_warning = f"Check {headings[0][0]} against the selected period ({period})."
    result = []
    differences = 0
    tabs, slip_loans = archive_tabs(wb, month) if archive_review else (None, {})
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
        # Keep the original issue strings for existing local diagnostics.
        details = {}
        placeholders = {}
        row_notes = []
        def address(c):
            return f"{get_column_letter(c+1)}{r}"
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
                cell = address(c)
                label = str(rows[h][c] or "Amount").strip()
                issues.append(f"{label} ({cell}): missing or invalid source amount. Verify the original workbook.")
                return None
        earnings=[amount(c,c!=basic) for c in range(basic,gross)]
        deductions = []
        for c in range(gross+1, ded):
            if (fcells[c].data_type != "f" and isinstance(a[c], str)
                    and re.fullmatch(r"[-\u2010-\u2015\u2212]", a[c].strip())):
                placeholders[c] = a[c].strip()
                deductions.append(None)
            else:
                deductions.append(amount(c, True))
        vals={key:amount(c) for key,c in (("gross",gross),("deductions",ded),("net",net),("first",first),("second",second),("due",due))}
        refund_amount=amount(refund,True)
        if placeholders:
            known_items = [value for value in deductions if value is not None]
            complete = len(known_items) + len(placeholders) == len(deductions) and vals["deductions"] is not None
            balanced = complete and sum(known_items, ZERO) == vals["deductions"]
            for c in placeholders:
                label = f"{str(rows[h][c]).strip()} ({address(c)})"
                if balanced:
                    row_notes.append(f"{label} has a dash. The other deductions match the saved total. "
                                     "No amount is inferred for this item.")
                else:
                    unresolved += 1
                    reason = ("Other deductions differ from the saved total." if complete else
                              "The other amounts are incomplete.")
                    issues.append(f"{label} has a dash. {reason} Check the original register.")
        if any(x is not None and x<0 for x in deductions) or (earnings[0] is not None and earnings[0]<0):
            issues.append("Negative salary or deduction requires review.")
        if earnings[1] or earnings[2]:
            issues.append("LWOP / adjusted salary treatment requires verification.")
        if refund_amount:
            issues.append("Refund requires verification.")
        policy_col, gfal_one_col, gfal_two_col = (known_columns[i] for i in (5, 6, 7))
        loan_labels = ("Policy" if labels[policy_col] == "gsispolicy" else "EML", "GFAL #1", "GFAL #2")
        active = [f"{label} ({address(c)})" for label, c in zip(loan_labels,
                  (policy_col, gfal_one_col, gfal_two_col)) if deductions[c-gross-1]]
        loan_display = {}
        if (active and archive_review and gross == 15 and tabs is not None
                and all(known_columns[i] == gross+1+i for i in (5, 6, 7))):
            # Only the historical V/W/X layout uses this template. Keep source labels
            # intact and keep the two GFAL amounts independent.
            lines = slip_loans.get(identity(code))
            for i, title, line in ((5, "GSIS Loan (EML)", 30), (7, "GSIS Loan (GFAL)", 31)):
                c = known_columns[i]
                value = deductions[c-gross-1]
                if value is None or value <= ZERO:
                    continue
                cell = address(c)
                if lines:
                    label, saved = lines[line - 30]
                    if norm(label) != norm(title) or saved != str(value):
                        issues.append(f"Check {cell} against the payslip label and amount on line {line}.")
                        continue
                elif slip_loans:
                    issues.append(f"Check {cell}. No unique payslip was found for this employee.")
                    continue
                loan_display[c] = title
            if deductions[gfal_one_col-gross-1]:
                issues.append(f"Check {address(gfal_one_col)} separately. The historical GFAL line uses {address(gfal_two_col)}.")
        elif active:
            details[len(issues)] = "Confirm GSIS classification for " + " and ".join(active) + "."
            issues.append("Verify Policy/EML and duplicated GFAL classifications.")
        grade=integer(a[sg],1,33) if sg is not None else None
        st=integer(a[step],1,8)
        if grade is None or st is None:
            issues.append("Salary grade or step missing or invalid.")
        # Turnover guide A24: the SG immediately after STEP is the register grade.
        # An earlier SG (usually hidden B) is a reference only, never a fallback.
        references = [{"cell": address(i), "sg": integer(a[i], 1, 33)}
                      for i, label in enumerate(labels[:step]) if label == "sg" and a[i] not in (None, "")]
        check, pay_issue = salary_check(year, grade, st, earnings[0], address(basic))
        if pay_issue:
            issues.append(pay_issue)
        def checked_sum(values):
            return sum(values,ZERO) if all(x is not None for x in values) else None
        def known(*values):
            return all(x is not None for x in values)
        calculations = (
            ("gross", checked_sum(earnings)),
            ("deductions", checked_sum(deductions)),
            ("net", vals["gross"]+refund_amount-vals["deductions"] if known(vals["gross"],refund_amount,vals["deductions"]) else None),
            ("due", checked_sum([vals["first"],vals["second"]])),
        )
        before_math = len(issues)
        for key,calculated in calculations:
            if known(vals[key],calculated) and vals[key]!=calculated:
                issues.append(f"{key.title()} differs from workbook arithmetic.")
        # Use the stored first and second cutoffs independently, even for uneven splits.
        combined = checked_sum([vals["first"], vals["second"]])
        cutoff_delta = combined - vals["net"] if known(combined, vals["net"]) else None
        if cutoff_delta is not None and cutoff_delta != ZERO:
            issues.append(f"Cutoffs {address(first)} + {address(second)} differ from net salary "
                          f"({address(net)}) by PHP {abs(cutoff_delta):,.2f}.")
        if known(vals["due"], vals["net"]) and vals["due"] != vals["net"]:
            issues.append("Net amount due differs from net salary.")
        differences += int(len(issues) > before_math)
        def serialize(value):
            return str(value) if value is not None else None
        # Preserve source headings, addresses and blank cells for the workbook view.
        # Use the already parsed values, never the calculated reconciliation totals.
        source_values = [*earnings, vals["gross"], *deductions, vals["deductions"],
                         refund_amount, vals["net"], vals["first"], vals["second"], vals["due"]]
        workbook_items = []
        for c, value in enumerate(source_values, start=basic):
            blank = a[c] in (None, "") and fcells[c].data_type != "f"
            workbook_items.append({
                "cell": address(c), "label": str(rows[h][c]).strip(),
                "amount": None if blank else serialize(value),
                "blank": blank, "placeholder": placeholders.get(c),
            })
        result.append({
            "workbook_items": workbook_items,
            "source_row": r, "employee_no": code, "name": a[name].strip(), "position": a[pos].strip(),
            "sg": grade, "step": st, "basic": serialize(earnings[0]),
            "sg_cell": address(sg) if sg is not None else None, "step_cell": address(step),
            "legacy_sg": references, "salary_check": check,
            "earnings": [serialize(x) for x in earnings],
            "notes": row_notes,
            "cutoff_check": {"first_cell": address(first), "second_cell": address(second),
                             "combined": serialize(combined), "difference": serialize(cutoff_delta),
                             "status": "unknown" if cutoff_delta is None else ("match" if cutoff_delta == ZERO else "difference")},
            "new_deduction_columns": [
                {"column": c+1, "cell": address(c), "label": str(rows[h][c]).strip()}
                for c in new_columns
            ],
            "deduction_items": [
                {"column": c+1, "cell": address(c), "label": str(rows[h][c]).strip(), "amount": serialize(value),
                 "template_label": loan_display.get(c),
                 "classification_pending": c == policy_col and c in loan_display and labels[c] == "gsispolicy",
                 "new_column": c in new_column_set,
                 "placeholder": placeholders.get(c),
                 "blank": a[c] in (None, "") and fcells[c].data_type != "f"}
                for c, value in enumerate(deductions, gross+1)
            ],
            "refund": serialize(refund_amount), **{k: serialize(v) for k,v in vals.items()},
            "issues": issues,
            "review_details": [details.get(i, issue) for i, issue in enumerate(issues)],
        })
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
            differences += 1
            warnings.append(f"Register {key} total differs from employee row totals.")
    proof = corroboration(tabs, month, result, archive_dir) if archive_review else None
    # Reproduce the documented historical template only when the entire payslip
    # set matches this month and register, and the specific EML line matches.
    # This is a display mapping, not verification of the GSIS billing category.
    if archive_review and proof and tabs and signature(month, tabs) == signature(month, result):
        for row in result:
            for item in row["deduction_items"]:
                if item["classification_pending"] and item["template_label"] == "GSIS Loan (EML)":
                    item["classification_pending"] = False
                    item["template_label_verified"] = True
                    row["notes"].append(
                        "The historical payslip uses the EML label for this source Policy amount. "
                        "The original register label is retained; GSIS billing classification is not independently verified.")
    if period_warning:
        if proof and period_key(source_period) and period_key(source_period) < month:
            notes.append(f"Period matches {proof['count']} {proof['source']} ({period}). "
                         f"{headings[0][0]} retains an older heading.")
        else:
            warnings.insert(0, period_warning)
    if proof and proof["cutoff_gaps"]:
        notes.append(f"{proof['cutoff_gaps']} of {proof['count']} source payslips have incomplete or unbalanced "
                     "cutoffs. The preview uses both register columns. Check the originals before reissuing.")
    if unresolved:
        count = "1 source amount requires" if unresolved == 1 else f"{unresolved} source amounts require"
        warnings.insert(0, f"{count} verification. Keep payslips on hold.")
    return {"month":month,"calculation_differences":differences,"notes":notes,"period_evidence":proof,"period_heading_count":len(headings),"source_period":source_period,"sha256":hashlib.sha256(raw).hexdigest(),"rows":result,"warnings":warnings,"review_count":sum(bool(x["issues"]) for x in result),"status":"preview_only","unresolved_amounts":unresolved,"statutory_validation":"not_performed","stored":False}
