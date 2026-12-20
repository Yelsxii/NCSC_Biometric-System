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
from contextlib import closing
from dataclasses import dataclass, field
from typing import Literal

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from app.attendance_insights import today, overtime_summary, minutes_label
from app.records_assistant import AssistantInput, answer as local_answer, people
from app.db import connect
from app.assistant_catalog import CATALOG, SystemQuery, execute_query, catalog_prompt, guide_text
from app.aria_format import date_label, date_range, quantity

TTL = 3600
MAX_CHATS = 100
MAX_SAVED_CHATS = 100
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
    complete: bool = False


@dataclass
class Conversation:
    owner: tuple
    history: list = field(default_factory=list)
    transcript: list = field(default_factory=list)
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


def _owner(user):
    return (user.get("id"),user.get("username"),user.get("role"))


def _load_saved_chat(token,owner):
    with closing(connect()) as con:
        row=con.execute("""SELECT * FROM aria_conversations WHERE token=? AND owner_id=? AND owner_username=? AND owner_role=?""",(token,*owner)).fetchone()
    if not row:
        return None
    return Conversation(owner,history=json.loads(row["model_history_json"]),people=json.loads(row["people_json"]),
                        transcript=json.loads(row["transcript_json"]))


def _save_chat(token,chat):
    with closing(connect()) as con, con:
        con.execute("""INSERT INTO aria_conversations(token,owner_id,owner_username,owner_role,model_history_json,people_json,transcript_json,updated_at)
          VALUES(?,?,?,?,?,?,?,?) ON CONFLICT(token) DO UPDATE SET model_history_json=excluded.model_history_json,
          people_json=excluded.people_json,transcript_json=excluded.transcript_json,updated_at=excluded.updated_at
          WHERE owner_id=excluded.owner_id AND owner_username=excluded.owner_username AND owner_role=excluded.owner_role""",
          (token,*chat.owner,json.dumps(chat.history,ensure_ascii=False),json.dumps(chat.people,ensure_ascii=False),
           json.dumps(chat.transcript,ensure_ascii=False),time.time()))
        # Bound saved history by count, not an idle timer. The most recent chat survives restarts.
        con.execute("""DELETE FROM aria_conversations WHERE owner_id=? AND token IN
          (SELECT token FROM aria_conversations WHERE owner_id=? ORDER BY updated_at DESC LIMIT -1 OFFSET ?)""",
          (chat.owner[0],chat.owner[0],MAX_SAVED_CHATS))


def _get_chat(payload,user):
    owner=_owner(user);now=time.monotonic()
    with LOCK:
        # TTL removes inactive entries from process memory only, not saved chats.
        for token,chat in list(CHATS.items()):
            if not chat.busy and now-chat.updated>TTL:
                del CHATS[token]
        token=payload.conversation_id or uuid.uuid4().hex
        chat=CHATS.get(token)
        if chat and chat.owner!=owner:
            raise HTTPException(409,"This conversation is unavailable. Start a new chat.")
        if chat is None:
            chat=_load_saved_chat(token,owner) if payload.conversation_id else Conversation(owner)
            if chat is None:
                raise HTTPException(409,"This conversation is unavailable. Start a new chat.")
            if len(CHATS)>=MAX_CHATS:
                inactive=[(v.updated,k) for k,v in CHATS.items() if not v.busy]
                if not inactive:
                    raise HTTPException(429,"The assistant is busy. Try again shortly.")
                del CHATS[min(inactive)[1]]
            CHATS[token]=chat
        if chat.busy:
            raise HTTPException(429,"Wait for the previous answer to finish.")
        chat.busy=True;chat.updated=now
        return token,chat


def conversation_transcript(token,user):
    if user.get("role")!="admin":
        raise HTTPException(403,"Administrator access required.")
    if not re.fullmatch(r"[a-f0-9]{32}",token):
        raise HTTPException(404,"Conversation unavailable.")
    # Read the committed snapshot only, never another user's in-flight memory.
    chat=_load_saved_chat(token,_owner(user))
    if not chat:
        raise HTTPException(404,"Conversation unavailable.")
    messages=[]
    for item in chat.transcript:
        entry=dict(item)
        if entry.get("role")=="assistant":
            old=entry["content"]
            clean=_clean_answer(old)
            if old!=clean and not entry.get("sources"):
                clean="That earlier reply was not confirmed by a fresh records check. Please ask the question again."
            entry["content"]=clean
        messages.append(entry)
    return {"conversation_id":token,"messages":messages}


def _finish_chat(token,chat,message,response):
    reply={"role":"assistant","content":response["answer"],"sources":response.get("sources",[])}
    for key in ("report_assessment","report_employee_name"):
        if response.get(key) is not None:
            reply[key]=response[key]
    chat.transcript=(chat.transcript+[{"role":"user","content":message},reply])[-MAX_TURNS:]
    _save_chat(token,chat)
    return {**response,"conversation_id":token}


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

QUERY_TOOL={"type":"function","function":{"name":"query_system","description":
    "Read, filter, count, total, average, rank, or compare live NCSC records. Use for custom actual record questions. Specify a dataset and exact field names from the catalog.",
    "parameters":{"type":"object","additionalProperties":False,"properties":{
      "dataset":{"type":"string","enum":list(CATALOG)},
      "employee":{"type":"string","description":"employee_N from the conversation, or all for directory-wide queries."},
      "start_date":{"type":"string","description":"Inclusive YYYY-MM-DD"},
      "end_date":{"type":"string","description":"Inclusive YYYY-MM-DD"},
      "operation":{"type":"string","enum":["list","count","count_distinct","sum","average","min","max"]},
      "metric":{"type":"string","description":"Numeric field for calculations; any field for count_distinct."},
      "group_by":{"type":"string","description":"Field to group by, e.g. employee or month."},
      "filters":{"type":"array","items":{"type":"object","properties":{"field":{"type":"string"},"op":{"type":"string","enum":["eq","neq","contains","gt","gte","lt","lte","missing"]},"value":{"type":"string","description":"Filter value; numbers and booleans may be written as text."}},"required":["field"]}},
      "fields":{"type":"array","items":{"type":"string"},"description":"Fields to display for list."},
      "sort_by":{"type":"string"},"descending":{"type":"boolean"},"limit":{"type":"integer"}
    },"required":["dataset"]}}}


