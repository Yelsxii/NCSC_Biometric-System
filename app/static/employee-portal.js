'use strict';
const $=id=>document.getElementById(id);
const ojtEntry=location.pathname.replace(/\/$/,"")==="/ojt";
if(ojtEntry){document.body.classList.add("ojt-entry");document.title="NCSC | OJT Work from Home";$("login-heading").textContent="OJT Work from Home";}

let account=null, ajaExportReady=false, epoch=0, zoom=1, fit=true, previewPages=[], previewIndex=0;
let busyFiling=false, historyVersion=0, activeReference='', previewFiling=null, filingHistoryKey='', filingRefreshPending=false;
// Archive selection reads completionBusy during its initial synchronous sync.
let completionContext=null,completionBusy=false;
const filingStatusLabels={pending_authorization:'Pending authorization',authorized:'Authorized',authorization_denied:'Not authorized',scheduled:'Scheduled',awaiting_completion:'Awaiting completion',plan_cancelled:'Plan cancelled',awaiting_signatures:'Awaiting signatures',approved:'Approved',returned:'Returned',disapproved:'Disapproved',cancelled:'Cancelled',cancellation_pending:'Cancellation pending',void_pending:'Void requested',voided:'Voided'};
function filingStatusLabel(status){return filingStatusLabels[status]||'For review';}
function ajaCancellationKind(f){
  return f.status==='cancelled'?(['confirmed','auto_cancelled'].includes(f.cancellation_request?.decision)?'requested':'direct'):'';
}
function meaningfulAjaNote(value){
  const note=String(value??'').trim();
  return /^(?:none|n\/?a|not applicable|[-—]+)$/i.test(note)?'':note;
}
function ajaAuthorizationMessage(f){
  // The status chip already conveys authorization and cancellation states.
  // Retain only distinct prior-authorization context for completed forms.
  return f.status==='awaiting_signatures'&&f.authorization?.decision==='authorized'
    ?'Prior authorization recorded':'';
}
function ajaDocumentNotice(f){
  // A status chip and available actions already describe preview-only states.
  return f.is_plan&&!['cancelled','plan_cancelled','cancellation_pending','authorization_denied'].includes(f.status)
    ?'Actual times will be added after completion.':'';
}
function renderAjaCancellation(f,formatDate){
  const requested=ajaCancellationKind(f)==='requested';
  const card=document.createElement('div');card.className='admin-aja-verified-result aja-cancellation-result is-new';
  card.dataset.kind=requested?'requested':'direct';
  card.innerHTML='<svg viewBox="0 0 32 32" aria-hidden="true"><circle class="admin-verified-ring" cx="16" cy="16" r="13" pathLength="1"/><path class="admin-verified-check" d="m10 16 4 4 8-9" pathLength="1"/></svg><div class="aja-cancellation-copy"><strong></strong><small></small></div>';
  const automatic=f.cancellation_request?.decision==='auto_cancelled';
  card.querySelector('strong').textContent='Cancelled';
  const timing=document.createElement('span');timing.textContent=automatic?'Automatically cancelled after seven days without HR action':requested?'Confirmed by HR':'Cancelled directly';
  const copy=card.querySelector('.aja-cancellation-copy');
  copy.append(timing);
  card.querySelector('small').textContent=formatDate(requested?(f.cancellation_request.decided_at||f.cancelled_at):f.cancelled_at);
  if(requested&&f.cancellation_request.requested_at){
    const requestDate=document.createElement('span');requestDate.textContent='Requested '+formatDate(f.cancellation_request.requested_at);copy.append(requestDate);
  }
  if(requested&&meaningfulAjaNote(f.cancellation_request?.reason)){
    const reason=document.createElement('div');reason.className='aja-cancellation-reason';
    const label=document.createElement('span');label.textContent='Cancellation reason';
    const value=document.createElement('p');value.textContent=f.cancellation_request.reason;
    reason.append(label,value);card.append(reason);
  }
  return card;
}

function setError(id,message){
  const node=$(id);node.textContent=message;node.classList.toggle('hidden',!message);
}
const clockDate=new Intl.DateTimeFormat('en-PH',{weekday:'short',day:'numeric',month:'short',year:'numeric',timeZone:'Asia/Manila'});
const clockTime=new Intl.DateTimeFormat('en-PH',{hour:'2-digit',minute:'2-digit',second:'2-digit',hour12:true,timeZone:'Asia/Manila'});
function updateWorkspaceClock(){
  const now=new Date();
  $('today').textContent=clockDate.format(now);
  $('live-time').textContent=clockTime.format(now);
  $('live-time').setAttribute('datetime',now.toISOString());
}
updateWorkspaceClock();window.setInterval(updateWorkspaceClock,1000);
$('toggle-password').addEventListener('click',()=>{
  const input=$('login-password'),btn=$('toggle-password'),visible=input.type==='password';
  input.type=visible?'text':'password';
  btn.setAttribute('aria-pressed',String(visible));
  btn.setAttribute('aria-label',visible?'Hide password':'Show password');
});
async function call(path,body){
  const headers={};
  if(body!==undefined){headers['Content-Type']='application/json';if(account?.csrf)headers['X-CSRF-Token']=account.csrf;}
  const r=await fetch('/api/employee-portal/'+path,{method:body===undefined?'GET':'POST',headers,credentials:'same-origin',...(body===undefined&&(path==='aja/filings'||path==='wfh'||path.startsWith('wfh/calendar?')||path==='travel/orders'||(path.startsWith('leave/applications')||path.startsWith('leave/computation?')||path==='leave/credits'))?{cache:'no-store'}:{}),...(body===undefined?{}:{body:JSON.stringify(body)})});
  const data=await r.json().catch(()=>({}));
  if(!r.ok){const detail=Array.isArray(data.detail)?data.detail.map(x=>x.msg).join('; '):data.detail;const error=Error(detail||'Request failed.');error.status=r.status;throw error;}
  return data;
}
function clearPreview(){
  epoch++;
  const dialog=$('dtr-preview-dialog');
  dialog.classList.remove('is-loading');dialog.removeAttribute('aria-busy');$('aja-preview-loading').hidden=true;
  if(dialog.open)dialog.close();
  ajaExportReady=false;previewPages=[];previewIndex=0;activeReference='';previewFiling=null;$('aja-paper').removeAttribute('src');
}
const ajaForm=$('aja-form'),timePicker=$('aja-time-picker');
const timeNames=['departure','return_time'];
let dates=[], scheduleMode='same', committedDateMode='single';
const dailyTimes=new Map();
let timeTarget=null,hour=8,minute=0,period='AM';
function timeDisplay(value){
  if(!/^([01]\d|2[0-3]):[0-5]\d$/.test(value||''))return '';
  const [h,m]=value.split(':').map(Number);
  return String(h%12||12).padStart(2,'0')+':'+String(m).padStart(2,'0')+' '+(h<12?'AM':'PM');
}
function parseTypedTime(value){
  const raw=String(value||'').trim().toUpperCase();
  let m=raw.match(/^(\d{1,2})(?::(\d{2}))?\s*(AM|PM)$/);
  let h,min;
  if(m){
    h=Number(m[1]);min=Number(m[2]||0);
    if(h<1||h>12||min>59)return '';
    h=h%12+(m[3]==='PM'?12:0);
  }else{
    m=raw.match(/^(\d{1,2}):(\d{2})$/);
    if(!m)return '';
    h=Number(m[1]);min=Number(m[2]);
    if(h>23||min>59)return '';
  }
  return String(h).padStart(2,'0')+':'+String(min).padStart(2,'0');
}
function syncTypedTime(target,normalize=false){
  const input=$(target+'-display'),raw=input.value.trim(),parsed=parseTypedTime(raw);
  $(target).value=parsed;
  if(normalize&&parsed)input.value=timeDisplay(parsed);
  if(normalize||input.hasAttribute('aria-invalid')){
    if(raw&&!parsed)input.setAttribute('aria-invalid','true');
    else input.removeAttribute('aria-invalid');
  }
  input.setCustomValidity(raw&&!parsed?'Enter a valid time, e.g. 8:30 AM or 13:30.':'');
  return parsed;
}
function activeTimeTargets(){
  return scheduleMode==='individual'&&dates.length>1?dates.flatMap(day=>['departure-'+day,'return_time-'+day]):timeNames;
}
function dateLabel(iso,short=false){
  return new Intl.DateTimeFormat('en-US',{month:short?'short':'long',day:'numeric',year:'numeric',timeZone:'UTC'}).format(new Date(iso+'T00:00:00Z'));
}
function collectDays(){
  return dates.map(date=>{
    const suffix=scheduleMode==='individual'&&dates.length>1?'-'+date:'';
    return {date,departure:$('departure'+suffix)?.value||'',return_time:$('return_time'+suffix)?.value||''};
  });
}
function tripDuration(departure,returnTime){
  if(!timeDisplay(departure)||!timeDisplay(returnTime)||returnTime<=departure)return '';
  const mins=value=>{const [h,m]=value.split(':').map(Number);return h*60+m;};
  const total=mins(returnTime)-mins(departure),h=Math.floor(total/60),m=total%60;
  return [h?h+'h':'',m?m+'m':''].filter(Boolean).join(' ');
}
function expectedForms(days){
  if(!days.length)return 0;
  const consecutive=days.every((day,i)=>!i||Date.parse(day.date)-Date.parse(days[i-1].date)===86400000);
  const identical=days.every(day=>day.departure===days[0].departure&&day.return_time===days[0].return_time);
  return consecutive&&identical?1:days.length;
}
function filingReady(values,days,profile,busy=false){
  return !busy&&!!profile&&['name','position','department'].every(key=>String(profile[key]||'').trim())&&
    ['origin','destination','purpose'].every(key=>{
      const value=String(values[key]||'').trim();
      return value.length>0&&value.length<=(key==='purpose'?500:200);
    })&&days.length>=1&&days.length<=14&&new Set(days.map(day=>day.date)).size===days.length&&
    days.every(day=>!day.departure||!day.return_time||!!tripDuration(day.departure,day.return_time));
}
function updateFileButton(){
  const ready=filingReady(Object.fromEntries(new FormData(ajaForm)),collectDays(),account);
  $('aja-submit').disabled=!ready||busyFiling;
  // Changing the class only when validity changes prevents replay on each edit.
  $('aja-route-connector').classList.toggle('is-ready',ready);
}
function renderFilingSummaryDates(dateValues,labels){
  const signature=JSON.stringify(labels);
  if(dateValues.dataset.dateSignature!==signature||!dateValues.children.length){
    dateValues.dataset.dateSignature=signature;
    let expanded=false;
    const renderDates=()=>{
      dateValues.replaceChildren();
      if(!labels.length){const empty=document.createElement("span");empty.className="aja-ticket-date-empty";empty.textContent="—";dateValues.append(empty);return;}
      for(const label of expanded?labels:labels.slice(0,3)){
        const chip=document.createElement("span");chip.className="aja-ticket-date-chip";chip.textContent=label;dateValues.append(chip);
      }
      if(labels.length>3){const more=document.createElement("button");more.type="button";more.className="aja-ticket-date-chip leave-date-more";more.textContent=expanded?"Show less":"+"+(labels.length-3)+" more";more.setAttribute("aria-expanded",String(expanded));more.onclick=()=>{expanded=!expanded;renderDates();dateValues.querySelector(".leave-date-more")?.focus({preventScroll:true});};dateValues.append(more);}
    };
    renderDates();
  }
}
function updateSummary(){
  const values=Object.fromEntries(new FormData(ajaForm)),days=collectDays();
  const individual=scheduleMode==='individual'&&dates.length>1;
  let count=Number(dates.length>0);
  const dateValues=$('summary-dates');
  const labels=dates.length?(committedDateMode==='range'?[rangeLabel(dates[0],dates.at(-1))]:dates.map(d=>dateLabel(d,true))):[];
  renderFilingSummaryDates(dateValues,labels);
  for(const key of ['origin','destination','purpose']){
    const value=String(values[key]||'').trim();
    if(value)count++;
    const summary=$('summary-'+key);if(summary)summary.textContent=value||'—';
  }
  for(const key of timeNames){
    const complete=days.length>0&&days.every(day=>timeDisplay(day[key]));
    // Expected times are optional.
    $('summary-'+key).textContent=timeDisplay($(key).value)||'—';
  }
  $('aja-summary-shared').classList.toggle('hidden',individual);
  $('aja-summary-individual').classList.toggle('hidden',!individual);
  const dateCount=$('aja-ticket-date-count');
  dateCount.textContent=dates.length+' '+(dates.length===1?'day':'days');dateCount.classList.toggle('hidden',!dates.length);
  const duration=tripDuration($('departure').value,$('return_time').value);
  $('aja-ticket-duration').textContent=duration||'—';
  $('aja-ticket-duration').classList.toggle('is-empty',!duration);
  const formCount=expectedForms(days);
  const schedulesReady=days.length>0&&days.every(day=>tripDuration(day.departure,day.return_time));
  $('aja-ticket-forms').textContent=schedulesReady?(formCount===1?'1 form expected':formCount+' forms expected'):'—';
  $('aja-ticket-forms').classList.toggle('is-empty',!schedulesReady);
  $('aja-summary-days').replaceChildren();
  if(individual)for(const day of days){
    const row=document.createElement('div');row.className='aja-daily-summary';
    const label=document.createElement('strong');label.textContent=dateLabel(day.date,true);
    const value=document.createElement('span');value.textContent=(timeDisplay(day.departure)||'—')+' → '+(timeDisplay(day.return_time)||'—');
    const duration=document.createElement('small');duration.textContent=tripDuration(day.departure,day.return_time)||'—';
    row.append(label,value,duration);$('aja-summary-days').append(row);
  }
  $('aja-progress').value=count;
  $('aja-completion').textContent=count+' of 4';
  updateFileButton();
}
function nextAjaTimeTarget(target,targets){
  const index=targets.indexOf(target);
  return index>=0&&index+1<targets.length?targets[index+1]+'-display':null;
}
function bindTimeInput(target){
  const input=$(target+'-display');
  $(target+'-trigger').addEventListener('click',()=>openTimePicker(target));
  input.addEventListener('input',()=>syncTypedTime(target));
  // Enter commits the typed time and advances, never implicitly files AJA.
  input.addEventListener('keydown',event=>{
    if(event.key!=='Enter'||event.isComposing)return;
    event.preventDefault();
    if(!syncTypedTime(target,true)){
      input.setAttribute('aria-invalid','true');
      input.reportValidity();
      updateSummary();
      return;
    }
    updateSummary();
    const next=nextAjaTimeTarget(target,activeTimeTargets());
    (next?$(next):ajaForm.querySelector('input[name="origin"]'))?.focus();
  });
  input.addEventListener('blur',()=>{syncTypedTime(target,true);updateSummary();});
  input.addEventListener('invalid',()=>input.setAttribute('aria-invalid','true'));
}
function captureDailyTimes(){
  for(const day of dates)if($('departure-'+day)){
    dailyTimes.set(day,timeNames.map(key=>$(key+'-'+day+'-display').value));
  }
}
function renderSchedules(){
  const individual=scheduleMode==='individual'&&dates.length>1;
  $('aja-schedule-options').classList.toggle('hidden',dates.length<2);
  $('aja-shared-times').classList.toggle('hidden',individual);
  for(const key of timeNames)$(key+'-display').disabled=individual;
  for(const b of ajaForm.querySelectorAll('[data-schedule-mode]'))b.setAttribute('aria-pressed',String(b.dataset.scheduleMode===scheduleMode));
  const host=$('aja-individual-times');host.replaceChildren();host.classList.toggle('hidden',!individual);
  if(!individual)return;
  for(const day of dates){
    const row=document.createElement('div');row.className='aja-daily-row';
    const title=document.createElement('strong');title.textContent=dateLabel(day,true);row.append(title);
    const pair=document.createElement('div');pair.className='aja-time-row';
    timeNames.forEach((key,i)=>{
      const clone=$(key+'-display').closest('.aja-time-field').cloneNode(true);
      const target=key+'-'+day;
      clone.querySelectorAll('[id]').forEach(el=>{el.id=el.id.replace(key,target);});
      clone.querySelector('label').htmlFor=target+'-display';
      const input=clone.querySelector('.aja-time-input');input.disabled=false;input.value=dailyTimes.get(day)?.[i]??$(key+'-display').value;input.removeAttribute('aria-invalid');
      const hidden=clone.querySelector('input[type=hidden]');hidden.removeAttribute('name');hidden.value='';
      const button=clone.querySelector('button');button.dataset.timeTarget=target;button.setAttribute('aria-expanded','false');button.setAttribute('aria-label',(i?'Choose return time for ':'Choose departure time for ')+dateLabel(day,true));
      pair.append(clone);row.append(pair);host.append(row);bindTimeInput(target);syncTypedTime(target);
    });
  }
}
function formChanged(){
  clearPreview();updateSummary();setError('aja-error','');
}
function rangeLabel(first,last){
  const a=new Date(first+'T00:00:00Z'),b=new Date(last+'T00:00:00Z');
  if(a.getUTCFullYear()===b.getUTCFullYear()&&a.getUTCMonth()===b.getUTCMonth()){
    return new Intl.DateTimeFormat('en-US',{month:'short',timeZone:'UTC'}).format(a)+' '+a.getUTCDate()+'–'+b.getUTCDate()+', '+a.getUTCFullYear();
  }
  if(a.getUTCFullYear()===b.getUTCFullYear()){
    const fmt=new Intl.DateTimeFormat('en-US',{month:'short',day:'numeric',timeZone:'UTC'});
    return fmt.format(a)+' – '+fmt.format(b)+', '+b.getUTCFullYear();
  }
  return dateLabel(first,true)+' – '+dateLabel(last,true);
}
function commitDates(next,mode=committedDateMode){
  captureDailyTimes();dates=[...new Set(next)].sort();
  committedDateMode=dates.length<2?'single':mode==='range'?'range':'multiple';
  if(dates.length<2)scheduleMode='same';
  renderFilingDateSelection('aja',dates,committedDateMode,commitDates);
  renderSchedules();formChanged();
}
function renderFilingDateSelection(prefix,dates,mode,onChange){
  const display=$(prefix+'-date-display'),chips=$(prefix+'-selected-dates');
  display.textContent=dates.length===1?dateLabel(dates[0]):dates.length?dates.length+' dates selected':'Select date/s';
  display.classList.toggle('aja-date-placeholder',!dates.length);
  display.hidden=dates.length>1;
  $(prefix+'-date-trigger').removeAttribute('aria-invalid');
  chips.replaceChildren();
  function addChip(label,remove,accessibleLabel){
    const chip=document.createElement('button');chip.type='button';chip.className='aja-date-chip';
    const name=document.createElement('span');name.textContent=label;
    const x=document.createElement('span');x.textContent='×';x.className='aja-chip-remove';x.setAttribute('aria-hidden','true');
    chip.append(name,x);chip.setAttribute('aria-label',accessibleLabel);chip.addEventListener('click',event=>{event.stopPropagation();remove();$(prefix+'-date-trigger').focus({preventScroll:true});});chips.append(chip);
  }
  if(mode==='range'&&dates.length>1){
    addChip(rangeLabel(dates[0],dates.at(-1)),()=>onChange([],mode),'Remove selected date range');
  }else if(dates.length>1)for(const date of dates){
    addChip(dateLabel(date,true),()=>onChange(dates.filter(d=>d!==date),'multiple'),'Remove '+dateLabel(date));
  }
}
const calendar=$('aja-date-picker');
let draftDates=[],dateMode='single',rangeStart=null,calendarMonth=new Date(),calendarOwner='aja',calendarRevision=0,rangeLoading=false;
function calendarControl(){return $(calendarOwner+'-date-control');}
function calendarTrigger(){return $(calendarOwner+'-date-trigger');}
function calendarCommit(days,mode){if(calendarOwner==='wfh')window.NcscWfhFilings?.commitDates(days,mode);else commitDates(days,mode);}
function isoDay(d){return d.toISOString().slice(0,10);}
// Shared month/year navigation for daily calendars. Browsing never changes selected dates.
function calendarPeriodNavigator(prefix,getMonth,setMonth,redraw,reposition){
 const picker=$(prefix+'-date-picker'),monthButton=$(prefix+'-month-label'),yearButton=$(prefix+'-year-label'),grid=$(prefix+'-period-grid');
 const prev=$(prefix+'-month-prev'),next=$(prefix+'-month-next');
 let mode='days',yearPointer='mouse';
 const months=Array.from({length:12},(_,i)=>new Intl.DateTimeFormat('en-US',{month:'short',timeZone:'UTC'}).format(new Date(Date.UTC(2000,i,1))));
 function render(){
  const date=getMonth(),y=date.getUTCFullYear(),m=date.getUTCMonth();
  monthButton.textContent=new Intl.DateTimeFormat('en-US',{month:'long',timeZone:'UTC'}).format(date);
  yearButton.textContent=String(y);
  monthButton.setAttribute('aria-pressed',String(mode==='months'));yearButton.setAttribute('aria-pressed',String(mode==='years'));
  picker.dataset.periodMode=mode;grid.hidden=mode==='days';
  const step=mode==='years'?'12 years':mode==='months'?'year':'month';
  prev.setAttribute('aria-label','Previous '+step);next.setAttribute('aria-label','Next '+step);
  prev.disabled=mode==='days'?y===1900&&m===0:mode==='months'?y===1900:Math.floor(y/12)*12<=1900;
  next.disabled=mode==='days'?y===2100&&m===11:mode==='months'?y===2100:Math.floor(y/12)*12+11>=2100;
  grid.replaceChildren();
  if(mode==='days')return false;
  const first=Math.floor(y/12)*12;
  grid.setAttribute('aria-label',mode==='years'?'Choose year':'Choose month');
  for(let i=0;i<12;i++){
   const value=mode==='years'?first+i:i,b=document.createElement('button');b.type='button';b.textContent=mode==='years'?String(value):months[i];
   b.disabled=mode==='years'&&(value<1900||value>2100);
   b.setAttribute('aria-pressed',String(value===(mode==='years'?y:m)));
   b.addEventListener('click',()=>{
    if(mode==='years'){setMonth(new Date(Date.UTC(value,m,1)));mode='months';}
    else{setMonth(new Date(Date.UTC(y,value,1)));mode='days';}
    refresh();(mode==='days'?monthButton:grid.querySelector('[aria-pressed="true"]'))?.focus({preventScroll:true});
   });grid.append(b);
  }
  return true;
 }
 function refresh(){redraw();reposition();}
 function toggle(target){mode=mode===target?'days':target;refresh();}
 monthButton.addEventListener('click',()=>toggle('months'));
 yearButton.addEventListener('pointerdown',e=>{yearPointer=e.pointerType||'mouse';});
 yearButton.addEventListener('click',e=>{if(e.detail===0||(yearPointer==='touch'&&e.detail===1))toggle('years');});
 yearButton.addEventListener('dblclick',e=>{if(yearPointer!=='touch'){e.preventDefault();toggle('years');}});
 for(const [button,delta] of [[prev,-1],[next,1]])button.addEventListener('click',()=>{
  const d=getMonth(),y=d.getUTCFullYear(),m=d.getUTCMonth();
  const target=mode==='days'?new Date(Date.UTC(y,m+delta,1)):new Date(Date.UTC(Math.max(1900,Math.min(2100,y+delta*(mode==='years'?12:1))),m,1));
  if(target.getUTCFullYear()<1900||target.getUTCFullYear()>2100)return;
  setMonth(target);refresh();
 });
 return {render,reset(){mode='days';},back(){if(mode==='days')return false;mode='days';refresh();monthButton.focus({preventScroll:true});return true;}};
}
const ajaPeriodNav=calendarPeriodNavigator('aja',()=>calendarMonth,d=>{calendarMonth=d;},calendarRender,placeCalendar);
function calendarRender(message=''){
  const y=calendarMonth.getUTCFullYear(),m=calendarMonth.getUTCMonth();
  if(ajaPeriodNav.render())return;
  const grid=$('aja-calendar-days');grid.replaceChildren();
  const wfh=calendarOwner==='wfh',month=isoDay(calendarMonth).slice(0,7),api=window.NcscWfhFilings;
  if(wfh&&!api?.monthReady(month)){const rev=calendarRevision;api?.ensureMonth(month).then(()=>{if(calendarOwner==='wfh'&&calendarRevision===rev&&isoDay(calendarMonth).slice(0,7)===month&&calendar.matches(':popover-open'))calendarRender();});}
  const first=new Date(Date.UTC(y,m,1)).getUTCDay(),last=new Date(Date.UTC(y,m+1,0)).getUTCDate();
  for(let n=0;n<first;n++)grid.append(document.createElement('span'));
  for(let n=1;n<=last;n++){
    const date=isoDay(new Date(Date.UTC(y,m,n))),b=document.createElement('button');b.type='button';b.textContent=n;
    const availability=wfh?api?.dateAvailability(date):null;
    if(wfh&&!availability?.allowed){b.disabled=true;b.title=availability?.reason||'Checking work calendar';}
    b.setAttribute('aria-label',dateLabel(date)+(wfh&&!availability?.allowed?' ('+(availability?.reason||'Checking work calendar')+')':''));b.setAttribute('aria-pressed',String(draftDates.includes(date)));
    if(dateMode==='range'&&draftDates.length>1&&draftDates.includes(date)){
      b.classList.add(date===draftDates[0]?'is-range-start':date===draftDates[draftDates.length-1]?'is-range-end':'is-range-middle');
    }
    if(date===travelToday()){b.classList.add('is-current');b.setAttribute('aria-current','date');}
    b.addEventListener('click',()=>selectDate(date));grid.append(b);
  }
  calendar.querySelectorAll('[data-date-mode]').forEach(b=>b.setAttribute('aria-pressed',String(b.dataset.dateMode===dateMode)));
  $('aja-calendar-status').textContent=message||(wfh&&!api?.monthReady(month)?'Checking work calendar…':wfh&&api?.monthFailed(month)?'Work calendar unavailable. Reopen the picker to retry.':draftDates.length+' date'+(draftDates.length===1?'':'s')+' selected');
  $('aja-date-apply').disabled=rangeLoading||!!rangeStart||!draftDates.length;
}
async function selectDate(date){
  const wfh=calendarOwner==='wfh',limit=wfh?31:14,api=window.NcscWfhFilings;
  if(rangeLoading||(wfh&&!api?.dateAvailability(date)?.allowed))return;
  if(dateMode==='single')draftDates=[date];
  else if(dateMode==='multiple'){
    if(draftDates.includes(date))draftDates=draftDates.filter(d=>d!==date);
    else if(draftDates.length>=limit){calendarRender('Maximum '+limit+' dates per filing.');return;}
    else draftDates=[...draftDates,date].sort();
  }else if(!rangeStart){rangeStart=date;draftDates=[date];}
  else{
    const a=new Date([rangeStart,date].sort()[0]+'T00:00:00Z'),b=new Date([rangeStart,date].sort()[1]+'T00:00:00Z');
    const length=Math.round((b-a)/86400000)+1;
    if(length>limit){calendarRender('Select a range of up to '+limit+' calendar days.');return;}
    const span=Array.from({length},(_,i)=>isoDay(new Date(a.getTime()+i*86400000)));
    if(wfh){
      const rev=calendarRevision;
      rangeLoading=true;calendarRender('Checking working dates…');
      const months=[...new Set(span.map(d=>d.slice(0,7)))];
      await Promise.all(months.map(m=>api.ensureMonth(m)));
      if(calendarRevision!==rev||calendarOwner!=='wfh')return;
      rangeLoading=false;
      if(months.some(m=>api.monthFailed(m))){calendarRender('Calendar unavailable. Reopen the picker and try again.');return;}
      draftDates=span.filter(d=>api.dateAvailability(d)?.allowed);rangeStart=null;
      const skipped=span.length-draftDates.length;
      calendarRender(draftDates.length+' working date'+(draftDates.length===1?'':'s')+' selected'+(skipped?'; '+skipped+' unavailable date'+(skipped===1?'':'s')+' excluded.':'.'));return;
    }
    draftDates=span;rangeStart=null;
  }
  calendarRender(dateMode==='range'&&rangeStart?'Choose the end date.':'');
}
function placeCalendar(){
  if(!calendar.matches(':popover-open'))return;
  NCSCPickerPosition.place(calendarControl(),calendar);
}
function closeCalendar(restore=false){
  const trigger=calendarTrigger();
  if(calendar.matches(':popover-open'))calendar.hidePopover();
  calendarRevision++;rangeLoading=false;rangeStart=null;
  trigger?.setAttribute('aria-expanded','false');
  NCSCPickerPosition.release(calendar);
  if(restore)trigger?.focus({preventScroll:true});
}
function openFilingCalendar(owner){
  if(calendar.matches(':popover-open')&&calendarOwner===owner){closeCalendar(true);return;}
  closeCalendar();closeTimePicker();calendarOwner=owner;calendarRevision++;
  const state=owner==='wfh'?window.NcscWfhFilings?.calendarState():{dates,mode:committedDateMode};
  if(!state)return;
  draftDates=[...state.dates];rangeStart=null;rangeLoading=false;dateMode=state.mode;
  const today=new Intl.DateTimeFormat('sv-SE',{timeZone:'Asia/Manila',year:'numeric',month:'2-digit',day:'2-digit'}).format(new Date());
  calendarMonth=new Date((draftDates[0]||today).slice(0,7)+'-01T00:00:00Z');ajaPeriodNav.reset();
  $('aja-date-title').textContent=owner==='wfh'?'Select work from home dates':'Select official business dates';
  calendarRender();calendar.style.maxHeight='';calendar.showPopover();
  NCSCPickerPosition.place(calendarControl(),calendar,{reveal:true});calendarTrigger().setAttribute('aria-expanded','true');
}
for(const owner of ['aja','wfh']){
  $(owner+'-date-trigger')?.addEventListener('click',()=>openFilingCalendar(owner));
  $(owner+'-date-control')?.addEventListener('click',e=>{if(!e.target.closest('button'))$(owner+'-date-trigger').click();});
}
calendar.querySelectorAll('[data-date-mode]').forEach(b=>b.addEventListener('click',()=>{
  const next=b.dataset.dateMode;
  if(next!==dateMode){
    calendarRevision++;rangeLoading=false;rangeStart=null;
    if(next==='single'&&draftDates.length>1)draftDates=draftDates.slice(0,1);
    if(next==='range'&&draftDates.length>1){
      const span=Math.round((Date.parse(draftDates.at(-1))-Date.parse(draftDates[0]))/86400000)+1;
      if(span!==draftDates.length)draftDates=[];
    }
  }
  dateMode=next;calendarRender();
}));

