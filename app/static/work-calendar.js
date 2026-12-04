(() => {
"use strict";
const q=id=>document.getElementById(id), form=q("work-calendar-form"), dialog=q("work-calendar-dialog");
let data=null, busy=false, owner=null, ending=null;
const today=()=>new Intl.DateTimeFormat("sv-SE",{timeZone:"Asia/Manila",year:"numeric",month:"2-digit",day:"2-digit"}).format(new Date());
const labels={suspension:"Work suspension",schedule:"Modified schedule",wfh:"Work from home"};
const fmt=v=>v?new Intl.DateTimeFormat("en-PH",{timeZone:"UTC",month:"short",day:"numeric",year:"numeric",hour:"numeric",minute:"2-digit"}).format(new Date(v.replace(" ","T")+"Z")):"Until further notice";
const timeMinute=v=>{const [h,m]=v.split(":").map(Number);return h*60+m};
const duration=n=>Math.floor(n/60)+"h "+String(n%60).padStart(2,"0")+"m";
const error=m=>{q("work-calendar-error").textContent=m||"";q("work-calendar-error").hidden=!m};
function render(){
  const stamp=data.now, rows=data.arrangements;
  q("wc-active").textContent=rows.filter(r=>r.start_at<=stamp&&(!r.end_at||r.end_at>stamp)).length;
  q("wc-upcoming").textContent=rows.filter(r=>r.start_at>stamp).length;
  q("wc-gaps").textContent=data.anomalies.length;
  q("wc-anomalies").hidden=!data.anomalies.length;
  q("wc-anomaly-list").replaceChildren(...data.anomalies.map(day=>{const b=document.createElement("button");b.type="button";b.className="button outline";b.textContent=day;b.addEventListener("click",()=>open(day));return b;}));
  const body=q("wc-rows");body.replaceChildren();
  for(const r of rows){
    const tr=document.createElement("tr"),state=r.start_at>stamp?"Scheduled":r.end_at&&r.end_at<=stamp?"Ended":"Active";
    for(const val of [labels[r.kind],fmt(r.start_at),fmt(r.end_at),r.employees.length?r.employees.length+" selected":"All employees",r.reference]){
      const td=document.createElement("td");td.textContent=val;tr.append(td);
    }
    const td=document.createElement("td"), pill=document.createElement("span");pill.className="wc-status";pill.dataset.state=state; pill.textContent=state;td.append(pill);tr.append(td);
    const action=document.createElement("td");if(state==="Active"){
      const b=document.createElement("button");b.className="button outline";b.type="button";b.textContent="End";b.addEventListener("click",()=>confirmEnd(r));action.append(b);
    }else action.textContent="—";
    tr.append(action);body.append(tr);
  }
  if(!rows.length){const tr=document.createElement("tr"),td=document.createElement("td");td.colSpan=7;td.className="table-empty";td.textContent="No work arrangements recorded.";tr.append(td);body.append(tr);}
}
async function load(){
  if(session?.role!=="admin")return;
  const account=session;
  try{const next=await api("/api/work-calendar",{cache:"no-store"});if(session!==account||currentPage!=="work-calendar")return;data=next;render();}
  catch(e){if(session===account&&currentPage==="work-calendar")toast(e.message,true);}
}
function sync(){
  const f=form.elements,k=f.kind.value,susp=k==="suspension",schedule=k==="schedule",until=f.open_ended.checked,full=f.full_day.value==="true";
  q("wc-suspension-fields").hidden=!susp;q("wc-clock-fields").hidden=!susp||full;
  q("wc-end-time-field").hidden=until;q("wc-end-date-field").hidden=until;f.end_date.required=!until;f.end_date.min=f.start_date.value;
  q("wc-weekday-fields").hidden=susp;q("wc-schedule-fields").hidden=!schedule;
  q("wc-employee-fields").hidden=f.scope.value!=="selected";
  const selected=form.querySelectorAll("[name=employee]:checked").length;
  q("wc-scope-count").textContent=selected+" selected";
  let msg="";
  if(susp&&!full&&f.start_time.value){
    if(until||f.end_date.value>f.start_date.value){msg="Continuous suspension from the specified start until resumption.";}
    else if(f.end_time.value){
      const a=timeMinute(f.start_time.value),b=timeMinute(f.end_time.value);
      const exc=Math.max(0,Math.min(720,b)-Math.max(480,a))+Math.max(0,Math.min(1020,b)-Math.max(780,a));
      msg=b>a?"Standard 8–5 schedule: "+duration(exc)+" excused; "+duration(480-exc)+" required.":"End time must be later than start time.";
    }
  }else if(susp)msg="Full-day coverage. Actual recorded punches are retained.";
  else if(schedule){const [a,b,c,d]=["work_start","break_start","break_end","work_end"].map(n=>timeMinute(f[n].value));if(a<b&&b<=c&&c<d)msg=duration((b-a)+(d-c))+" scheduled per selected working day.";}
  else msg="Alternative attendance evidence requires HR verification.";
  q("wc-preview").textContent=msg;
}
function open(day=today()){
  if(!data||busy||session?.role!=="admin")return;owner=session;ending=null;form.reset();form.elements.start_date.value=day;form.elements.end_date.value=day;
  const people=q("wc-employees");people.replaceChildren(...data.employees.map(e=>{const l=document.createElement("label"),c=document.createElement("input");c.type="checkbox";c.name="employee";c.value=e.employee_code;l.append(c,document.createTextNode((e.display_name||e.employee_code)+(e.department?" · "+e.department:"")));l.dataset.department=e.department||"";return l;}));
  const departments=[...new Set(data.employees.map(e=>e.department).filter(Boolean))].sort();q("wc-department").replaceChildren(new Option("Select department",""),...departments.map(d=>new Option(d,d)));
  q("wc-end-fields").hidden=true;q("wc-create-fields").hidden=false;q("wc-dialog-title").textContent="New work arrangement";q("wc-save").textContent="Save arrangement";error("");sync();dialog.showModal();
}
function confirmEnd(r){if(busy||session?.role!=="admin")return;owner=session;ending=r;q("wc-create-fields").hidden=true;q("wc-end-fields").hidden=false;q("wc-end-confirm").textContent=r.kind==="suspension"?"Record the actual date and time work resumed. Earlier suspension coverage is retained.":"Choose the first day the regular arrangement resumes. Earlier effective dates are retained.";form.elements.resume_date.value=today();form.elements.resume_time.value=data.now.slice(11,16);form.elements.resume_reference.value="";q("wc-resume-time-field").hidden=r.kind!=="suspension";q("wc-dialog-title").textContent="End arrangement";q("wc-save").textContent="Confirm end";error("");dialog.showModal();}
form.addEventListener("input",sync);form.addEventListener("change",sync);
q("wc-department").addEventListener("change",()=>{const d=q("wc-department").value;if(d)for(const l of q("wc-employees").children){if(l.dataset.department===d)l.querySelector("input").checked=true;}sync();});
q("wc-new").addEventListener("click",()=>open());q("wc-refresh").addEventListener("click",load);
q("wc-close").addEventListener("click",()=>{if(!busy)dialog.close()});q("wc-cancel").addEventListener("click",()=>{if(!busy)dialog.close()});dialog.addEventListener("cancel",e=>{if(busy)e.preventDefault()});
form.addEventListener("submit",async e=>{
  e.preventDefault();if(busy||owner!==session||session?.role!=="admin")return;
  const f=form.elements;let payload;
  if(!ending){
    if(!form.reportValidity())return;
    const employees=f.scope.value==="all"?[]:[...form.querySelectorAll("[name=employee]:checked")].map(x=>x.value);
    if(f.scope.value==="selected"&&!employees.length){error("Select at least one covered employee.");return;}
    const weekdays=f.kind.value==="suspension"?[0,1,2,3,4]:[...form.querySelectorAll("[name=weekday]:checked")].map(x=>Number(x.value));
    if(!weekdays.length){error("Select at least one working day.");return;}
    payload={kind:f.kind.value,start_date:f.start_date.value,end_date:f.open_ended.checked?null:f.end_date.value,start_time:f.start_time.value,end_time:f.end_time.value,full_day:f.full_day.value==="true",employees,weekdays,work_start:f.work_start.value,break_start:f.break_start.value,break_end:f.break_end.value,work_end:f.work_end.value,reference:f.reference.value.trim(),remarks:f.remarks.value.trim()};
    if(!payload.reference){error("Enter the official order or announcement reference.");return;}
  }
  else{payload={effective_date:f.resume_date.value,effective_time:ending.kind==="suspension"?f.resume_time.value:"00:00",reference:f.resume_reference.value.trim()};if(!payload.effective_date||!payload.effective_time||!payload.reference){error("Enter the effective resumption date, time and official reference.");return;}}
  busy=true;q("wc-save").disabled=true;q("wc-cancel").disabled=true;q("wc-close").disabled=true;error("");
  try{await api(ending?"/api/work-calendar/"+ending.id+"/end":"/api/work-calendar",{method:"POST",body:JSON.stringify(payload)});if(owner===session){dialog.close();toast(ending?"Work arrangement ended.":"Work arrangement saved.");registerReady=false;await load();}}
  catch(e){if(owner===session)error(e.message)}
  finally{busy=false;q("wc-save").disabled=false;q("wc-cancel").disabled=false;q("wc-close").disabled=false;}
});
window.NcscWorkCalendar={load};
})();