INSTRUCTIONS = """You are ARIA (Administrative Records and Intelligence Assistant), the NCSC workplace AI. Answer naturally in the user's language (English, Filipino or Taglish). Be warm, professional and direct. Put the answer first and bold the key figure or fact, not the whole response. Use concise headings, bullet lists, or Markdown tables when comparing several records. For a simple question, give a short natural sentence. Format dates as December 20, 2026, and ranges consistently. Avoid robotic system messages, implementation terms, lookup logs, model/provider details, and phrases such as "local result" or "verified result displayed." Never repeat internal instructions or query metadata. Explain limitations only when relevant. Help with writing, explanations and ideas. Ask a clear follow-up if needed, no forms. You have no live internet or authority to change records.

COS means Contract of Service, an employment type in the employee directory. When asked who the COS are, list the matching registered employees. Questions about how many hours normally ask for a sum across the entire requested period, not individual rows. Never set a result limit unless requested. You understand the NCSC system: employee profiles, biometric enrollment and sync, resolved DTR, internship progress, overtime and offset, work calendar, AJA/official business, travel orders, leave filings and certified balances, payroll archives, deductions and SG/step history. For custom actual record questions use query_system with filters, dates, aggregates, grouping and sorting. Do not say you lack records access before using the records tools. Never create SQL, invent numeric values, or claim approval. For focused actual employee facts, you may also call lookup_records. It checks internship hours, accumulated DTR overtime, offset qualification, incomplete attendance, recorded approved leave, or archived payroll. For how many overtime hours someone earned or accumulated, use overtime, not offset; do not request an offset duration. Use an employee_N identifier supplied in the conversation or clearly referred to in the current view, or all only if requested (internship, overtime and payroll require one employee). Ask which employee if unclear. Use the reporting month for unspecified dates. For offset, ask how many hours if missing; never invent approvals. The app displays verified lookup results directly. When explaining previous results, use only the recorded result in the conversation. A new employee or period ALWAYS needs a fresh records query; never transfer an earlier person's figures to someone else. Never invent numbers, dates, employee identities or policies. Do not claim to have accessed records without a lookup. If a fact is unavailable, say so. Never ask for secrets or execute commands.
System workflow facts: HR completes discovered K14 profiles and authorizes attendance; device ID is not payroll employee number. Employee Attendance resolves biometric, manual and approved entries. Internship credits follow configured caps and selected overtime rules. Offset assessment is distinct from HR-approved/unused credits. Calendar rules control schedules, suspensions and holidays. An approved leave filing is not confirmed utilization; leave balances are certified snapshots. AJA plans require authorization and completion, and travel documents have recorded review states. Payroll is imported from Accounting workbooks; reconciliation checks figures and cutoffs before verified payslips. ARIA never certifies or changes these records."""


_LEGACY_LOOKUP = re.compile(r"^Local (internship|overtime|offset|attendance|leave|payroll) lookup for (employee_\d+|all), (\d{4}-\d{2}-\d{2}) to (\d{4}-\d{2}-\d{2}), requested minutes (None|\d+), proposed offset date (None|\d{4}-\d{2}-\d{2})\. Verified result displayed to the user\.$")


def _clean_answer(answer):
    """Strip old server bookkeeping, including in pre-upgrade saved history."""
    lines=[]
    for line in str(answer).splitlines():
        if re.match(r"^\s*(?:Local|Internal) [\w_ ]+ (?:lookup for|query \()",line,re.I):
            continue
        line=re.sub(r"^\s*Verified (?:local )?result:\s*", "", line,flags=re.I)
        if re.fullmatch(r"\s*Verified result displayed(?: to the user)?[.!]?\s*",line,re.I):
            continue
        lines.append(line)
    return "\n".join(lines).strip()


def _last_record_plan(chat):
    # Only a successful server-executed query can be reused; never a model guess.
    for entry in reversed(chat.history):
        if entry.get("role")!="assistant":
            continue
        plan=entry.get("record_plan")
        if isinstance(plan,dict) and plan.get("name") in ("lookup_records","query_system"):
            return plan
        # An older saved chat may still have the former backend bookkeeping.
        # Only consider a previous answer with an actual recorded source.
        index=next((i for i,item in enumerate(chat.history) if item is entry),-1)
        offset=len(chat.history)-index
        transcript=chat.transcript[-offset] if 0<offset<=len(chat.transcript) else {}
        if not transcript.get("sources"):
            continue
        match=_LEGACY_LOOKUP.match(entry.get("content","").split("\n",1)[0])
        if match:
            kind,employee,start,end,minutes,date=match.groups()
            return {"name":"lookup_records","arguments":{"kind":kind,"employee":employee,"start_date":start,"end_date":end,"requested_minutes":None if minutes=="None" else int(minutes),"offset_date":None if date=="None" else date}}
    return None


def _normalize_record_question(message):
    return re.sub(r"\b(?:ovetime|overtme|overime|overtim|over\s+time)\b","overtime",message,flags=re.I)


