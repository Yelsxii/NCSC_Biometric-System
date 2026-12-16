# Payroll & Payslips — Phase 1

This is a local, read-only staging preview, not a payroll approval or payment system.
No actual payroll data, loan statements or payslips belong in Git, test fixtures or logs.

Payroll access follows the existing Regional Admin role (`admin`). No separate
username allowlist is required. Reviewers and employee portal accounts cannot
access payroll. Assign the administrator role only to authorized personnel and
never expose the service over insecure networks.

Import a monthly XLSX/XLSM workbook with Payroll_ROI. Select the intended month.
The original file is not changed, macros are not run, and no payroll record is posted.
Only the selected register is read. Cached formula values are required; recalculate
and save an authorized source workbook before importing. The standard layout is
recognized from headers; special first-salary layouts are rejected.

Checks include unique employee numbers, SG/step, period, earnings, all deduction
columns (including duplicate GFAL columns, preserved separately), refund, net,
cutoffs and register totals using decimal arithmetic. LWOP, adjusted salary, refunds
and ambiguous loan labels require review. The workbook's arithmetic is not statutory
verification. Neither a zero deduction nor a payslip preview proves a loan is paid.
Employee-directory matching, verified salary tables, statutory validation, loan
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
