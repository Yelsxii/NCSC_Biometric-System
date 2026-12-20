"""Conversational AI with bounded, account-scoped memory and local records tools.

The configured provider receives the typed message (with best-effort redaction)
and chat context, never the local query results, employee directory, payroll rows,
attendance logs, credentials, or biometric data. Tool requests are validated and
executed locally; the browser receives the authoritative local answer directly.
"""
from __future__ import annotations

import datetime as dt
import json
import os
import re
import threading
import time
import urllib.request
import uuid
from dataclasses import dataclass, field
from typing import Literal

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from app.attendance_insights import today
from app.records_assistant import AssistantInput, answer as local_answer, people, remote_enabled

TTL = 3600
MAX_CHATS = 100
MAX_TURNS = 16
LOCK = threading.Lock()
REMOTE_SLOTS = threading.BoundedSemaphore(4)


class ChatInput(BaseModel):
    model_config = ConfigDict(extra="forbid")
    message: str = Field(min_length=1, max_length=3000)
    conversation_id: str | None = Field(default=None, pattern=r"^[a-f0-9]{32}$")
    context_employee_code: str | None = Field(default=None, max_length=64)
    context_month: str | None = Field(default=None, pattern=r"^\d{4}-(0[1-9]|1[0-2])$")


class Lookup(BaseModel):
    model_config = ConfigDict(extra="forbid")
    kind: Literal["internship", "offset", "attendance", "leave", "payroll"]
    employee: str | None
    start_date: dt.date | None
    end_date: dt.date | None
    offset_date: dt.date | None
    requested_minutes: int | None = Field(ge=1, le=1440)


@dataclass
class Conversation:
    owner: tuple
    history: list = field(default_factory=list)
    people: dict = field(default_factory=dict)
    updated: float = field(default_factory=time.monotonic)
    busy: bool = False


CHATS: dict[str, Conversation] = {}


def available(user):
    return user.get("role") == "admin" and remote_enabled()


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

    Best effort: never attach the directory to the provider request. Users are
    also warned not to type private information. Dates/hours are preserved.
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
    "type": "function", "name": "lookup_records",
    "description": "Retrieve authorized NCSC records locally. The results are displayed directly to the user, not returned to the remote model. Use for factual employee record questions, not general HR explanations.",
    "strict": True,
    "parameters": {"type":"object", "additionalProperties":False,
        "properties": {
            "kind":{"type":"string","enum":["internship","offset","attendance","leave","payroll"]},
            "employee":{"type":["string","null"],"description":"An opaque employee_N token already supplied in the conversation, or all if explicitly requested. Never invent a token."},
            "start_date":{"type":["string","null"],"description":"ISO YYYY-MM-DD or null for the current reporting period."},
            "end_date":{"type":["string","null"],"description":"ISO YYYY-MM-DD or null for the current reporting period."},
            "offset_date":{"type":["string","null"],"description":"Proposed offset date in ISO format, or null."},
            "requested_minutes":{"type":["integer","null"],"description":"Requested offset duration in minutes, or null if not stated."}},
        "required":["kind","employee","start_date","end_date","offset_date","requested_minutes"]}
}

INSTRUCTIONS = """You are NCSC Assistant, a helpful general conversational AI. Answer ordinary questions directly, in the user's language (including Taglish). You can explain concepts, draft, reason, and ask a useful follow-up question when information is missing. Do not require a form. Keep answers clear, factual, concise and conversational. You have no live web browsing. Do not invent current facts or claim to have read internal records.

For actual NCSC employee records, use lookup_records: internship hours and projected completion, overtime/offset qualification, incomplete/missing attendance, approved leave periods, archived gross/deductions/net pay. The local tool's authoritative result is displayed directly to the user; you never receive the record values. For follow-ups about a previous result, choose an appropriate fresh local lookup when possible. Never invent values, employee identities, employee tokens, policies or approvals. For individual queries use an employee_N token already mentioned or the currently viewed employee if clearly referred to. Ask which employee if ambiguous. Use all only when requested and supported; internship and payroll require one employee. Interpret natural-language dates, use the reporting month if no dates are specified; for offset clarify the requested number of hours if absent and use the proposed date or next day after the period. Offset is assessment only, not approval. Explain limitations or ask a clarifying question if a requested fact is outside the local tool capabilities. You cannot change any record, send messages, approve requests, or execute code. Never request secrets, passwords, or unnecessary private information."""


