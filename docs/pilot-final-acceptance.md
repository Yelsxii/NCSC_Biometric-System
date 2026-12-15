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

## Acceptance execution record (to be completed by authorized NCSC personnel)

Baseline application commit: 7e827e0. Python regression: 469 passed, 1 skipped, 16 subtests passed; live diagnostics passed. Browser suite not yet complete when this record was prepared. CI evidence: https://github.com/Yelsxii/NCSC_Biometric-System/actions/runs/49474727175

Record the tested application commit, date, workstation/printer, tester role, result (Pass/Fail/Not tested), and evidence reference for each item. Store completed records and any sensitive evidence in authorized internal storage, not in GitHub. Use synthetic records for test transactions; never change live balances or attendance merely to test a workflow.

### P — Physical Form 6 printing
Printer baseline: Brother DCP-T730DW, Folio (8.5 x 13 in). Original Excel baseline: front print area A1:J71, back A1:K62, front scale 81%. Verify these against the approved local original; preview zoom is not print scaling. For generated PDFs select matching paper, actual size/100% if supported, and verify printable margins and duplex orientation (manual duplex if needed). Do not apply 81% again to an already rendered PDF.
- [ ] P1. Required local template assets present; compare with original authorized form.
- [ ] P2. Synthetic ordinary Vacation Leave: name, position, inclusive dates, leave type, Section 6.C, credits and signatory fields match expected values.
- [ ] P3. Synthetic half-day Sick Leave where authorized: correct fractional units and form fields.
- [ ] P4. Synthetic intermittent Paternity Leave: selected dates and working days match; no misleading continuous duration.
- [ ] P5. Synthetic continuous Adoption Leave: calendar entitlement and scheduled working-day form calculation remain distinct; validate policy assumptions before official use.
- [ ] P6. Front and back on correct Folio paper; alignment, checkboxes, commutation, signatures, original instructions, no clipping, unwanted pages or repeated scaling. Compare physical sample with original.
- [ ] P7. Authorized HR/operator records printer settings and accepts representative samples, or logs defect and retests.

### C — Policy decision register
For each question record the governing issuance, authorized written interpretation, effective date, affected employees, system behavior, and any required change/retest. Do not treat an unresolved item as accepted.
- [ ] C1. Adoption: retain the established pilot primary/spouse workflow and separate calendar duration from scheduled working-day coverage. Obtain authoritative reconciliation of the one-year reckoning, eligibility and entitlement under RA 11642 section 36, IRR section 57 and CSC MC 5 s. 2021 before relying on disputed cases.
- [ ] C2. Wellness: apply CSC MC 1 s. 2026 directly: agency grant up to five days per calendar year, at most three consecutive days, separate non-consecutive availment, separate from earned credits, no carryover or commutation, five-day advance filing except emergency filing on return, confidentiality and existing authorized approval route. Record the actual NCSC grant and COS/JO contractual authority, not a new entitlement. Retain full-day pilot default and literal adjacent-date counting (existing code); the circular does not expressly settle fractional use or bridging rest days/holidays. The present maximum three working days per application is a pilot filing arrangement, not a separate statutory cap on total non-consecutive annual use.
- [ ] C3. VAWC: ten paid days, non-cumulative/non-commutable, continuous or intermittent, authorized extension unpaid or charged to earned credits, and confidentiality are established. Do not reopen these. Confirm only any unsupported automatic reset/counting interpretation and case-specific authorization for extensions.
- [ ] C4. Rehabilitation: CSC-DBM JC 1 s. 2006 expressly permits medically recommended half-time/intermittent use within the cumulative six-month ceiling; retain these rules and required monthly monitoring. Confirm only the precise cumulative conversion/time-accounting convention if not established in authoritative guidance.
- [ ] C5. Other leaves: retain expressly authorized fractional use; do not invent half-day entitlement where rules are silent. Ordinary rest days, holidays and suspensions are excluded from working-day leave unless part of the authorized work schedule; calendar-day leave duration remains separate. Verify actual approved employee schedules as operational data, not a new legal-policy question.

### U — HR user acceptance and turnover
- [ ] U1. Authorized HR and employee representatives verify login, role boundaries, employee ownership, session handling, exports and confidential information using fictional accounts. Check actual deployment permissions; CI is not a security certification.
- [ ] U2. Reconcile authorized opening leave balances, prior utilization, manual DTR sources, biometric ID mappings, holiday and work schedules. Record discrepancies and HR resolution; preserve raw records.
- [ ] U3. Verify representative file, return for correction, approve/disapprove, retrospective approval, cancellation, defer, adjust and void where applicable. Check reservations, utilization, ledger and DTR after each approved outcome; verify no double deduction or unauthorized change.
- [ ] U4. Verify biometric import, live refresh, manual DTR fallback, attendance reports, AJA and Travel Order coverage and export, using an authorized test setup.
- [ ] U5. Verify Form 6 physical acceptance and existing paper approval routing. Regional digital approval does not replace Central Office paper certification/approval where required.
- [ ] U6. Authorized custodian confirms backup of application data, template/configuration and documented restore test in an isolated location; preserve logs securely. Confirm task restart and recovery instructions, access revocation and support owner. Never share credentials in the repository.
- [ ] U7. Provide HR quick-start instructions, known limitations, issue-reporting procedure, and responsible system/data custodians; demonstrate workflows to authorized staff.
- [ ] U8. Review complete CI results, printing evidence, policy register, defect log and reconciliation. Authorized HR/management records decision: accepted for pilot / accepted with explicit scope restrictions / not accepted. Unresolved policy or material defects must be excluded from operational use until authorized resolution. Official turnover requires appropriate approval, not merely a developer sign-off.

### Sign-off record (blank until actual acceptance)
- Application version / tested commit:
- Test date and environment:
- Physical print result / evidence:
- Policy register reference / unresolved restrictions:
- HR UAT result / defect log reference:
- Backup/restore verification / custodian:
- HR representative / signature / date:
- Technical custodian / signature / date:
- Authorizing official / decision / signature / date:
- Approved operational scope and limitations:

Policy references for this narrowed register: [CSC MC 1 s. 2026](https://www.csc.gov.ph/phocadownload/userupload/irmo/mc/2026/MC%20No.%2001%20s.%202026%20-%20Wellness%20Leave%20Policy.pdf), [CSC VAWC guidance](https://csc.gov.ph/10-day-leave-for-violence-victims-csc-calls-for-strict-implementation), [CSC-DBM JC 1 s. 2006](https://www.dbm.gov.ph/wp-content/uploads/2012/03/JC-2006-1.pdf). Established rules are not open redesign tasks. This register does not certify unverified implementation details or agency authorization.