$('aja-date-clear').addEventListener('click',()=>{
  draftDates=[];rangeStart=null;closeCalendar(true);calendarCommit([],'single');
  if(calendarOwner==='aja')dailyTimes.clear();
});
$('aja-date-apply').addEventListener('click',()=>{if(rangeLoading||dateMode==='range'&&rangeStart){calendarRender('Choose the end date or switch to Single.');return;}const chosen=[...draftDates],mode=dateMode;closeCalendar(true);calendarCommit(chosen,mode);});
$('aja-date-close').addEventListener('click',()=>closeCalendar(true));
calendar.addEventListener('cancel',e=>{e.preventDefault();closeCalendar(true);});
document.addEventListener('pointerdown',e=>{if(calendar.matches(':popover-open')&&!calendar.contains(e.target)&&!calendarControl().contains(e.target))closeCalendar();});
document.addEventListener('keydown',e=>{if(e.key==='Escape'&&calendar.matches(':popover-open')){e.preventDefault();if(!ajaPeriodNav.back())closeCalendar(true);}});
document.querySelectorAll('.aja-form-body').forEach(body=>body.addEventListener('scroll',placeCalendar,{passive:true}));
window.addEventListener('resize',()=>closeCalendar());
ajaForm.querySelectorAll('[data-schedule-mode]').forEach(b=>b.addEventListener('click',()=>{
  closeTimePicker();captureDailyTimes();scheduleMode=b.dataset.scheduleMode;renderSchedules();formChanged();
}));
function refreshTimePicker(){
  for(const button of $('aja-hours').querySelectorAll('button'))button.setAttribute('aria-pressed',String(Number(button.dataset.hour)===hour));
  for(const button of $('aja-minutes').querySelectorAll('button'))button.setAttribute('aria-pressed',String(Number(button.dataset.minute)===minute));
  for(const button of timePicker.querySelectorAll('[data-period]'))button.setAttribute('aria-pressed',String(button.dataset.period===period));
}
function closeTimePicker(restore=false){
  const trigger=timeTarget?$(timeTarget+'-trigger'):null;
  if(trigger)trigger.setAttribute('aria-expanded','false');
  timeTarget=null;
  if(timePicker.matches(':popover-open'))timePicker.hidePopover();
  NCSCPickerPosition.release(timePicker);
  if(restore&&trigger)trigger.focus({preventScroll:true});
}
const timePickerHome=timePicker.parentElement;
function placeTimePicker(){
  if(!timeTarget||!timePicker.matches(':popover-open'))return;
  NCSCPickerPosition.place($(timeTarget+'-display'),timePicker);
}
function centerTimeChoice(list){
  const selected=list.querySelector('[aria-pressed=true]');
  if(selected)list.scrollTop=Math.max(0,selected.offsetTop-list.firstElementChild.offsetTop-(list.clientHeight-selected.offsetHeight)/2);
}
function openTimePicker(target){
  if(timeTarget===target&&timePicker.matches(':popover-open')){closeTimePicker(true);return;}
  closeTimePicker();closeCalendar();
  timeTarget=target;
  const existing=$(target).value;
  if(timeDisplay(existing)){
    const [h,m]=existing.split(':').map(Number);
    hour=h%12||12;minute=m;period=h<12?'AM':'PM';
  }else{hour=8;minute=0;period='AM';}
  $('aja-time-title').textContent=$(target+'-label').textContent.replace('*','').trim();
  refreshTimePicker();
  const trigger=$(target+'-trigger');
  timePicker.style.left='0px';timePicker.style.top='0px';timePicker.style.maxHeight='';
  timePicker.showPopover();
  NCSCPickerPosition.place($(target+'-display')||trigger,timePicker,{reveal:true});
  trigger.setAttribute('aria-expanded','true');
  centerTimeChoice($('aja-hours'));centerTimeChoice($('aja-minutes'));
  $('aja-hours').querySelector('[aria-pressed=true]')?.focus({preventScroll:true});
}
function applyTime(clear=false){
  if(!timeTarget)return;
  const target=$(timeTarget),h=hour%12+(period==='PM'?12:0);
  target.value=clear?'':String(h).padStart(2,'0')+':'+String(minute).padStart(2,'0');
  const display=$(timeTarget+'-display');display.value=timeDisplay(target.value);display.setCustomValidity('');display.removeAttribute('aria-invalid');
  closeTimePicker(true);
  target.dispatchEvent(new Event('input',{bubbles:true}));
}
for(const [list,key,start,end] of [['aja-hours','hour',1,12],['aja-minutes','minute',0,59]]){
  for(let n=start;n<=end;n++){
    const button=document.createElement('button');button.type='button';button.dataset[key]=String(n);button.textContent=String(n).padStart(2,'0');
    button.addEventListener('click',()=>{if(key==='hour')hour=n;else minute=n;refreshTimePicker();});
    $(list).append(button);
  }
}
for(const button of timePicker.querySelectorAll('[data-period]'))button.addEventListener('click',()=>{period=button.dataset.period;refreshTimePicker();});
for(const target of timeNames)bindTimeInput(target);
$('aja-time-apply').addEventListener('click',()=>applyTime());
$('aja-time-clear').addEventListener('click',()=>applyTime(true));
$('aja-time-close').addEventListener('click',()=>closeTimePicker(true));
document.addEventListener('pointerdown',event=>{
  if(timeTarget&&!timePicker.contains(event.target)&&!$(timeTarget+'-trigger').contains(event.target)&&!event.target.closest('[data-time-target]'))closeTimePicker();
});
document.addEventListener('keydown',event=>{if(event.key==='Escape'&&timePicker.matches(':popover-open')){event.preventDefault();closeTimePicker(true);}});
timePicker.addEventListener('cancel',event=>{event.preventDefault();closeTimePicker(true);});
window.addEventListener('resize',()=>closeTimePicker());
document.querySelector('.aja-form-body').addEventListener('scroll',placeTimePicker,{passive:true});
function identity(){
  $('employee-name').textContent=account?.name||'—';
  $('employee-position').textContent=account?.position||'—';
  $('employee-department').textContent=account?.department||'—';
  $('aja-avatar').textContent=account?.name?.split(',').map(part=>part.trim()[0]||'').join('').toUpperCase()||'—';
  updateSummary();
}
const employeeCompactRail=window.matchMedia('(max-width:1100px)');
// Expanded desktop groups are independent. Compact flyouts stay exclusive.
const employeeExpandedGroups=new Set(['aja']);
let employeeOpenFlyout='';
function renderEmployeeDocumentGroups(){
  document.querySelectorAll('#workspace [data-doc-group]').forEach(node=>{
    const open=employeeCompactRail.matches?node.dataset.docGroup===employeeOpenFlyout:employeeExpandedGroups.has(node.dataset.docGroup);
    node.classList.toggle('is-open',open);
    const toggle=node.querySelector('[data-doc-toggle]');
    toggle.setAttribute('aria-expanded',String(open));
    node.querySelector('.employee-doc-submenu').inert=!open;
  });
}
function setEmployeeDocumentGroup(group,open=true){
  if(employeeCompactRail.matches){
    employeeOpenFlyout=open?group:'';
  }else if(group){
    if(open)employeeExpandedGroups.add(group);
    else employeeExpandedGroups.delete(group);
  }
  renderEmployeeDocumentGroups();
}
function selectPage(page){
  if(ojtEntry&&!["wfh","wfh-file","wfh-history"].includes(page))page="wfh-file";
  const canFileLeave=!!account?.allowed_leave_types?.length;
  const canReadLeave=canFileLeave||!!account?.has_leave_history;
  const leaveGroup=document.querySelector('#workspace [data-doc-group="leave"]');
  leaveGroup.classList.toggle('hidden',!canReadLeave);
  leaveGroup.querySelector('[data-page="leave"]').classList.toggle('hidden',!canFileLeave);
  if(!canReadLeave)employeeExpandedGroups.delete('leave');
  if((page==='leave'&&!canFileLeave)||(page==='leave-history'&&!canReadLeave))page='activities';
  closeTimePicker();closeCalendar();closeFilingMenu();closeEmployeeAjaFilter();employeeWfhFilterControl?.close();closeTravelCalendar();travelReferenceMonthPicker.close();
  document.querySelectorAll('#workspace .page[data-view]').forEach(node=>node.classList.toggle('hidden',node.dataset.view!==page));
  document.querySelectorAll('#workspace .nav-item[data-page]').forEach(button=>{
    const active=button.dataset.page===page;
    button.classList.toggle('active',active);
    if(active)button.setAttribute('aria-current','page');else button.removeAttribute('aria-current');
  });
  const selected=document.querySelector('#workspace .nav-item[data-page].active');
  const group=selected?.closest('[data-doc-group]')?.dataset.docGroup;
  document.querySelectorAll('#workspace [data-doc-group]').forEach(node=>node.classList.toggle('has-current',node.dataset.docGroup===group));
  if(group)employeeExpandedGroups.add(group);
  employeeOpenFlyout='';
  renderEmployeeDocumentGroups();
  $('section-name').textContent=page==='wfh'?'Remote attendance':page==='wfh-file'?'File Work from Home':page==='wfh-history'?'My WFH Filings':page==='filings'?'My AJA Filings':page==='travel-history'?'My Travel Orders':page==='travel'?'Travel Order':page==='leave'?'Leave Management':page==='leave-history'?'My Leave Applications':'AJA / Official Business';
  window.NcscWfhFilings?.enterEmployee(page,call,account,selectPage,historyMessage);
  if(page==='travel')updateTravelSummary();
  if(page==='travel-history')void loadTravelHistory();
  window.NcscLeave?.enter(page);
}
let filingToastTimer=null, lastFilingRefreshError='';
function clearFilingToast(){
  clearTimeout(filingToastTimer);
  const node=$('toast');
  if(node.matches(':popover-open'))node.hidePopover();
  node.classList.add('hidden');node.classList.remove('toast-leaving');
  $('toast-message').textContent='';
  if(node.parentElement!==document.body)document.body.append(node);
}
function dismissFilingToast(){
  const node=$('toast');
  clearTimeout(filingToastTimer);
  if(node.classList.contains('hidden'))return;
  node.classList.add('toast-leaving');
  filingToastTimer=setTimeout(clearFilingToast,200);
}
function placeFilingToast(){
  const node=$('toast');
  if(node.classList.contains('hidden'))return;
  // Keep the notification accessible even when a modal is open.
  const parent=[...document.querySelectorAll('dialog[open]')].at(-1)||document.body;
  if(node.parentElement!==parent){
    if(node.matches(':popover-open'))node.hidePopover();
    parent.append(node);
  }
  if(!node.matches(':popover-open'))node.showPopover();
}
function historyMessage(message,error=false){
  if(!message)return;
  const node=$('toast');
  clearTimeout(filingToastTimer);
  node.classList.remove('toast-leaving','hidden');
  node.dataset.tone=error?'error':'success';
  $('toast-message').textContent=String(message);
  placeFilingToast();
  filingToastTimer=setTimeout(dismissFilingToast,error?7000:4500);
}
$('toast-dismiss').addEventListener('click',dismissFilingToast);
document.querySelectorAll('dialog').forEach(dialog=>dialog.addEventListener('close',placeFilingToast));
function historyEmpty(message){
  filingHistoryKey='';const row=document.createElement('tr'),cell=document.createElement('td');cell.colSpan=7;cell.className='table-empty';cell.textContent=message;row.append(cell);$('aja-filings-rows').replaceChildren(row);
}
function filedDate(value){
  // SQLite CURRENT_TIMESTAMP is UTC; display the filing date in Philippine time.
  const raw=String(value||'').trim();
  const timestamp=new Date(/^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}$/.test(raw)?raw.replace(' ','T')+'Z':raw);
  return Number.isNaN(timestamp.getTime())?'—':new Intl.DateTimeFormat('en-US',{month:'short',day:'numeric',year:'numeric',timeZone:'Asia/Manila'}).format(timestamp);
}
// Same popover and circular action styling as the Employees directory.
const filingMenu=$('profile-action-menu');
const voidMenuAction=FilingVoid.menuButton('aja-menu-void');filingMenu.querySelector('#aja-menu-archive').before(voidMenuAction);
voidMenuAction.addEventListener('click',()=>{
  const context=filingMenuContext;if(!context||context.owner!==account||context.wfh)return;
  const row=context.travel||cachedFilings?.find(f=>f.reference===context.reference);
  if(!row?.can_request_void)return;
  closeFilingMenu();
  FilingVoid.requestDialog(context.travel?'travel':'aja',row,call,()=>{if(context.owner===account){historyMessage('Void requested.');if(context.travel)void loadTravelHistory();else void loadFilings();}});
});
let filingMenuContext=null, filingActionBusy=false, filingDeleteContext=null, showArchivedFilings=false, cachedFilings=null, employeeArchiveSelection=null, employeeAjaBulkRestoring=false;
function closeFilingMenu(restore=false){
  const context=filingMenuContext;filingMenuContext=null;
  if(filingMenu.matches(':popover-open'))filingMenu.hidePopover();
  if(context){
    context.trigger.setAttribute('aria-expanded','false');
    if(restore&&context.trigger.isConnected)context.trigger.focus({preventScroll:true});
  }
}
function filingActions(status,canCancel,canRequestCancel){
  return {download:!['cancelled','voided','void_pending'].includes(status),modify:!['cancelled','voided','void_pending'].includes(status)&&(status==='awaiting_signatures'||!!canCancel||!!canRequestCancel)};
}
function openFilingMenu(trigger,reference,owner,travel=null,wfh=null){
  if(!owner||owner!==account||filingActionBusy)return;
  if(filingMenuContext?.trigger===trigger){closeFilingMenu(true);return;}
  closeFilingMenu();
  filingMenuContext={trigger,reference,owner,travel,wfh};
  filingMenu.setAttribute('aria-label',wfh?'Work from Home actions':travel?'Travel Order actions':'AJA filing actions');
  const cancelApproved=trigger.dataset.canCancel==='true',late=trigger.dataset.canRequestCancel==='true';
  const planned=trigger.dataset.isPlan==='true';
  const available=planned?{download:false,modify:cancelApproved||late}:filingActions(trigger.dataset.status,cancelApproved,late);
  if(trigger.dataset.hasActual==='true'&&trigger.dataset.status==='awaiting_signatures')available.modify=late;
  $('aja-menu-complete').hidden=!planned||trigger.dataset.canComplete!=='true';
  $('aja-menu-view').querySelector('span').textContent='View';
  $('profile-menu-delete').hidden=!available.modify;
  $('profile-menu-delete').querySelector('span').textContent=late?'Request cancellation':cancelApproved?'Cancel filing':'Delete';
  $('aja-menu-download').hidden=!available.download;
  const archive=$('aja-menu-archive');archive.hidden=!['cancelled','voided'].includes(trigger.dataset.status)&&trigger.dataset.archived!=='true';archive.querySelector('span').textContent=trigger.dataset.archived==='true'?'Restore':'Archive';
  if(travel){$('aja-menu-complete').hidden=true;$('aja-menu-download').hidden=true;$('profile-menu-delete').hidden=(!travel.can_request_cancel&&travel.status!=='pending')||!!travel.archived;$('profile-menu-delete').querySelector('span').textContent=travel.can_request_cancel?'Request cancellation':'Cancel filing';archive.hidden=!travel.archived&&!travelArchiveEligible(travel);archive.querySelector('span').textContent=travel.archived?'Restore':'Archive';}
  if(wfh){
    $('aja-menu-complete').hidden=true;$('aja-menu-download').hidden=true;archive.hidden=true;
    $('profile-menu-delete').hidden=!(wfh.can_cancel||wfh.can_request_cancel);
    $('profile-menu-delete').querySelector('span').textContent=wfh.can_request_cancel?'Request cancellation':'Cancel filing';
  }
  const cancelIcon=$('profile-menu-delete').querySelector('svg');
  cancelIcon.innerHTML=travel||wfh||cancelApproved||late?'<circle cx="12" cy="12" r="9"/><path d="m5.65 5.65 12.7 12.7"/>':'<path d="M3 6h18M9 6V3h6v3M5 6l1 15h12l1-15M10 10v7m4-7v7"/>';
  archive.dataset.action=(travel?travel.archived:trigger.dataset.archived==='true')?'restore':'archive';
  const voidRow=travel||cachedFilings?.find(f=>f.reference===reference);
  voidMenuAction.hidden=!!wfh||!voidRow?.can_request_void||!!voidRow.archived;
  filingMenu.showPopover();
  const r=trigger.getBoundingClientRect(),w=filingMenu.offsetWidth,h=filingMenu.offsetHeight;
  filingMenu.style.left=Math.max(8,Math.min(innerWidth-w-8,r.right-w))+'px';
  filingMenu.style.top=Math.max(8,r.bottom+h+14<=innerHeight?r.bottom+6:r.top-h-6)+'px';
  trigger.setAttribute('aria-expanded','true');
  $('aja-menu-view').focus({preventScroll:true});
}
async function runFilingAction(action,context=filingMenuContext){
  if(context?.wfh){if(action==='view'&&context.owner===account){closeFilingMenu();window.NcscWfhFilings?.openEmployeeDetails(context.wfh);}return;}
  if(context?.travel){if(action==='view'&&context.owner===account&&!travelSaveBusy&&!$('travel-draft-dialog').open){closeFilingMenu();openTravelDetails(context.travel);}return;}
  if(!context||context.owner!==account||filingActionBusy||busyFiling||$('dtr-preview-dialog').open||filingDeleteDialog.open)return;
  closeFilingMenu(true);filingActionBusy=true;context.trigger.disabled=true;context.trigger.setAttribute('aria-busy','true');historyMessage('');
  try{
    if(action==='complete'&&context.trigger.dataset.isPlan==='true')await openPlanCompletion(context.reference,context.owner);
    else if(action==='view')await openFiledDocument(context.reference,context.owner);
    else await downloadFiledPdf(context.reference,context.owner);
  }catch(err){if(context.owner===account)historyMessage(err.message,true);}
  finally{filingActionBusy=false;context.trigger.disabled=false;context.trigger.removeAttribute('aria-busy');}
}
$('aja-menu-view').addEventListener('click',()=>runFilingAction('view'));
$('aja-menu-complete').addEventListener('click',()=>runFilingAction('complete'));
$('aja-menu-download').addEventListener('click',()=>runFilingAction('download'));
async function changeFilingArchive(context){
  if(!context||context.owner!==account||filingActionBusy)return;
  const archived=context.trigger.dataset.archived!=='true';
  const previous=cachedFilings;
  // Ignore any older list request that might still contain the previous archive state.
  historyVersion++;filingRefreshPending=false;
  closeFilingMenu(true);filingActionBusy=true;context.trigger.disabled=true;
  try{
    if(previous!==null){
      cachedFilings=previous.map(f=>f.reference===context.reference?{...f,archived}:f);
      renderFilings(cachedFilings,context.owner);
    }
    $(showArchivedFilings?'aja-archive-back':'aja-archive-toggle').focus({preventScroll:true});
    const saved=await call('aja/filings/'+encodeURIComponent(context.reference)+'/archive',{archived});
    if(context.owner!==account)return;
    if(saved.archived!==archived)throw Error('The archive change could not be confirmed.');
    historyMessage(archived?'Filing archived.':'Filing restored.');
  }catch(err){
    if(context.owner===account){
      cachedFilings=previous;
      if(previous!==null)renderFilings(previous,context.owner);
      historyMessage(err.message,true);
    }
  }finally{
    filingActionBusy=false;context.trigger.disabled=false;
    // The regular quiet polling reconciles with the server. No blocking list reload.
    if(context.owner===account)void loadFilings(true);
  }
}
$('aja-menu-archive').addEventListener('click',()=>{const context=filingMenuContext;if(context?.wfh)return;if(context?.travel){closeFilingMenu();void changeSelectedTravel([context.reference],!context.travel.archived);}else void changeFilingArchive(context);});
function updateArchiveNavigation(){
  employeeArchiveSelection?.sync();
  $('aja-history-title').textContent=showArchivedFilings?'Archived AJA Filings':'AJA Filings';
  $('aja-archive-back').hidden=!showArchivedFilings;
  $('aja-archive-toggle').hidden=showArchivedFilings;
  $('aja-new-filing').hidden=showArchivedFilings;
}
async function navigateFilingArchive(archived){
  if(!account||(filingActionBusy&&!employeeAjaBulkRestoring)||busyFiling||completionBusy||showArchivedFilings===archived)return;
  const owner=account;
  closeEmployeeAjaFilter();showArchivedFilings=archived;$('employee-aja-search').value='';$('employee-aja-status-filter').value='all';updateArchiveNavigation();historyMessage('');
  const target=$(archived?'aja-archive-back':'aja-archive-toggle');
  target.focus({preventScroll:true});
  if(cachedFilings!==null){renderFilings(cachedFilings,owner);if(!employeeAjaBulkRestoring)void loadFilings(true);}
  else await loadFilings();
  if(owner===account&&showArchivedFilings===archived&&document.activeElement===document.body)target.focus({preventScroll:true});
}
$('aja-archive-toggle').addEventListener('click',()=>void navigateFilingArchive(true));
$('aja-archive-back').addEventListener('click',()=>void navigateFilingArchive(false));
employeeArchiveSelection=createAjaArchiveSelection({host:$('aja-filings-rows'),archived:()=>showArchivedFilings,busy:()=>filingActionBusy||busyFiling||completionBusy,reference:row=>row.querySelector('.aja-reference-cell')?.textContent,restore:refs=>changeSelectedEmployeeAja(refs,false),archive:refs=>changeSelectedEmployeeAja(refs,true),eligible:ref=>!!cachedFilings?.some(f=>f.reference===ref&&!f.archived&&f.status==='cancelled')});
async function changeSelectedEmployeeAja(references,archived){
  if(!account||showArchivedFilings===archived||filingActionBusy||busyFiling||completionBusy||cachedFilings===null)return references;
  const owner=account,previous=cachedFilings,targets=new Set(references.filter(ref=>previous.some(f=>f.reference===ref&&!!f.archived!==archived&&(!archived||f.status==='cancelled'))));
  const verb=archived?'archived':'restored';
  const failed=references.filter(ref=>!targets.has(ref));
  closeFilingMenu();filingActionBusy=true;employeeAjaBulkRestoring=true;historyVersion++;filingRefreshPending=false;
  cachedFilings=previous.map(f=>targets.has(f.reference)?{...f,archived}:f);renderFilings(cachedFilings,owner);
  try{
    for(const ref of targets){
      if(owner!==account)return references;
      try{const saved=await call('aja/filings/'+encodeURIComponent(ref)+'/archive',{archived});if(saved.archived!==archived)throw Error('Archive change not confirmed.');}
      catch(error){failed.push(ref);}
    }
    if(owner!==account)return references;
    const failedSet=new Set(failed);
    cachedFilings=cachedFilings.map(f=>failedSet.has(f.reference)&&targets.has(f.reference)?previous.find(old=>old.reference===f.reference):f);
    const count=references.length-failed.length;
    historyMessage(failed.length?count+' '+verb+'. '+failed.length+' could not be '+verb+'.':count===1?'Filing '+verb+'.':count+' filings '+verb+'.',!!failed.length);
    return failed;
  }finally{
    if(owner===account){filingActionBusy=false;employeeAjaBulkRestoring=false;renderFilings(cachedFilings,owner);void loadFilings(true);}
  }
}
// Form previews share the same two-click cancellation and feedback surface.
const previewCancelIds=['aja-preview-cancel','leave-preview-cancel','travel-draft-cancel','wfh-detail-cancel'];
function resetPreviewCancellation(button){
  if(!button?.dataset.confirm)return;
  animateFilingChange(button,()=>{
    (button.querySelector('span')||button).textContent=button.dataset.confirmLabel||'Cancel filing';
    delete button.dataset.confirm;delete button.dataset.confirmLabel;
  });
}
function armPreviewCancellation(button,reference){
  if(button.dataset.confirm===reference)return true;
  resetPreviewCancellation(button);
  const label=button.querySelector('span')||button;
  animateFilingChange(button,()=>{
    button.dataset.confirmLabel=label.textContent;
    button.dataset.confirm=reference;
    label.textContent='Confirm cancellation';
  });
  return false;
}
for(const id of previewCancelIds){
  const button=$(id),host=button?.closest('dialog');
  if(!host)continue;
  host.addEventListener('pointerdown',event=>{if(!button.contains(event.target)&&!button.disabled)resetPreviewCancellation(button);});
  host.addEventListener('close',()=>{if(!host.open)resetPreviewCancellation(button);});
}
const filingDeleteDialog=$('profile-archive-dialog');
function closeFilingDelete(){
  if(filingActionBusy)return;
  const context=filingDeleteContext;filingDeleteContext=null;
  if(filingDeleteDialog.open)filingDeleteDialog.close();
  if(context?.trigger.isConnected)context.trigger.focus({preventScroll:true});
}
function openFilingCancellation(context){
  if(!context||context.owner!==account||filingActionBusy||filingDeleteDialog.open)return;
  const {approved,late,planned}=context;
  if(!approved&&!late&&!(context.status==='awaiting_signatures'&&!planned))return;
  if(filingMenuContext)closeFilingMenu(true);
  filingDeleteContext=context;
  $('profile-archive-heading').textContent=late?'Request cancellation?':approved?'Cancel AJA filing?':'Delete AJA filing?';
  $('profile-archive-description').textContent=late?'Request cancellation only if the entire '+(context.wfh?'work-from-home activity':context.travel?'travel':'official business')+' did not proceed. If HR takes no action for seven days, eligible requests without recorded activity are automatically cancelled. For partially completed activities, contact HR.':approved?'This cancels the unused future application. HR can still see its authorization and cancellation history.':'Remove this filing? You can submit a corrected AJA afterward.';
  $('aja-cancel-reason-field').hidden=!late;$('aja-cancel-reason').value='';
  $('confirm-profile-archive').disabled=late;
  $('confirm-profile-archive').textContent=late?'Send request':approved?'Cancel filing':'Delete';
  $('profile-archive-name').textContent=context.reference;
  setError('profile-archive-error','');
  filingDeleteDialog.showModal();placeFilingToast();$('cancel-profile-archive').focus({preventScroll:true});
}
$('profile-menu-delete').addEventListener('click',()=>{
  const context=filingMenuContext;
  if(!context)return;
  if(context.wfh){closeFilingMenu();requestWfhCancellation(context.wfh,context.trigger);return;}
  if(context.travel){closeFilingMenu();requestTravelCancellation(context.travel,context.trigger);return;}
  openFilingCancellation({...context,approved:context.trigger.dataset.canCancel==='true',late:context.trigger.dataset.canRequestCancel==='true',planned:context.trigger.dataset.isPlan==='true',status:context.trigger.dataset.status});
});
$('aja-cancel-reason').addEventListener('input',()=>{
  if(filingDeleteContext?.late&&!filingActionBusy)$('confirm-profile-archive').disabled=!$('aja-cancel-reason').value.trim();
});
$('cancel-profile-archive').addEventListener('click',closeFilingDelete);
filingDeleteDialog.addEventListener('cancel',event=>{event.preventDefault();closeFilingDelete();});
$('confirm-profile-archive').addEventListener('click',async()=>{
  const context=filingDeleteContext;
  if(!context||context.owner!==account||filingActionBusy)return;
  const reason=$('aja-cancel-reason').value.trim();
  if(context.late&&!reason)return;
  filingActionBusy=true;
  const confirm=$('confirm-profile-archive'),cancel=$('cancel-profile-archive');
  confirm.disabled=cancel.disabled=true;$('aja-cancel-reason').disabled=true;
  const feedback=beginActionFeedback(confirm,context.late?'Sending…':context.approved?'Cancelling…':'Deleting…',context.late?'Request sent':context.approved?'Cancelled':'Deleted',!context.late);
  setError('profile-archive-error','');
  try{
    await call(context.wfh?'wfh/requests/'+encodeURIComponent(context.wfh.id)+'/request-cancellation':context.travel?'travel/orders/'+encodeURIComponent(context.reference)+'/request-cancellation':(context.planned&&context.approved?'aja/plans/':'aja/filings/')+encodeURIComponent(context.reference)+(context.late?'/request-cancellation':context.approved?'/cancel':'/delete'),context.late?{reason}:{});
    if(context.owner!==account)return;
    await feedback.success();if(context.owner!==account)return;
    feedback.reset();filingDeleteContext=null;filingDeleteDialog.close();
    if(context.wfh){window.NcscWfhFilings?.cancellationFinished();historyMessage('Cancellation request sent to HR.');return;}
    if(context.travel){
      if($('travel-draft-dialog').open)$('travel-draft-dialog').close();
      await loadTravelHistory();historyMessage('Cancellation request sent to HR.');return;
    }
    clearPreview();await loadFilings();
    historyMessage(context.late?'Cancellation request sent to HR.':context.approved?'AJA filing cancelled.':'AJA filing deleted.');
    $('aja-new-filing').focus({preventScroll:true});
  }catch(err){if(context.owner===account)historyMessage(err.message,true);}
  finally{feedback.reset();filingActionBusy=false;cancel.disabled=false;$('aja-cancel-reason').disabled=false;confirm.disabled=context.late&&!$('aja-cancel-reason').value.trim();confirm.textContent=context.late?'Send request':context.approved?'Cancel filing':'Delete';}
});
document.addEventListener('pointerdown',e=>{
  if(filingMenuContext&&!filingMenu.contains(e.target)&&!e.target.closest('[data-filing-menu]'))closeFilingMenu();
});
document.addEventListener('keydown',e=>{
  if(!filingMenuContext)return;
  if(e.key==='Escape'){e.preventDefault();closeFilingMenu(true);}
  else if(e.key==='Tab'){closeFilingMenu(true);}
  else if(e.key==='ArrowDown'||e.key==='ArrowUp'){
    e.preventDefault();const items=[...filingMenu.querySelectorAll('button:not([hidden])')],i=items.indexOf(document.activeElement);
    items[(i+(e.key==='ArrowDown'?1:items.length-1)+items.length)%items.length].focus({preventScroll:true});
  }
});
window.addEventListener('resize',()=>closeFilingMenu());
document.querySelector('#aja-filings-panel .table-wrap').addEventListener('scroll',()=>closeFilingMenu(),{passive:true});
function filingMenuButton(reference,owner,status,canCancel,canRequestCancel,archived,isPlan,canComplete,hasActual,travel=null,wfh=null){
  const button=document.createElement('button');button.type='button';button.dataset.archived=String(!!archived);button.dataset.isPlan=String(!!isPlan);button.dataset.canComplete=String(!!canComplete);button.dataset.hasActual=String(!!hasActual);
  button.className='profile-more aja-filing-action';
  button.dataset.filingMenu='';button.dataset.status=status;button.dataset.canCancel=String(!!canCancel);button.dataset.canRequestCancel=String(!!canRequestCancel);button.setAttribute('aria-haspopup','true');button.setAttribute('aria-expanded','false');button.setAttribute('aria-controls','profile-action-menu');button.setAttribute('aria-label','Actions for '+reference);
  button.innerHTML='<svg viewBox="0 0 24 24" fill="currentColor" aria-hidden="true"><circle cx="5" cy="12" r="1.8"/><circle cx="12" cy="12" r="1.8"/><circle cx="19" cy="12" r="1.8"/></svg>';
  button.addEventListener('click',()=>openFilingMenu(button,reference,owner,travel,wfh));
  return button;
}
function isWfhFilingActionOpen(){return !!filingMenuContext?.wfh||!!filingDeleteContext?.wfh&&filingDeleteDialog.open||!!$('leave-cancel-dialog')?.open;}
function requestWfhCancellation(record,trigger){
  if(!record||!account||window.NcscWfhFilings?.busy()||filingActionBusy||window.NcscLeave?.busy())return;
  if(record.can_request_cancel){openFilingCancellation({owner:account,trigger,reference:record.reference,status:record.status,late:true,wfh:record});return;}
  if(record.can_cancel)window.NcscLeave?.cancelWFH(record,trigger,()=>window.NcscWfhFilings?.cancellationFinished());
}
document.querySelector('#employee-wfh-panel .table-wrap')?.addEventListener('scroll',()=>closeFilingMenu(),{passive:true});
async function downloadFiledPdf(reference,owner){
  const response=await fetch('/api/employee-portal/aja/filings/'+encodeURIComponent(reference)+'/pdf',{credentials:'same-origin',cache:'no-store'});
  if(!response.ok)throw Error('Unable to download the saved AJA PDF.');
  const blob=await response.blob();
  if(!owner||owner!==account)return;
  const url=URL.createObjectURL(blob),anchor=document.createElement('a');
  const disposition=response.headers.get('Content-Disposition')||'';
  const encoded=disposition.match(/filename\*=UTF-8''([^;]+)/i)?.[1];
  let filename=disposition.match(/filename="([^"]+)"/i)?.[1]||('AJA - '+(owner.name||'Employee')+' - '+reference+'.pdf');
  if(encoded){try{filename=decodeURIComponent(encoded);}catch(e){/* Use the safe fallback. */}}
  anchor.href=url;anchor.download=filename;document.body.append(anchor);anchor.click();anchor.remove();
  setTimeout(()=>URL.revokeObjectURL(url),30000);
}
async function loadFilings(quiet=false){
  if(employeeAjaBulkRestoring){if(cachedFilings!==null)renderFilings(cachedFilings,account);return;}
  if(quiet&&(filingRefreshPending||employeeAjaFilterControl?.isOpen()||filingMenuContext||filingActionBusy||busyFiling||$('dtr-preview-dialog').open||filingDeleteDialog.open||$('aja-completion-dialog').open))return;
  if(!quiet)closeFilingMenu();
  const version=++historyVersion,owner=account;filingRefreshPending=true;
  if(!quiet){if(cachedFilings!==null)renderFilings(cachedFilings,owner);else historyEmpty('Loading filings…');}
  try{
    const data=await call('aja/filings');
    if(version!==historyVersion||owner!==account)return;
    if(quiet&&(employeeAjaFilterControl?.isOpen()||filingMenuContext||filingActionBusy||busyFiling||$('dtr-preview-dialog').open||filingDeleteDialog.open||$('aja-completion-dialog').open||document.querySelector('[data-view=filings]').classList.contains('hidden')))return;
    cachedFilings=data.filings;
    renderFilings(cachedFilings,owner);
    lastFilingRefreshError='';
  }catch(err){if(version===historyVersion&&owner===account&&!document.querySelector('[data-view=filings]').classList.contains('hidden')){if(cachedFilings===null)historyEmpty('Could not load filings.');if(!quiet||lastFilingRefreshError!==err.message){lastFilingRefreshError=err.message;historyMessage(cachedFilings===null?err.message:'Refresh failed. Showing last loaded filings. '+err.message,true);}}}
  finally{if(version===historyVersion)filingRefreshPending=false;}
}
function matchesEmployeeAjaFilter(f,filter,term){
  const statusMatch=matchesAjaStatusFilter(f,filter,filingStatusLabel);
  if(!statusMatch)return false;
  if(!term)return true;
  return [f.reference,f.destination,f.origin,f.purpose,filingStatusLabel(f.status,f),filedDate(f.filed_at),f.filed_at,...(f.days||[]).flatMap(d=>[d.date,dateLabel(d.date,true)])].join(' ').toLowerCase().includes(term);
}
function renderFilings(filings,owner){
    const scoped=filings.filter(f=>!!f.archived===showArchivedFilings);
    const term=$('employee-aja-search').value.trim().toLowerCase(),filter=syncAjaStatusFilter($('employee-aja-status-filter'),scoped,filingStatusLabel);
    const visible=scoped.filter(f=>matchesEmployeeAjaFilter(f,filter,term));
    employeeAjaFilterControl?.refresh();
    updateArchiveNavigation();
    $('aja-history-count').textContent=term||filter!=='all'?visible.length+' of '+scoped.length+' filings':scoped.length+(scoped.length===1?' filing':' filings');
    const key=JSON.stringify([showArchivedFilings,filter,term,filings]);if(key===filingHistoryKey){employeeArchiveSelection?.sync();return;}
    const host=$('aja-filings-rows');host.replaceChildren();filingHistoryKey=key;
    if(!visible.length){historyEmpty(term||filter!=='all'?'No matching filings.':showArchivedFilings?'No archived filings.':'No AJA filings yet.');filingHistoryKey=key;employeeArchiveSelection?.sync();return;}
    for(const [index,filing] of visible.entries()){
      const row=document.createElement('tr');
      const number=document.createElement('td');number.className='id-cell aja-row-number';number.textContent=String(index+1);row.append(number);
      const values=[filing.reference,filedDate(filing.filed_at),window.NcscFilingDisplay.selectedDatesLabel(filing.days.map(day=>day.date)),filing.destination];
      values.forEach((value,i)=>{
        const cell=document.createElement('td');cell.className=i===0?'id-cell aja-reference-cell':'profile-position-cell';cell.textContent=value;row.append(cell);
      });
      const status=document.createElement('td'),badge=document.createElement('span');badge.className='aja-filing-status';badge.dataset.status=filing.status;badge.dataset.cancellationKind=ajaCancellationKind(filing);badge.textContent=filingStatusLabel(filing.status,filing);badge.title=badge.textContent;status.append(badge);if(filing.review_remarks){const note=document.createElement('small');note.className='aja-review-remarks';note.textContent=filing.review_remarks;status.append(note);}row.append(status);
      const action=document.createElement('td');action.className='directory-action-cell';
      const trigger=filingMenuButton(filing.reference,owner,filing.status,filing.can_cancel,filing.can_request_cancel,filing.archived,filing.is_plan,filing.can_complete,!!filing.actual_evidence);
      action.append(trigger);row.append(action);
      row.classList.add('aja-row-shortcut');
      row.addEventListener('dblclick',event=>{
        if(event.target.closest('.directory-action-cell,button,a,input,select,textarea,[contenteditable]'))return;
        if(owner!==account||filingActionBusy||busyFiling||filingDeleteDialog.open||$('dtr-preview-dialog').open)return;
        event.preventDefault();
        void runFilingAction('view',{trigger,reference:filing.reference,owner});
      });
      row.addEventListener('mousedown',event=>{
        if(event.button===0&&event.detail===2&&!event.target.closest('.directory-action-cell,button,a,input,select,textarea,[contenteditable]'))event.preventDefault();
      });
      host.append(row);
    }
    employeeArchiveSelection?.sync();
}
let employeeAjaFilterControl=null;
function closeEmployeeAjaFilter(){employeeAjaFilterControl?.close();}
function placeEmployeeAjaFilterMenu(anchor,menu,{maxHeight=Infinity,preferBelow=false,exactWidth=false,viewport=false}={}){
  const r=anchor.getBoundingClientRect(),margin=8,gap=5;
  const dialog=viewport?{left:0,right:window.innerWidth}:$('profile-dialog').getBoundingClientRect();
  const leftBound=Math.max(margin,dialog.left+margin),rightBound=Math.min(window.innerWidth-margin,dialog.right-margin);
  const availableWidth=Math.max(0,rightBound-leftBound);
  const width=Math.min(exactWidth?r.width:Math.max(r.width,Math.min(245,availableWidth)),availableWidth);
  menu.style.width=width+'px';
  menu.style.left=Math.max(leftBound,Math.min(r.left,rightBound-width))+'px';
  menu.style.maxHeight='none';
  const below=Math.max(0,window.innerHeight-r.bottom-gap-margin),above=Math.max(0,r.top-gap-margin);
  const desired=Math.min(menu.scrollHeight+2,maxHeight);
  const up=desired>below&&above>below&&below<Math.min(68,desired);
  const height=Math.min(desired,Math.max(0,up?above:below));
  menu.dataset.direction=up?'up':'down';
  menu.style.maxHeight=height+'px';
  menu.style.top=Math.max(margin,up?r.top-gap-height:r.bottom+gap)+'px';
}
function initializeEmployeeAjaFilter(prefix="employee-aja",selectId=prefix+"-status-filter"){
  const select=$(selectId);if(!select)return null;const field=select.closest('.profile-select-field');
  const trigger=document.createElement('button'),menu=document.createElement('div');
  if(typeof menu.showPopover!=='function')return;
  trigger.type='button';trigger.id=prefix+'-filter-trigger';trigger.className='profile-select-trigger';
  trigger.setAttribute('aria-haspopup','listbox');trigger.setAttribute('aria-expanded','false');
  trigger.setAttribute('aria-labelledby',prefix+'-filter-label '+prefix+'-filter-value');
  trigger.setAttribute('aria-controls',prefix+'-filter-menu');
  trigger.innerHTML='<span id="'+prefix+'-filter-value"></span><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="m6 9 6 6 6-6"/></svg>';
  menu.id=prefix+'-filter-menu';menu.className='profile-select-menu';menu.setAttribute('popover','manual');
  menu.setAttribute('role','listbox');menu.setAttribute('aria-labelledby',prefix+'-filter-label');
  let options=[],optionSignature='';
  function refreshOptions(){
    const source=[...select.options];
    const signature=JSON.stringify(source.map(o=>[o.value,o.textContent]));
    if(signature===optionSignature)return;
    if(isOpen())close(true);
    optionSignature=signature;
    options=source.map(option=>{
      const button=document.createElement('button');button.type='button';button.tabIndex=-1;button.dataset.value=option.value;
      button.setAttribute('role','option');button.textContent=option.textContent;
      button.addEventListener('click',()=>{
        select.value=option.value;select.dispatchEvent(new Event('change',{bubbles:true}));close(true);
      });
      return button;
    });
    menu.replaceChildren(...options);
  }
  function isOpen(){return menu.matches(':popover-open');}
  function refresh(){
    refreshOptions();
    const value=select.selectedOptions[0]?.textContent||'All filings';
    if(trigger.querySelector('span').textContent!==value)trigger.querySelector('span').textContent=value;
    options.forEach((button,i)=>{if(button.textContent!==select.options[i].textContent)button.textContent=select.options[i].textContent;button.setAttribute('aria-selected',String(button.dataset.value===select.value));});
  }
  function close(restore=false){if(isOpen())menu.hidePopover();trigger.setAttribute('aria-expanded','false');if(restore)trigger.focus({preventScroll:true});}
  function open(){
    if(isOpen())return;closeFilingMenu();refresh();menu.showPopover();placeEmployeeAjaFilterMenu(trigger,menu,{viewport:true,exactWidth:true,maxHeight:300});
    trigger.setAttribute('aria-expanded','true');(options.find(b=>b.dataset.value===select.value)||options[0])?.focus({preventScroll:true});
  }
  trigger.addEventListener('click',()=>isOpen()?close(true):open());
  trigger.addEventListener('keydown',e=>{if(['ArrowDown','ArrowUp'].includes(e.key)){e.preventDefault();open();}else if(e.key==='Escape'&&isOpen()){e.preventDefault();close(true);}});
  menu.addEventListener('keydown',e=>{
    if(['ArrowDown','ArrowUp','Home','End'].includes(e.key)){e.preventDefault();const i=options.indexOf(document.activeElement);const next=e.key==='Home'?0:e.key==='End'?options.length-1:Math.max(0,Math.min(options.length-1,i+(e.key==='ArrowDown'?1:-1)));options[next]?.focus({preventScroll:true});}
    else if(e.key==='Escape'){e.preventDefault();e.stopPropagation();close(true);}
    else if(e.key==='Tab'){close(true);}
  });
  document.addEventListener('pointerdown',e=>{if(isOpen()&&!trigger.contains(e.target)&&!menu.contains(e.target))close();},true);
  menu.addEventListener('toggle',()=>trigger.setAttribute('aria-expanded',String(isOpen())));
  select.addEventListener('change',refresh);
  field.append(trigger,menu);field.classList.add('enhanced');select.tabIndex=-1;
  $(prefix+'-filter-label').htmlFor=trigger.id;
  refresh();return {refresh,close,isOpen};
}
employeeAjaFilterControl=initializeEmployeeAjaFilter();
const employeeWfhFilterControl=initializeEmployeeAjaFilter("employee-wfh","employee-wfh-filter");
$("employee-wfh-toolbar")?.addEventListener("submit",e=>e.preventDefault());
$('employee-aja-toolbar').addEventListener('submit',e=>e.preventDefault());
function applyEmployeeAjaFilters(){closeFilingMenu();if(account&&cachedFilings!==null)renderFilings(cachedFilings,account);}
$('employee-aja-search').addEventListener('input',()=>{closeEmployeeAjaFilter();applyEmployeeAjaFilters();});
$('employee-aja-status-filter').addEventListener('change',applyEmployeeAjaFilters);
window.addEventListener('resize',closeEmployeeAjaFilter);
document.querySelector('#aja-filings-panel .table-wrap').addEventListener('scroll',closeEmployeeAjaFilter,{passive:true});
function refreshEmployeeFilings(){if(account&&!document.hidden&&!document.querySelector('[data-view=filings]').classList.contains('hidden'))void loadFilings(true);}
window.setInterval(refreshEmployeeFilings,5000);
window.addEventListener('focus',refreshEmployeeFilings);
document.addEventListener('visibilitychange',refreshEmployeeFilings);
employeeCompactRail.addEventListener('change',()=>{
  for(const node of document.querySelectorAll('#workspace [data-doc-group].is-open')){
    if(node.querySelector('.employee-doc-submenu').contains(document.activeElement))node.querySelector('[data-doc-toggle]').focus({preventScroll:true});
  }
  employeeOpenFlyout='';
  renderEmployeeDocumentGroups();
});
// Keep pointer dismissal separate from selection. Moving focus between rail
// buttons must not collapse an item's flyout before its click is dispatched.
const employeeNav=document.querySelector('#workspace .sidebar .nav');
document.addEventListener('click',event=>{
  if(employeeCompactRail.matches&&!employeeNav.contains(event.target))setEmployeeDocumentGroup('');
});
document.addEventListener('focusin',event=>{
  if(!employeeCompactRail.matches||employeeNav.contains(event.target))return;
  if(document.querySelector('#workspace [data-doc-group].is-open'))setEmployeeDocumentGroup('');
});
document.addEventListener('keydown',event=>{
  if(event.key!=='Escape'||!employeeCompactRail.matches)return;
  const open=document.querySelector('#workspace [data-doc-group].is-open');
  if(!open)return;
  event.preventDefault();
  setEmployeeDocumentGroup('');
  open.querySelector('[data-doc-toggle]').focus({preventScroll:true});
});
employeeNav.addEventListener('click',event=>{
  const button=event.target.closest('button');
  if(!button||!employeeNav.contains(button)||button.disabled||!account)return;
  if(button.matches('[data-doc-toggle]')){
    setEmployeeDocumentGroup(button.dataset.docToggle,button.getAttribute('aria-expanded')!=='true');
    return;
  }
  if(!button.matches('.nav-item[data-page]'))return;
  if(busyFiling||filingActionBusy||window.NcscLeave?.busy())return;
  const page=button.dataset.page;
  const parent=button.closest('[data-doc-group]')?.querySelector('[data-doc-toggle]');
  // Select first, then restore focus to the visible parent of the closed flyout.
  selectPage(page);
  if(employeeCompactRail.matches)parent?.focus({preventScroll:true});
  if(page==='filings')void loadFilings();
});
$('aja-new-filing').addEventListener('click',()=>{if(!busyFiling&&!filingActionBusy){selectPage('activities');$('aja-date-trigger').focus({preventScroll:true});}});
const completionDialog=$('aja-completion-dialog');
function closeCompletion(){if(!completionBusy&&completionDialog.open){closeTimePicker();completionDialog.close();}}
$('aja-complete-close').addEventListener('click',closeCompletion);
completionDialog.addEventListener('cancel',event=>{if(completionBusy||timePicker.matches(':popover-open')){event.preventDefault();if(!completionBusy)closeTimePicker(true);}});
completionDialog.addEventListener('close',()=>{if(!completionDialog.open){closeTimePicker();timePickerHome.append(timePicker);completionContext=null;$('aja-complete-days').replaceChildren();}});
completionDialog.querySelector('.aja-complete-body').addEventListener('scroll',placeTimePicker,{passive:true});
function completionField(key,events,suggest,date){
  const target='actual-'+key+'-'+date,wrap=document.createElement('div');wrap.className='aja-actual-field';
  const label=document.createElement('label');label.id=target+'-label';label.htmlFor=target+'-display';label.textContent=key==='departure'?'Actual departure':'Actual return';
  const select=document.createElement('select');select.setAttribute('aria-label',label.textContent+' source');select.dataset.source=key;
  const manual=document.createElement('option');manual.value='';manual.textContent='Manual declaration';select.append(manual);
  for(const event of events){const opt=document.createElement('option');opt.value=String(event.id);opt.textContent='Biometric · '+timeDisplay(event.time);select.append(opt);}
  const source=document.createElement('div');source.className='aja-actual-source';
  const sourceText=document.createElement('span');sourceText.className='aja-actual-source-text';sourceText.textContent='Manual declaration';
  select.hidden=true;source.append(select);
  if(events.length){
    const toggle=document.createElement('button');toggle.type='button';toggle.className='aja-actual-select';toggle.setAttribute('aria-label',label.textContent+' source');toggle.setAttribute('aria-haspopup','listbox');toggle.setAttribute('aria-expanded','false');
    const chosen=document.createElement('span');toggle.append(chosen);toggle.insertAdjacentHTML('beforeend','<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="m7 10 5 5 5-5"/></svg>');
    const menu=document.createElement('div');menu.className='aja-actual-menu';menu.popover='auto';menu.id=target+'-sources';menu.setAttribute('role','listbox');menu.setAttribute('aria-label',label.textContent+' source');toggle.setAttribute('aria-controls',menu.id);
    const items=[...select.options].map(option=>{
      const button=document.createElement('button');button.type='button';button.setAttribute('role','option');button.textContent=option.textContent;button.dataset.value=option.value;
      button.addEventListener('click',()=>{select.value=option.value;select.dispatchEvent(new Event('change',{bubbles:true}));menu.hidePopover();toggle.focus({preventScroll:true});});menu.append(button);return button;
    });
    function syncSource(){chosen.textContent=select.selectedOptions[0]?.textContent||'Manual declaration';for(const item of items)item.setAttribute('aria-selected',String(item.dataset.value===select.value));}
    function placeSource(){
      const r=toggle.getBoundingClientRect(),gap=5,below=innerHeight-r.bottom-gap-8,above=r.top-gap-8;
      menu.style.width=r.width+'px';menu.style.left=Math.max(8,Math.min(r.left,innerWidth-r.width-8))+'px';menu.style.maxHeight=Math.max(45,Math.min(230,Math.max(below,above)))+'px';
      const up=menu.offsetHeight>below&&above>below;menu.style.top=(up?Math.max(8,r.top-gap-menu.offsetHeight):r.bottom+gap)+'px';
    }
    toggle.addEventListener('click',()=>{if(menu.matches(':popover-open')){menu.hidePopover();return;}closeTimePicker();menu.showPopover();placeSource();items.find(item=>item.dataset.value===select.value)?.focus({preventScroll:true});});
    menu.addEventListener('toggle',()=>toggle.setAttribute('aria-expanded',String(menu.matches(':popover-open'))));
    menu.addEventListener('keydown',event=>{
      if(event.key==='Escape'){event.preventDefault();event.stopPropagation();menu.hidePopover();toggle.focus({preventScroll:true});return;}
      const i=items.indexOf(document.activeElement);
      if(['ArrowDown','ArrowUp','Home','End'].includes(event.key)){event.preventDefault();const n=event.key==='Home'?0:event.key==='End'?items.length-1:(i+(event.key==='ArrowDown'?1:items.length-1))%items.length;items[n]?.focus();}
    });
    select.addEventListener('change',syncSource);source.append(toggle,menu);
    if(suggest&&events.length===1)select.value=String(events[0].id);syncSource();
  }else source.append(sourceText);
  const control=document.createElement('div');control.className='aja-time-control';
  const time=document.createElement('input');time.type='hidden';time.id=target;time.dataset.actual=key;
  const display=document.createElement('input');display.type='text';display.id=target+'-display';display.className='aja-time-input';display.placeholder='hh:mm AM';display.maxLength=12;display.autocomplete='off';display.spellcheck=false;display.required=true;
  const trigger=document.createElement('button');trigger.type='button';trigger.id=target+'-trigger';trigger.className='aja-time-trigger';trigger.dataset.timeTarget=target;trigger.setAttribute('aria-label','Choose '+label.textContent.toLowerCase());trigger.setAttribute('aria-haspopup','dialog');trigger.setAttribute('aria-controls','aja-time-picker');trigger.setAttribute('aria-expanded','false');trigger.innerHTML='<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle cx="12" cy="12" r="8"/><path d="M12 7v5l3 2"/></svg>';
  control.append(display,time,trigger);
  const note=document.createElement('small');note.className='aja-actual-source-note';
  function update(){
    if(timeTarget===target)closeTimePicker();
    const found=events.find(e=>String(e.id)===select.value);
    display.readOnly=!!found;trigger.disabled=!!found;time.value=found?found.time:'';display.value=timeDisplay(time.value);display.setCustomValidity('');display.removeAttribute('aria-invalid');
    wrap.dataset.evidence=found?'biometric':'manual';note.textContent=found?'Biometric recorded':'HR verification required';
  }
  if(suggest&&events.length===1)select.value=String(events[0].id);
  select.addEventListener('change',update);
  display.addEventListener('input',()=>syncTypedTime(target));
  display.addEventListener('blur',()=>syncTypedTime(target,true));
  display.addEventListener('keydown',event=>{if(event.key==='Enter'){event.preventDefault();syncTypedTime(target,true);display.reportValidity();}});
  trigger.addEventListener('click',()=>{if(!trigger.disabled)openTimePicker(target);});
  update();wrap.append(label,source,control,note);return wrap;
}
async function openPlanCompletion(reference,owner){
  const plan=await call('aja/plans/'+encodeURIComponent(reference));
  if(owner!==account)return;
  completionContext={reference,owner,plan};
  closeTimePicker();completionDialog.append(timePicker);
  $('aja-complete-title').textContent=plan.can_complete?'Complete AJA':'AJA plan details';
  $('aja-complete-context').textContent=plan.reference;
  $('aja-complete-origin').textContent=plan.origin;
  $('aja-complete-destination').textContent=plan.destination;
  $('aja-complete-purpose').textContent=plan.purpose;
  $('aja-complete-description').textContent=plan.can_complete?'Confirm actual times. If a scan is unavailable, enter the time manually.':(plan.cancellation_reason||'Complete actual times on or after the last scheduled date.');
  $('aja-complete-submit').hidden=!plan.can_complete;
  setError('aja-complete-error','');
  const host=$('aja-complete-days');host.replaceChildren();
  for(const day of plan.days){
    const section=document.createElement('section');section.className='aja-actual-day';section.dataset.date=day.date;
    const heading=document.createElement('div');heading.className='aja-actual-heading';const title=document.createElement('strong');title.textContent=dateLabel(day.date,true);heading.append(title);
    if(day.departure||day.return_time){const expected=document.createElement('span');expected.className='aja-actual-expected';expected.textContent='Expected: '+(timeDisplay(day.departure)||'—')+' – '+(timeDisplay(day.return_time)||'—');heading.append(expected);}section.append(heading);
    if(plan.can_complete){
      const events=plan.candidates[day.date]||[];
      const fields=document.createElement('div');fields.className='aja-actual-grid';
      const suggest=(plan.suggestible_dates||[]).includes(day.date)&&events.filter(e=>e.direction==='OUT').length<=1&&events.filter(e=>e.direction==='IN').length<=1&&events.length<=2&&!(events.length===2&&events[0].direction!=='OUT');
      fields.append(completionField('departure',events.filter(e=>e.direction==='OUT'),suggest,day.date),completionField('return_time',events.filter(e=>e.direction==='IN'),suggest,day.date));
      const reason=document.createElement('label');reason.className='aja-actual-reason';reason.textContent='Reason for missing scan';
      const input=document.createElement('textarea');input.rows=2;input.maxLength=600;input.placeholder='Briefly explain why a biometric scan is missing.';input.dataset.reason='';reason.append(input);
      function checkReason(){const missing=[...fields.querySelectorAll('select')].some(s=>!s.value);reason.hidden=!missing;input.required=missing;}
      fields.addEventListener('change',checkReason);checkReason();section.append(fields,reason);
    }
    host.append(section);
  }
  completionDialog.showModal();placeFilingToast();
}
$('aja-completion-form').addEventListener('submit',async event=>{
  event.preventDefault();const context=completionContext;if(!context||context.owner!==account||completionBusy||!context.plan.can_complete)return;
  closeTimePicker();
  for(const field of $('aja-complete-days').querySelectorAll('[data-actual]'))syncTypedTime(field.id,true);
  const days=[...$('aja-complete-days').querySelectorAll('[data-date]')].map(section=>({
    date:section.dataset.date,departure:section.querySelector('[data-actual=departure]').value,
    return_time:section.querySelector('[data-actual=return_time]').value,
    out_scan:Number(section.querySelector('[data-source=departure]').value)||null,
    in_scan:Number(section.querySelector('[data-source=return_time]').value)||null,
    reason:section.querySelector('[data-reason]').value.trim()
  }));
  if(days.some(d=>!d.departure||!d.return_time||d.return_time<=d.departure)){setError('aja-complete-error','Enter actual departure and return in chronological order.');return;}
  completionBusy=true;const button=$('aja-complete-submit');button.disabled=true;setError('aja-complete-error','');
  const feedback=beginActionFeedback(button,'Completing…','Completed',false,true);
  try{
    await call('aja/plans/'+encodeURIComponent(context.reference)+'/complete',{days});
    if(context.owner!==account)return;
    await feedback.success();if(context.owner!==account)return;feedback.reset();
    completionDialog.close();await loadFilings();historyMessage('Actual times saved. Print the completed form for signatures.');
    await openFiledDocument(context.reference,context.owner);
  }catch(err){if(context.owner===account)historyMessage(err.message,true);}
  finally{feedback.reset();completionBusy=false;button.disabled=false;button.textContent='Complete filing';}
});
async function openFiledDocument(reference,owner=account){
  if(!owner||owner!==account)return;
  clearPreview();
  const dialog=$('dtr-preview-dialog'),version=epoch;
  dialog.classList.add('is-loading');dialog.setAttribute('aria-busy','true');
  $('aja-preview-loading').hidden=false;
  $('aja-preview-cancel').hidden=true;
  $('aja-preview-void').hidden=true;
  $('aja-preview-manage-plan').hidden=true;
  for(const id of ['dtr-preview-print','dtr-preview-download'])$(id).disabled=true;
  dialog.showModal();placeFilingToast();
  // Open the shell before requesting the server-rendered document.
  try{
    const data=await call('aja/filings/'+encodeURIComponent(reference)+'/document?preview_only=true');
    if(owner!==account||version!==epoch||!dialog.open)return;
  ajaExportReady=data.can_export===true||!!data.pdf;
  const planned=!!data.filing.is_plan;
  for(const id of ['dtr-preview-print','dtr-preview-download']){
    const button=$(id);button.hidden=['cancelled','voided','void_pending'].includes(data.filing.status);button.disabled=planned||!ajaExportReady||button.hidden;
    button.title=planned?'Available after actual-time completion':(id==='dtr-preview-print'?'Print AJA on Folio paper':'Download PDF');
  }
  $('aja-preview-export-actions').hidden=['cancelled','voided','void_pending'].includes(data.filing.status);
  const manage=$('aja-preview-manage-plan');
  manage.hidden=!planned||!data.filing.can_complete;
  manage.textContent='Complete filing';
  activeReference=data.filing.reference;previewPages=data.previews;
  $('dtr-preview-note').textContent=ajaDocumentNotice(data.filing);
  $('dtr-preview-note').hidden=!$('dtr-preview-note').textContent;
  const filing=data.filing;
  previewFiling=filing;
  const cancel=$('aja-preview-cancel');
  const canDelete=filing.status==='awaiting_signatures'&&!planned&&!filing.can_cancel&&!filing.can_request_cancel;
  const canVoid=!!filing.can_request_void&&!filing.archived&&!cachedFilings?.find(r=>r.reference===filing.reference)?.archived;
  $('aja-preview-void').hidden=!canVoid;
  cancel.hidden=canVoid||(!filing.can_cancel&&!filing.can_request_cancel&&!canDelete);
  cancel.querySelector('span').textContent=filing.can_request_cancel?'Request cancellation':canDelete?'Delete filing':'Cancel filing';
  $('aja-preview-action-stack').hidden=manage.hidden&&$('aja-preview-export-actions').hidden;
  $('dtr-preview-context').textContent=filing.employee_name;
  $('aja-preview-reference').textContent=activeReference;
  $('aja-preview-filed').textContent=filedDate(filing.filed_at);
  const status=$('aja-preview-status');status.dataset.status=filing.status;status.dataset.cancellationKind=ajaCancellationKind(filing);status.textContent=filingStatusLabel(filing.status,filing);
  const schedule=$('aja-preview-schedule');schedule.replaceChildren();
  const caption=document.createElement('span');caption.textContent='Official business date(s)';schedule.append(caption);
  for(const day of filing.days){
    const item=document.createElement('div');item.className='employee-aja-detail-field';
    const date=document.createElement('strong');date.textContent=dateLabel(day.date,true);
    const time=document.createElement('span');time.textContent=(planned?'Expected: ':'')+(timeDisplay(day.departure)||'—')+' – '+(timeDisplay(day.return_time)||'—');
    item.append(date,time);
    const evidence=filing.actual_evidence?.find(e=>e.date===day.date);
    if(evidence){const note=document.createElement('small');note.className='aja-evidence-detail';note.textContent='OUT: '+(evidence.departure.source==='biometric'?'Biometric':'Manual')+' · IN: '+(evidence.return_time.source==='biometric'?'Biometric':'Manual');item.append(note);}
    schedule.append(item);
  }
  const review=$('aja-employee-review');review.replaceChildren();
  const reviewed=filing.status!=='awaiting_signatures';
  review.classList.toggle('hidden',!planned&&!filing.authorization&&(!reviewed||(!filing.reviewed_at&&!filing.review_remarks&&!filing.cancelled_at)));
  const authorizationMessage=ajaAuthorizationMessage(filing),authorizationNote=meaningfulAjaNote(filing.authorization?.remarks);
  if(authorizationMessage){const info=document.createElement('p');info.textContent=authorizationMessage;review.append(info);}
  if(authorizationNote){const note=document.createElement('p');note.textContent=authorizationNote;review.append(note);}
  if(reviewed){
    if(filing.status==='approved'){
      const mark=document.createElement('div');mark.className='admin-aja-verified-result';
      mark.innerHTML='<svg viewBox="0 0 32 32" aria-hidden="true"><circle class="admin-verified-ring" cx="16" cy="16" r="13" pathLength="1"/><path class="admin-verified-check" d="m10 16 4 4 8-9" pathLength="1"/></svg><div class="admin-aja-verified-copy"><strong>Verified</strong><span></span></div>';
      mark.querySelector('span').textContent=filedDate(filing.reviewed_at);review.append(mark);
    }else if(filing.status==='cancelled'){
      review.append(renderAjaCancellation(filing,filedDate));
    }else if(filing.status==='cancellation_pending'){
      const date=document.createElement('p');date.textContent='Requested '+filedDate(filing.cancellation_request.requested_at)+(filing.cancellation_request.deadline?' (seven-day deadline: '+filedDate(filing.cancellation_request.deadline)+')':'');review.append(date);
    }else if(filing.reviewed_at){const date=document.createElement('p');date.textContent='Decision recorded '+filedDate(filing.reviewed_at);review.append(date);}
    if(meaningfulAjaNote(filing.review_remarks)){const note=document.createElement('p');note.textContent=filing.review_remarks;review.append(note);}
    const request=filing.cancellation_request;
    if(request&&filing.status!=='cancelled'){
      if(request.decision==='declined'){const notice=document.createElement('p');notice.textContent='Cancellation request declined '+filedDate(request.decided_at);review.append(notice);}
      if(meaningfulAjaNote(request.reason)){const reason=document.createElement('p');reason.textContent=request.reason;review.append(reason);}
    }
  }
  review.classList.toggle('hidden',!review.childElementCount);
    zoom=.75;fit=false;
    dialog.classList.remove('is-loading');dialog.removeAttribute('aria-busy');$('aja-preview-loading').hidden=true;
    showPreviewPage(0);
  }catch(err){
    if(owner!==account||version!==epoch||!dialog.open)return;
    clearPreview();
    throw err;
  }finally{
    if(version===epoch){dialog.classList.remove('is-loading');dialog.removeAttribute('aria-busy');$('aja-preview-loading').hidden=true;}
  }
}
$('aja-preview-manage-plan').addEventListener('click',async()=>{
  if(!account||!activeReference||filingActionBusy||completionBusy)return;
  const owner=account,reference=activeReference;filingActionBusy=true;
  $('dtr-preview-dialog').close();
  try{await openPlanCompletion(reference,owner);}catch(err){if(owner===account)historyMessage(err.message,true);}finally{filingActionBusy=false;}
});
$('aja-preview-void').addEventListener('click',()=>{
  const filing=previewFiling,owner=account,host=$('dtr-preview-dialog'),button=$('aja-preview-void');
  if(!owner||!filing?.can_request_void||filing.archived||cachedFilings?.find(r=>r.reference===filing.reference)?.archived||!host.open||filing.reference!==activeReference||button.hidden||button.disabled||filingActionBusy||completionBusy||ajaPrintJob||window.NcscLeave?.busy())return;
  FilingVoid.requestDialog('aja',filing,call,()=>{
    if(owner!==account)return;
    if(host.open&&previewFiling?.reference===filing.reference)clearPreview();
    historyMessage('Void requested.');void loadFilings();
  });
});
$('aja-preview-cancel').addEventListener('click',async()=>{
  const filing=previewFiling,host=$('dtr-preview-dialog'),button=$('aja-preview-cancel'),owner=account;
  if(!filing||!owner||!host.open||filing.reference!==activeReference||filingActionBusy||button.hidden||button.disabled||ajaPrintJob)return;
  // Requests for past dates and deletion retain their dedicated dialog.
  if(filing.can_request_cancel||!filing.can_cancel){
    openFilingCancellation({reference:filing.reference,owner,trigger:button,approved:!!filing.can_cancel,late:!!filing.can_request_cancel,planned:!!filing.is_plan,status:filing.status});return;
  }
  if(!armPreviewCancellation(button,filing.reference))return;
  filingActionBusy=true;
  const disabled=[...host.querySelectorAll('button')].map(node=>[node,node.disabled]);
  const feedback=beginActionFeedback(button,'Cancelling…','Cancelled',true,true);
  for(const [node] of disabled)node.disabled=true;
  try{
    await call((filing.is_plan?'aja/plans/':'aja/filings/')+encodeURIComponent(filing.reference)+'/cancel',{});
    if(owner!==account)return;
    await feedback.success();if(owner!==account)return;
    feedback.reset();resetPreviewCancellation(button);clearPreview();
    await loadFilings();historyMessage('AJA filing cancelled.');
  }catch(err){if(owner===account)historyMessage(err.message,true);}
  finally{feedback.reset();resetPreviewCancellation(button);filingActionBusy=false;for(const [node,state] of disabled)node.disabled=state;}
});
function show(user){
  if(ojtEntry&&user&&user.employment_type!=="OJT"){location.replace("/employee");return;}
  window.NcscWfhFilings?.resetEmployee();
  window.NcscLeave?.reset();
  employeeExpandedGroups.clear();employeeExpandedGroups.add(ojtEntry?'wfh':'aja');employeeOpenFlyout='';
  clearPreview();if($('aja-completion-dialog').open)$('aja-completion-dialog').close();completionContext=null;account=user;cachedFilings=null;employeeAjaBulkRestoring=false;$('employee-aja-search').value='';syncAjaStatusFilter($('employee-aja-status-filter'),[],filingStatusLabel);employeeAjaFilterControl?.refresh();showArchivedFilings=false;updateArchiveNavigation();historyVersion++;filingRefreshPending=false;lastFilingRefreshError='';clearFilingToast();historyEmpty('No filings yet.');selectPage(ojtEntry?'wfh-file':'activities');$('login-view').classList.toggle('hidden',!!user);$('workspace').classList.toggle('hidden',!user);
  if($('travel-draft-dialog').open)$('travel-draft-dialog').close();travelForm.reset();$('travel-draft-details').replaceChildren();resetTravelHistory();
  $('aja-form').reset();identity();updateTravelSummary();
  setError('aja-error','');updateFileButton();
}
$('login-form').addEventListener('submit',async e=>{
  e.preventDefault();const b=$('login-submit');if(b.disabled)return;setError('login-error','');b.disabled=true;
  try{const data=await call('login',Object.fromEntries(new FormData(e.target)));show(data);e.target.reset();}
  catch(err){setError('login-error',err.message);}finally{b.disabled=false;}
});
$('logout-sidebar').addEventListener('click',async()=>{if(busyFiling||filingActionBusy)return;try{await call('logout',{});show(null);}catch(err){if(document.querySelector('[data-view=filings]').classList.contains('hidden'))setError('aja-error',err.message);else historyMessage(err.message,true);}});
$('aja-form').addEventListener('reset',()=>{
  closeTimePicker();closeCalendar();clearPreview();$('aja-submit').disabled=true;$('aja-route-connector').classList.remove('is-ready');
  queueMicrotask(()=>{
    dates=[];dailyTimes.clear();scheduleMode='same';
    for(const target of timeNames){$(target).value='';const input=$(target+'-display');input.value='';input.disabled=false;input.setCustomValidity('');input.removeAttribute('aria-invalid');}
    commitDates([]);identity();
  });
});
$('aja-form').addEventListener('input',formChanged);
function showPreviewPage(index){
  if(!previewPages.length)return;
  previewIndex=Math.max(0,Math.min(previewPages.length-1,index));
  $('aja-paper').src='data:image/png;base64,'+previewPages[previewIndex];
  $('aja-page-nav').classList.toggle('hidden',previewPages.length<2);
  $('aja-page-count').textContent=(previewIndex+1)+' / '+previewPages.length;
  $('aja-page-prev').disabled=previewIndex===0;$('aja-page-next').disabled=previewIndex===previewPages.length-1;
  $('aja-stage').scrollTop=0;$('aja-stage').scrollLeft=0;applyZoom();requestAnimationFrame(applyZoom);
}
$('aja-page-prev').addEventListener('click',()=>showPreviewPage(previewIndex-1));
$('aja-page-next').addEventListener('click',()=>showPreviewPage(previewIndex+1));
function applyZoom(){
  const stage=$('aja-stage');
  if(!$('dtr-preview-dialog').open)return;
  const width=816,height=1248;
  if(fit){
    const style=getComputedStyle(stage),px=value=>parseFloat(value)||0;
    const availableWidth=stage.clientWidth-px(style.paddingLeft)-px(style.paddingRight);
    const availableHeight=stage.clientHeight-px(style.paddingTop)-px(style.paddingBottom);
    if(availableWidth>0&&availableHeight>0)zoom=Math.min(availableWidth/width,availableHeight/height,1);
  }
  zoom=Math.max(.12,zoom);
  $('aja-paper').style.width=Math.round(width*zoom)+'px';
  $('aja-paper').style.height=Math.round(height*zoom)+'px';
  $('dtr-zoom-value').textContent=Math.round(zoom*100)+'%';
  $('dtr-zoom-fit').setAttribute('aria-pressed',String(fit));
}
$('aja-form').addEventListener('submit',async e=>{
  e.preventDefault();if(!account||busyFiling)return;
  closeTimePicker();closeCalendar();
  if(!dates.length){setError('aja-error','Select at least one official business date.');$('aja-date-trigger').setAttribute('aria-invalid','true');$('aja-date-trigger').focus();return;}
  for(const target of activeTimeTargets()){
    if($(target+'-display').value.trim()&&!syncTypedTime(target,true)){
      setError('aja-error','Enter valid departure and return times.');$(target+'-display').setAttribute('aria-invalid','true');$(target+'-display').focus();return;
    }
  }
  const days=collectDays(),bad=days.find(day=>day.departure&&day.return_time&&day.return_time<=day.departure);
  if(bad){setError('aja-error','Return must be after departure on '+dateLabel(bad.date,true)+'. Overnight trips require HR review.');return;}
  const values=Object.fromEntries(new FormData(e.target));
  if(!filingReady(values,days,account,busyFiling)){updateFileButton();return;}
  const payload={days,origin:values.origin,destination:values.destination,purpose:values.purpose};
  clearPreview();const owner=account;
  busyFiling=true;ajaForm.inert=true;$('aja-submit').disabled=true;setError('aja-error','');
  const feedback=beginActionFeedback('aja-submit','Submitting…','Submitted');
  let filed=false;
  try{
    const data=await call('aja/plan',payload);
    if(owner!==account)return;
    filed=true;
    await feedback.success(data.already_filed?'Already filed':'Submitted');if(owner!==account)return;feedback.reset();
    ajaForm.reset();
    selectPage('filings');
    historyMessage(data.already_filed?'AJA already filed.':'AJA submitted successfully.');
    await loadFilings();
    if(data.filing.can_complete)await openPlanCompletion(data.filing.reference,owner);
  }catch(err){
    if(owner===account){
      if(filed)historyMessage('AJA saved. Refresh My AJA Filings to see your application. '+err.message,true);
      else historyMessage(err.message,true);
    }
  }finally{
    feedback.reset();busyFiling=false;ajaForm.inert=false;$('aja-submit').textContent='Submit';updateFileButton();
  }
});
$('dtr-preview-back').addEventListener('click',()=>{if(!filingActionBusy)$('dtr-preview-dialog').close();});
$('dtr-preview-dialog').addEventListener('cancel',e=>{if(filingActionBusy)e.preventDefault();});
$('dtr-zoom-out').addEventListener('click',()=>{fit=false;zoom=Math.max(.12,zoom-.15);applyZoom();});
$('dtr-zoom-in').addEventListener('click',()=>{fit=false;zoom=Math.min(2,zoom+.15);applyZoom();});
$('dtr-zoom-fit').addEventListener('click',()=>{fit=true;applyZoom();});
window.addEventListener('resize',()=>{if(fit)applyZoom();});
if(typeof ResizeObserver!=='undefined'){
  const previewSizeObserver=new ResizeObserver(()=>{if(fit&&$('dtr-preview-dialog').open)applyZoom();});
  previewSizeObserver.observe($('aja-stage'));
}
$('dtr-preview-download').addEventListener('click',async()=>{
  const button=$('dtr-preview-download'),owner=account,version=epoch,reference=activeReference;
  if(!ajaExportReady||!owner||!reference||button.disabled)return;
  button.disabled=true;button.setAttribute('aria-busy','true');
  try{await downloadFiledPdf(reference,owner);}
  catch(e){if(owner===account&&version===epoch){const note=$('dtr-preview-note');note.textContent=e.message;note.hidden=false;}}
  finally{if(owner===account&&version===epoch){button.disabled=!ajaExportReady;button.removeAttribute('aria-busy');}}
});
// Print from a same-page HTML frame. Native PDF viewer printing is not
// reliably scriptable across Chrome versions, and a new tab is not wanted.
let ajaPrintJob=null;
function releaseAjaPrint(job){
  if(ajaPrintJob!==job)return;
  ajaPrintJob=null;
  job.controller.abort();
  job.frame?.remove();
  const button=$('dtr-preview-print');button.disabled=false;button.removeAttribute('aria-busy');
}
$('dtr-preview-dialog').addEventListener('close',()=>{
  const dialog=$('dtr-preview-dialog');
  if(dialog.open)return;
  if(dialog.classList.contains('is-loading'))clearPreview();
  if(ajaPrintJob)releaseAjaPrint(ajaPrintJob);
});
$('dtr-preview-print').addEventListener('click',async()=>{
  const button=$('dtr-preview-print'),dialog=$('dtr-preview-dialog');
  if(!account||!ajaExportReady||!activeReference||!previewPages.length||!dialog.open||button.hidden||ajaPrintJob)return;
  const owner=account,reference=activeReference,version=epoch,pages=previewPages.slice();
  const job={controller:new AbortController(),frame:null};ajaPrintJob=job;
  button.disabled=true;button.setAttribute('aria-busy','true');
  const note=$('dtr-preview-note');note.hidden=true;
  const current=()=>ajaPrintJob===job&&owner===account&&version===epoch&&reference===activeReference&&dialog.open;
  try{
    // Recheck the filing's ownership, cancellation status, and actual PDF
    // dimensions using the server's existing validated print endpoint.
    const response=await fetch('/api/employee-portal/aja/filings/'+encodeURIComponent(reference)+'/pdf?print_ready=true',{
      credentials:'same-origin',cache:'no-store',signal:job.controller.signal
    });
    if(!response.ok||!response.headers.get('Content-Type')?.includes('application/pdf')){
      await response.body?.cancel();
      throw new Error('The filing is no longer available or is not a valid Folio PDF.');
    }
    await response.body?.cancel();
    if(!current())return;
    const frame=document.createElement('iframe');job.frame=frame;
    frame.className='aja-print-frame';frame.title='Printable AJA forms';frame.setAttribute('aria-hidden','true');frame.tabIndex=-1;
    document.body.append(frame);
    const doc=frame.contentDocument;
    doc.open();
    doc.write('<!doctype html><html lang="en"><head><meta charset="utf-8"><title>AJA</title><style>@page{size:215.9mm 330.2mm;margin:0}html,body{margin:0;padding:0;background:#fff;width:215.9mm}*{box-sizing:border-box}img{display:block;width:215.9mm;height:330.2mm;object-fit:contain;break-inside:avoid;break-after:page;page-break-after:always}img:last-child{break-after:auto;page-break-after:auto}@media print{html,body{print-color-adjust:exact;-webkit-print-color-adjust:exact}}</style></head><body></body></html>');
    doc.close();
    const images=pages.map(page=>{const image=doc.createElement('img');image.alt='';image.src='data:image/png;base64,'+page;doc.body.append(image);return image;});
    await Promise.all(images.map(image=>image.decode()));
    if(!current())return;
    frame.contentWindow.addEventListener('afterprint',()=>releaseAjaPrint(job),{once:true});
    frame.contentWindow.focus();
    frame.contentWindow.print();
  }catch(err){
    if(current()){note.textContent='Unable to print this filing. '+err.message;note.hidden=false;}
  }finally{
    // Chromium's HTML print dialog blocks until dismissed; afterprint also
    // handles the normal lifecycle. Never navigate the portal to a PDF tab.
    releaseAjaPrint(job);
  }
});
// Travel Order form and persistent HR-verification inbox; no attendance credit yet.
const travelForm=$('travel-form'),travelCalendar=$('travel-date-picker');
let travelStart='',travelEnd='',travelDraftStart='',travelDraftEnd='',travelChoosingEnd=false,travelMonth=null;
function travelToday(){return new Intl.DateTimeFormat('sv-SE',{timeZone:'Asia/Manila',year:'numeric',month:'2-digit',day:'2-digit'}).format(new Date());}
function travelDuration(a,b){return a&&b&&b>=a?Math.round((Date.parse(b)-Date.parse(a))/86400000)+1:0;}
function inspectTravelReferenceParts(year,month,sequence){
 const errors={year:'',month:'',sequence:''};
 if(!/^[0-9]{4}$/.test(year))errors.year=year?'Enter a four-digit year.':'Enter the year.';
 else if(Number(year)<1900||Number(year)>2100)errors.year='Enter a year from 1900 to 2100.';
 if(!/^(0[1-9]|1[0-2])$/.test(month))errors.month=month?'Enter a valid month from 01 to 12.':'Select the month.';
 if(!sequence)errors.sequence='Enter the sequence number.';
 else if(!/^[0-9]+$/.test(sequence))errors.sequence='The sequence number must contain digits only.';
 else if(!/[1-9]/.test(sequence))errors.sequence='The sequence number must be greater than zero.';
 else if(sequence.length>92)errors.sequence='The sequence number is too long.';
 const reference=Object.values(errors).some(Boolean)?'':'RO 1 '+year+'-'+month+'-'+sequence;
 return {reference,errors};
}
const travelReferenceControls={year:$('travel-order-year'),month:$('travel-order-month'),sequence:$('travel-order-sequence')};

