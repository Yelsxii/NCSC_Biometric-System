"""ARIA: loopback-only Ollama chat and validated, read-only NCSC tools.

Conversation memory belongs to the authenticated administrator and is bounded.
The small local model selects queries; the application calculates real records.
No browser-to-Ollama calls, paid provider fallback, or arbitrary tool execution.
"""
from __future__ import annotations

import calendar
import datetime as dt
import json
import os
import re
import threading
import time
import urllib.error
import urllib.request
import uuid
from dataclasses import dataclass, field
from typing import Literal

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from app.attendance_insights import today, overtime_summary, minutes_label
from app.records_assistant import AssistantInput, answer as local_answer, people

TTL = 3600
MAX_CHATS = 100
MAX_TURNS = 12
MAX_HISTORY_CHARS = 6000
OLLAMA_URL = "http://127.0.0.1:11434"
LOCAL_MODELS = {"qwen3:0.6b", "qwen3:1.7b", "qwen3:4b"}
LOCK = threading.Lock()
MODEL_SLOT = threading.BoundedSemaphore(1)


class ChatInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    message: str = Field(min_length=1, max_length=3000)
    conversation_id: str | None = Field(default=None, pattern=r"^[a-f0-9]{32}$")
    context_employee_code: str | None = Field(default=None, max_length=64)
    context_month: str | None = Field(default=None, pattern=r"^\d{4}-(0[1-9]|1[0-2])$")


