# Adoption Leave — policy audit and implementation boundaries

Reviewed 15 December 2026. This is a development specification, not an entitlement determination or a completed implementation.

## Authorities and unresolved interaction
- CSC MC No. 5, s. 2021, CSC Resolution No. 2100020, section 20: https://www.csc.gov.ph/csc-issues-new-rules-on-maternity-adoption-leave-for-gov-t-workers
- CSC Resolution No. 2101012: https://www.csc.gov.ph/csc-amends-application-process-for-adoption-leave
- RA 11642, sections 34, 36 and 39: https://lawphil.net/statutes/repacts/ra2022/ra_11642_2022.html
- RA 11642 IRR: https://elibrary.judiciary.gov.ph/thebookshelf/showdocs/2/96120

The 2021 CSC rule under RA 8552 specifies 60 paid continuous days for a qualifying female employee or qualifying single male employee (also a married male employee with an unemployed wife), where the adoptee is below seven at placement. It provides a separate seven-day paid continuous or intermittent benefit for the legitimate government-employee spouse of the qualified female employee. Form 6 and authenticated placement authority or court decree are specified; a temporary photocopy concession was subsequently introduced for emergencies, with authentication to follow.

RA 11642 repealed RA 8552 and section 36 provides paid maternity/paternity benefits under existing laws for biological parents, subject to the one-year availment window from issuance of the Order of Adoption. Adult adoption and prior care/custody of at least three years before issuance are exclusions from those leave benefits. Section 34 gives the administrative order the effect of the former judicial decree. Section 39 protects confidential adoption records.

Do not automatically apply the old under-seven condition, blanket 60-day duration, or biological-parent 105-day duration to every modern adoption. Obtain authoritative CSC/agency confirmation on duration by claimant, working/calendar days for spouse benefit, the pre-placement route after RA 11642, interim/transitional records, and whether the entire leave or its commencement must fall within the statutory window. Do not invent half-day, commutation, annual reset, lifetime delivery cap, extension, or new service-duration requirements.

## Current branch inspection
- Adoption Leave is listed for Permanent under the local pilot gate; COS/GIP/OJT are not offered this leave. Do not conflate this local gate with all categories of government appointees.
- leave_computation.py uses generic review mode, not a verified adoption entitlement computation.
- leave_management.py has no adoption-specific input, approval verification, utilization or retrospective combined-completion branch.
- leave-management.js has generic adoption guidance and no dedicated entitlement/date controls.
- leave_credits.py has a generic case-benefits card, not a verified case-level entitlement ledger.
- dtr_sources.py does not include Adoption Leave in the approved coverage query.
- Existing Form 6 mapping is present, but adoption-specific date/print tests are required.

## Acceptance criteria
1. Employee form: reuse existing entitlement selector, compact date picker and short guidance where applicable. Distinguish authorized adoption case/claimant basis from annual credits. Avoid storing child identity or confidential adoption documents in general-purpose free text. No invented mandatory extra fields. Expose verified restrictions in UI and backend, with no hard-coded disputed limits.
2. HR review: existing signed decision and supporting-document confirmation, no additional approval stage. Verify applicable authority and date, statutory exclusions, claimant basis, authorized schedule and earlier availment of the same case. Use confidential offline documents. Preserve legacy approvals without inventing data. Confirm actual paid basis and any overlap before posting.
3. Entitlement: no ordinary VL/SL deduction for the authorized paid adoption benefit. Do not infer automatic annual renewal, a universal maximum, or an entitlement solely from an employee's profile. Track cases across years; prevent duplicate reservation and posting only on verified case linkage.
4. Lifecycle: pending, approved, retrospective completion, actual utilization, authorized cancellation and audited void, with case-specific safeguards; no banked defer or automatic cancellation of protected authorizations without policy confirmation. Do not automatically erase prior paid entitlement. No new HR stage.
5. DTR: verified scheduled and actual work-date coverage, neutral Leave indication without confidential identifiers, preserve attendance and existing AJA/TO/holiday rules, and remove only authorized corrected dates.
6. Form 6: use existing native template and checkbox, preserve filed inclusive dates and distinguish working-day field from calendar entitlement. No child identifiers in general exports. Check actual rendering and physical print.
7. Tests: authorized and unrelated employee access, applicable local employment categories, older versus modern authority, statutory date boundary and exceptions, continuous/intermittent and half-day policy, same-case reservations, cross-year history, cancellation/defer/void, no ordinary debit, actual DTR, Form 6, and all shared leave browser regressions. Use fictional data only.