/* Reference month shares the compact Reporting month grid and visual rules. */
function initializeTravelReferenceMonth(){
 const select=travelReferenceControls.month,field=select.closest('.travel-reference-month-field');
 const trigger=document.createElement('button'),picker=document.createElement('div');
 if(typeof picker.showPopover!=='function')return {refresh(){},close(){}};
 trigger.type='button';trigger.id='travel-reference-month-trigger';trigger.className='travel-reference-month-trigger';
 trigger.setAttribute('aria-haspopup','dialog');trigger.setAttribute('aria-expanded','false');
 trigger.setAttribute('aria-labelledby','travel-order-month-label travel-reference-month-value');
 trigger.setAttribute('aria-describedby','travel-order-number-hint');
 trigger.setAttribute('aria-controls','travel-reference-month-picker');
 trigger.innerHTML='<span id="travel-reference-month-value">Select</span><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="m6 9 6 6 6-6"/></svg>';
 picker.id='travel-reference-month-picker';picker.className='attendance-month-picker aja-date-picker';picker.setAttribute('popover','manual');picker.setAttribute('role','dialog');picker.setAttribute('aria-labelledby','travel-reference-month-title');
 picker.innerHTML='<div class="month-picker-heading"><span id="travel-reference-month-title">Select month</span></div><div class="month-picker-year travel-reference-picker-year"><strong id="travel-reference-picker-year-value"></strong></div><div class="month-picker-grid" role="group" aria-label="Months"></div>';
 const grid=picker.querySelector('.month-picker-grid');
 const buttons=[...select.options].filter(o=>o.value).map(option=>{
  const button=document.createElement('button');button.type='button';button.dataset.value=option.value;button.textContent=option.textContent.slice(0,3);button.setAttribute('aria-label',option.textContent);button.setAttribute('aria-pressed','false');
  button.addEventListener('click',()=>{select.value=option.value;select.dispatchEvent(new Event('change',{bubbles:true}));close(true);});grid.append(button);return button;
 });
 function isOpen(){return picker.matches(':popover-open');}
 function refresh(){
  const selected=select.value;
  trigger.querySelector('span').textContent=select.selectedOptions[0]?.textContent||'Select';
  trigger.dataset.empty=String(!selected);
  const year=travelReferenceControls.year.value;picker.querySelector('#travel-reference-picker-year-value').textContent=/^[0-9]{4}$/.test(year)?year:'';
  buttons.forEach(b=>b.setAttribute('aria-pressed',String(b.dataset.value===selected)));
  if(select.getAttribute('aria-invalid')==='true')trigger.setAttribute('aria-invalid','true');else trigger.removeAttribute('aria-invalid');
 }
 function close(restore=false){if(isOpen())picker.hidePopover();trigger.setAttribute('aria-expanded','false');if(restore)trigger.focus({preventScroll:true});}
 function open(){
  if(isOpen())return;
  closeTravelCalendar();closeCalendar();closeTimePicker();refresh();picker.showPopover();
  NCSCPickerPosition.place(trigger,picker);
  trigger.setAttribute('aria-expanded','true');
  (buttons.find(b=>b.dataset.value===select.value)||buttons[0]).focus({preventScroll:true});
 }
 trigger.addEventListener('click',()=>isOpen()?close(true):open());
 trigger.addEventListener('keydown',e=>{if(e.key==='ArrowDown'||e.key==='ArrowUp'){e.preventDefault();open();}});
 picker.addEventListener('keydown',e=>{
  const i=buttons.indexOf(document.activeElement);
  const delta={ArrowLeft:-1,ArrowRight:1,ArrowUp:-4,ArrowDown:4}[e.key];
  if(delta!==undefined||e.key==='Home'||e.key==='End'){e.preventDefault();const next=e.key==='Home'?0:e.key==='End'?11:Math.max(0,Math.min(11,i+delta));buttons[next].focus({preventScroll:true});}
  else if(e.key==='Escape'){e.preventDefault();e.stopPropagation();close(true);}
  else if(e.key==='Tab'){close(true);}
 });
 document.addEventListener('pointerdown',e=>{if(isOpen()&&!picker.contains(e.target)&&!trigger.contains(e.target))close();},true);
 window.addEventListener('resize',()=>close());
 travelForm.querySelector('.aja-form-body').addEventListener('scroll',()=>close(),{passive:true});
 select.addEventListener('change',refresh);
 select.addEventListener('invalid',e=>{e.preventDefault();refresh();trigger.focus({preventScroll:true});});
 field.append(trigger,picker);field.classList.add('month-picker-enhanced');select.tabIndex=-1;
 $('travel-order-month-label').htmlFor=trigger.id;
 refresh();return {refresh,close};
}
const travelReferenceMonthPicker=initializeTravelReferenceMonth();

