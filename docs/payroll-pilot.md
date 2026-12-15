# Payroll & Payslips — Phase 1

This is a local, read-only staging preview, not a payroll approval or payment system.
No actual payroll data, loan statements or payslips belong in Git, test fixtures or logs.

Access is disabled by default. The system owner must authorize named existing admin
accounts through the local .env setting PAYROLL_AUTHORIZED_USERS (comma-separated
login usernames), then restart the service and sign in again. Do not grant access
to every administrator or expose the service over insecure networks.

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
