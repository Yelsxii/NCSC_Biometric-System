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
Employee-directory matching, statutory validation, loan
ledger, persistent period snapshots, PDF generation, authorization tests and HR
acceptance remain later phases. Do not use this preview to issue payslips.

Use fictional data in automated tests. Never upload actual salary workbooks to CI.

## Historical source archive

Place authorized Google Sheets XLSX exports or original XLSM workbooks in the local
`data/payroll-history/` directory (or set `PAYROLL_ARCHIVE_DIR` to a private absolute
path). Name regular workbooks `YYYY-MM.xlsx` and special payroll workbooks
`YYYY-MM-special.xlsx`. Use one standard source per period unless reviewing variants.
The Regional Admin history lists the available originals and can download or preview
standard registers. Special payroll sources remain downloadable for separate review.
Historical standard previews may display structurally valid registers with unresolved amounts. Such cells are shown as For verification, never silently zeroed; reconciliation checks that depend on unavailable amounts are not performed. New imports retain strict numeric and formula-cache validation. Neither kind of preview authorizes payslip issuance.
Source files and payroll records must stay outside Git; the archive is not a ledger,
validated payroll or automatic Drive synchronization. The original files are not edited.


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

Open View or Review, then Salary history. Check the payroll employee number,
enter the approved effective date, grade, step and document reference, and
confirm. Each entry is permanent and records the admin ID and UTC timestamp.
The key is the payroll employee number with outer spaces and case ignored.
Do not reuse an employee number. Duplicate dates are rejected. The latest
entry effective by the start of the month is compared to that month's workbook.
Later changes in that month require review. Future entries are labeled separately.
No automatic backfill, workbook edit, pay adjustment, proration or posting occurs.
The local SQLite file and its backups now contain private salary history.


## Historical deductions and cutoff checks

A single literal dash in a deduction cell stays a dash. The historical reader
treats it as a placeholder only when every other item is available and those
items reconcile to the saved deduction total. An unknown or conflicting
amount still requires review. Blank cells and numeric zeroes display separately.
The reader never infers tax liability or changes a saved amount. New imports
still require numeric values.

The register's First Cut Off and Second Cut Off headers identify the two
amounts (AH and AI in the standard SG layout). The preview shows each cell
address, sums the original values to the cent, and compares the sum with net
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

## Register and employee notes

The summary shows employee and cutoff counts. The calculation indicator refers
only to register arithmetic. For historical V/W/X layouts, View shows the
template labels for positive V (EML) and X (GFAL), with each original label
and cell beside its amount. The preview compares these with E30/I30 and
E31/I31 when corresponding monthly tabs exist. Without tabs these labels are
template conventions only. A Policy to EML label needs confirmation against
the GSIS record before issuance. No classification is saved or approved.

A conflicting tab, a nonzero W entry or a calculation problem still requires
review. New imports retain their original checks. Open Verification details
below the table for the register heading, period evidence, source payslip
differences, and links to pending loan labels. A hold remains visible with
the section closed. Employee details retain their source and review notes.