function currentTravelReference(){
 return inspectTravelReferenceParts(travelReferenceControls.year.value,travelReferenceControls.month.value,travelReferenceControls.sequence.value);
}
function resetTravelReferenceDefaults(){
 const year=travelReferenceControls.year;
 year.defaultValue=travelToday().slice(0,4);year.value=year.defaultValue;
 travelReferenceControls.month.value='';travelReferenceControls.sequence.value='';
 for(const control of Object.values(travelReferenceControls)){control.removeAttribute('aria-invalid');control.setCustomValidity('');}
 travelReferenceMonthPicker.close();travelReferenceMonthPicker.refresh();
}
function validateTravelReference(result){
 const hint=$('travel-order-number-hint');let message='';
 for(const [part,control] of Object.entries(travelReferenceControls)){
  const error=result.errors[part];
  control.setCustomValidity(error);
  const showError=!!control.value&&!!error;
  if(showError){control.setAttribute('aria-invalid','true');if(!message)message=error;}
  else control.removeAttribute('aria-invalid');
 }
 if(hint.textContent!==message)hint.textContent=message;
 hint.hidden=!message;hint.classList.toggle('is-invalid',!!message);
 travelReferenceMonthPicker.refresh();
}
function travelValues(){
 const values=Object.fromEntries(new FormData(travelForm));
 values.order_number=currentTravelReference().reference;
 return values;
}
resetTravelReferenceDefaults();
function travelDateText(a,b){return a&&b?(a===b?dateLabel(a,true):rangeLabel(a,b)):'—';}
function updateTravelSummary(){
 const v=travelValues(),duration=travelDuration(travelStart,travelEnd);
 validateTravelReference(currentTravelReference());
 for(const [id,value] of [['travel-name',account?.name],['travel-position',account?.position],['travel-department',account?.department],['travel-avatar',$('aja-avatar').textContent],['travel-summary-number',v.order_number],['travel-summary-destination',v.destination],['travel-summary-purpose',v.purpose],['travel-summary-dates',travelDateText(travelStart,travelEnd)]])$(id).textContent=String(value||'').trim()||'—';
 $('travel-date-display').textContent=duration?travelDateText(travelStart,travelEnd):'Select travel date/s';
 $('travel-date-trigger').dataset.empty=String(!duration);
 $('travel-day-count').hidden=!duration;$('travel-day-count').textContent=duration+' '+(duration===1?'day':'days');
 const count=[duration,String(v.order_number||'').trim(),String(v.destination||'').trim(),String(v.purpose||'').trim()].filter(Boolean).length;
 $('travel-progress').value=count;$('travel-progress-label').textContent=count+' of 4';
 $('travel-submit').disabled=count!==4||!account||!['name','position','department'].every(k=>String(account[k]||'').trim());
}
const travelPeriodNav=calendarPeriodNavigator('travel',()=>travelMonth,d=>{travelMonth=d;},renderTravelCalendar,placeTravelCalendar);
function renderTravelCalendar(){
 const y=travelMonth.getUTCFullYear(),m=travelMonth.getUTCMonth(),grid=$('travel-calendar-days');
 if(travelPeriodNav.render())return;
 grid.replaceChildren();const first=new Date(Date.UTC(y,m,1)).getUTCDay(),last=new Date(Date.UTC(y,m+1,0)).getUTCDate(),today=travelToday();
 for(let i=0;i<first;i++)grid.append(document.createElement('span'));
 for(let n=1;n<=last;n++){
  const date=isoDay(new Date(Date.UTC(y,m,n))),button=document.createElement('button');button.type='button';button.textContent=n;button.setAttribute('aria-label',dateLabel(date,true));
  button.setAttribute('aria-pressed',String(date===travelDraftStart||date===travelDraftEnd));
  if(travelDraftStart&&travelDraftEnd&&travelDraftStart!==travelDraftEnd){
    if(date===travelDraftStart)button.classList.add('is-range-start');
    else if(date===travelDraftEnd)button.classList.add('is-range-end');
    else if(date>travelDraftStart&&date<travelDraftEnd)button.classList.add('is-range-middle');
  }
  if(date===today){button.classList.add('is-current');button.setAttribute('aria-current','date');}
  button.addEventListener('click',()=>{if(!travelChoosingEnd){travelDraftStart=date;travelDraftEnd=date;travelChoosingEnd=true;}else{[travelDraftStart,travelDraftEnd]=[travelDraftStart,date].sort();travelChoosingEnd=false;}renderTravelCalendar();grid.querySelectorAll('button')[n-1]?.focus({preventScroll:true});});grid.append(button);
 }
 const count=travelDuration(travelDraftStart,travelDraftEnd);
 $('travel-calendar-status').textContent=travelChoosingEnd?'Choose end date, or Apply for one day.':count?count+' '+(count===1?'day':'days')+' selected':'Choose start date.';
 $('travel-date-apply').disabled=false;
}
function placeTravelCalendar(){
 if(!travelCalendar.matches(':popover-open'))return;
 NCSCPickerPosition.place($('travel-date-trigger'),travelCalendar);
}
function travelPickerTrigger(){return $('travel-date-trigger');}
function closeTravelCalendar(restore=false){
 if(travelCalendar.matches(':popover-open'))travelCalendar.hidePopover();
 NCSCPickerPosition.release(travelCalendar);
 $('travel-date-trigger').setAttribute('aria-expanded','false');
 if(restore)travelPickerTrigger().focus({preventScroll:true});
}
function openTravelCalendar(){
 if(travelCalendar.matches(':popover-open')){closeTravelCalendar(true);return;}
 closeCalendar();closeTimePicker();travelReferenceMonthPicker.close();travelChoosingEnd=false;
 travelDraftStart=travelStart;travelDraftEnd=travelEnd;
 travelMonth=new Date((travelDraftStart||travelToday()).slice(0,7)+'-01T00:00:00Z');travelPeriodNav.reset();
 renderTravelCalendar();travelCalendar.showPopover();NCSCPickerPosition.place(travelPickerTrigger(),travelCalendar,{reveal:true});travelPickerTrigger().setAttribute('aria-expanded','true');
}
$('travel-date-trigger').addEventListener('click',openTravelCalendar);

