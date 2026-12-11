"""Fail-closed holiday discovery and persistent calendar cache.

Only public proclamation pages are requested. Local declarations are never
automatically applied to the entire office. Existing HR calendar overrides win.
"""
from contextlib import closing
from datetime import date, datetime, timedelta, timezone
from html.parser import HTMLParser
import json
import os
import re
import threading
from urllib.parse import urlparse
from urllib.request import Request, HTTPRedirectHandler, build_opener

from fastapi import HTTPException
from app.db import connect
from app.holidays import DATES, VERIFIED_YEARS, PROVISIONAL_YEARS

PCO = "https://pco.gov.ph/documents-issuances/"
HOSTS = {"pco.gov.ph", "www.pco.gov.ph", "lawphil.net", "www.lawphil.net"}
PHT = timezone(timedelta(hours=8))
MONTHS = {m.lower(): i for i, m in enumerate(
    ("January","February","March","April","May","June","July","August","September","October","November","December"),1)}
MONTH = "|".join(MONTHS)
WEEKDAY = "Monday|Tuesday|Wednesday|Thursday|Friday|Saturday|Sunday"
LOCAL = re.compile(r"\b(?:ilocos norte|ilocos sur|la union|pangasinan)\b", re.I)
_LOCK = threading.Lock()
_STOP = threading.Event()
_THREAD = None

def now():
    return datetime.now(PHT)

def clean(s):
    return " ".join(s.replace("\u2019","'").replace("\u2018","'").replace("\u2013","-").replace("\u2014","-").split())

def normalized(s):
    return re.sub(r"[^a-z0-9]+"," ",clean(s).lower()).strip()

def safe_url(url):
    p = urlparse(url)
    return p.scheme == "https" and p.hostname in HOSTS and not p.username and not p.password and p.port in (None,443)

