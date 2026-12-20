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

## NCSC Assistant (conversational AI)
The chat accepts ordinary questions and follow-up messages in natural language, without choosing an employee or dates in a form. The configured model answers general questions and may ask for missing information. Record questions can request one of the application's existing authorized read-only tools (internship, offset, attendance evidence gaps, recorded approved leave, archived payroll). Results come directly from the local calculation or workbook, not model estimates. The currently viewed employee/month is only a local contextual hint.

The integration is off by default. An authorized administrator must configure the private local `.env` and restart the website:
```dotenv
NCSC_ASSISTANT_OPENAI_ENABLED=true
NCSC_ASSISTANT_OPENAI_MODEL=gpt-6.1-terra
OPENAI_API_KEY=your-private-key
```
Use a Responses API model available to your API project that supports function calling. Keep the API key on the server; do not commit it or paste it in chat. External use requires a separate API account and may incur charges.

The model receives typed messages with best-effort redaction of known names and explicit IDs, plus bounded conversational context. Avoid confidential details: redaction is not guaranteed for all personal information. Directory rows, raw payroll/attendance/leave records, credentials and local lookup results are never attached to the provider request. The AI's tool selections are validated locally and cannot write records, approve requests, or run arbitrary code. Messages are not stored in the database; account-bound conversation memory expires after one hour of inactivity and is lost when the server restarts. Start a new chat to clear the displayed conversation. The provider request uses `store: false`; follow your organization's data handling and API authorization requirements. If the API is unavailable, chat shows a clear configuration or service error rather than pretending to be an AI. The older local-only API is retained for compatibility.

## Acceptance test
Use fictional or explicitly authorized records on a backup/test installation. Confirm new scan and roster latency with the real device; verify an OJT's partial day, complete day, cap and conflicting attendance; assess and approve test overtime, reserve, release and mark used (no double spend); verify PDF and Word contents and access permissions; try ordinary chat questions, follow-ups, local record lookups, and the unavailable-API state. Regression tests use synthetic SQLite records and do not require a device or API key.