class Lookup(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: Literal["internship", "overtime", "offset", "attendance", "leave", "payroll"]
    employee: str | None = None
    start_date: dt.date | None = None
    end_date: dt.date | None = None
    offset_date: dt.date | None = None
    requested_minutes: int | None = Field(default=None, ge=1, le=1440)


@dataclass
class Conversation:
    owner: tuple
    history: list = field(default_factory=list)
    people: dict = field(default_factory=dict)
    updated: float = field(default_factory=time.monotonic)
    busy: bool = False


CHATS: dict[str, Conversation] = {}


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


# Never honor a system proxy or follow a redirect away from the local host.
OPENER = urllib.request.build_opener(urllib.request.ProxyHandler({}), _NoRedirect())


def _enabled():
    return os.getenv("NCSC_ASSISTANT_OLLAMA_ENABLED", "false").strip().lower() == "true"


def _model():
    return os.getenv("NCSC_ASSISTANT_OLLAMA_MODEL", "qwen3:1.7b").strip()


def _config_state():
    if not _enabled():
        return "disabled"
    if _model() not in LOCAL_MODELS:
        return "invalid_model"
    return "ready"


def _request(path, body=None, timeout=2):
    request = urllib.request.Request(OLLAMA_URL + path,
        data=json.dumps(body).encode("utf-8") if body is not None else None,
        headers={"Content-Type": "application/json"}, method="POST" if body is not None else "GET")
    with OPENER.open(request, timeout=timeout) as response:
        data = json.loads(response.read(512000))
    if not isinstance(data, dict):
        raise ValueError("Invalid Ollama response")
    return data


def status(user):
    if user.get("role") != "admin":
        return {"available": False, "authorized": False, "state": "unauthorized"}
    state = _config_state()
    if state == "ready":
        try:
            models = _request("/api/tags").get("models")
            if not isinstance(models, list):
                raise ValueError("Invalid model list")
            if not any(isinstance(m, dict) and (m.get("name") == _model() or m.get("model") == _model()) for m in models):
                state = "model_missing"
        except (OSError, ValueError, TypeError):
            state = "offline"
    return {"available": state == "ready", "authorized": True, "state": state, "model": _model()}


def available(user):
    return status(user)["available"]


def _get_chat(payload, user):
    owner = (user.get("id"), user.get("username"), user.get("role"))
    now = time.monotonic()
    with LOCK:
        for token, chat in list(CHATS.items()):
            if not chat.busy and now-chat.updated > TTL:
                del CHATS[token]
        if payload.conversation_id:
            token = payload.conversation_id
            chat = CHATS.get(token)
            if not chat or chat.owner != owner:
                raise HTTPException(409, "This conversation has expired. Start a new chat.")
        else:
            if len(CHATS) >= MAX_CHATS:
                inactive = [(v.updated, k) for k, v in CHATS.items() if not v.busy]
                if not inactive:
                    raise HTTPException(429, "The assistant is busy. Try again shortly.")
                del CHATS[min(inactive)[1]]
            token = uuid.uuid4().hex
            chat = Conversation(owner)
            CHATS[token] = chat
        if chat.busy:
            raise HTTPException(429, "Wait for the previous answer to finish.")
        chat.busy = True
        chat.updated = now
        return token, chat


def _employee_token(chat, person):
    for token, saved in chat.people.items():
        if saved["employee_code"] == person["employee_code"]:
            return token
    token = f"employee_{len(chat.people)+1}"
    chat.people[token] = person
    return token


def _redact(message, directory, chat):
    """Match full names, reordered names, and unique/ambiguous name tokens locally.

    Use opaque identifiers to keep lookup selection tied to real employees.
    The entire directory is never attached to the model request.
    """
    variants = {}
    for person in directory:
        name = person.get("display_name") or ""
        tokens = re.findall(r"[^\W\d_]+", name, flags=re.UNICODE)
        if not tokens:
            continue
        forms = [tokens, [x for x in tokens if len(x)>1]]
        if "," in name:
            last, first = name.split(",", 1)
            given = re.findall(r"[^\W\d_]+", first, flags=re.UNICODE)
            surname = re.findall(r"[^\W\d_]+", last, flags=re.UNICODE)
            forms.extend([given+surname, [x for x in given+surname if len(x)>1]])
        else:
            surname = tokens[-1:]
        # Recognize known surnames and distinctive given names when used alone.
        # Common date/month words and Taglish vocabulary must not be replaced.
        stop = {"may","june","july","march","april","august","december","january","november",
                "october","september","february","will","time","leave","work","hours","name","from"}
        forms += [[x] for x in surname+tokens if len(x)>=4 and x.casefold() not in stop]
        for words in forms:
            if not words:
                continue
            key = tuple(x.casefold() for x in words)
            variants.setdefault(key, {})[person["employee_code"]] = person
    # One pass over the original text avoids replacing an inserted opaque token.
    patterns = sorted(variants, key=lambda words:(len(words),sum(map(len,words))), reverse=True)
    if patterns:
        alternatives = ["[\\s,.'’\\-]+".join(re.escape(x) for x in words) for words in patterns]
        pattern = re.compile(r"(?<!\w)(?:"+"|".join(alternatives)+r")(?!\w)", re.I)
        def substitute(match):
            words = tuple(x.casefold() for x in re.findall(r"[^\W\d_]+", match.group(), flags=re.UNICODE))
            matched = variants.get(words,{})
            return _employee_token(chat,next(iter(matched.values()))) if len(matched)==1 else "[ambiguous employee]"
        message = pattern.sub(substitute, message)
    by_code = {str(p["employee_code"]):p for p in directory}
    message = re.sub(r"\b(?:employee|biometric|user)\s*(?:id|code|no\.?|number)\s*[:#]?\s*([A-Za-z0-9_-]+)",
        lambda m: _employee_token(chat,by_code[m.group(1)]) if m.group(1) in by_code else "[employee ID]", message, flags=re.I)
    message = re.sub(r"[\w.+-]+@[\w.-]+\.[A-Za-z]{2,}", "[email]", message)
    message = re.sub(r"(?<!\d)(?:\+63|0)9\d{9}(?!\d)", "[phone number]", message)
    return message


TOOL = {
    "type": "function",
    "function": {
        "name": "lookup_records",
        "description": "Fetch actual NCSC records. Use overtime for accumulated DTR overtime hours for one employee, offset only for an offset assessment. Use for actual record questions, not general explanations.",
        "parameters": {"type": "object", "additionalProperties": False,
            "properties": {
                "kind": {"type": "string", "enum": ["internship", "overtime", "offset", "attendance", "leave", "payroll"]},
                "employee": {"type": "string", "description": "Opaque employee_N identifier from the messages or current view; all only if explicitly requested."},
                "start_date": {"type": "string", "description": "Start YYYY-MM-DD. Omit if not specified."},
                "end_date": {"type": "string", "description": "End YYYY-MM-DD. Omit if not specified."},
                "offset_date": {"type": "string", "description": "Proposed offset date YYYY-MM-DD. Omit if unknown."},
                "requested_minutes": {"type": "integer", "description": "Requested offset duration in minutes; e.g. 8 hours = 480. Omit if unknown."}},
            "required": ["kind"]}
    }
}

INSTRUCTIONS = """You are ARIA (Administrative Records and Intelligence Assistant), the NCSC workplace AI. Answer naturally in the user's language (English, Filipino or Taglish). Be warm, professional and direct. Prefer a short paragraph for simple questions; use Markdown headings, bold and lists only when useful. Expand when asked. Help with writing, explanations and ideas. Ask a clear follow-up if needed, no forms. You run locally and have no live internet or authority to change anything.

For actual employee facts, call lookup_records. It checks internship hours, accumulated DTR overtime, offset qualification, incomplete attendance, recorded approved leave, or archived payroll. For how many overtime hours someone earned or accumulated, use overtime, not offset; do not request an offset duration. Use an employee_N identifier supplied in the conversation or clearly referred to in the current view, or all only if requested (internship, overtime and payroll require one employee). Ask which employee if unclear. Use the reporting month for unspecified dates. For offset, ask how many hours if missing; never invent approvals. The app displays verified lookup results directly. When explaining previous results, use only the verified result in the conversation; never invent numbers, dates, employee identities or policies. Do not claim to have accessed records without a lookup. If a fact is unavailable, say so. Never ask for secrets or execute commands."""


def _recent_history(history, message):
    """Keep complete recent turns within the 4096-token model's small context."""
    recent = []
    budget = max(0, MAX_HISTORY_CHARS - len(message))
    for i in range(len(history) - 2, -1, -2):
        pair = history[i:i+2]
        size = sum(len(item["content"]) for item in pair)
        if size > budget or len(recent) >= MAX_TURNS:
            break
        recent[0:0] = pair
        budget -= size
    return recent + [{"role": "user", "content": message}]


def provider_reply(history, context):
    """Normalize Ollama native chat messages into the existing tool dispatcher."""
    if _config_state() != "ready":
        raise HTTPException(503, "ARIA is not configured for a supported local model.")
    if not MODEL_SLOT.acquire(blocking=False):
        raise HTTPException(429, "ARIA is answering another question. Please try again shortly.")
    try:
        body = {"model": _model(), "messages": [{"role": "system", "content": INSTRUCTIONS+"\n"+context}] + history,
            "tools": [TOOL], "stream": False, "think": False,
            "keep_alive": "10m", "options": {"num_ctx": 4096, "num_predict": 640, "temperature": 0.2}}
        result = _request("/api/chat", body, timeout=90)
        message = result.get("message")
        if not isinstance(message, dict) or result.get("done") is False:
            raise ValueError("Missing model output")
        calls = message.get("tool_calls") or []
        if not isinstance(calls, list):
            raise ValueError("Invalid tool calls")
        if calls:
            output = []
            for item in calls:
                if not isinstance(item, dict) or not isinstance(item.get("function"), dict):
                    raise ValueError("Invalid tool call")
                function = item["function"]
                arguments = function.get("arguments")
                output.append({"type": "function_call", "name": function.get("name"),
                    "arguments": json.dumps(arguments) if isinstance(arguments, dict) else arguments})
            return output
        answer = message.get("content")
        if not isinstance(answer, str) or not answer.strip():
            raise ValueError("Empty model output")
        # Thinking traces are not answers; some model templates include tags.
        answer = re.sub(r"<think>.*?</think>", "", answer, flags=re.S).strip()
        if "<think>" in answer or not answer:
            raise ValueError("Incomplete model answer")
        return [{"type": "message", "content": [{"type": "output_text", "text": answer}]}]
    except urllib.error.HTTPError as exc:
        if exc.code == 404:
            raise HTTPException(503, f"ARIA's local model is missing. Run ollama pull {_model()} on the website computer.") from None
        raise HTTPException(502, "Ollama could not generate an answer. Check that the local model is running and try again.") from None
    except (TimeoutError, OSError, ValueError, TypeError, KeyError):
        raise HTTPException(502, "ARIA could not answer. Open Ollama on the website computer, wait a moment, and try again.") from None
    finally:
        MODEL_SLOT.release()


def _period(month):
    now=today()
    if not month:
        return now.replace(day=1),now
    try:
        start=dt.date.fromisoformat(month+"-01")
        next_month=(start.replace(day=28)+dt.timedelta(days=4)).replace(day=1)
        return start,min(now,next_month-dt.timedelta(days=1)) if start<=now else next_month-dt.timedelta(days=1)
    except ValueError:
        return now.replace(day=1),now


_MONTHS = {name.casefold(): i for i in range(1, 13) for name in (calendar.month_name[i], calendar.month_abbr[i])}
_MONTHS["sept"] = 9
_MONTH_PATTERN = "(?:" + "|".join(sorted(_MONTHS, key=len, reverse=True)) + r")\.?"
_DAY_PATTERN = r"\d{1,2}(?:st|nd|rd|th)?"
_DATE_PATTERN = re.compile(r"(?<!\w)(?:\d{4}-\d{2}-\d{2}|"
    + _MONTH_PATTERN + r"\s+" + _DAY_PATTERN + r"(?:,?\s+\d{4})?|"
    + _DAY_PATTERN + r"\s+" + _MONTH_PATTERN + r"(?:,?\s+\d{4})?|today|yesterday)(?!\w)", re.I)


def _date_value(value, anchor, previous=False):
    value = value.casefold().strip()
    if value in ("today", "yesterday"):
        return today() - dt.timedelta(days=(value=="yesterday"))
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", value):
        return dt.date.fromisoformat(value)
    month = next(_MONTHS[word] for word in re.findall(r"[a-z]+", value) if word in _MONTHS)
    numbers = re.findall(r"\d+", value)
    year = int(numbers[1]) if len(numbers)==2 else anchor.year
    result = dt.date(year, month, int(numbers[0]))
    # Only roll a range's start into the previous year when it crosses a
    # calendar-year boundary; a later day in the same month is not last year.
    if len(numbers)==1 and previous and result > anchor and result.month > anchor.month:
        result = result.replace(year=year-1)
    return result


def _overtime_period(message, month):
    """Resolve explicit common date ranges; never silently drop a date hint."""
    q = message.casefold()
    now = today()
    try:
        dates = list(_DATE_PATTERN.finditer(q))
        if len(dates)==2:
            between = q[dates[0].end():dates[1].start()]
            if not re.search(r"\b(?:to|until|til|through|and|hanggang|up to|as of)\b|[–—-]", between):
                return None
            end = _date_value(dates[1].group(), now)
            start = _date_value(dates[0].group(), end, previous=True)
            return (start, end) if start<=end else None
        if len(dates)>2:
            return None
        if len(dates)==1:
            part = dates[0]
            date = _date_value(part.group(), now)
            before = q[:part.start()]
            if re.search(r"\b(?:from|since|mula(?: sa)?)\s*$", before):
                return date, now
            if re.search(r"\b(?:as of|up to|until|hanggang)\s*$", before):
                return _period(month)[0], date
            # A single date with an incomplete range must not become a one-day total.
            if re.search(r"\b(?:from|since|between|to|through|until|hanggang)\b", q):
                return None
            return date, date
        if re.search(r"\blast month\b", q):
            end = now.replace(day=1)-dt.timedelta(days=1)
            return end.replace(day=1),end
        if re.search(r"\bthis month\b", q):
            return now.replace(day=1),now
        if re.search(r"\b(?:this|last) week\b",q):
            start=now-dt.timedelta(days=now.weekday())
            return (start-dt.timedelta(days=7),start-dt.timedelta(days=1)) if "last week" in q else (start,now)
        if re.search(r"\bthis year\b",q):
            return now.replace(month=1,day=1),now
        months=list(re.finditer(r"(?<!\w)("+_MONTH_PATTERN+r")(?:\s+(\d{4}))?(?!\w)",q))
        if len(months)==1 and not re.search(r"\b(?:from|since|between|to|until|through|hanggang)\b",q):
            m=months[0]; number=_MONTHS[m[1].rstrip(".")]
            year=int(m[2]) if m[2] else now.year-(number>now.month)
            start=dt.date(year,number,1)
            return start,min(now,start.replace(day=calendar.monthrange(year,number)[1]))
        if months or re.search(r"\b(?:from|since|between|until|through|hanggang|last|next)\b|\d{1,4}[/.-]\d{1,2}|\b\d{4}\b",q):
            return None
        return _period(month)
    except (ValueError, StopIteration, IndexError):
        return None


def _direct_overtime_request(message, current, month):
    """Fast, deterministic routing for actual DTR overtime-total questions."""
    q=message.casefold()
    if not re.search(r"\bovertime\b|\bot\b",q) or not re.search(
        r"\b(?:how many|how much|total|accumulat\w*|earned|rendered|ilang|ilan|naipon|sum|show|check)\b",q):
        return None
    # Do not confuse a recorded DTR total with an offset assessment, approval,
    # entitlement, compensation calculation, or general HR policy question.
    if re.search(r"\b(?:offset\w*|qualif\w*|approved|approval|eligib\w*|policy|entitlement|entitled|minimum|require\w*|payroll|salary|rate|compensat\w*|can|should|need)\b",q):
        return None
    employees=list(dict.fromkeys(re.findall(r"\bemployee_\d+\b",q)))
    has_period=bool(_DATE_PATTERN.search(q) or re.search(r"\b(?:last|this)\s+(?:month|week|year)\b",q))
    if not employees and "[ambiguous employee]" not in q and not current and not has_period:
        return None
    if re.search(r"\ball employees\b|\beveryone\b",q) or len(employees)>1 or "[ambiguous employee]" in q:
        return {"answer":"Which employee's DTR overtime would you like me to total? Please give one employee's full name."}
    employee=employees[0] if employees else current
    if not employee:
        return {"answer":"Whose DTR overtime should I check? Please give the employee's name."}
    period=_overtime_period(q,month)
    if not period or period[0]>period[1]:
        return {"answer":"Please specify the overtime period, for example October 1, 2026 to today."}
    return {"kind":"overtime","employee":employee,"start_date":period[0].isoformat(),"end_date":period[1].isoformat()}


def _overtime_answer(code, start, end):
    data=overtime_summary(code,start,end)
    first=dt.date.fromisoformat(data["start_date"])
    last=dt.date.fromisoformat(data["end_date"])
    name=data["employee"]["display_name"]
    label=lambda date: f"{date.strftime('%b')} {date.day}, {date.year}"
    seconds=data["total_seconds"]
    if seconds is None:
        reply=f"**{name}** — {label(first)} to {label(last)}\n\nNo resolved DTR overtime values were found for this period."
    else:
        duration=minutes_label(seconds//60)+(f" {seconds%60:02d}s" if seconds%60 else "")
        reply=f"**{name}** — {label(first)} to {label(last)}\n\n**Total DTR overtime: {duration}** across {data['overtime_days']} overtime date(s)."
    if data["held_dates"]:
        reply+=f"\n\n{len(data['held_dates'])} date(s) with incomplete or conflicting attendance are excluded."
    reply+="\n\nThis is recorded DTR overtime, not an approved offset balance."
    return {"answer":reply,"sources":["Employee Attendance • Overtime earned"]}


def _lookup(args, chat, user, month, directory):
    try:
        lookup=Lookup.model_validate_json(args)
    except (ValidationError,TypeError,ValueError):
        return {"answer":"Could you clarify the type of record, employee, and period you want to check?","sources":[]},None
    if lookup.employee=="all" and lookup.kind in ("internship","overtime","payroll"):
        return {"answer":"Which employee would you like me to check?","sources":[]},None
    person=chat.people.get(lookup.employee or "")
    if lookup.employee!="all" and (not person or not any(p["employee_code"]==person["employee_code"] for p in directory)):
        return {"answer":"Which employee should I check? Please give the name, or say all employees for a directory-wide attendance, leave or offset check.","sources":[]},None
    if lookup.kind=="offset" and lookup.requested_minutes is None:
        return {"answer":"How many hours of offset would you like to assess?","sources":[]},None
    default_start,default_end=_period(month)
    start=lookup.start_date or default_start
    end=lookup.end_date or default_end
    if lookup.kind in ("offset","overtime"):
        end=min(end,today())
    if start>end:
        return {"answer":"Please clarify the reporting period. For overtime, the period must already have elapsed.","sources":[]},None
    try:
        query=AssistantInput(question=lookup.kind,employee_code=person["employee_code"] if person else None,
            start_date=start,end_date=end,offset_date=lookup.offset_date,requested_minutes=lookup.requested_minutes or 480,use_openai=False)
        data=_overtime_answer(query.employee_code, query.start_date, query.end_date) if lookup.kind=="overtime" else local_answer(query,user)
    except (HTTPException,ValidationError) as exc:
        return {"answer":str(exc.detail) if isinstance(exc,HTTPException) else "Please choose a valid reporting period and offset duration.","sources":[]},None
    # Only the selected result summary is retained for local follow-ups.
    return data, f"Local {lookup.kind} lookup for {lookup.employee}, {start.isoformat()} to {end.isoformat()}, requested minutes {lookup.requested_minutes}, proposed offset date {lookup.offset_date}. Verified result displayed to the user."


def _quick_reply(message):
    """Respond immediately to simple greetings and ARIA's own introduction.
    Never use this shortcut for record queries or mixed requests.
    """
    cleaned = re.sub(r"[^\w\s]", " ", message.casefold())
    cleaned = " ".join(cleaned.split())
    if re.fullmatch(r"(?:hi|hello|hey|good morning|good afternoon|good evening)(?: aria)?", cleaned):
        return "Hello! I’m ARIA. How can I help you today?"
    if re.fullmatch(r"(?:(?:hi|hello|hey) aria )?(?:introduce yourself|who are you|what is aria|what does aria stand for)", cleaned):
        return ("I'm **ARIA**, your Administrative Records and Intelligence Assistant.\n\n"
                "I can help with general questions, writing, and read-only NCSC records such as attendance, internship hours, overtime, leave and payroll.\n\n"
                "What would you like to do today?")
    return None


def chat_answer(payload:ChatInput,user):
    if user.get("role")!="admin":
        raise HTTPException(403,"The AI assistant is available to authorized administrators only.")
    if _config_state() != "ready":
        raise HTTPException(503,"ARIA is disabled or its local model is not configured. Ask your administrator to enable the Ollama integration.")
    message=payload.message.strip()
    if not message:
        raise HTTPException(422,"Enter a message.")
    token,chat=_get_chat(payload,user)
    try:
        quick = _quick_reply(message)
        if quick is not None:
            chat.history=(_recent_history(chat.history,message)+[{"role":"assistant","content":quick}])[-MAX_TURNS:]
            return {"answer":quick,"sources":[],"record_lookup":False,"conversation_id":token}
        directory=people()
        current=next((p for p in directory if p["employee_code"]==payload.context_employee_code),None)
        current_token=_employee_token(chat,current) if current else None
        cleaned=_redact(message,directory,chat)
        context=f"Today (Philippines): {today().isoformat()}. Current reporting month: {payload.context_month or today().strftime('%Y-%m')}. Currently viewed employee: {current_token or 'none'}."
        history=_recent_history(chat.history, cleaned)
        direct=_direct_overtime_request(cleaned,current_token,payload.context_month)
        if direct and "answer" in direct:
            output=[{"type":"message","content":[{"type":"output_text","text":direct["answer"]}]}]
        elif direct:
            output=[{"type":"function_call","name":"lookup_records","arguments":json.dumps(direct)}]
        else:
            output=provider_reply(history,context)
        calls=[item for item in output if isinstance(item,dict) and item.get("type")=="function_call"]
        if calls:
            if len(calls)!=1 or calls[0].get("name")!="lookup_records":
                raise HTTPException(502,"The AI requested an unsupported action. Please rephrase your question.")
            result,memory=_lookup(calls[0].get("arguments"),chat,user,payload.context_month,directory)
            reply=result["answer"]
            # Local-only follow-up memory contains the authoritative summary,
            # not raw records. Redact names to keep identifiers stable.
            safe_reply=(memory+"\nVerified local result: "+_redact(reply,directory,chat)) if memory else reply
            policy=result.get("report_assessment")
            report_person=next((p.get("display_name") for p in directory if policy and p["employee_code"]==policy.get("employee_code")),None)
            response={"answer":reply,"sources":result.get("sources",[]),"report_assessment":policy,"report_employee_name":report_person,"record_lookup":bool(memory)}
        else:
            reply="\n".join((part.get("text") or part.get("refusal") or "") for item in output if isinstance(item,dict) and item.get("type")=="message"
                for part in item.get("content",[]) if part.get("type") in ("output_text","refusal")).strip()
            if not reply:
                raise HTTPException(502,"The AI returned no answer. Please try again.")
            safe_reply=reply
            # Opaque employee references may be shown as names only on the local server.
            reply=re.sub(r"\bemployee_\d+\b",lambda m:chat.people.get(m.group(),{}).get("display_name",m.group()),reply)
            response={"answer":reply,"sources":[],"record_lookup":False}
        chat.history=(history+[{"role":"assistant","content":safe_reply[:3000]}])[-MAX_TURNS:]
        return {**response,"conversation_id":token}
    finally:
        with LOCK:
            chat.busy=False
            chat.updated=time.monotonic()
