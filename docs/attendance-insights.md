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

ARIA is a conversational, admin-only assistant running on Ollama on the website computer, with no OpenAI API or cloud fallback. It answers general questions and selects structured read-only queries across the employee directory, resolved attendance, internship, offset, leave, AJA, travel, calendar, archived regular payroll, deductions, salary history, synchronization, work codes and imports. The app performs filtering, counting, sums, averages, minimums, maximums, grouping and sorting using the actual records. Specific straightforward questions bypass generation; custom inquiries use a validated query planner. A small local model may still misunderstand complex wording, so check the sources and clarify ambiguous queries. Query ranges are bounded to 367 days, payroll comparisons to six months, and complete list/ranking answers to at most 500 rows (larger results require a narrower selection). Not every internal field is exposed; private reasons, secrets and executable queries are excluded. It cannot browse the internet or modify records.

### Windows setup
1. Install Ollama locally and download the model once: `ollama pull qwen3:1.7b`. Keep Ollama running on the website computer (the loopback API at port 11434). For local-only operation, disable Ollama cloud features as described in the [Ollama local FAQ](https://docs.ollama.com/faq); never expose the Ollama API on the LAN.
2. Add or update these settings in the existing private `.env`:
```dotenv
NCSC_ASSISTANT_OLLAMA_ENABLED=true
NCSC_ASSISTANT_OLLAMA_MODEL=qwen3:1.7b
NCSC_ASSISTANT_OPENAI_ENABLED=false
```
3. Restart the website scheduled task and hard-refresh the browser. Open ARIA. The composer becomes available when the configured local model is found, not when a generation has been tested. If the model or Ollama is unavailable, the panel gives setup guidance. Close and reopen it after fixing the issue.
4. Try a general question and follow-up, then a fictional or authorized employee-record question; verify the record result. Use `ollama ps` while a response is being generated to inspect GPU/CPU usage. Compare biometric and document response times during use.

ARIA sends chat only to the fixed local loopback API; it bypasses system proxies and rejects redirects. It uses one concurrent generation per website process, a 4096-token context, non-thinking mode, and a ten-minute model keep-alive to conserve GPU memory. Cold starts and response latency depend on hardware. No generation is started by checking the model status. The supported local choices are Qwen3 0.6B, 1.7B and 4B; 1.7B is the initial choice for the tested 4 GB GPU. Use `ollama stop qwen3:1.7b` to unload the model when not in use.

The model receives a catalog of permitted fields and opaque employee identifiers, not a directory dump. Selected verified result summaries may be included in bounded local conversation memory for follow-up questions. The latest 12 messages per conversation (and up to 100 recent conversations per administrator) are saved in the local SQLite database. The one-hour idle timer evicts only process memory; saved chats can resume after website restarts. The current browser tab saves only the conversation ID in session storage and restores its authenticated transcript when ARIA opens after a refresh. Older pre-upgrade conversations were never saved; unavailable IDs start a fresh chat with the latest question. For a short follow-up such as "How about [another employee]?" ARIA repeats the most recent successful single-record query for the newly matched employee and retains the date range unless a new one is requested. Query context is saved separately from the displayed answer. Overtime totals include every resolved attendance day in the requested period, while a complete daily breakdown shows every date in that period. Directory and other list queries no longer apply a hidden default row limit. Explicit rankings or user-requested limits remain supported. COS is the Contract of Service employment type. Dates use full month names, and long comparisons use readable tables. Older unverified bookkeeping replies are not reused as confirmed facts. Start a new chat for a fresh context. Saved transcripts contain employee-record results; protect database backups and administrator access. Local model service and OS access remain subject to office data-handling rules. The older records API is retained for compatibility; its external intent routing is blocked whenever ARIA is enabled. Keep its optional OpenAI setting disabled. No external key is needed.

## Acceptance test
Use fictional or explicitly authorized records on a backup/test installation. Confirm new scan and roster latency with the real device; verify an OJT's partial day, complete day, cap and conflicting attendance; assess and approve test overtime, reserve, release and mark used (no double spend); verify PDF and Word contents and access permissions; try ordinary chat questions, follow-ups, local record lookups, and the unavailable-Ollama state. Regression tests use synthetic SQLite records and do not require a device, Ollama installation, or API key.