def provider_reply(history, context):
    body = {"model":os.environ["NCSC_ASSISTANT_OPENAI_MODEL"],"instructions":INSTRUCTIONS+"\n"+context,
        "input":history,"tools":[TOOL],"parallel_tool_calls":False,"store":False,"max_output_tokens":2300}
    if body["model"].startswith("gpt-6."):
        body["reasoning"]={"effort":"low"}
    request = urllib.request.Request("https://api.openai.com/v1/responses",data=json.dumps(body).encode(),
        headers={"Authorization":"Bearer "+os.environ["OPENAI_API_KEY"],"Content-Type":"application/json"},method="POST")
    if not REMOTE_SLOTS.acquire(blocking=False):
        raise HTTPException(429,"The assistant is busy. Try again shortly.")
    try:
        with urllib.request.urlopen(request,timeout=45) as response:
            result=json.loads(response.read(512000))
        if not isinstance(result.get("output"),list):
            raise ValueError("Missing model output")
        return result["output"]
    except (OSError,ValueError,KeyError,TypeError):
        raise HTTPException(502,"The AI service could not answer. Check the configured API key, model, billing, and internet connection, then try again.")
    finally:
        REMOTE_SLOTS.release()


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


def _lookup(args, chat, user, month, directory):
    try:
        lookup=Lookup.model_validate_json(args)
    except (ValidationError,TypeError,ValueError):
        return {"answer":"Could you clarify the type of record, employee, and period you want to check?","sources":[]},None
    if lookup.employee=="all" and lookup.kind in ("internship","payroll"):
        return {"answer":"Which employee would you like me to check?","sources":[]},None
    person=chat.people.get(lookup.employee or "")
    if lookup.employee!="all" and (not person or not any(p["employee_code"]==person["employee_code"] for p in directory)):
        return {"answer":"Which employee should I check? Please give the name, or say all employees for a directory-wide attendance, leave or offset check.","sources":[]},None
    if lookup.kind=="offset" and lookup.requested_minutes is None:
        return {"answer":"How many hours of offset would you like to assess?","sources":[]},None
    default_start,default_end=_period(month)
    start=lookup.start_date or default_start
    end=lookup.end_date or default_end
    if lookup.kind=="offset":
        end=min(end,today())
    if start>end:
        return {"answer":"Please clarify the reporting period. For overtime, the period must already have elapsed.","sources":[]},None
    try:
        query=AssistantInput(question=lookup.kind,employee_code=person["employee_code"] if person else None,
            start_date=start,end_date=end,offset_date=lookup.offset_date,requested_minutes=lookup.requested_minutes or 480,use_openai=False)
        data=local_answer(query,user)
    except (HTTPException,ValidationError) as exc:
        return {"answer":str(exc.detail) if isinstance(exc,HTTPException) else "Please choose a valid reporting period and offset duration.","sources":[]},None
    # The next AI call receives the lookup choices only, not the returned data.
    return data, f"Local {lookup.kind} lookup for {lookup.employee}, {start.isoformat()} to {end.isoformat()}, requested minutes {lookup.requested_minutes}, proposed offset date {lookup.offset_date}. Result displayed privately to the user. Use another local lookup for follow-up record questions."


def chat_answer(payload:ChatInput,user):
    if user.get("role")!="admin":
        raise HTTPException(403,"The AI assistant is available to authorized administrators only.")
    if not remote_enabled():
        raise HTTPException(503,"AI is not configured. Ask your administrator to configure the OpenAI API integration.")
    message=payload.message.strip()
    if not message:
        raise HTTPException(422,"Enter a message.")
    token,chat=_get_chat(payload,user)
    try:
        directory=people()
        current=next((p for p in directory if p["employee_code"]==payload.context_employee_code),None)
        current_token=_employee_token(chat,current) if current else None
        cleaned=_redact(message,directory,chat)
        context=f"Today (Philippines): {today().isoformat()}. Current reporting month: {payload.context_month or today().strftime('%Y-%m')}. Currently viewed employee: {current_token or 'none'}."
        history=chat.history[-MAX_TURNS:]+[{"role":"user","content":cleaned}]
        output=provider_reply(history,context)
        calls=[item for item in output if isinstance(item,dict) and item.get("type")=="function_call"]
        if calls:
            if len(calls)!=1 or calls[0].get("name")!="lookup_records":
                raise HTTPException(502,"The AI requested an unsupported action. Please rephrase your question.")
            result,memory=_lookup(calls[0].get("arguments"),chat,user,payload.context_month,directory)
            # No tool outputs are provided to the external model.
            reply=result["answer"]
            safe_reply=memory or "Local records lookup needs clarification or could not finish. No result values were sent."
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
        chat.history=(history+[{"role":"assistant","content":safe_reply[:4000]}])[-MAX_TURNS:]
        return {**response,"conversation_id":token}
    finally:
        with LOCK:
            chat.busy=False
            chat.updated=time.monotonic()
