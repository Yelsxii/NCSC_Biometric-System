# Payroll & Payslips — Phase 1

Workbook previews are read-only. Regional Admins can record approved salary history separately in the local database.
No actual payroll data, loan statements or payslips belong in Git, test fixtures or logs.

Payroll access follows the existing Regional Admin role (`admin`). No separate
username allowlist is required. Reviewers and employee portal accounts cannot
access payroll. Assign the administrator role only to authorized personnel and
never expose the service over insecure networks.

Import a monthly XLSX/XLSM workbook with Payroll_ROI. Select the intended month.
The original file is not changed, macros are not run, and no payroll record is posted.
Only the selected register supplies payroll amounts. Optional payslip evidence is used for comparison. Cached formula values are required; recalculate
and save an authorized source workbook before importing. The standard layout is
recognized from headers; special first-salary layouts are rejected.

Checks include unique employee numbers, SG/step, period, earnings, all deduction
columns (including duplicate GFAL columns, preserved separately), refund, net,
cutoffs and register totals using decimal arithmetic. LWOP, adjusted salary, refunds
and ambiguous loan labels require review. The workbook's arithmetic is not statutory
verification. Neither a zero deduction nor a payslip preview proves a loan is paid.
New deduction columns can appear between established deduction columns. The importer
preserves their exact headings, cell addresses and values, and checks them against
the workbook total; the original columns must still occur in their established
order. Duplicate new headings, missing headings, invalid amounts or inconsistent
totals are rejected or held for correction. Preparation marks each new column and
asks the reviewer to check it against Accounting's authorized workbook. The slip
can be previewed before confirmation; printing and PDF download require explicit
confirmation for that employee and source. Confirmation is per review, not a
deduction balance, payment status, automatic loan classification or stored mapping.
Employee-directory matching, statutory validation, loan
ledger, persistent period snapshots and HR acceptance remain later phases.
Vector PDF preview and export are available; authorized source review is still
required before issuing payslips.

Use fictional data in automated tests. Never upload actual salary workbooks to CI.

## Monthly preparation and payslip preview

Following the turnover guide, retain the original monthly workbook from
Accounting, add SG directly after Step if missing, and verify the authorized
current period and salary information. Import the prepared workbook. Select
View (or Review if flagged) in the employee table to see salary-rate checks,
earnings, deductions and both cutoff amounts in the register page. Correct the
approved source outside the system and re-import it if necessary; no amount is
automatically edited or recalculated. Select View payslip to open the shared
print/download modal with A4 or Folio. A held document may be previewed, but
printing and downloading remain disabled until the backend checks pass.
The preparation page keeps the pay period beside the employee, allows entry to
approved salary history through the Adjust button, and displays long deduction
lists alongside earnings with an optional hide-zero view. Hidden zero amounts
remain in the source record and in the payslip's required fields.
Print two copies only after authorized review, one for the employee and one
signed at the back for filing. Recording salary history is optional and is
separate from the workbook and document preview.

## Historical source archive

Place authorized Google Sheets XLSX exports or original XLSM workbooks in the local
`data/payroll-history/` directory (or set `PAYROLL_ARCHIVE_DIR` to a private absolute
path). Name regular workbooks `YYYY-MM.xlsx` and special payroll workbooks
`YYYY-MM-special.xlsx`. Use one standard source per period unless reviewing variants.
The Regional Admin history lists the available originals and can download or preview
standard registers. Special payroll sources remain downloadable for separate review.
Historical standard previews may display structurally valid registers with unresolved amounts. Such cells are shown as For verification, never silently zeroed; reconciliation checks that depend on unavailable amounts are not performed. New imports retain strict numeric and formula-cache validation, except for literal deduction dash placeholders evaluated as described below. Neither kind of preview authorizes payslip issuance.
Source files and payroll records must stay outside Git; the archive is not a ledger,
validated payroll or automatic Drive synchronization. The original files are not edited.

Opening the archive warms the newest regular register in the background, after
the list response. Validated register previews are reused in server memory for
up to five minutes (at most four cached months); the actual workbook and
supporting evidence contents must still match. Salary history and confirmation
of new deductions are checked separately on every review or document request.
The browser responses remain no-store. A cold register may still take longer
while all source and evidence checks run.


## Salary verification and history

The SG immediately after STEP (normally I) controls the comparison. Earlier SG
columns, including hidden B, are shown as legacy references. Missing current
grades require review. The app never chooses the higher number or infers a
promotion from a difference.