class RestrictedRedirect(HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        if not safe_url(newurl):
            raise ValueError("Unexpected source redirect")
        return super().redirect_request(req, fp, code, msg, headers, newurl)

def fetch(url):
    if not safe_url(url):
        raise ValueError("Unexpected source")
    with build_opener(RestrictedRedirect()).open(Request(url,headers={
        "User-Agent":"NCSC-RO1-HolidayCalendar/1.0 (public proclamation retrieval)",
        "Accept":"text/html"}),timeout=12) as response:
        if not safe_url(response.geturl()):
            raise ValueError("Unexpected source")
        raw=response.read(4_000_001)
        if len(raw)>4_000_000:
            raise ValueError("Source exceeds size limit")
        return raw.decode(response.headers.get_content_charset() or "utf-8",errors="replace")

class Page(HTMLParser):
    def __init__(self, html):
        super().__init__(convert_charrefs=True)
        self.rows=[]; self.stack=[]; self.parts=[]; self.skip=0
        self.feed(html)
    def handle_starttag(self, tag, attrs):
        if tag in ("script","style"):
            self.skip+=1
        if tag=="tr":
            self.stack.append([])
    def handle_endtag(self, tag):
        if tag in ("script","style"):
            self.skip=max(0,self.skip-1)
        if tag=="tr" and self.stack:
            self.rows.append(clean(" ".join(self.stack.pop())))
    def handle_data(self, value):
        if self.skip:
            return
        self.parts.append(value)
        for row in self.stack:
            row.append(value)
    @property
    def text(self):
        return clean(" ".join(self.parts))

def index_rows(html):
    """Require a numbered proclamation and a declaration title in one row."""
    entries={}
    for row in sorted(Page(html).rows,key=len):
        match=re.search(r"\b(?:proclamation\s+(?:no\.?\s*)?)?(\d{1,5})\s*[:.]?\s*(?:[A-Za-z]+\s+\d{1,2},?\s+\d{4}\s*)?(declaring\b.*)",row,re.I)
        if not match:
            continue
        number,title=match.groups()
        if len(title)>700:
            continue
        entries.setdefault(number,clean(title))
    return entries

def one_day(title):
    """Extract only a single date and an explicit non-working designation."""
    m=re.match(r"declaring\s+(?:("+WEEKDAY+r"),?\s+)?(\d{1,2})\s+("+MONTH+r")\s+(\d{4})\s*,?\s+(?:as\s+)?(?:a\s+)?(regular holiday|special\s*\(\s*non-working\s*\)\s+day)\s+(.*)",clean(title),re.I)
    if not m:
        return None
    weekday,day,month,year,kind,tail=m.groups()
    try:
        d=date(int(year),MONTHS[month.lower()],int(day))
    except ValueError:
        return None
    if weekday and d.strftime("%A").lower()!=weekday.lower():
        return None
    nationwide=bool(re.match(r"(?:throughout the country|throughout the philippines|nationwide)\b",tail,re.I))
    if nationwide and re.search(r"\b(?:except|excluding|amending|in lieu of|instead of)\b",tail,re.I):
        return None
    if not nationwide and not re.match(r"in\b",tail,re.I):
        return None
    label="Regular holiday" if kind.lower().startswith("regular") else "Special non-working day"
    if re.search(r"eid['l\u2019ul ]*\s*fitr",tail,re.I):
        label="Eid'l Fitr"
    elif re.search(r"eid['l\u2019ul ]*\s*adha",tail,re.I):
        label="Eid'l Adha"
    return d.isoformat(),label,nationwide

def annual_year(title):
    m=re.match(r"declaring the regular holidays and special\s*\(\s*non-working\s*\)\s*days for the year\s+(\d{4})\b",clean(title),re.I)
    return int(m.group(1)) if m else None

def annual_dates(html,year,number=None):
    """Strictly parse explicit regular/non-working sections of a legal text.

    Unknown formats, missing headings, inconsistent weekday names and
    incomplete annual lists are deliberately left for manual verification.
    """
    body=Page(html).text
    if not re.search(r"declaring the regular holidays and special\s*\(\s*non-working\s*\)\s*days for the year\s+"+str(year)+r"\b",body,re.I):
        return None
    if number is not None and not re.search(r"proclamation\s+no\.?\s*"+re.escape(str(number))+r"\b",body,re.I):
        return None
    section=re.search(r"section\s+1\s*\.?(.*?)section\s+2\s*\.?",body,re.I)
    if not section:
        return None
    body=section.group(1)
    headings=list(re.finditer(r"\b([A-D])\s*\.\s*(regular holidays|special\s*\(\s*non-working\s*\)\s*days?|special\s*\(\s*working\s*\)\s*days?|additional special\s*\(\s*non-working\s*\)\s*days?)\b",body,re.I))
    if len(headings)<3 or headings[0].group(1).upper()!="A" or headings[1].group(1).upper()!="B":
        return None
    output={}
    seen=set()
    for i,h in enumerate(headings):
        block=body[h.end():headings[i+1].start() if i+1<len(headings) else len(body)].strip()
        kind=h.group(2).lower()
        working="(working" in kind.replace(" ","") and "non-working" not in kind
        matches=list(re.finditer(r"([^()]{2,100}?)\s*-\s*(\d{1,2})\s+("+MONTH+r")\s*(?:\(([^)]*)\))?",block,re.I))
        if not matches:
            return None
        cursor=0
        for item in matches:
            if block[cursor:item.start()].strip():
                return None
            label,day,month,weekday=item.groups()
            label=clean(label)
            if not re.fullmatch(r"[\w][\w'., /&()-]{1,79}",label) or re.search(r"\b(?:section|whereas|days?)\s+\d",label,re.I):
                return None
            try:
                d=date(year,MONTHS[month.lower()],int(day))
            except ValueError:
                return None
            if weekday and re.fullmatch(WEEKDAY,weekday,re.I) and d.strftime("%A").lower()!=weekday.lower():
                return None
            key=d.isoformat()
            if key in seen:
                return None
            seen.add(key)
            if not working:
                output[key]=label
            cursor=item.end()
        if block[cursor:].strip():
            return None
        if working and len(matches)!=1:
            return None
    # Required statutory anchors and a plausible complete annual list.
    mandatory=("01-01","04-09","05-01","06-12","08-21","11-01","11-30","12-08","12-25","12-30")
    if not 14<=len(output)<=30 or any(f"{year}-{md}" not in output for md in mandatory):
        return None
    return output

def cached_calendar(con,start,end):
    """National/HR-confirmed additions; existing local overrides are separate."""
    rows=con.execute("SELECT day,name FROM holiday_sync_dates WHERE day BETWEEN ? AND ?",(start,end))
    dates={r[0]:r[1] for r in rows}
    years={r[0] for r in con.execute("SELECT year FROM holiday_sync_years")}
    return dates, VERIFIED_YEARS | years, PROVISIONAL_YEARS | years

def _status(con,state,message,success=False):
    stamp=now().isoformat(timespec="seconds")
    con.execute("""INSERT INTO holiday_sync_status(id,last_attempt,last_success,state,message)
        VALUES(1,?,?,?,?) ON CONFLICT(id) DO UPDATE SET last_attempt=excluded.last_attempt,
        last_success=COALESCE(excluded.last_success,holiday_sync_status.last_success),
        state=excluded.state,message=excluded.message""",(stamp,stamp if success else None,state,message))

def _conflict(con,dates):
    for day,name in dates.items():
        existing=con.execute("SELECT holiday_name FROM attendance_calendar WHERE attendance_date=?",(day,)).fetchone()
        if existing is not None:
            return True
        existing=con.execute("SELECT name FROM holiday_sync_dates WHERE day=?",(day,)).fetchone()
        if existing is not None and normalized(existing[0])!=normalized(name):
            return True
        if day in DATES and normalized(DATES[day])!=normalized(name):
            return True
    return False

def _affected_filing(con,dates):
    for day in dates:
        if con.execute("SELECT 1 FROM leave_applications WHERE start_date<=? AND end_date>=? AND status IN ('pending','recommended','approval_recorded','returned') LIMIT 1",(day,day)).fetchone():
            return True
        if con.execute("SELECT 1 FROM travel_orders WHERE start_date<=? AND end_date>=? AND status IN ('pending','approved') LIMIT 1",(day,day)).fetchone():
            return True
        if con.execute("SELECT 1 FROM attendance_day_reviews WHERE attendance_date=? LIMIT 1",(day,)).fetchone():
            return True
    return False

def _apply(con,record,dates,actor=None):
    for day,name in dates.items():
        con.execute("""INSERT INTO holiday_sync_dates(day,name,source_url,proclamation,confirmed_by)
            VALUES(?,?,?,?,?) ON CONFLICT(day) DO NOTHING""",
            (day,name,record["source_url"],record["proclamation"],actor))
    if record["target_year"] is not None:
        con.execute("INSERT OR IGNORE INTO holiday_sync_years(year,source_url) VALUES(?,?)",
                    (record["target_year"],record["source_url"]))

def save_candidate(con,record,official_match,today):
    dates=record["dates"]
    key=record["id"]
    old=con.execute("SELECT state,dates_json,title FROM holiday_sync_candidates WHERE id=?",(key,)).fetchone()
    payload=json.dumps(dates,sort_keys=True)
    if old and old[0] in ("applied","dismissed") and old[1]==payload and old[2]==record["title"]:
        return
    state="review"
    reason="Verify source and applicable scope."
    if dates and all(day in DATES and normalized(DATES[day])==normalized(name) for day,name in dates.items()):
        state,reason="known","Already included in the built-in calendar."
    elif not dates:
        reason="Source format requires manual review."
    elif record["scope"]!="national":
        reason="Confirm that this declaration applies to the office."
    elif any(day<=today.isoformat() for day in dates):
        reason="Current or historical date. Review affected attendance before applying."
    elif _conflict(con,dates):
        reason="Conflicts with an existing calendar entry. Retain the HR override."
    elif _affected_filing(con,dates):
        reason="Existing filings or reviewed attendance overlap. HR must assess the affected records."
    elif official_match:
        _apply(con,record,dates)
        state,reason="applied","National declaration matched in the official PCO index and Lawphil."
    else:
        reason="Official PCO corroboration unavailable. Verify before applying."
    con.execute("""INSERT INTO holiday_sync_candidates(id,proclamation,title,scope,dates_json,
        source_url,official_url,target_year,state,reason) VALUES(?,?,?,?,?,?,?,?,?,?)
        ON CONFLICT(id) DO UPDATE SET title=excluded.title,dates_json=excluded.dates_json,
        official_url=excluded.official_url,state=excluded.state,reason=excluded.reason,updated_at=CURRENT_TIMESTAMP""",
        (key,record["proclamation"],record["title"],record["scope"],payload,
         record["source_url"],PCO if official_match else "",record["target_year"],state,reason))

def discover(today=None):
    today=today or now().date()
    official={}
    official_ok=False
    try:
        official=index_rows(fetch(PCO))
        official_ok=bool(official)
    except Exception:
        pass
    records=[]
    succeeded=0
    for year in (today.year-1,today.year):
        base=f"https://lawphil.net/executive/proc/proc{year}/"
        try:
            entries=index_rows(fetch(base+f"proc{year}.html"))
            if not entries:
                continue
            succeeded+=1
        except Exception:
            continue
        for number,title in entries.items():
            target=annual_year(title)
            single=one_day(title)
            source=base+f"proc_{number}_{year}.html"
            dates={}
            scope="national"
            if target is not None:
                if target<=max(VERIFIED_YEARS) or target<today.year or target>today.year+2:
                    continue
                try:
                    dates=annual_dates(fetch(source),target,number) or {}
                except Exception:
                    dates={}
                other=official.get(number,"")
                match=annual_year(other)==target and bool(dates)
            elif single:
                day,label,national=single
                if date.fromisoformat(day)<today-timedelta(days=7) or date.fromisoformat(day)>today+timedelta(days=740):
                    continue
                if not national and not LOCAL.search(title):
                    continue
                scope="national" if national else "local"
                if day in DATES and national and normalized(DATES[day])==normalized(label):
                    continue
                dates={day:label}
                other=one_day(official.get(number,""))
                match=bool(national and other==single)
            else:
                # Unrecognized Region I or national declarations remain visible
                # as source links, never converted into dates by guesswork.
                if not re.search(r"non-working|regular holiday",title,re.I):
                    continue
                if not (LOCAL.search(title) or re.search(r"throughout the country|nationwide",title,re.I)):
                    continue
                if not any(str(y) in title for y in (today.year,today.year+1)):
                    continue
                scope="local" if LOCAL.search(title) else "national"
                match=False
            records.append(({"id":f"{year}-{number}","proclamation":f"Proclamation No. {number}, s. {year}",
                "title":title,"scope":scope,"dates":dates,"source_url":source,"target_year":target},match))
    return records, succeeded, official_ok

def sync_once():
    if not _LOCK.acquire(blocking=False):
        return False
    try:
        with closing(connect()) as con,con:
            _status(con,"checking","Checking public proclamation sources.")
        records,succeeded,official_ok=discover()
        with closing(connect()) as con,con:
            for record,match in records:
                save_candidate(con,record,match,now().date())
            if succeeded==2 and official_ok:
                _status(con,"updated","Public proclamation indexes checked. Existing verified dates retained.",True)
            else:
                _status(con,"limited","One or more sources unavailable or unrecognized. Existing verified dates retained.")
        return True
    except Exception:
        with closing(connect()) as con,con:
            _status(con,"limited","Holiday source check failed. Existing verified dates retained.")
        return False
    finally:
        _LOCK.release()

def status_view(con):
    status=con.execute("SELECT * FROM holiday_sync_status WHERE id=1").fetchone()
    candidates=[]
    for row in con.execute("SELECT * FROM holiday_sync_candidates WHERE state='review' ORDER BY updated_at DESC,id DESC LIMIT 50"):
        item=dict(row)
        item["dates"]=json.loads(item.pop("dates_json"))
        candidates.append(item)
    upcoming=[dict(r) for r in con.execute("SELECT * FROM holiday_sync_dates WHERE day>=? ORDER BY day LIMIT 60",(now().date().isoformat(),))]
    return {"enabled":enabled(),"status":dict(status) if status else {"state":"not_checked","message":"Holiday source check has not run yet."},
            "review":candidates,"upcoming":upcoming,"announced_years":sorted(VERIFIED_YEARS | {r[0] for r in con.execute("SELECT year FROM holiday_sync_years")})}

def review_candidate(identifier,action,actor):
    with closing(connect()) as con,con:
        con.execute("BEGIN IMMEDIATE")
        row=con.execute("SELECT * FROM holiday_sync_candidates WHERE id=? AND state='review'",(identifier,)).fetchone()
        if not row:
            raise HTTPException(404,"Holiday declaration not awaiting review.")
        record=dict(row)
        dates=json.loads(record["dates_json"])
        if action=="apply":
            if not dates or any(day<=now().date().isoformat() for day in dates):
                raise HTTPException(409,"Use the existing date-specific calendar editor for current, historical or unparsed declarations.")
            if _conflict(con,dates):
                raise HTTPException(409,"An existing calendar entry conflicts. Use the date-specific calendar editor.")
            _apply(con,record,dates,actor)
        elif action!="dismiss":
            raise HTTPException(422,"Choose apply or dismiss.")
        con.execute("UPDATE holiday_sync_candidates SET state=?,reason=?,updated_at=CURRENT_TIMESTAMP WHERE id=?",
                    ("applied" if action=="apply" else "dismissed","Reviewed by HR.",identifier))
        con.execute("INSERT INTO audit_events(actor_id,action,entity,entity_id,details) VALUES(?,?,?,?,?)",
                    (actor,action,"holiday_sync",0,json.dumps({"proclamation":record["proclamation"],"dates":dates})))
    return {"ok":True}

def enabled():
    return os.getenv("HOLIDAY_SYNC_ENABLED","true").lower() not in ("0","false","no") and not os.getenv("PYTEST_CURRENT_TEST") and not os.getenv("QA_LEAVE_BUCKET")

def _worker():
    while not _STOP.is_set():
        sync_once()
        if _STOP.wait(6*3600):
            break

def start_holiday_sync():
    global _THREAD
    if not enabled() or (_THREAD and _THREAD.is_alive()):
        return
    _STOP.clear()
    _THREAD=threading.Thread(target=_worker,name="holiday-sync",daemon=True)
    _THREAD.start()

def stop_holiday_sync():
    _STOP.set()

def request_holiday_sync():
    if not enabled():
        raise HTTPException(409,"Automatic holiday checking is disabled.")
    if _LOCK.locked():
        return {"checking":True}
    threading.Thread(target=sync_once,name="holiday-sync-manual",daemon=True).start()
    return {"checking":True}