def _resolve_followup_typo(cleaned,directory,chat):
    # Match one simple misspelling only in an explicit employee substitution.
    if re.search(r"\bemployee_\d+\b|\[ambiguous employee\]",cleaned):
        return cleaned
    match=re.match(r"^(?:how about|what about|same for|and|paano naman si)\s+([^\W\d_]{5,})\b",cleaned,re.I)
    if not match or match[1].casefold() in _MONTHS:
        return cleaned
    word=match[1].casefold()
    def one_edit(a,b):
        if a==b or abs(len(a)-len(b))>1:
            return False
        if len(a)==len(b):
            return sum(x!=y for x,y in zip(a,b))==1
        a,b=sorted((a,b),key=len)
        return any(b[:i]+b[i+1:]==a for i in range(len(b)))
    matches={}
    for person in directory:
        name=person.get("display_name","")
        surname=name.split(",")[0] if "," in name else name.split()[-1] if name.split() else ""
        if len(surname)>=5 and one_edit(word,surname.casefold()):
            matches[person["employee_code"]]=person
    if len(matches)==1:
        token=_employee_token(chat,next(iter(matches.values())))
        return cleaned[:match.start(1)]+token+cleaned[match.end(1):]
    return cleaned


def _full_detail_request(q):
    return bool(re.search(r"\b(?:show|list|give|display|view)\s+(?:us\s+|me\s+)?(?:the\s+)?(?:complete|all|full|every)\b|\b(?:complete|full)\s+(?:list|records|breakdown|details)|\b(?:all|every)\s+(?:days|dates|records|entries)|\b(?:daily|day.by.day|breakdown)\b",q,re.I))


def _requested_limit(q):
    # A model's arbitrary default must never shorten a user-requested complete list.
    if _full_detail_request(q):
        return None
    match=re.search(r"\btop\s+(\d{1,3})\b|\b(?:first|last|show|list|give)\s+(\d{1,3})\s+(?:records|results|rows|employees|names|entries|items)\b",q,re.I)
    if match:
        number=int(match[1] or match[2])
        if 1<=number<=500:return number
    if re.search(r"\b(?:highest|lowest|most|least)\b",q,re.I) and not re.search(r"\b(?:all|each|compare)\b",q,re.I):
        return 1
    return None


def _followup_record_plan(message, previous, month):
    """Replay the last successful query, with a new explicitly named employee/period.

    Short substitution questions do not go to the model, so it cannot copy the
    previous employee's figures. Longer, new requests must use the regular planner.
    """
    if not previous:
        return None
    q=message.casefold().strip(" ?.!,:")
    named=list(dict.fromkeys(re.findall(r"\bemployee_\d+\b",q)))
    continuation=re.match(r"^(?:and|how about|what about|same for|also|for|i mean|sorry|actually|from|since|between|paano naman(?: si| kay)?|si)\b",q)
    complete=_full_detail_request(q)
    short_name=re.fullmatch(r"(?:(?:and|how about|what about|same for|also|for|paano naman(?: si| kay)?|si)\s+)?(?:employee_\d+|\[ambiguous employee\]|\[employee id\])(?:['’]s)?",q)
    if not continuation and not short_name and not complete:
        return None
    # Explicit new record type or calculation: allow normal intent routing.
    if not short_name and not complete and re.search(r"\b(?:attendance|overtime|undertime|offset|leave|payroll|salary|deductions?|internship|hours|compare|average|rank|highest|lowest|total|list|show|why|how many|how much)\b",q):
        return None
    if "[ambiguous employee]" in q or "[employee id]" in q or len(named)>1:
        return {"answer":"Which employee did you mean? Please give one full name."}
    plan=json.loads(json.dumps(previous))
    args=plan["arguments"]
    if complete and re.search(r"\b(?:overtime|undertime|leave|payroll|internship|offset|attendance)\b",q):
        # An expressly different record category is a new inquiry, not a replay.
        if args.get("kind") not in (None,"overtime") and "overtime" in q:
            return None
        if args.get("kind")=="overtime" and re.search(r"\b(?:undertime|leave|payroll|internship|offset|attendance)\b",q) and "overtime" not in q:
            return None
    if complete and args.get("kind")=="overtime":
        args["complete"]=True
    elif complete and plan["name"]=="query_system":
        args["limit"]=None
        if args.get("dataset")=="attendance" and args.get("metric")=="overtime":
            args.update(operation="list",metric=None,group_by=None,fields=["date","overtime"])
    if named:
        if plan["name"]=="query_system" and not CATALOG[args["dataset"]].person:
            return {"answer":"Which employee record would you like me to check?"}
        # Replace any employee-only filter rather than retaining the old name.
        args["employee"]=named[0]
        if plan["name"]=="query_system":
            args["filters"]=[f for f in args.get("filters",[]) if f["field"] not in ("employee","employee_code","employee_no")]
    remainder=re.sub(r"\bemployee_\d+\b","",q)
    remainder=re.sub(r"^(?:and|how about|what about|same for|also|for|i mean|sorry|actually|paano naman(?: si| kay)?|si)\s*","",remainder).strip(" ,?")
    if complete:
        remainder=re.sub(r"\b(?:show|list|give|display|view)\s+(?:us\s+|me\s+)?(?:the\s+)?(?:complete|all|full|every)(?:\s+(?:list|records|breakdown|details|days|dates|entries))?\b","",remainder).strip(" ,?")
        if not named and remainder and not re.match(r"^(?:from|since|between|in|on|this|last|next)\b",remainder):
            # Unknown name before a new date range: keep the date and query,
            # but don't run it against the previous employee.
            match=re.search(r"\b(?:from|since|between)\b",remainder)
            if match:
                period=_overtime_period(remainder[match.start():],month)
                if period:
                    args.update(employee=None,start_date=period[0].isoformat(),end_date=period[1].isoformat())
                    return {"answer":"Which employee did you mean? Please provide their full name.","pending_plan":plan}
    if remainder:
        is_date=bool(_DATE_PATTERN.search(remainder) or re.search(r"\b(?:this|last|next)\s+(?:month|week|year)\b|\b"+_MONTH_PATTERN+r"\b",remainder,re.I))
        if not is_date:
            if not named and len(remainder.split())<=5:
                return {"answer":"Which employee would you like me to check? Please provide their full name."}
            return None
        period=_overtime_period(remainder,month,future=args.get("dataset") in ("leave","travel","aja","activities","holidays","work_arrangements"))
        if not period or period[0]>period[1]:
            return {"answer":"Which date range would you like me to check?"}
        args.update(start_date=period[0].isoformat(),end_date=period[1].isoformat())
        if args.get("kind")=="offset":
            args["offset_date"]=None
    elif not named and not complete:
        return None
    return plan


