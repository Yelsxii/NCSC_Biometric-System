# NCSC-RO1 pilot final acceptance gates

This checklist does not certify legal entitlement, deployment, or hardware. Use fictional test employees only. Preserve original Form 6 instructions, existing approvals, raw biometric evidence, and current access restrictions.

## Automated regression
- Run Python pytest and live diagnostics behavior checks.
- Run all dedicated leave browser workflows and the general browser smoke suite.
- General smoke fixture now explicitly registers a synthetic employee, rather than depending on raw scans to create a visible directory employee. The live diagnostics fixture now edits the existing AM IN field, not the removed free-text remark.
- Cross-leave calendar audit exercises ordinary working days, rest days, holidays, full-day suspensions, and employee-specific schedules. Calendar duration and working-date coverage are separate.
- HR access audit tests admin, reviewer, two different employee accounts, anonymous access, ownership and CSRF. A reviewer may access general attendance but must not receive confidential Adoption Leave case identifiers or sensitive category in the DTR.
- These are targeted regression checks, not a comprehensive security assessment. Do not mark passed until the relevant CI run completes.

## Local Form 6 acceptance (HR/authorized operator)
- Check that data/leave-print-template/blank.pdf, checked.pdf and layout.json exist; if missing or invalid, use scripts/install_leave_template.ps1 with the official original Excel template and approved printer settings.
- Use the configured Folio paper and front/back geometry of the original Excel template; when printing the generated PDF, do not apply the Excel worksheet scaling a second time.
- Print a fictional continuous calendar-day Adoption Leave, a fictional intermittent working-day case, and an ordinary full/half-day earned-credit filing where permitted. Verify Section 6.C is based on scheduled working days applied for, dates match the original filing, correct leave/commutation boxes, names/positions, signatures and original back-page text, and no clipping or unwanted extra pages.
- Test printing from the actual workstation/printer and record printer, date, browser/driver settings, pass/fail and authorized HR sign-off. Never upload real employee records to a public issue.

## Policy acceptance
- Adoption: CSC Resolution 2100020 (MC 5 s. 2021) provides the earlier 60/7-day benefits. RA 11642 section 36 and its IRR section 57 have different reckoning wording; obtain written authoritative clarification of entitlement, eligibility, counting and the permitted window. Do not present the standard pilot counting defaults as a new official rule. No half-day adoption filing is enabled.
  - https://www.csc.gov.ph/csc-issues-new-rules-on-maternity-adoption-leave-for-gov-t-workers
  - https://elibrary.judiciary.gov.ph/thebookshelf/showdocs/2/94036
  - https://elibrary.judiciary.gov.ph/thebookshelf/showdocs/2/96120
- Wellness: confirm the authorized NCSC policy and COS contract coverage, maximum days, and treatment of consecutive dates and fractional use. Agency grant is discretionary, not automatic.
  - https://www.csc.gov.ph/wellness-leave-for-government-workers-to-promote-a-healthier-more-resilient-public-sector
- VAWC: retain confidential HR review and confirm the entitlement period/counting, extension and credit treatment rather than inventing an automatic annual reset.
  - https://csc.gov.ph/programs/ten-day-leave-for-vawc-victims
- Other unresolved fractional leave, medical/documentary exceptions, and rehabilitation monthly/cumulative periods: reconcile with the applicable signed HR policy and CSC guidance. Do not convert local assumptions into nationwide mandates.
- Compressed workweek: verify actual authorized schedules and applicable credit conversion, not biometric presence alone.
  - https://csc.gov.ph/csc-grants-agencies-more-flexibility-in-updated-four-day-workweek-setup
- Policy sign-off, actual printer verification, and authorized HR acceptance are separate gates. Neither passing CI nor this checklist substitutes for them.
