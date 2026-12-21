(() => {
"use strict";
const q=id=>document.getElementById(id), form=q("work-calendar-form"), dialog=q("work-calendar-dialog");
let data=null, busy=false, owner=null, ending=null, calendarMonth=null, selectedDay=null, filingScroll=0, peopleExpanded=false;
let selectedDates=[],lastDateMode="single",loadedAt=0,arrangementSignature="";
const today=()=>new Intl.DateTimeFormat("sv-SE",{timeZone:"Asia/Manila",year:"numeric",month:"2-digit",day:"2-digit"}).format(new Date());
const labels={suspension:"Work suspension",schedule:"Modified schedule",wfh:"Work from home"};
const fmt=v=>v?new Intl.DateTimeFormat("en-PH",{timeZone:"UTC",month:"short",day:"numeric",year:"numeric",hour:"numeric",minute:"2-digit"}).format(new Date(v.replace(" ","T")+"Z")):"Until further notice";
const timeMinute=v=>{const [h,m]=v.split(":").map(Number);return h*60+m};
const duration=n=>Math.floor(n/60)+"h "+String(n%60).padStart(2,"0")+"m";
const error=m=>{q("work-calendar-error").textContent=m||"";q("work-calendar-error").hidden=!m};
let holidayBusy=false,holidayPoll=null,sourceCheck=null,gapsExpanded=false,holidaysExpanded=false,historyExpanded=false,arrangementsExpanded=false;
const displayDay=day=>new Intl.DateTimeFormat("en-PH",{timeZone:"UTC",month:"short",day:"numeric",year:"numeric"}).format(new Date(day+"T00:00:00Z"));
function openHolidayDetails(){
  if(session?.role!=="admin"||!data)return;
  const panel=q("wc-holiday-details");
  if(!panel.open)panel.showModal();
}
function renderGapDates(dates){
  const list=q("wc-anomaly-list"),more=q("wc-gap-more");
  list.replaceChildren(...(gapsExpanded?dates:dates.slice(0,3)).map(day=>{const chip=document.createElement("span");chip.className="wc-gap-date";chip.textContent=displayDay(day);return chip;}));
  more.hidden=dates.length<=3;more.setAttribute("aria-expanded",String(gapsExpanded));more.textContent=gapsExpanded?"Show less":"View all";more.setAttribute("aria-label",gapsExpanded?"Show fewer attendance review dates":"View all "+dates.length+" attendance review dates");
}
function holidaySource(url,label){
  const a=document.createElement("a");
  try{const parsed=new URL(url);if(parsed.protocol!=="https:"||!["lawphil.net","www.lawphil.net","pco.gov.ph","www.pco.gov.ph"].includes(parsed.hostname))throw Error();a.href=parsed.href;}catch(_){return document.createTextNode(label);}
  a.target="_blank";a.rel="noopener noreferrer";a.textContent=label;return a;
}
function renderOfficeHolidays(dates){
  const holder=q("wc-office-holidays"),more=q("wc-holiday-more");
  holder.replaceChildren();
  if(!dates.length){const p=document.createElement("p");p.className="wc-holiday-empty";p.textContent="No declared holidays in the next 90 days.";holder.append(p);}
  for(const entry of (holidaysExpanded?dates:dates.slice(0,4))){
    const d=new Date(entry.day+"T00:00:00Z"),row=document.createElement("div"),tile=document.createElement("span"),month=document.createElement("small"),day=document.createElement("strong"),copy=document.createElement("div"),name=document.createElement("strong"),meta=document.createElement("small");
    row.className="wc-office-holiday-row";tile.className="wc-office-date";
    month.textContent=new Intl.DateTimeFormat("en-PH",{timeZone:"UTC",month:"short"}).format(d);
    day.textContent=d.getUTCDate();tile.append(month,day);tile.setAttribute("role","img");tile.setAttribute("aria-label",displayDay(entry.day));
    name.textContent=entry.name;meta.textContent=new Intl.DateTimeFormat("en-PH",{timeZone:"UTC",weekday:"long"}).format(d);
    copy.className="wc-office-holiday-copy";copy.append(name,meta);row.append(tile,copy);holder.append(row);
  }
  more.hidden=dates.length<=4;
  more.setAttribute("aria-expanded",String(holidaysExpanded));
  more.textContent=holidaysExpanded?"Show less":"View all";more.setAttribute("aria-label",holidaysExpanded?"Show fewer holidays":"View all "+dates.length+" upcoming holidays");
}
function syncCheckButton(){
  const h=data?.holidays,button=q("wc-holiday-check");
  const checking=Boolean(sourceCheck)||h?.status?.state==="checking";
  button.disabled=!h?.enabled||holidayBusy||checking;
  button.setAttribute("aria-busy",String(checking));
  button.querySelector("span").textContent=checking?"Checking…":"Check updates";
  button.title=!h?.enabled?"Holiday source checking is disabled":"Check official holiday sources";
}
function renderHolidays(){
  const h=data.holidays;
  if(!h){syncCheckButton();return;}
  const status=h.status||{},pending=h.review||[],upcoming=h.upcoming||[];
  const checked=status.last_success?new Intl.DateTimeFormat("en-PH",{dateStyle:"medium",timeStyle:"short",timeZone:"Asia/Manila"}).format(new Date(status.last_success)):"Not yet completed";
  q("wc-holiday-diagnostic").textContent=status.state==="checking"?"Checking official sources…":status.message||"No source check recorded.";
  renderOfficeHolidays(h.office_upcoming||[]);
  const state=pending.length?"review":!h.enabled?"disabled":status.state==="checking"?"checking":status.state==="updated"&&status.last_success?"updated":"attention";
  const summary=q("wc-holiday-summary");summary.dataset.state=state;
  summary.textContent=state==="review"?pending.length+" declaration"+(pending.length===1?"":"s")+" for review":state==="disabled"?"Automatic checks off":state==="checking"?"Checking updates":state==="updated"?"Sources checked":"Source check needs attention";
  q("wc-holiday-last").textContent=status.last_success?checked:"Not yet completed";
  q("wc-holiday-count").textContent=String(pending.length);
  // The declared office calendar remains usable even when public-source checks fail.
  q("wc-holiday-modal-state").textContent=summary.textContent;
  q("wc-holiday-modal-state").dataset.state=state;
  syncCheckButton();
  const holder=q("wc-holiday-pending");holder.replaceChildren();
  if(pending.length){
    const heading=document.createElement("h4");heading.textContent="For verification";holder.append(heading);
    for(const record of pending){
      const item=document.createElement("article");item.className="wc-holiday-item";
      const title=document.createElement("strong");title.textContent=record.title;
      const reason=document.createElement("p");reason.textContent=record.reason;
      const source=document.createElement("div");source.className="wc-holiday-source-row";source.append(holidaySource(record.source_url,record.proclamation));
      if(record.official_url)source.append(holidaySource(record.official_url,"Official listing"));
      const days=Object.entries(record.dates||{}).sort(([a],[b])=>a.localeCompare(b));
      const dateList=document.createElement("div");
      for(const [day,name] of days){const line=document.createElement("p");line.textContent=displayDay(day)+": "+name;dateList.append(line);}
      const actions=document.createElement("div");actions.className="wc-holiday-actions";
      const makeButton=(label,action)=>{const b=document.createElement("button");b.type="button";b.className="button outline";b.textContent=label;b.disabled=holidayBusy;b.addEventListener("click",()=>holidayConfirm(record,action,item,actions));return b;};
      if(days.length&&days.every(([day])=>day>today()))actions.append(makeButton("Apply to office calendar","apply"));
      actions.append(makeButton("Dismiss","dismiss"));
      item.append(title,reason,source,dateList,actions);holder.append(item);
    }
  }else{const p=document.createElement("p");p.className="wc-review-empty";p.textContent="No declarations awaiting review.";holder.append(p);}
  const active=q("wc-holiday-upcoming");active.replaceChildren();
  const sources=[...new Map(upcoming.filter(e=>e.source_url&&e.proclamation).map(e=>[e.source_url,e])).values()];
  active.hidden=!sources.length;
  if(sources.length){
    const heading=document.createElement("h3");heading.textContent="Applied declaration references";active.append(heading);
    for(const entry of sources){const row=document.createElement("div");row.className="wc-holiday-active";row.append(holidaySource(entry.source_url,entry.proclamation));active.append(row);}
  }
}
function holidayConfirm(record,action,item,actions){
  if(holidayBusy||session?.role!=="admin")return;
  const prompt=document.createElement("div");prompt.className="wc-holiday-confirm";
  const copy=document.createElement("p");copy.textContent=action==="apply"?"Confirm that you verified the proclamation, its applicability to the entire office, and any affected filings or attendance. This updates calendar dates only.":"Dismiss this declaration from the review list?";
  const footer=document.createElement("div");footer.className="wc-holiday-actions";
  const back=document.createElement("button"),confirm=document.createElement("button");back.type=confirm.type="button";back.className="button outline";confirm.className="button primary";back.textContent="Back";confirm.textContent=action==="apply"?"Confirm application":"Confirm dismissal";
  back.addEventListener("click",()=>{prompt.remove();actions.hidden=false;});
  confirm.addEventListener("click",async()=>{
    if(holidayBusy||session?.role!=="admin")return;
    const account=session;holidayBusy=true;confirm.disabled=back.disabled=true;
    try{
      await api("/api/work-calendar/holidays/"+encodeURIComponent(record.id)+"/review",{method:"POST",body:JSON.stringify({action})});
      if(session===account){registerReady=false;toast(action==="apply"?"Holiday calendar updated.":"Declaration dismissed.");await load();}
    }catch(e){if(session===account)toast(e.message,true);}
    finally{holidayBusy=false;confirm.disabled=back.disabled=false;if(session===account&&currentPage==="work-calendar")await load();}
  });
  footer.append(back,confirm);prompt.append(copy,footer);actions.hidden=true;item.append(prompt);
}
async function checkHolidays(){
  if(holidayBusy||sourceCheck||session?.role!=="admin"||!data?.holidays?.enabled)return;
  const account=session,baseline=data.holidays.status||{},request={account};
  sourceCheck=request;syncCheckButton();
  clearTimeout(holidayPoll);
  let attempts=0,sawChecking=false;
  const finish=()=>{
    if(sourceCheck!==request)return;
    sourceCheck=null;syncCheckButton();
  };
  const poll=async()=>{
    if(sourceCheck!==request)return;
    if(session!==account||currentPage!=="work-calendar"){finish();return;}
    const result=await load();
    if(sourceCheck!==request)return;
    const status=result?.holidays?.status;
    if(status?.state==="checking")sawChecking=true;
    const completed=status&&status.state!=="checking"&&(sawChecking||status.last_attempt!==baseline.last_attempt||status.state!==baseline.state);
    if(completed){finish();return;}
    if(++attempts>=60){finish();return;}
    holidayPoll=setTimeout(poll,1500);
  };
  try{
    await api("/api/work-calendar/holidays/check",{method:"POST",body:"{}"});
    if(session!==account){finish();return;}
    holidayPoll=setTimeout(poll,750);
  }catch(e){if(session===account)toast(e.message,true);finish();}
}
function eventsForDay(day){
  const monthly=data?.monthly||{},events=[];
  for(const h of monthly.holidays||[])if(h.day===day)events.push({kind:"holiday",title:h.name});
  const start=day+" 00:00:00",end=new Date(new Date(day+"T00:00:00Z").getTime()+86400000).toISOString().slice(0,10)+" 00:00:00";
  for(const r of monthly.arrangements||[])if((!r.selected_dates||r.selected_dates.includes(day))&&r.start_at<end&&(!r.end_at||r.end_at>start)){
    events.push({kind:"arrangement",title:labels[r.kind]||"Work arrangement",note:(r.employee_count?r.employee_count+" selected employees":"All employees")});
  }
  if((data?.anomalies||[]).includes(day))events.push({kind:"gap",title:"Biometric records for verification",note:"Missing entries alone do not establish absence."});
  return events;
}
function renderDay(){
  q("wc-day-heading").textContent=displayDay(selectedDay);
  const holder=q("wc-day-events");holder.replaceChildren();
  const events=eventsForDay(selectedDay);
  if(!events.length){const p=document.createElement("p");p.textContent="No recorded holiday, arrangement period or recent attendance flag.";holder.append(p);}
  for(const event of events){
    const row=document.createElement("div"),dot=document.createElement("i"),copy=document.createElement("div"),title=document.createElement("strong"),note=document.createElement("small");
    row.className="wc-day-event";dot.dataset.kind=event.kind;title.textContent=event.title;copy.append(title);if(event.note){note.textContent=event.note;copy.append(note);}row.append(dot,copy);holder.append(row);
  }
}
function renderMonth(){
  if(!data?.monthly)return;
  const month=data.monthly.month,first=new Date(month+"-01T00:00:00Z"),year=first.getUTCFullYear(),m=first.getUTCMonth(),count=new Date(Date.UTC(year,m+1,0)).getUTCDate();
  const grid=q("wc-month-grid"),current=data.now.slice(0,10);
  if(!selectedDay||!selectedDay.startsWith(month+"-"))selectedDay=current.startsWith(month+"-")?current:month+"-01";
  q("wc-month-label").textContent=new Intl.DateTimeFormat("en-PH",{month:"long",year:"numeric",timeZone:"UTC"}).format(first);
  q("wc-month-prev").disabled=month<="2000-01";
  q("wc-month-next").disabled=month>="2100-12";
  grid.replaceChildren();
  for(let i=0;i<first.getUTCDay();i++){const blank=document.createElement("span");blank.className="wc-month-blank";grid.append(blank);}
  for(let n=1;n<=count;n++){
    const day=month+"-"+String(n).padStart(2,"0"),b=document.createElement("button"),number=document.createElement("span"),markers=document.createElement("span"),events=eventsForDay(day);
    b.type="button";b.className="wc-month-day";b.dataset.day=day;b.setAttribute("aria-pressed",String(day===selectedDay));
    if(day===current)b.setAttribute("aria-current","date");
    if([0,6].includes(new Date(day+"T00:00:00Z").getUTCDay()))b.dataset.weekend="true";
    const kinds=[...new Set(events.map(e=>e.kind))];
    if(kinds.includes("holiday"))b.dataset.holiday="true";
    b.setAttribute("aria-label",displayDay(day)+(events.length?", "+events.length+" recorded item"+(events.length===1?"":"s"):""));
    number.textContent=n;markers.className="wc-day-markers";markers.setAttribute("aria-hidden","true");
    for(const kind of kinds){const dot=document.createElement("i");dot.dataset.kind=kind;markers.append(dot);}
    b.append(number,markers);b.addEventListener("click",()=>{selectedDay=day;for(const cell of grid.querySelectorAll("button"))cell.setAttribute("aria-pressed",String(cell.dataset.day===day));renderDay();});grid.append(b);
  }
  renderDay();
}
function moveMonth(delta){
  if(!calendarMonth)return;
  const d=new Date(calendarMonth+"-01T00:00:00Z");d.setUTCMonth(d.getUTCMonth()+delta);
  const month=d.toISOString().slice(0,7);if(month<"2000-01"||month>"2100-12")return;
  load(month);
}
function arrangementState(r,stamp){
  if(r.start_at>stamp)return "Scheduled";
  if(r.end_at&&r.end_at<=stamp)return "Ended";
  const day=stamp.slice(0,10),minute=timeMinute(stamp.slice(11,16));
  const dateAllowed=d=>(!r.selected_dates||r.selected_dates.includes(d))&&(r.kind==="suspension"||!r.weekdays||r.weekdays.includes((new Date(d+"T00:00:00Z").getUTCDay()+6)%7));
  const open=r.kind==="wfh"?420:r.repeat_daily?timeMinute(r.start_time):r.suspension_coverage==="am"?480:r.suspension_coverage==="pm"?780:null;
  const close=r.kind==="wfh"?1021:r.repeat_daily?timeMinute(r.end_time):r.suspension_coverage==="am"?720:r.suspension_coverage==="pm"?1020:null;
  if(dateAllowed(day)&&(open===null||minute>=open)&&(close===null||minute<close))return "Active";
  if(dateAllowed(day)&&open!==null&&minute<open)return "Scheduled";
  if(!r.end_at)return "Scheduled";
  const last=r.end_at.slice(11,19)==="00:00:00"?new Date(Date.parse(r.end_at.replace(" ","T")+"Z")-86400000).toISOString().slice(0,10):r.end_at.slice(0,10);
  if(r.selected_dates)return r.selected_dates.some(d=>d>day&&d<=last&&dateAllowed(d))?"Scheduled":"Ended";
  for(let cursor=new Date(day+"T00:00:00Z"),i=0;i<7&&cursor.toISOString().slice(0,10)<last;i++){
    cursor.setUTCDate(cursor.getUTCDate()+1);if(dateAllowed(cursor.toISOString().slice(0,10)))return "Scheduled";
  }
  return "Ended";
}
const displayTime=t=>new Intl.DateTimeFormat("en-PH",{timeZone:"UTC",hour:"numeric",minute:"2-digit"}).format(new Date("2000-01-01T"+t.slice(0,5)+":00Z"));
function arrangementTiming(r){
  if(r.kind==="wfh")return "7:00 AM – 5:00 PM";
  if(r.repeat_daily)return displayTime(r.start_time)+" – "+displayTime(r.end_time)+" daily";
  if(r.suspension_coverage==="am")return "Half day (AM)";
  if(r.suspension_coverage==="pm")return "Half day (PM)";
  if(r.kind==="schedule"&&r.work_start&&r.work_end)return displayTime(r.work_start)+" – "+displayTime(r.work_end);
  return "";
}
function arrangementPeriod(r){
  const from=r.start_at.replace("T"," "),until=r.end_at?.replace("T"," ");
  if(r.selected_dates){const selected=r.selected_dates.filter(d=>d>=from.slice(0,10)&&(!until||d+" 00:00:00"<until));
    if(selected.length)return {period:(window.NcscFilingDisplay?.selectedDatesLabel(selected)||selected.map(displayDay).join(", ")),duration:selected.length+" selected date"+(selected.length===1?"":"s")};}
  if(!until)return {period:fmt(r.start_at)+" – Until further notice",duration:"Open-ended"};
  if(r.repeat_daily)return {period:displayDay(from.slice(0,10))+(from.slice(0,10)===until.slice(0,10)?"":" – "+displayDay(until.slice(0,10))),duration:""};
  const a=new Date(from.replace(" ","T")+"Z"),b=new Date(until.replace(" ","T")+"Z"),minutes=Math.round((b-a)/60000);
  const whole=from.slice(11,19)==="00:00:00"&&until.slice(11,19)==="00:00:00";
  if(whole&&minutes>0&&minutes%1440===0){
    const last=new Date(b.getTime()-86400000).toISOString().slice(0,10),days=minutes/1440,first=from.slice(0,10);
    return {period:displayDay(first)+(first===last?"":" – "+displayDay(last)),duration:days+" calendar day"+(days===1?"":"s")};
  }
  return {period:fmt(r.start_at)+" – "+fmt(r.end_at),duration:minutes>0?Math.floor(minutes/60)+"h "+minutes%60+"m elapsed":"—"};
}
function currentStamp(){
  if(!data)return "";
  const ms=Date.parse(data.now.replace(" ","T")+"Z")+(loadedAt?Math.max(0,Date.now()-loadedAt):0);
  return new Date(ms).toISOString().slice(0,19).replace("T"," ");
}
function renderArrangements(){
  if(!data)return;
  const rows=data.arrangements,stamp=currentStamp(),holder=q("wc-arrangement-cards"),history=q("wc-arrangement-history"),more=q("wc-arrangement-more");
  arrangementSignature=rows.map(r=>arrangementState(r,stamp)).join("|");
  const current=rows.filter(r=>arrangementState(r,stamp)!=="Ended").sort((a,b)=>Number(arrangementState(a,stamp)==="Scheduled")-Number(arrangementState(b,stamp)==="Scheduled")||a.start_at.localeCompare(b.start_at));
  const ended=rows.filter(r=>arrangementState(r,stamp)==="Ended");
  const visible=historyExpanded?ended:current;
  history.hidden=!ended.length;history.setAttribute("aria-expanded",String(historyExpanded));history.textContent=historyExpanded?"Back to current":"View history ("+ended.length+")";
  holder.replaceChildren();
  if(!visible.length){
    const empty=document.createElement("div");empty.className="wc-arrangement-empty";
    const title=document.createElement("strong");title.textContent=historyExpanded?"No past arrangements":"No current or scheduled arrangements";
    empty.append(title);holder.append(empty);
  }
  for(const r of (arrangementsExpanded?visible:visible.slice(0,3))){
    const state=arrangementState(r,stamp),card=document.createElement("article"),head=document.createElement("div"),name=document.createElement("strong"),pill=document.createElement("span"),period=document.createElement("div"),dates=document.createElement("strong"),length=document.createElement("small"),meta=document.createElement("div"),coverage=document.createElement("span");
    card.className="wc-order-card";card.dataset.state=state;head.className="wc-order-head";name.textContent=labels[r.kind]||"Work arrangement";pill.className="wc-status";pill.dataset.state=state;pill.textContent=state;head.append(name,pill);
    const range=arrangementPeriod(r);period.className="wc-order-period";dates.textContent=range.period;const timing=arrangementTiming(r);length.textContent=timing||range.duration;period.append(dates);if(length.textContent)period.append(length);
    meta.className="wc-order-meta";coverage.textContent=r.employees.length?r.employees.length+" selected employees":"All employees";meta.append(coverage);
    if(!r.end_at&&r.start_at<=stamp){const end=document.createElement("button");end.className="button outline wc-end-action";end.type="button";end.textContent="End arrangement";end.addEventListener("click",()=>confirmEnd(r));meta.append(end);}
    card.append(head,period,meta);holder.append(card);
  }
  more.hidden=visible.length<=3;more.setAttribute("aria-expanded",String(arrangementsExpanded));more.textContent=arrangementsExpanded?"Show less":"View all";more.setAttribute("aria-label",arrangementsExpanded?"Show fewer arrangements":"View all "+visible.length+" arrangements");
}
function render(){
  renderHolidays();renderMonth();renderArrangements();
  const gaps=data.anomalies.length;

  q("wc-gap-summary").textContent=gaps?"Working dates without biometric records":"No recent monitored dates flagged.";
  q("wc-gap-content").hidden=!gaps;
  renderGapDates(data.anomalies);
}
let refreshRequest=0;
async function load(month=calendarMonth){
  if(session?.role!=="admin")return;
  const account=session,request=++refreshRequest,button=q("wc-refresh");
  button.disabled=true;button.setAttribute("aria-busy","true");
  try{const next=await api("/api/work-calendar"+(typeof month==="string"?"?month="+encodeURIComponent(month):""),{cache:"no-store"});if(request!==refreshRequest||session!==account||currentPage!=="work-calendar")return;data=next;loadedAt=Date.now();calendarMonth=next.monthly?.month||today().slice(0,7);render();return next;}
  catch(e){if(request===refreshRequest&&session===account&&currentPage==="work-calendar")toast(e.message,true);}
  finally{if(request===refreshRequest){button.disabled=false;button.removeAttribute("aria-busy");}}
}
function syncCoverageLayout(){
  const layout=q("wc-create-fields"),selected=form.elements.scope.value==="selected";
  const reference=layout.querySelector(".wc-reference-card"),destination=layout.querySelector(selected?".wc-form-side":".wc-form-main");
  const moved=reference.parentElement!==destination;
  const animate=moved&&!q("wc-filing-panel").hidden&&!matchMedia("(prefers-reduced-motion: reduce)").matches;
  const before=animate?reference.getBoundingClientRect():null;
  if(moved)reference.getAnimations().forEach(a=>a.cancel());
  q("wc-employee-fields").hidden=!selected;
  layout.classList.toggle("wc-layout-all",!selected);
  layout.classList.toggle("wc-layout-selected",selected);
  if(moved)destination.append(reference);
  if(before){
    const after=reference.getBoundingClientRect(),dx=before.left-after.left,dy=before.top-after.top;
    if(dx||dy)reference.animate([{transform:"translate("+dx+"px,"+dy+"px)",opacity:.86},{transform:"translate(0,0)",opacity:1}],{duration:280,easing:"cubic-bezier(.25,.75,.25,1)"});
  }
}
function dateMode(){return form.elements.date_mode?.value||"single";}
function setDates(dates){
  selectedDates=[...new Set(dates)].sort();
  form.elements.start_date.value=selectedDates[0]||"";
  form.elements.end_date.value=selectedDates.at(-1)||"";
  sync();
}
function sync(){
  if(ending)return;
  const f=form.elements,k=f.kind.value,susp=k==="suspension",schedule=k==="schedule",dateType=dateMode(),multiple=dateType==="multiple",range=dateType==="range",mode=f.full_day.value,full=mode!=="false";
  if(lastDateMode!==dateType){
    if(multiple){selectedDates=f.start_date.value?[f.start_date.value]:[];f.end_date.value=f.start_date.value;}
    else if(lastDateMode==="multiple"){f.start_date.value=selectedDates[0]||today();f.end_date.value=range?(selectedDates.at(-1)||f.start_date.value):f.start_date.value;}
    lastDateMode=dateType;
  }
  if(!range)f.open_ended.checked=false;
  const until=range&&f.open_ended.checked;
  const period=q("wc-period-fields"),coverage=q("wc-suspension-fields");
  coverage.hidden=!susp;q("wc-clock-fields").hidden=!susp||full;
  q("wc-open-ended-field").hidden=!range;
  period.classList.toggle("is-suspension",susp);
  period.classList.toggle("is-open-ended",until);
  period.classList.toggle("is-single-date",!range);
  q("wc-start-date-label").textContent=multiple?"Selected dates":range?"Effective from":"Effective date";
  q("wc-end-time-field").hidden=until;
  q("wc-end-date-field").hidden=!range||until;f.end_date.required=range&&!until;f.end_date.disabled=!range||until;f.end_date.min=f.start_date.value;
  f.start_date.required=!multiple;
  if(!range&&!multiple)f.end_date.value=f.start_date.value;
  if(range&&!until&&f.start_date.value&&f.end_date.value&&f.end_date.value<f.start_date.value)f.end_date.value="";
  q("wc-repeat-daily-field").hidden=!(susp&&!full&&range&&!until);
  q("wc-weekday-fields").hidden=susp||!range;q("wc-schedule-fields").hidden=!schedule;
  syncCoverageLayout();
  const selected=form.querySelectorAll("[name=employee]:checked").length;
  q("wc-scope-count").textContent=selected+" selected";
  let msg="";
  if(susp&&!full&&f.start_time.value){
    if(until||(range&&f.end_date.value>f.start_date.value&&!f.repeat_daily.checked)){msg="Continuous suspension from the specified start until the end.";}
    else if(f.end_time.value){
      const a=timeMinute(f.start_time.value),b=timeMinute(f.end_time.value);
      const exc=Math.max(0,Math.min(720,b)-Math.max(480,a))+Math.max(0,Math.min(1020,b)-Math.max(780,a));
      msg=b>a?"Standard 8–5 schedule: "+duration(exc)+" excused; "+duration(480-exc)+" required.":"End time must be later than start time.";
    }
  }else if(susp&&(mode==="am"||mode==="pm"))msg=(mode==="am"?"Morning":"Afternoon")+" session suspended; the other session remains required.";
  else if(susp)msg="Actual attendance records are retained.";
  else if(schedule){const [a,b,c,d]=["work_start","break_start","break_end","work_end"].map(n=>timeMinute(f[n].value));if(a<b&&b<=c&&c<d)msg=duration((b-a)+(d-c))+" scheduled per selected working day.";}
  else msg="Remote attendance is available from 7:00 AM to 5:00 PM."
  q("wc-preview").textContent=msg;
  q("wc-summary-kind").textContent=labels[k]||"—";
  q("wc-summary-route").hidden=multiple||!range;
  q("wc-summary-period").hidden=range;
  q("wc-summary-period").textContent=multiple?(selectedDates.length?(window.NcscFilingDisplay?.selectedDatesLabel(selectedDates)||selectedDates.map(displayDay).join(", ")):"Select dates"):f.start_date.value?displayDay(f.start_date.value):"—";
  q("wc-summary-coverage").textContent=f.scope.value==="selected"?selected+" selected employee"+(selected===1?"":"s"):"All employees";renderCoverageSummary();
  q("wc-summary-start").textContent=f.start_date.value?displayDay(f.start_date.value):"—";
  q("wc-summary-end").textContent=until?"Until further notice":f.end_date.value?displayDay(f.end_date.value):"—";
  const span=f.start_date.value&&f.end_date.value?Math.round((new Date(f.end_date.value+"T00:00:00Z")-new Date(f.start_date.value+"T00:00:00Z"))/86400000)+1:0;
  q("wc-summary-duration").textContent=until?"Open-ended":multiple?selectedDates.length+" selected date"+(selectedDates.length===1?"":"s"):span>0?span+" calendar day"+(span===1?"":"s"):"—";
  q("wc-summary-mode").textContent=susp?(mode==="am"?"Half day (AM)":mode==="pm"?"Half day (PM)":full?"Full-day suspension":f.start_time.value?(displayTime(f.start_time.value)+(until?" onward":f.end_time.value?" – "+displayTime(f.end_time.value):"")):"Specific time"):schedule?"Modified working hours":"Alternative work arrangement";
  q("wc-summary-weekdays").hidden=susp||!range;
  const dayNames=["Mon","Tue","Wed","Thu","Fri","Sat","Sun"];
  q("wc-summary-weekday-list").replaceChildren(...[...form.querySelectorAll("[name=weekday]:checked")].map(input=>{const chip=document.createElement("span");chip.textContent=dayNames[Number(input.value)];return chip;}));
  const reference=f.reference.value.trim();q("wc-summary-reference").textContent=reference||"Not yet entered";q("wc-summary-reference").title=reference;
  window.NcscLeave?.refreshSharedPickers?.();
}
function showFiling(){
  const panel=q("wc-filing-panel"),main=q("main-content");
  filingScroll=main.scrollTop;
  panel.append(form);q("work-calendar-panel").hidden=true;panel.hidden=false;
  q("wc-filing-back").hidden=false;q("wc-close").hidden=true;q("section-name").textContent="New work arrangement";
  main.scrollTop=0;q("wc-filing-back").focus({preventScroll:true});
}
function closeFiling(restore=true){
  window.NcscLeave?.closeSharedPickers?.();
  const panel=q("wc-filing-panel");
  if(!panel.hidden){
    panel.hidden=true;q("work-calendar-panel").hidden=false;dialog.append(form);
    q("wc-filing-back").hidden=true;q("wc-close").hidden=false;if(currentPage==="work-calendar")q("section-name").textContent="Work Calendar";
    if(restore&&currentPage==="work-calendar"){q("main-content").scrollTop=filingScroll;q("wc-new").focus({preventScroll:true});}
  }
  if(dialog.open)dialog.close();
}
function resetFiling(){closeFiling(false);owner=null;ending=null;peopleExpanded=false;}
function renderCoverageSummary(){
  const selected=[...q("wc-employees").querySelectorAll("input:checked")].map(input=>input.closest("label").querySelector(".wc-employee-name")?.textContent||input.value);
  const holder=q("wc-summary-people"),list=q("wc-summary-people-list"),more=q("wc-summary-people-more");
  holder.hidden=form.elements.scope.value!=="selected"||!selected.length;
  list.replaceChildren(...(peopleExpanded?selected:selected.slice(0,3)).map(name=>{const chip=document.createElement("span");chip.textContent=name;chip.className="wc-person-chip";chip.title=name;return chip;}));
  more.hidden=selected.length<=3;more.textContent=peopleExpanded?"Show less":"… +"+(selected.length-3);more.setAttribute("aria-expanded",String(peopleExpanded));more.setAttribute("aria-label",peopleExpanded?"Show fewer employees":"Show "+(selected.length-3)+" more employees");
}
function open(day=today()){
  if(!data||busy||session?.role!=="admin")return;owner=session;ending=null;peopleExpanded=false;form.reset();selectedDates=[];lastDateMode="single";form.elements.start_date.value=day;form.elements.end_date.value=day;
  const people=q("wc-employees");people.replaceChildren(...data.employees.map(e=>{const l=document.createElement("label"),c=document.createElement("input"),copy=document.createElement("span"),name=document.createElement("strong"),dept=document.createElement("small");c.type="checkbox";c.className="aja-selection-check";c.name="employee";c.value=e.employee_code;name.className="wc-employee-name";name.textContent=e.display_name||e.employee_code;dept.textContent=e.department||"";copy.className="wc-employee-copy";copy.append(name,dept);l.append(c,copy);l.dataset.department=e.department||"";return l;}));
  const departments=[...new Set(data.employees.map(e=>e.department).filter(Boolean))].sort();
  q("wc-department").replaceChildren(new Option("All departments",""),...departments.map(d=>new Option(d,d)));
  q("wc-department").value="";q("wc-employee-search").value="";filterEmployees();
  q("wc-end-fields").hidden=true;q("wc-create-fields").hidden=false;q("wc-dialog-title").textContent="New work arrangement";q("wc-save").textContent="Save arrangement";error("");sync();showFiling();
}
function confirmEnd(r){if(busy||session?.role!=="admin")return;owner=session;ending=r;q("wc-create-fields").hidden=true;q("wc-end-fields").hidden=false;q("wc-end-confirm").textContent=r.kind==="suspension"?"Enter the date and time the suspension ends. Earlier coverage is retained.":"Choose the first day outside this arrangement. Earlier effective dates are retained.";form.elements.resume_date.value=today();form.elements.resume_time.value=data.now.slice(11,16);form.elements.resume_reference.value="";q("wc-resume-time-field").hidden=r.kind!=="suspension";q("wc-dialog-title").textContent="End arrangement";q("wc-save").textContent="Confirm end";q("wc-filing-back").hidden=true;q("wc-close").hidden=false;error("");dialog.showModal();}
form.addEventListener("input",sync);form.addEventListener("change",sync);
function filterEmployees(){
  const department=q("wc-department").value,query=q("wc-employee-search").value.trim().toLocaleLowerCase();
  let visible=0;
  for(const row of q("wc-employees").children){
    row.hidden=Boolean(department&&row.dataset.department!==department)||!row.textContent.toLocaleLowerCase().includes(query);
    if(!row.hidden)visible++;
  }
  q("wc-employee-empty").hidden=visible>0;
  q("wc-employees").hidden=visible===0;
  q("wc-department-help").textContent=department?"Only employees in this department are listed. Switching departments replaces the selection.":"Select employees individually or choose a department to select its employees.";
}
q("wc-employee-search").addEventListener("input",filterEmployees);
q("wc-department").addEventListener("change",()=>{
  const department=q("wc-department").value;
  if(department){
    for(const row of q("wc-employees").children)row.querySelector("input").checked=row.dataset.department===department;
    peopleExpanded=false;
  }
  q("wc-employee-search").value="";
  filterEmployees();sync();
});
q("wc-new").addEventListener("click",()=>open());q("wc-refresh").addEventListener("click",()=>load());
q("wc-month-prev").addEventListener("click",()=>moveMonth(-1));q("wc-month-next").addEventListener("click",()=>moveMonth(1));q("wc-month-today").addEventListener("click",()=>{selectedDay=today();load(selectedDay.slice(0,7));});
q("wc-holiday-check").addEventListener("click",checkHolidays);
q("wc-holiday-view").addEventListener("click",openHolidayDetails);
for(const id of ["wc-holiday-close","wc-holiday-back"])q(id).addEventListener("click",()=>q("wc-holiday-details").close());
q("wc-gap-more").addEventListener("click",()=>{gapsExpanded=!gapsExpanded;renderGapDates(data?.anomalies||[]);});
q("wc-arrangement-history").addEventListener("click",()=>{historyExpanded=!historyExpanded;arrangementsExpanded=false;renderArrangements();});
q("wc-arrangement-more").addEventListener("click",()=>{arrangementsExpanded=!arrangementsExpanded;renderArrangements();});
q("wc-holiday-more").addEventListener("click",()=>{holidaysExpanded=!holidaysExpanded;renderOfficeHolidays(data?.holidays?.office_upcoming||[]);});
for(const id of ["wc-close","wc-cancel","wc-filing-back"])q(id).addEventListener("click",()=>{if(!busy)closeFiling()});dialog.addEventListener("cancel",e=>{if(busy)e.preventDefault()});
q("wc-summary-people-more").addEventListener("click",()=>{peopleExpanded=!peopleExpanded;renderCoverageSummary();});
form.addEventListener("submit",async e=>{
  e.preventDefault();if(busy||owner!==session||session?.role!=="admin")return;
  const f=form.elements;let payload;
  if(!ending){
    if(!form.reportValidity())return;
    const employees=f.scope.value==="all"?[]:[...form.querySelectorAll("[name=employee]:checked")].map(x=>x.value);
    if(f.scope.value==="selected"&&!employees.length){error("Select at least one covered employee.");return;}
    const mode=dateMode(),multiple=mode==="multiple",range=mode==="range";
    if(multiple&&!selectedDates.length){error("Select at least one effective date.");return;}
    const weekdays=f.kind.value==="suspension"||!range?[0,1,2,3,4,5,6]:[...form.querySelectorAll("[name=weekday]:checked")].map(x=>Number(x.value));
    if(!weekdays.length){error("Select at least one working day.");return;}
    payload={kind:f.kind.value,start_date:f.start_date.value,end_date:f.open_ended.checked?null:f.end_date.value,selected_dates:multiple?selectedDates:null,repeat_daily:f.kind.value==="suspension"&&f.full_day.value==="false"&&!f.open_ended.checked&&(multiple||(range&&f.repeat_daily.checked)),start_time:f.start_time.value,end_time:f.end_time.value,full_day:f.full_day.value!=="false",suspension_coverage:f.kind.value==="suspension"?({"true":"full","false":"specific","am":"am","pm":"pm"}[f.full_day.value]):null,employees,weekdays,work_start:f.work_start.value,break_start:f.break_start.value,break_end:f.break_end.value,work_end:f.work_end.value,reference:f.reference.value.trim(),remarks:f.remarks.value.trim()};
    if(!payload.reference){error("Enter the official order or announcement reference.");return;}
  }
  else{payload={effective_date:f.resume_date.value,effective_time:ending.kind==="suspension"?f.resume_time.value:"00:00",reference:f.resume_reference.value.trim()};if(!payload.effective_date||!payload.effective_time||!payload.reference){error("Enter the end date, time and official reference.");return;}}
  busy=true;q("wc-save").disabled=true;q("wc-cancel").disabled=true;q("wc-close").disabled=true;q("wc-filing-back").disabled=true;error("");
  try{await api(ending?"/api/work-calendar/"+ending.id+"/end":"/api/work-calendar",{method:"POST",body:JSON.stringify(payload)});if(owner===session){closeFiling();toast(ending?"Work arrangement ended.":"Work arrangement saved.");registerReady=false;await load();}}
  catch(e){if(owner===session)error(e.message)}
  finally{busy=false;q("wc-save").disabled=false;q("wc-cancel").disabled=false;q("wc-close").disabled=false;q("wc-filing-back").disabled=false;}
});
window.NcscWorkCalendar={load,reset:resetFiling,busy:()=>busy,captureNavigation:()=>({month:calendarMonth}),dateMode,selectedDates:()=>[...selectedDates],setDates};
if(typeof window.setInterval==="function")window.setInterval(()=>{
  if(!data||document.hidden||session?.role!=="admin"||currentPage!=="work-calendar"||q("work-calendar-panel").hidden)return;
  const signature=data.arrangements.map(r=>arrangementState(r,currentStamp())).join("|");
  if(signature!==arrangementSignature)renderArrangements();
},15000);
})();