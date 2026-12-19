# Attendance insights

## Installation
Pull the current feature branch and install `requirements.txt` into the existing website Python environment before restarting the scheduled task. Startup creates additive tables and revision triggers; existing attendance, employee, leave and payroll records are retained. Back up the local SQLite database before updating.

## Biometric Management
The enrollment guide uses the existing device convention: first initial followed by surname, no spaces (JGOMEZ). Verify the unique device ID, enroll on the terminal, wait for discovery, then complete HR registration and authorize attendance. Advanced settings contain existing work-code mappings and diagnostics. See [sync settings](k14-live-refresh.md).

## Internship hours
In Employee Profiles, choose the appropriate internship employment type and set required hours, start date and optional end date. The daily credit limit defaults to eight hours; overtime inclusion is an explicit setting. On the employee's Attendance page, view validated rendered hours, credited hours toward the target, remaining hours and dates held for review. Incomplete, conflicting, future or unsupported records do not silently earn credit. Correct attendance through the normal review workflow. The estimated completion duration is not a guaranteed completion date.

## Overtime and offset
Open Overtime & offset on Attendance. Select an employee, evidence date range, proposed offset date and required hours. The provisional, editable criteria default to 10 hours rendered and 2 hours after the actual scheduled end. These are assessment inputs, not official policy or approval. Time after the scheduled end is based on resolved attendance intervals; it may differ from the total DTR overtime field. Hold ambiguous or incomplete days for attendance review.
- Assess: shows qualifying evidence, assessment sufficiency, approved balance and existing transactions separately.
- Approve credits: HR administrator supplies an approval reference after confirming evidence and applicable rules; no automatic approval. Repeated approval cannot duplicate the same date.
- Reserve: allocates approved, unused credits to a proposed date, subject to the evidence range and available balance.
- Mark used: HR confirms actual usage on or after the date; release a reservation if cancelled. Reserved or used credits cannot be spent twice. Changed source evidence is held and must be reassessed.
- Reports: preview/download PDF or download editable Word; optional prepared/reviewed names are text only, not signatures. Reports summarize the selected assessment and are not official authorization.

No offset action modifies DTR remarks, leave credits or payroll automatically.

## Records assistant
Local read-only questions work without an API key, including employee attendance, internship progress, overtime/offset, and (administrator only) leave and payroll. Select the person and date range or use an unambiguous employee name. The assistant uses the application's actual calculation and records, not model-estimated amounts.

Optional external intent classification is administrator-controlled. Off by default. Configure the private local `.env` only after authorization:
```dotenv
NCSC_ASSISTANT_OPENAI_ENABLED=true
NCSC_ASSISTANT_OPENAI_MODEL=your-approved-model
OPENAI_API_KEY=your-private-key
```
No employee rows are sent to the API. An administrator must explicitly opt in for each question; do not include sensitive details in the free-text question. The classifier routes only to permitted local queries and falls back to local parsing if unavailable. External use requires a separately configured API account and may incur charges.

## Acceptance test
Use fictional or explicitly authorized records on a backup/test installation. Confirm new scan and roster latency with the real device; verify an OJT's partial day, complete day, cap and conflicting attendance; assess and approve test overtime, reserve, release and mark used (no double spend); verify PDF and Word contents and access permissions; try local assistant questions and, if enabled, the optional remote classifier. Regression tests use synthetic SQLite records and do not require a device or API key.