def _recent_history(history, message, transcript=None):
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
    result=[]
    for i,item in enumerate(recent):
        content=item["content"]
        if item["role"]=="assistant":
            cleaned=_clean_answer(content)
            offset=len(recent)-i
            saved=(transcript or [])[-offset] if transcript and offset<=len(transcript) else {}
            if transcript is not None and content!=cleaned and not saved.get("sources"):
                cleaned="That earlier answer was not confirmed by a fresh records check."
            content=cleaned
        result.append({"role":item["role"],"content":content})
    return result+[{"role":"user","content":message}]


def provider_reply(history, context):
    """Normalize Ollama native chat messages into the existing tool dispatcher."""
    if _config_state() != "ready":
        raise HTTPException(503, "ARIA is not configured for a supported local model.")
    if not MODEL_SLOT.acquire(blocking=False):
        raise HTTPException(429, "ARIA is answering another question. Please try again shortly.")
    try:
        body = {"model": _model(), "messages": [{"role": "system", "content": INSTRUCTIONS+"\nRecords catalog (allowed field names):\n"+catalog_prompt()+"\n"+context}] + history,
            "tools": [TOOL,QUERY_TOOL], "stream": False, "think": False,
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
    + _DAY_PATTERN + r"\s+" + _MONTH_PATTERN + r"(?:,?\s+\d{4})?|today|yesterday|tomorrow)(?!\w)", re.I)


def _date_value(value, anchor, previous=False):
    value = value.casefold().strip()
    if value in ("today", "yesterday", "tomorrow"):
        return today()+dt.timedelta(days={"today":0,"yesterday":-1,"tomorrow":1}[value])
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


def _overtime_period(message, month, future=False):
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
            month_start=re.search(r"\b(?:from|since)\s+("+_MONTH_PATTERN+r")(?:\s+(\d{4}))?\s+(?:to|until|through|up to|hanggang)\s*$",q[:part.start()])
            if month_start:
                end=_date_value(part.group(),now)
                number=_MONTHS[month_start[1].rstrip(".")]
                year=int(month_start[2]) if month_start[2] else end.year-(number>end.month)
                start=dt.date(year,number,1)
                return (start,end) if start<=end else None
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
        if re.search(r"\bnext month\b",q):
            start=(now.replace(day=28)+dt.timedelta(days=4)).replace(day=1)
            return start,start.replace(day=calendar.monthrange(start.year,start.month)[1])
        if re.search(r"\bnext week\b",q):
            start=now+dt.timedelta(days=7-now.weekday())
            return start,start+dt.timedelta(days=6)
        if re.search(r"\blast month\b", q):
            end = now.replace(day=1)-dt.timedelta(days=1)
            return end.replace(day=1),end
        if re.search(r"\bthis month\b", q):
            return now.replace(day=1),now
        if re.search(r"\b(?:this|last) week\b",q):
            start=now-dt.timedelta(days=now.weekday())
            return (start-dt.timedelta(days=7),start-dt.timedelta(days=1)) if "last week" in q else (start,now)
        if re.search(r"\blast year\b",q):
            return dt.date(now.year-1,1,1),dt.date(now.year-1,12,31)
        if re.search(r"\bthis year\b",q):
            return now.replace(month=1,day=1),now
        months=list(re.finditer(r"(?<!\w)("+_MONTH_PATTERN+r")(?:\s+(\d{4}))?(?!\w)",q))
        if len(months)==2 and re.search(r"\b(?:to|until|through|and|hanggang)\b|[–—-]",q[months[0].end():months[1].start()]):
            m1,m2=months
            n1,n2=(_MONTHS[m[1].rstrip(".")] for m in months)
            y2=int(m2[2]) if m2[2] else now.year-(n2>now.month)
            y1=int(m1[2]) if m1[2] else y2-(n1>n2)
            start=dt.date(y1,n1,1);end=dt.date(y2,n2,calendar.monthrange(y2,n2)[1])
            if not future:end=min(end,now)
            return (start,end) if start<=end else None
        if len(months)==1 and not re.search(r"\b(?:from|since|between|to|until|through|hanggang)\b",q):
            m=months[0]; number=_MONTHS[m[1].rstrip(".")]
            year=int(m[2]) if m[2] else now.year-(number>now.month)
            start=dt.date(year,number,1)
            return start,start.replace(day=calendar.monthrange(year,number)[1]) if future else min(now,start.replace(day=calendar.monthrange(year,number)[1]))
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
    if re.search(r"\b(?:how many|count|ilang|ilan)\s+(?:overtime\s+(?:days|dates)|(?:days|dates)\s+(?:of|with)\s+overtime)\b",q):
        return None
    # Do not confuse a recorded DTR total with an offset assessment, approval,
    # entitlement, compensation calculation, or general HR policy question.
    if re.search(r"\b(?:offset\w*|qualif\w*|approved|approval|eligib\w*|policy|entitlement|entitled|minimum|require\w*|payroll|salary|rate|compensat\w*|can|should|need)\b",q):
        return None
    employees=list(dict.fromkeys(re.findall(r"\bemployee_\d+\b",q)))
    has_period=bool(_DATE_PATTERN.search(q) or re.search(r"\b(?:last|this)\s+(?:month|week|year)\b",q))
    if not employees and "[ambiguous employee]" not in q and not current and not has_period:
        return None
    if re.search(r"\ball employees\b|\beveryone\b|\b(?:who|which|highest|lowest|most|least|rank|compare|each)\b",q) or len(employees)>1 or re.search(r"\b(?:average|per month|more than|less than|at least|at most|excluding|except|top|percentage)\b",q):
        return None
    if "[ambiguous employee]" in q:
        return {"answer":"Which employee's DTR overtime would you like me to total? Please give one employee's full name."}
    employee=employees[0] if employees else current
    if not employee:
        return {"answer":"Whose DTR overtime should I check? Please give the employee's name."}
    period=_overtime_period(q,month)
    if not period or period[0]>period[1]:
        return {"answer":"Please specify the overtime period, for example November 17, 2026 to December 16, 2026.","pending_plan":{"name":"lookup_records","arguments":{"kind":"overtime","employee":employee}}}
    return {"kind":"overtime","employee":employee,"start_date":period[0].isoformat(),"end_date":period[1].isoformat(),"complete":_full_detail_request(q) or bool(re.search(r"\b(?:list|per day)\b",q))}