## Release boundary
Policy reconciliation is required before making disputed adoption entitlements automatic. This audit changes no runtime behavior or existing employee records. 

## Interim implementation (15 December 2026)
The development branch now supports manual verification of continuous full-day paid adoption periods in the existing approval workflow, without an automatic statutory entitlement. An authorized approval is recorded with its calendar span and planned working dates; confirmed full utilization records actual work dates. The existing Credits card shows case-based history across years and DTR uses neutral Leave coverage. Shared cancellation/void actions remain, with automatic cancellation and ordinary defer disabled for this pilot. No annual balance or automatic duration is certified. Intermittent spouse entitlement, formal case linkage/aggregate cap, and reconciled date-window policy are still outstanding. Do not release as a complete statutory Adoption Leave engine until these items and dedicated browser tests are verified.

RA 11642 IRR Section 57 and NACC MC 1 s. 2023 Section 27 use a placement-to-order formulation that differs from RA 11642 Section 36's Order of Adoption reference. This is an additional reason to avoid a universal date limit. The DOLE FOI response dated 6 March 2025 describes a 60-day adoption benefit in a private-sector context; it is not a CSC implementing issuance for this government pilot.

## Signed case authorization and release limits
Use the existing HR approval to record an internal non-identifying case code, claimant, signed counting basis and arrangement, authorized days, prior days outside the system and authorized date window. These are transcriptions of the verified applicable authority, not additional statutory eligibility requirements. The digital pilot accepts full-day ranges and enforces the recorded window and linked approved reservation/confirmed utilization across years, including reuse after an authorized reversal. A continuous grant is filed in one period. An authorized intermittent spouse grant can use separate full-day ranges against the same case, subject to the verified remaining entitlement. No automatic 60/105-day default or disputed date-window interpretation is introduced. Pending requests are not case-reserved before HR links them. Exceptional partial use, pre-approval case linking, multi-date picker and historical cases without verified authorization remain manual reconciliation items. Obtain CSC/agency confirmation before activating the workflow for real cases.

Subsequent intermittent filings may now link to a previously approved case belonging to the same employee. The verified window appears in the existing date picker, the pending request reserves the recorded case balance, and approval reuses the same authorization. Cancellation or return releases a pending reservation. The initial request remains unverified until HR records the first signed authorization. Separate date ranges, rather than one non-contiguous Form 6, are supported in this pilot.

Verified intermittent cases can select exact non-consecutive full dates in a single filing. The same list is validated in the quote and submit transaction, preserved through approval, printed in Form 6 and used for exact DTR coverage. The calendar/working-day basis remains the recorded authorization, not a new interpretation of statute. Separate continuous ranges remain supported. Dedicated tests and installed template verification are release requirements.

### Standard planning defaults
New employee UI declares the claimant using the existing detail selector. Primary: 60 continuous calendar days. Eligible spouse: up to 7 working days, continuous or exact intermittent. These are NCSC pilot counting interpretations, not a conclusive legal determination. HR verifies claimant, signed authority, prior use and the actual window; standard declared approvals cannot silently change the basis or allowance. Legacy case authorizations remain unchanged. Exceptional authorizations outside the standard path require HR reconciliation. Form 6 original instructions are not edited. Half-day and commutation remain disabled.