function commitTravelDates(){
 travelStart=travelDraftStart;travelEnd=travelDraftEnd;closeTravelCalendar(true);updateTravelSummary();
}
$('travel-date-clear').addEventListener('click',()=>{travelDraftStart=travelDraftEnd='';travelChoosingEnd=false;commitTravelDates();});
$('travel-date-apply').addEventListener('click',commitTravelDates);
document.addEventListener('pointerdown',e=>{if(travelCalendar.matches(':popover-open')&&!travelCalendar.contains(e.target)&&!$('travel-date-trigger').contains(e.target))closeTravelCalendar();});
document.addEventListener('keydown',e=>{if(e.key==='Escape'&&travelCalendar.matches(':popover-open')){e.preventDefault();if(!travelPeriodNav.back())closeTravelCalendar(true);}});
window.addEventListener('resize',()=>closeTravelCalendar());
travelForm.querySelector('.aja-form-body').addEventListener('scroll',placeTravelCalendar,{passive:true});
travelForm.addEventListener('input',updateTravelSummary);
travelForm.addEventListener('change',updateTravelSummary);
travelForm.addEventListener('reset',()=>{travelStart=travelEnd='';closeTravelCalendar();setError('travel-error','');queueMicrotask(()=>{resetTravelReferenceDefaults();updateTravelSummary();});});