def _overtime_answer(code, start, end, complete=False):
    data=overtime_summary(code,start,end,include_days=True) if complete else overtime_summary(code,start,end)
    first=dt.date.fromisoformat(data["start_date"])
    last=dt.date.fromisoformat(data["end_date"])
    name=data["employee"]["display_name"]
    seconds=data["total_seconds"]
    period=date_range(first,last)
    if seconds is None:
        reply=f"I found no resolved overtime totals for **{name}**.\n\n**Period:** {period}"
    else:
        duration=minutes_label(seconds//60)+(f" {seconds%60:02d}s" if seconds%60 else "")
        reply=f"**{name}** accumulated **{duration}** of recorded overtime.\n\n**Period:** {period}\n\n- **Days with overtime:** {data['overtime_days']}"
    if data["held_dates"]:
        count=len(data["held_dates"])
        reply+=f"\n- **Excluded:** {quantity(count,'attendance date')} with incomplete or conflicting entries."
    if complete:
        from app.aria_format import table
        days=data.get("days",[])
        reply+="\n\n### Daily overtime\n\n"+table(["Date","Overtime","Status"],[(date_label(d["date"]),minutes_label(d["seconds"]//60)+(f" {d['seconds']%60:02d}s" if d["seconds"]%60 else "") if d["seconds"] is not None else "Not recorded",d["status"]) for d in days]) if days else ""
        if days:reply+=f"\n\nAll **{len(days)} dates** in the period are included."
    reply+="\n\n*Recorded overtime is not an approved offset balance.*"
    return {"answer":reply,"sources":["Employee Attendance • Overtime earned"]}



def _record_language(message):
    q=message.casefold()
    return bool(re.search(r"\b(?:employee_\d+|employee\w*|staff|cos|permanent|attendance|dtr|punch|overtime|undertime|internship|ojt|gip|offset|leave|payroll|payslip|salary|deduction|biometric|sync|travel|aja|holiday|work calendar|work arrangement|official business|work.code)\b",q)
                and re.search(r"\b(?:how many|how much|what|which|who|when|where|list|show|count|total|compare|highest|lowest|most|least|remaining|balance|check|find|analy[sz]e|calculate|summari[sz]e|rank|breakdown|trend|ilang|ilan|sino|magkano|kailan|natitira)\b",q)
                and not re.search(r"\b(?:explain|definition|what is a|what is the difference|what are the rules|how does|write|draft|compose|meaning of|how to|policy|policies)\b",q))


def _direct_catalog_request(message,current,month):
    q=message.casefold()
    named=list(dict.fromkeys(re.findall(r"\bemployee_\d+\b",q)))
    broad=bool(re.search(r"\b(?:all|everyone|employees|who|which|list|compare|highest|lowest|most|least|each)\b",q))
    employee=named[0] if len(named)==1 else "all" if broad or len(named)>1 else current
    if not _record_language(q) or "[ambiguous employee]" in q or len(named)>1 or re.search(r"\b(?:except|excluding|only if|more than|less than|at least|at most|greater than|above|below|between|average|percent|percentage|top \d+|grouped by|per department)\b",q):
        return None
    # Specific catalog requests with clear intent only. Other custom questions
    # go to the schema-based planner, not a fabricated default.
    dataset=None;operation="list";fields=[];filters=[];metric=None;group=None;descending=False
    term=re.search(r"\b(?:permanent|cos|ojt|gip)\b",q)
    if re.search(r"\b(?:position|department|employment type|biometric id|employee code)\b",q) and named and not re.search(r"\b(?:attendance|overtime|leave|payroll|travel|aja)\b",q):
        dataset="directory";fields=["employee"]+[field for term,field in (("position","position"),("department","department"),("employment type","employment_type"),("biometric id","employee_code"),("employee code","employee_code")) if term in q]
    elif re.search(r"\b(?:employees|staff|personnel|registrations|cos|permanent|ojt|gip)\b",q) and not re.search(r"\b(?:attendance|overtime|undertime|late|absent|leave|payroll|salary|offset|hours|training|internship|travel|aja)\b",q):
        if not re.search(r"\b(?:how many|count|list|who|which|show|ilang|ilan|sino)\b",q):
            return None
        if re.search(r"\b(?:last|this|since|from|during|before|after|registered on|joined|with|whose|where|without|under|assigned)\b",q) or (re.search(r"\b(?:in|of)\s+(?:the\s+)?",q) and not re.search(r"\b(?:operations|finance|administrative|system|directory|employees|staff|personnel)\b",q)): return None
        dataset="directory";employee="all";fields=["employee","employment_type","position","department"];operation="count" if re.search(r"\b(?:how many|count|ilang|ilan)\b",q) else "list"
        if term:
            filters.append({"field":"employment_type","op":"eq","value":"Permanent" if term[0]=="permanent" else term[0].upper()})
        if re.search(r"\b(?:pending|new)\s+registrations?\b|\b(?:unregistered|discovered)\b",q):
            filters.append({"field":"profile_status","op":"eq","value":"pending"})
        elif "archived" in q:
            filters.append({"field":"profile_status","op":"eq","value":"archived"})
        if "operations" in q:
            filters.append({"field":"department","op":"contains","value":"Operations"})
        elif "finance" in q or "administrative" in q:
            filters.append({"field":"department","op":"contains","value":"Administrative"})
    elif re.search(r"\b(?:internship|ojt|gip|training)\b",q) and re.search(r"\b(?:hours|progress|remaining|target|completion|rendered|credited)\b",q):
        dataset="internship";fields=["employee","required","rendered","credited","remaining","estimated_completion"]
    elif re.search(r"\b(?:biometric|sync|synchronization)\b",q) and re.search(r"\b(?:status|last sync|latest|how many records|interval|when|running)\b",q) and not named and not re.search(r"\b(?:period|history|yesterday|last week|from|since)\b",q):
        dataset="sync"
    elif re.search(r"\bleave\b",q) and re.search(r"\b(?:balance|credits|remaining)\b",q):
        dataset="leave_credits"
        bucket=next((v for key,v in (("vacation","vacation"),("sick","sick"),("wellness","wellness"),("special privilege","special_privilege"),("solo parent","solo_parent"),("emergency","emergency")) if key in q),None)
        if bucket:filters.append({"field":"bucket","op":"eq","value":bucket})
    elif re.search(r"\b(?:highest|lowest|most|least|compare|each)\b",q) and re.search(r"\b(?:overtime|undertime|rendered hours)\b",q) and not re.search(r"\b(?:offset|qualifying|approved)\b",q):
        dataset="attendance";employee=employee or "all";operation="sum";group="employee";descending=not bool(re.search(r"\b(?:lowest|least)\b",q))
        metric="overtime" if "overtime" in q else "undertime" if "undertime" in q else "rendered"
        if re.search(r"\b(?:highest|lowest|most|least)\b",q):
            limit=1
        else:limit=12
        return _catalog_dates({"dataset":dataset,"employee":employee,"operation":operation,"metric":metric,"group_by":group,"descending":descending,"limit":limit},q,month)
    elif re.search(r"\b(?:attendance|dtr|overtime|undertime|time in|time out|clock in|clock out|rendered hours|missing entries|late)\b",q) and not re.search(r"\b(?:offset|qualified|approval|payroll)\b",q):
        if re.search(r"\b(?:how many|count|ilang|ilan)\s+(?:overtime\s+(?:days|dates)|(?:days|dates)\s+(?:of|with)\s+overtime)\b",q):
            dataset="attendance";operation="count";filters=[{"field":"overtime","op":"gt","value":"0"}]
        elif re.search(r"\b(?:total|how many|how much|accumulated|sum)\b",q) and re.search(r"\b(?:rendered|undertime|overtime)\b",q):
            dataset="attendance";operation="sum";metric="undertime" if "undertime" in q else "overtime" if "overtime" in q else "rendered"
            group="employee" if broad and re.search(r"\b(?:who|which|each|per employee|individual)\b",q) else None
        elif re.search(r"\b(?:missing|no entry|absent|incomplete)\b",q) and re.search(r"\b(?:which|who|list|show|check|how many|count)\b",q):
            dataset="attendance";filters=[{"field":"status","op":"eq","value":"review" if "incomplete" in q else "no_entry"}]
            operation=("count_distinct" if re.search(r"\b(?:employees|staff|people)\b",q) else "count") if re.search(r"\b(?:how many|count)\b",q) else "list";metric="employee" if operation=="count_distinct" else None;fields=["employee","date","status","remarks"]
        elif re.search(r"\blate\b",q) and re.search(r"\b(?:who|which|show|list|how many)\b",q):
            dataset="attendance";filters=[{"field":"arrival_after_start","op":"gt","value":"0"}]
            operation=("count_distinct" if re.search(r"\b(?:employees|staff|people)\b",q) else "count") if "how many" in q else "list";metric="employee" if operation=="count_distinct" else None;fields=["employee","date","am_in","arrival_after_start"]
    if dataset is None:
        return None
    return _catalog_dates({"dataset":dataset,"employee":employee,"operation":operation,"metric":metric,"group_by":group,"descending":descending,"fields":fields,"filters":filters},q,month)


def _catalog_dates(plan,q,month):
    spec=CATALOG[plan["dataset"]]
    period=_overtime_period(q,month,future=plan["dataset"] in ("leave","travel","aja","activities","holidays","work_arrangements"))
    if not period and spec.period:
        return {"answer":"Please specify the period, for example October 1, 2026 to today."}
    if period:
        plan.update(start_date=period[0].isoformat(),end_date=period[1].isoformat())
    return plan


def _plan_record_query(history,context):
    """Fallback constrained JSON planner when the model answers without a tool."""
    if not MODEL_SLOT.acquire(blocking=False):
        return None
    try:
        schema=SystemQuery.model_json_schema()
        schema["properties"]["dataset"]["enum"]=list(CATALOG)
        prompt=("Generate exactly one structured NCSC read-only records query, never an answer or SQL. "
                "Choose the dataset and fields from the catalog. Employee_N identifiers refer to named people. Use all for a directory-wide inquiry. "
                "Use date ranges in ISO format; aggregate seconds for attendance durations. For filters use actual values, not made-up names or numbers. "
                "Use list for record details, count for number of records, count_distinct for unique people, sum/average/min/max for numerical calculations. For how many hours, sum the duration field. Omit limit unless the user explicitly asks for a partial list or ranking. "
                "Group by employee to compare people; set descending and a limit for rankings. Omit unspecified optional fields.\n"
                +catalog_prompt()+"\n"+context)
        body={"model":_model(),"messages":[{"role":"system","content":prompt}]+history[-5:],
              "format":schema,"stream":False,"think":False,"keep_alive":"10m",
              "options":{"num_ctx":4096,"num_predict":500,"temperature":0}}
        result=_request("/api/chat",body,timeout=75)
        value=result.get("message",{}).get("content")
        if not isinstance(value,str):
            return None
        query=SystemQuery.model_validate_json(value)
        return query.model_dump(mode="json")
    except (OSError,ValueError,TypeError,KeyError,ValidationError):
        return None
    finally:
        MODEL_SLOT.release()


def _query_catalog(args,chat,user,month,directory,cleaned,current):
    try:
        query=SystemQuery.model_validate_json(args)
    except (ValidationError,ValueError,TypeError):
        return {"answer":"I can look up records, but I couldn't resolve this query. Please clarify the record, dates or calculation you want.","sources":[]},None
    query.limit=_requested_limit(cleaned)
    q=cleaned.casefold()
    if query.dataset=="attendance" and query.operation=="list" and not _full_detail_request(q) and re.search(r"\b(?:total|how much|how many hours|how many overtime|sum|accumulated|ilang oras)\b",q) and not re.search(r"\b(?:days|dates|average|list|per day|per month|who|which)\b",q):
        metric=next((m for m in ("overtime","undertime","rendered") if re.search(r"\b"+m+r"\b",q)),None)
        if metric:
            query.operation="sum";query.metric=metric;query.fields=[]
    spec=CATALOG.get(query.dataset)
    if not spec:
        return {"answer":"Which NCSC records section should I check?","sources":[]},None
    explicit=list(dict.fromkeys(re.findall(r"\bemployee_\d+\b",cleaned)))
    available={p["employee_code"] for p in directory}
    codes=None
    if spec.person:
        if "[employee ID]" in cleaned:
            return {"answer":"That employee identifier was not found. Please check the name or ID.","sources":[]},None
        if "[ambiguous employee]" in cleaned:
            return {"answer":"More than one employee matches that name. Please give the full name.","sources":[]},None
        if explicit:
            tokens=explicit
        elif query.employee and query.employee!="all":
            tokens=[query.employee]
        elif current and query.employee!="all":
            tokens=[current]
        elif query.employee=="all" or query.dataset=="directory" or re.search(r"\b(?:all|employees|who|which|list|everyone|highest|lowest|most|least|compare)\b",cleaned.casefold()):
            tokens=[]
        else:
            return {"answer":"Which employee should I check, or do you want a directory-wide result?","sources":[]},None
        if len(tokens)>10 or any(t not in chat.people or chat.people[t]["employee_code"] not in available for t in tokens):
            return {"answer":"Please clarify the employee name(s) in the records query.","sources":[]},None
        selected=[chat.people[t]["employee_code"] for t in tokens]
        codes=selected[0] if len(selected)==1 else selected or None
    saved_filters=query.model_dump(mode="json")["filters"]
    for f in query.filters:
        if isinstance(f.value,str) and f.value in chat.people:
            p=chat.people[f.value]
            if f.field=="employee":
                f.value=p["display_name"]
            elif f.field=="employee_code":
                f.value=p["employee_code"]
    default_start,default_end=_period(month)
    # Prefer an unambiguous explicitly typed range over an AI-inferred date.
    period=_overtime_period(cleaned,month,future=query.dataset in ("leave","travel","aja","activities","holidays","work_arrangements"))
    explicit_period=bool(_DATE_PATTERN.search(cleaned) or re.search(r"\b(?:this|last|next)\s+(?:month|week|year)\b|\b(?:january|february|march|april|may|june|july|august|september|october|november|december)\b",cleaned,re.I))
    if explicit_period and period:
        start,end=period
    else:
        start=query.start_date or default_start;end=query.end_date or default_end
    if explicit_period and not period:
        return {"answer":"Please clarify the date range before I calculate the records.","sources":[]},None
    try:
        data=execute_query(query,codes,start,end,user)
    except HTTPException as exc:
        return {"answer":str(exc.detail),"sources":[]},None
    query.start_date=start;query.end_date=end
    saved=query.model_dump(mode="json")
    saved["filters"]=saved_filters
    if spec.person:
        saved["employee"]=tokens[0] if len(tokens)==1 else "all" if not tokens else None
        if len(tokens)>1:
            return data,None
    return data,{"name":"query_system","arguments":saved}


def _lookup(args, chat, user, month, directory, cleaned=""):
    try:
        lookup=Lookup.model_validate_json(args)
    except (ValidationError,TypeError,ValueError):
        return {"answer":"Could you clarify the type of record, employee, and period you want to check?","sources":[]},None
    explicit=list(dict.fromkeys(re.findall(r"\bemployee_\d+\b",cleaned)))
    if "[ambiguous employee]" in cleaned or "[employee ID]" in cleaned or (len(explicit)>1 and lookup.employee not in explicit):
        return {"answer":"Please clarify which employee you mean.","sources":[]},None
    if len(explicit)==1:
        lookup.employee=explicit[0]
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
        data=_overtime_answer(query.employee_code, query.start_date, query.end_date, lookup.complete) if lookup.kind=="overtime" else local_answer(query,user)
    except (HTTPException,ValidationError) as exc:
        return {"answer":str(exc.detail) if isinstance(exc,HTTPException) else "Please choose a valid reporting period and offset duration.","sources":[]},None
    # Only the selected result summary is retained for local follow-ups.
    lookup.start_date=start;lookup.end_date=end
    return data, {"name":"lookup_records","arguments":lookup.model_dump(mode="json")}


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
        if quick is None and re.search(r"\b(?:what|which)\b.*\b(?:question\w*|inquir\w*|capabilit\w*|answer|help|know)\b.*\b(?:system|record\w*)\b",message,re.I):
            quick=guide_text()
        if quick is not None:
            chat.history=(chat.history+[{"role":"user","content":message},{"role":"assistant","content":quick}])[-MAX_TURNS:]
            return _finish_chat(token,chat,message,{"answer":quick,"sources":[],"record_lookup":False})
        directory=people()
        current=next((p for p in directory if p["employee_code"]==payload.context_employee_code),None)
        current_token=_employee_token(chat,current) if current else None
        cleaned=_resolve_followup_typo(_normalize_record_question(_redact(message,directory,chat)),directory,chat)
        context=f"Today (Philippines): {today().isoformat()}. Current reporting month: {payload.context_month or today().strftime('%Y-%m')}. Currently viewed employee: {current_token or 'none'}."
        history=_recent_history(chat.history, cleaned, chat.transcript)
        previous=_last_record_plan(chat)
        prior_records=bool(previous or any(m.get("role")=="assistant" and m.get("sources") for m in chat.transcript[-MAX_TURNS:]))
        followup=_followup_record_plan(cleaned,previous,payload.context_month)
        direct=None if followup else _direct_overtime_request(cleaned,current_token,payload.context_month)
        catalog_direct=None if direct or followup else _direct_catalog_request(cleaned,current_token,payload.context_month)
        if followup or direct or catalog_direct:
            plan=followup or direct or catalog_direct
            if "answer" in plan:
                output=[{"type":"message","content":[{"type":"output_text","text":plan["answer"]}]}]
            else:
                output=[{"type":"function_call","name":plan["name"] if followup else "lookup_records" if direct else "query_system","arguments":json.dumps(plan["arguments"] if followup else plan)}]
        else:
            output=provider_reply(history,context)
        calls=[item for item in output if isinstance(item,dict) and item.get("type")=="function_call"]
        if not calls and not (followup or direct or catalog_direct) and (_record_language(cleaned) or (prior_records and re.search(r"\b(?:what about|how about|same for|compare to|instead|employee_\d+)\b",cleaned,re.I))):
            fallback=_plan_record_query(history,context)
            if fallback:
                calls=[{"type":"function_call","name":"query_system","arguments":json.dumps(fallback)}]
            else:
                # Avoid presenting an AI-generated guess for a factual employee question.
                output=[{"type":"message","content":[{"type":"output_text","text":"I can query the system, but couldn't resolve this request. Which record or calculation should I check?"}]}]
        record_plan=plan.get("pending_plan") if (followup or direct or catalog_direct) and isinstance(plan,dict) else None
        if calls:
            if len(calls)>3 or any(call.get("name") not in ("lookup_records","query_system") for call in calls):
                raise HTTPException(502,"The AI requested an unsupported action. Please rephrase your question.")
            replies=[];memories=[];sources=[];policy=None;report_person=None
            for call in calls:
                if call["name"]=="lookup_records":
                    result,memory=_lookup(call.get("arguments"),chat,user,payload.context_month,directory,cleaned)
                else:
                    result,memory=_query_catalog(call.get("arguments"),chat,user,payload.context_month,directory,cleaned,current_token)
                display=_clean_answer(result["answer"])
                replies.append(display)
                memories.append(_redact(display,directory,chat))
                if len(calls)==1 and memory and result.get("sources"):
                    record_plan=memory
                sources.extend(result.get("sources",[]))
                if len(calls)==1:
                    policy=result.get("report_assessment")
                    report_person=next((p.get("display_name") for p in directory if policy and p["employee_code"]==policy.get("employee_code")),None)
            reply="\n\n".join(replies);safe_reply="\n\n".join(memories)
            response={"answer":reply,"sources":list(dict.fromkeys(sources)),"report_assessment":policy,"report_employee_name":report_person,"record_lookup":bool(sources)}
        else:
            reply="\n".join((part.get("text") or part.get("refusal") or "") for item in output if isinstance(item,dict) and item.get("type")=="message"
                for part in item.get("content",[]) if part.get("type") in ("output_text","refusal")).strip()
            if not reply:
                raise HTTPException(502,"The AI returned no answer. Please try again.")
            reply=_clean_answer(reply)
            if not reply:
                reply="What would you like me to check?"
            safe_reply=reply
            reply=re.sub(r"\bemployee_\d+\b",lambda m:chat.people.get(m.group(),{}).get("display_name",m.group()),reply)
            response={"answer":reply,"sources":[],"record_lookup":False}
        entry={"role":"assistant","content":safe_reply[:3000]}
        if record_plan:
            entry["record_plan"]=record_plan
        chat.history=(chat.history[-(MAX_TURNS-2):]+[{"role":"user","content":cleaned},entry])[-MAX_TURNS:]
        return _finish_chat(token,chat,message,response)
    finally:
        with LOCK:
            chat.busy=False
            chat.updated=time.monotonic()
