# VAWC Leave — workflow audit and acceptance criteria

Reviewed 2026-12-11. This is a development checklist, not a determination of individual entitlement.

## Authorities
- RA 9262, sections 43 and 44: https://lawphil.net/statutes/repacts/ra2004/ra_9262_2004.html
- CSC MC 15, s. 2006 (CSC Resolution 05-1206): https://www.csc.gov.ph/phocadownload/userupload/irmo/mc/2006/mc15s2006.pdf
- CSC guidance: https://csc.gov.ph/programs/ten-day-leave-for-vawc-victims
- CSC reminder, 13 December 2024: https://csc.gov.ph/10-day-leave-for-violence-victims-csc-calls-for-strict-implementation

## Policy decisions and implementation boundaries
- Ten-day paid entitlement separate from earned VL/SL, non-cumulative and non-commutable. Continuous or intermittent. File before absence when practicable or upon return.
- Eligible female government employees regardless of appointment status, including qualifying child-victim cases. No inference from employee name, and no automatic grant based on category. Confirm COS/JO/GIP/OJT applicability separately; appointment-based contractual status is not equivalent to COS.
- Supporting documents reviewed privately: BPO or TPO/PPO, certification of application, or alternative police report AND medical certificate at the immediate supervisor's discretion. Do not collect incident narratives or upload case documents to general-purpose forms.
- Extensions require protection-order basis and authorized earned leave or unpaid treatment. No automatically granted additional paid days. Do not blanket-deny an extension.
- Confirm fractional-day and working-calendar conventions with HR before automating. No invented case window or advance-filing minimum. Reconcile official prior availments before displaying a definitive balance.
- MC 15, s. 2006 sections 4–6 and RA 9262 section 43, IRR section 42, do not specify an automatic January 1 grant or a lifetime cap. Non-cumulative means unused leave does not accumulate. Interim digital accounting estimates one continuing entitlement across all calendar years. HR must confirm that prior availments belong to the same entitlement before approval. Refer distinct or renewed entitlements, missing external usage, or ambiguous legacy balances privately to authorized HR/CSC; never infer a new grant, statutory denial, or ordinary-credit charge. Do not retroactively alter approved attendance or historical postings. This is an interim control, not a definitive interpretation of renewal rights.
- A continuation crossing December/January does not gain ten additional days. Reservations and actual basic utilization share the same ten-day allocation; extensions retain their explicitly authorized pay treatment. Prior conflicting allocations over ten days require reconciliation.
- Restrict sensitive records to specifically authorized staff and the employee. Use a neutral authorized leave indication in general attendance reports. Do not expose case details, identifiers, document images or incident narratives in summaries, exports, notifications, or audit previews.

## Existing implementation / initial corrections
- Existing review-mode computation, no dedicated reservation/annual utilization engine, no VAWC-specific DTR mapping. The generic completion event is not proof of a calculated entitlement balance.
- Initial scope: non-commutation server/UI, removal of new free-text employee case narratives, shared filing guidance, confidential HR evidence/eligibility and extension verification through existing decision confirmation. No CSS redesign, new HR stage, schema migration, or automatic credit deduction.
- Legacy records unchanged. Existing access and export paths still require an explicit confidentiality audit before production rollout.

## Required completion checks (not yet certified)
1. Eligibility and access: own-record employee; authorized HR; unrelated staff denied; no private details in general attendance, exports or credit cards.
2. Dates: continuous and exact intermittent working dates; holidays/office schedule; overlap rejection; cross-year boundary and fractional-day policy; provisional calendars handled safely.
3. Entitlement: approved baseline/prior use; reservation across simultaneous filings; no double count; no automatic VL/SL charge for basic entitlement; authorized extension split handled separately.
4. Lifecycle: pending, returned, disapproved, future approved, ended awaiting utilization, retrospective full utilization through the existing decision flow, actual partial use only when authorized, cancelled/deferred and voided. No new status or additional approval stage. Never mark a completed filing unused without an audited correction.
5. Outcome: exact verified dates, conflict detection, once-only utilization, pending cancellation prevents posting, partial/unused dates removed only on authorized outcome. Void restores only linked entitlement/earned-credit charges; duplicate posting/reversal rejected.
6. UI: shared picker, date chips, compact three-column credit estimates, neutral labels and no duplicate notes; reset on type switch; responsive layout, employee/HR live status sync, allowed actions and print/export access.
7. End-to-end: fictional data only; verify employee portal, HR review, credits, DTR and Form 6 output; rerun Mandatory, Wellness, Calamity and general browser suites. Record actual CI results. Do not mark VAWC finalized merely because generic tests pass.