let travelHistoryRows=[],travelHistoryVersion=0,travelModalRecord=null,travelSaveBusy=false,travelHistoryReady=false,showArchivedTravel=false,travelArchiveBusy=false;
let travelSelection=null;
function travelArchiveEligible(r){return ['cancelled','disapproved','voided'].includes(r.status);}
const travelStatusLabels={pending:'Pending verification',approved:'Verified',cancellation_pending:'Cancellation pending',disapproved:'Declined',cancelled:'Cancelled',void_pending:'Void requested',voided:'Voided'};
function resetTravelHistory(){
  travelHistoryVersion++;travelHistoryRows=[];travelHistoryReady=false;travelModalRecord=null;showArchivedTravel=false;travelArchiveBusy=false;travelSelection?.reset();employeeArchiveSelection?.reset();
  $('employee-travel-search').value='';$('employee-travel-filter').value='all';renderTravelHistory();
}
function travelDetailFields(record){
  const days=travelDuration(record.start_date,record.end_date);
  return [['Employee',record.employee_name],['Travel Order No.',formatTravelOrderNumber(record.order_number)],['Travel period',travelDateText(record.start_date,record.end_date)],['Duration',days+' '+(days===1?'day':'days')],['Destination',record.destination],['Purpose',record.purpose]];
}
function configureTravelReviewLayout(record){
  const dialog=$('travel-draft-dialog'),panel=dialog.querySelector('.travel-preview-panel');
  const draftFooter=$('travel-submit-review-footer'),notice=$('travel-draft-dialog-notice'),actions=$('employee-travel-footer'),meta=$('travel-draft-dialog-meta');
  const draft=!record;
  dialog.classList.toggle('is-submit-review',draft);
  panel.hidden=draft;draftFooter.hidden=!draft;
  dialog.querySelector('.travel-record-heading').hidden=draft;
  if(draft)draftFooter.append(notice,actions);
  else{panel.insertBefore(notice,meta);panel.append(actions);}
}
function openTravelDetails(record=null){
  travelModalRecord=record;
  configureTravelReviewLayout(record);
  const v=record||{...travelValues(),employee_name:account.name,start_date:travelStart,end_date:travelEnd};
  window.NcscFilingDisplay.renderRecordFields($('travel-draft-details'),travelDetailFields(v));
  $('travel-draft-title').textContent=record?'Travel Order details':'Submit Travel Order';
  $('travel-draft-dialog-notice').hidden=true;
  $('travel-draft-dialog-notice').textContent='';
  $('travel-draft-dialog-meta').hidden=!record;
  $('travel-draft-dialog-filed').textContent=record?filedDate(record.filed_at):'';
  const status=$('travel-draft-dialog-status');status.hidden=!record;status.dataset.status=record?.status||'';status.textContent=record?travelStatusLabels[record.status]:'';
  const canVoid=!!record?.can_request_void&&!record.archived;
  const canRequest=!!record?.can_request_cancel&&!record.archived;
  const cancellation=record?.cancellation_request;
  if(cancellation){
    const notice=$('travel-draft-dialog-notice');notice.hidden=false;
    notice.textContent=(cancellation.decision==='auto_cancelled'?'Automatically cancelled '+filedDate(cancellation.decided_at)+' after seven days':cancellation.decision==='pending'?'Cancellation requested '+filedDate(cancellation.requested_at)+(cancellation.deadline?' (seven-day deadline: '+filedDate(cancellation.deadline)+')':''):cancellation.decision==='confirmed'?'Cancellation confirmed':'Cancellation declined')+'. Reason: '+cancellation.reason;
  }
  $('employee-travel-footer').hidden=!!record&&record.status!=='pending'&&!canVoid&&!canRequest;
  $('travel-preview-void').hidden=!canVoid;
  $('travel-draft-submit').hidden=!!record;$('travel-draft-back').hidden=!!record;$('travel-draft-cancel').hidden=!canRequest&&(canVoid||record?.status!=='pending');$('travel-draft-cancel').textContent=canRequest?'Request cancellation':'Cancel filing';
  $('travel-draft-dialog').showModal();placeFilingToast();
}
function renderTravelHistory(){
  const host=$('employee-travel-rows'),term=$('employee-travel-search').value.trim().toLowerCase(),filter=$('employee-travel-filter').value;
  const scoped=travelHistoryRows.filter(r=>!!r.archived===showArchivedTravel);
  const rows=scoped.filter(r=>(filter==='all'||r.status===filter)&&[r.order_number,formatTravelOrderNumber(r.order_number),r.reference,r.destination,r.purpose,r.start_date,r.end_date].join(' ').toLowerCase().includes(term));
  closeFilingMenu();host.replaceChildren();
  if(!rows.length){const tr=host.insertRow(),td=tr.insertCell();td.colSpan=7;td.className='table-empty';td.textContent=travelHistoryReady?(term||filter!=='all'?'No matching Travel Orders.':showArchivedTravel?'No archived Travel Orders.':'No Travel Orders yet.'):'Loading Travel Orders…';}
  rows.forEach((r,i)=>{
    const tr=host.insertRow();
    [i+1,formatTravelOrderNumber(r.order_number),filedDate(r.filed_at),travelDateText(r.start_date,r.end_date),r.destination].forEach((value,index)=>{const cell=tr.insertCell();cell.className=index===0?'id-cell travel-row-number':index===1?'id-cell travel-reference-cell':'profile-position-cell';cell.textContent=value;});
    const badge=document.createElement('span');badge.className='travel-status';badge.dataset.status=r.status;badge.textContent=travelStatusLabels[r.status]||r.status;tr.insertCell().append(badge);
    tr.dataset.travelReference=r.reference;
    const action=tr.insertCell(),btn=filingMenuButton(r.reference,account,r.status,false,false,r.archived,false,false,false,r);action.className='directory-action-cell';action.append(btn);tr.addEventListener('dblclick',e=>{if(!e.target.closest('button,input')&&!travelSaveBusy&&!travelArchiveBusy&&!$('travel-draft-dialog').open){closeFilingMenu();openTravelDetails(r);}});
  });
  $('employee-travel-count').textContent=rows.length+' of '+scoped.length+' filings';
  $('travel-history-title').textContent=showArchivedTravel?'Archived Travel Orders':'My Travel Orders';$('travel-archive-back').hidden=!showArchivedTravel;$('travel-archive-toggle').hidden=showArchivedTravel;$('employee-travel-new').hidden=showArchivedTravel;
  travelSelection?.sync();
}
let travelHistoryRefreshes=0;
async function loadTravelHistory(quiet=false){
  const owner=account;if(!owner||travelArchiveBusy||(quiet&&(travelHistoryRefreshes||filingMenuContext?.travel||travelSaveBusy||$('travel-draft-dialog').open)))return;
  const version=++travelHistoryVersion;
  if(!quiet||!travelHistoryReady)renderTravelHistory();travelHistoryRefreshes++;
  try{const data=await call('travel/orders');if(owner!==account||version!==travelHistoryVersion||travelArchiveBusy||(quiet&&(filingMenuContext?.travel||travelSaveBusy||$('travel-draft-dialog').open)))return;const changed=!travelHistoryReady||JSON.stringify(travelHistoryRows)!==JSON.stringify(data.orders);travelHistoryRows=data.orders;travelHistoryReady=true;if(changed||!quiet)renderTravelHistory();}
  catch(err){if(owner===account&&version===travelHistoryVersion&&!quiet){travelHistoryReady=true;renderTravelHistory();if(!travelHistoryRows.length)$('employee-travel-rows').querySelector('td').textContent='Could not load Travel Orders.';historyMessage(err.message,true);}}
  finally{travelHistoryRefreshes--;}
}
travelForm.addEventListener('submit',e=>{
  e.preventDefault();updateTravelSummary();
  if($('travel-submit').disabled||travelSaveBusy||$('travel-draft-dialog').open)return;
  closeTravelCalendar();travelReferenceMonthPicker.close();openTravelDetails();
});
$('travel-draft-back').addEventListener('click',()=>{
  if(!travelSaveBusy&&!travelModalRecord)$('travel-draft-dialog').close();
});
$('travel-draft-submit').addEventListener('click',async()=>{
  if(travelSaveBusy||travelModalRecord||!account)return;
  updateTravelSummary();if($('travel-submit').disabled||!travelForm.checkValidity()){$('travel-draft-dialog').close();travelForm.reportValidity();return;}
  const owner=account,btn=$('travel-draft-submit'),back=$('travel-draft-back'),close=$('travel-draft-close');
  travelSaveBusy=true;btn.disabled=back.disabled=close.disabled=true;
  const feedback=beginActionFeedback(btn,'Submitting…','Submitted');
  try{const result=await call('travel/orders',{...travelValues(),start_date:travelStart,end_date:travelEnd});if(owner!==account)return;
    await feedback.success(result.already_filed?'Already filed':'Submitted');if(owner!==account)return;feedback.reset();
    $('travel-draft-dialog').close();showArchivedTravel=false;travelHistoryVersion++;travelHistoryRows=[result.order,...travelHistoryRows.filter(r=>r.reference!==result.order.reference)];travelHistoryReady=true;travelForm.reset();selectPage('travel-history');historyMessage(result.already_filed?'Travel Order already filed.':'Travel Order submitted successfully.');
  }catch(err){if(owner===account)historyMessage(err.message,true);}
  finally{feedback.reset();travelSaveBusy=false;btn.disabled=back.disabled=close.disabled=false;btn.textContent='Submit';}
});
function requestTravelCancellation(record,trigger){
  if(!record||(!record.can_request_cancel&&record.status!=='pending')||record.archived||!account||travelSaveBusy||travelArchiveBusy||window.NcscLeave?.busy())return;
  if(record.can_request_cancel){openFilingCancellation({owner:account,trigger,reference:record.reference,status:record.status,late:true,travel:record});return;}
  const owner=account;
  window.NcscLeave?.cancelTravel(record,trigger,result=>{
    if(owner!==account)return;
    travelHistoryVersion++;
    if(result?.order)travelHistoryRows=travelHistoryRows.map(r=>r.reference===record.reference?result.order:r);
    if($('travel-draft-dialog').open&&travelModalRecord?.reference===record.reference)$('travel-draft-dialog').close();
    renderTravelHistory();void loadTravelHistory(true);
  });
}
$('travel-preview-void').addEventListener('click',()=>{
  const record=travelModalRecord,owner=account,host=$('travel-draft-dialog'),button=$('travel-preview-void');
  if(!owner||!record?.can_request_void||record.archived||!host.open||button.hidden||button.disabled||travelSaveBusy||travelArchiveBusy||window.NcscLeave?.busy())return;
  FilingVoid.requestDialog('travel',record,call,()=>{
    if(owner!==account)return;
    if(host.open&&travelModalRecord?.reference===record.reference)host.close();
    historyMessage('Void requested.');void loadTravelHistory();
  });
});
$('travel-draft-cancel').addEventListener('click',async()=>{
  const record=travelModalRecord,owner=account,button=$('travel-draft-cancel');
  if(record?.can_request_cancel){requestTravelCancellation(record,button);return;}
  if(!record||record.status!=='pending'||record.archived||!owner||travelSaveBusy||travelArchiveBusy||window.NcscLeave?.busy())return;
  if(!armPreviewCancellation(button,record.reference))return;
  travelSaveBusy=true;
  const feedback=beginActionFeedback(button,'Cancelling…','Cancelled',true,true);button.disabled=true;
  try{
    const result=await call('travel/orders/'+encodeURIComponent(record.reference)+'/cancel',{});
    if(owner!==account)return;
    travelHistoryVersion++;travelHistoryRows=travelHistoryRows.map(r=>r.reference===record.reference?result.order:r);
    await feedback.success();if(owner!==account)return;
    feedback.reset();resetPreviewCancellation(button);$('travel-draft-dialog').close();
    renderTravelHistory();historyMessage('Travel Order cancelled.');
  }catch(err){if(owner===account)historyMessage(err.message,true);}
  finally{feedback.reset();resetPreviewCancellation(button);travelSaveBusy=false;button.disabled=false;}
});
$('travel-draft-dialog').addEventListener('cancel',e=>{if(travelSaveBusy)e.preventDefault();});
$('travel-draft-dialog').addEventListener('close',()=>{if(!$('travel-draft-dialog').open)resetPreviewCancellation($('travel-draft-cancel'));});
async function changeSelectedTravel(references,archived){
  if(!account||travelArchiveBusy||travelSaveBusy||showArchivedTravel===archived)return references;
  const owner=account,previous=travelHistoryRows,targets=new Set(references.filter(ref=>previous.some(r=>r.reference===ref&&!!r.archived!==archived&&(!archived||travelArchiveEligible(r)))));
  const failed=references.filter(ref=>!targets.has(ref)),verb=archived?'archived':'restored';
  travelArchiveBusy=true;travelHistoryVersion++;closeFilingMenu();
  travelHistoryRows=previous.map(r=>targets.has(r.reference)?{...r,archived}:r);renderTravelHistory();
  try{
    for(const ref of targets){
      if(owner!==account)return references;
      try{const saved=await call('travel/orders/'+encodeURIComponent(ref)+'/archive',{archived});if(saved.archived!==archived)throw Error('Archive change not confirmed.');}
      catch(error){failed.push(ref);}
    }
    if(owner!==account)return references;
    const failedSet=new Set(failed);
    travelHistoryRows=travelHistoryRows.map(r=>targets.has(r.reference)&&failedSet.has(r.reference)?previous.find(old=>old.reference===r.reference):r);
    const count=references.length-failed.length;
    historyMessage(failed.length?count+' '+verb+'. '+failed.length+' could not be '+verb+'.':count===1?'Travel Order '+verb+'.':count+' Travel Orders '+verb+'.',!!failed.length);
    return failed;
  }finally{if(owner===account){travelArchiveBusy=false;renderTravelHistory();void loadTravelHistory(true);}}
}
function navigateTravelArchive(archived){
  if(travelArchiveBusy||travelSaveBusy||showArchivedTravel===archived)return;
  showArchivedTravel=archived;closeFilingMenu();$('employee-travel-search').value='';$('employee-travel-filter').value='all';renderTravelHistory();void loadTravelHistory(true);
}
$('travel-archive-toggle').addEventListener('click',()=>navigateTravelArchive(true));
$('travel-archive-back').addEventListener('click',()=>navigateTravelArchive(false));
document.querySelector('#employee-travel-panel .table-wrap').addEventListener('scroll',()=>closeFilingMenu(),{passive:true});
travelSelection=createAjaArchiveSelection({host:$('employee-travel-rows'),archived:()=>showArchivedTravel,busy:()=>travelSaveBusy||travelArchiveBusy,reference:row=>row.dataset.travelReference,restore:refs=>changeSelectedTravel(refs,false),archive:refs=>changeSelectedTravel(refs,true),eligible:ref=>travelHistoryRows.some(r=>r.reference===ref&&!r.archived&&travelArchiveEligible(r))});
$('employee-travel-new').addEventListener('click',()=>{if(!travelSaveBusy)selectPage('travel');});
$('employee-travel-toolbar').addEventListener('submit',e=>e.preventDefault());
$('employee-travel-search').addEventListener('input',renderTravelHistory);
$('employee-travel-filter').addEventListener('change',renderTravelHistory);
function refreshEmployeeTravel(){if(account&&!document.hidden&&!travelSaveBusy&&!$('travel-draft-dialog').open&&!document.querySelector('[data-view=travel-history]').classList.contains('hidden'))void loadTravelHistory(true);}
setInterval(refreshEmployeeTravel,5000);document.addEventListener('visibilitychange',refreshEmployeeTravel);window.addEventListener('focus',refreshEmployeeTravel);

$('travel-draft-close').addEventListener('click',()=>{if(!travelSaveBusy)$('travel-draft-dialog').close();});

call('me').then(show).catch(()=>show(null)).finally(()=>{$('login-submit').disabled=false;});
