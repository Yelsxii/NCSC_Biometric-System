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

## ARIA (Administrative Records and Intelligence Assistant)

ARIA is a conversational, admin-only assistant running on Ollama on the website computer, with no OpenAI API or cloud fallback. It answers general questions, asks clarifying questions, and can request the existing read-only tools for internship progress, offset assessment, attendance review, recorded approved leave and archived payroll. Verified record results are calculated by the application and shown directly. The small model can misinterpret requests; verify its answers against the source records. It cannot browse the internet or modify records.

### Windows setup
1. Install Ollama locally and download the model once: `ollama pull qwen3:1.7b`. Keep Ollama running on the website computer (the loopback API at port 11434). For local-only operation, disable Ollama cloud features as described in the [Ollama local FAQ](https://docs.ollama.com/faq); never expose the Ollama API on the LAN.
2. Add or update these settings in the existing private `.env`:
```dotenv
NCSC_ASSISTANT_OLLAMA_ENABLED=true
NCSC_ASSISTANT_OLLAMA_MODEL=qwen3:1.7b
NCSC_ASSISTANT_OPENAI_ENABLED=false
```
3. Restart the website scheduled task and hard-refresh the browser. Open ARIA. "Local AI ready" means the configured model was found, not that a generation has been tested. If the model or Ollama is unavailable, the panel gives setup guidance. Close and reopen it after fixing the issue.
4. Try a general question and follow-up, then a fictional or authorized employee-record question; verify the record result. Use `ollama ps` while a response is being generated to inspect GPU/CPU usage. Compare biometric and document response times during use.

ARIA sends chat only to the fixed local loopback API; it bypasses system proxies and rejects redirects. It uses one concurrent generation per website process, a 4096-token context, non-thinking mode, and a one-minute model keep-alive to conserve GPU memory. Cold starts and response latency depend on hardware. No generation is started by checking the model status. The supported local choices are Qwen3 0.6B, 1.7B and 4B; 1.7B is the initial choice for the tested 4 GB GPU. Use `ollama stop qwen3:1.7b` to unload the model when not in use.

The model uses opaque employee identifiers and does not receive a directory dump. Selected verified result summaries may be included in bounded local conversation memory for follow-up questions. Messages are not saved in the database: account-bound memory expires after one hour of inactivity or website restart. Start a new chat for a fresh context. Local model service and OS access remain subject to office data-handling rules. The older records API is retained for compatibility; its external intent routing is blocked whenever ARIA is enabled. Keep its optional OpenAI setting disabled. No external key is needed.

## Acceptance test
Use fictional or explicitly authorized records on a backup/test installation. Confirm new scan and roster latency with the real device; verify an OJT's partial day, complete day, cap and conflicting attendance; assess and approve test overtime, reserve, release and mark used (no double spend); verify PDF and Word contents and access permissions; try ordinary chat questions, follow-ups, local record lookups, and the unavailable-Ollama state. Regression tests use synthetic SQLite records and do not require a device, Ollama installation, or API key.