For a full-time national government monthly rate, the selected year determines
the schedule under [EO 64, sections 3 and 5](https://lawphil.net/executive/execord/eo2024/pdf/eo_64_2024.pdf).
The 2026 rates match [DBM NBC 601, Annex A](https://www.dbm.gov.ph/wp-content/uploads/Issuances/2026/National-Budget-Circular/NATIONAL-BUDGET-CIRCULAR-NO.-601_NEW.pdf#page=8).
Supported years are 2024 through 2027. Check later DBM issuances before using
a future schedule. A rate match does not establish an appointment or confirm
the source period. Partial pay, exceptions and mid-month changes need manual
review. Confirm conflicting period headings against the authorized register.

Open View or Review in the monthly register. Select Adjust
when an authorized grade or step changes. Existing records are available under
Salary records. Check the payroll employee number,
enter the approved grade and step, and save. Save is available only when a valid
grade or step differs from the current record (or imported grade and step if there
is no applicable recorded salary). Unchanged adjustments are rejected without
creating history. The effective date defaults to the
first day of the selected payroll month; the source is recorded as payroll review.
Only use this dialog for approved full-month changes; partial-month changes require
manual review of the authorized source. Each entry is permanent and records the admin ID and UTC timestamp.
The key is the payroll employee number with outer spaces and case ignored.
Do not reuse an employee number. Duplicate dates are rejected. The latest
entry effective by the start of the month is compared to that month's workbook.
Later changes in that month require review. Future entries are labeled separately.
Correct and re-import Accounting's authorized workbook when the recorded change
does not match the source. Printing and downloading stay on hold until the checks
pass. No automatic backfill, workbook edit, pay adjustment, proration or posting occurs.
The local SQLite file and its backups now contain private salary history.


## Historical deductions and cutoff checks

A single literal dash in a deduction cell stays a dash in both new imports
and historical previews. It is reconciled only when every other deduction
is available and those items match the saved deduction total. Otherwise the
register is held for verification. Blank cells and numeric zeroes display
separately. The reader never infers tax liability or changes a saved amount.
Other nonnumeric values and missing formula caches retain strict validation
in fresh imports. A fresh import may reuse prior reconciliation from the one
local archived standard workbook for the selected month only when every
employee and source worksheet amount, label, salary grade, step, and cutoff
matches and the historical period is corroborated. A changed register, ambiguous
archive, or missing evidence cannot inherit the prior loan mapping. The uploaded
file's digest remains the source for PDF generation.

To rehearse an existing month, use Import payroll with a separate working copy
and select that month. The import is a read-only preview: the archived workbook
remains unchanged, and no import is automatically stored. Do not record salary
history during a rehearsal.

The register's First Cut Off and Second Cut Off headers identify the two
amounts (AH and AI in the standard SG layout). The verifier sums the original values to the cent, identifies affected source
cells when corrections are required, and compares the sum with net
salary and net amount due. The split can be uneven. Original PDFs and
spreadsheet formulas are never rewritten.

## Period evidence

For historical previews, the app checks optional evidence in this order.

1. A private YYYY-MM-payslips subfolder of the local payroll archive with one
   text-based NCSC PDF per employee. Use one page per file, at most 100 files,
   4 MiB per file and 64 MiB total. An incomplete folder keeps the warning.
2. Individual payslip tabs in the workbook for the selected period.
3. A local YYYY-MM.payslips.json comparison record from previously checked PDFs,
   when no payslip tabs or local PDF folder are present. The record contains
   only the month, counts, version and a single SHA-256 digest for the set.
   It is a snapshot, not a signature of approval or a live Drive sync.

An older full-month heading becomes an information note only when all employee
numbers, basic pay, gross, total deductions and net match for the selected
month. Missing, ambiguous or future headings stay flagged. The preview keeps
the original heading visible. Cutoff discrepancies on source payslips are
shown separately from the register reconciliation. Recheck any corrected PDFs
by placing the complete set in the local folder. Keep evidence outside Git.

## Payroll notifications

The register opens directly to the employee table. Payroll warnings use the
shared bottom-right notification, with unresolved amounts taking priority.
Open View or Review to check the employee's source information and get the
specific reason for any hold. A confirmed period
with an older heading or a reconciled placeholder alone stays silent.
Original payslip cutoff differences remain separate from register errors.

In the historical V/W/X layout the preview uses EML for V and GFAL for X.
The source labels and amounts stay in the preview data. When the complete
matching payslip set corroborates the selected period and the EML line matches
the source Policy amount, reproducing that historical template does not repeat
the classification hold. This is not independent confirmation of the GSIS
billing category; the original label remains available in the register.
Without line-level evidence, a Policy/EML classification hold remains. A
conflicting tab, nonzero W entry or calculation issue still requires review.

## Test a new deduction without changing real payroll

From the repository root on Windows, generate the fictional QA workbook in
the temporary directory:

```powershell
.\.venv\Scripts\python.exe -c "from pathlib import Path; import tempfile; from tests.test_payroll_preview import workbook_with_new_deduction; p=Path(tempfile.gettempdir())/'QA-Dynamic-Deduction.xlsx'; p.write_bytes(workbook_with_new_deduction()); print(p)"
```

Import it for October 2026 (do not copy it into the official payroll archive).
Open QA EMPLOYEE (QA-001). Cooperative Loan should appear as a New deduction
of 500.00; gross 33,705.00, deductions 4,250.00, net 29,455.00, and both
cutoffs 14,727.50. View the Folio payslip before and after choosing the new
deduction confirmation. The first preview must be held from printing/downloading,
and the second must include the loan and be available for export. This is a
fictional test only; do not submit an official payslip from it.
