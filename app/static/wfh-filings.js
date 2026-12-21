(() => {
  "use strict";
  const $=id=>document.getElementById(id);
  const labels={pending:"Pending approval",approved:"Approved",declined:"Declined",cancelled:"Cancelled",cancellation_pending:"Cancellation pending"};
  const slotNames={am_in:"AM IN",am_out:"AM OUT",pm_in:"PM IN",pm_out:"PM OUT"};
  const dayLabel=value=>value?new Intl.DateTimeFormat("en-US",{month:"short",day:"numeric",year:"numeric",timeZone:"UTC"}).format(new Date(value.slice(0,10)+"T00:00:00Z")):"—";
  const filedLabel=value=>value?new Intl.DateTimeFormat("en-US",{month:"short",day:"numeric",year:"numeric",timeZone:"Asia/Manila"}).format(new Date(/(?:Z|[+-]\d{2}:\d{2})$/.test(value)?value:value.replace(" ","T")+"Z")):"—";
  const contiguous=days=>days.length<2||(Date.parse(days.at(-1))-Date.parse(days[0]))/86400000+1===days.length;
  const period=r=>r.dates?.length?window.NcscFilingDisplay.selectedDatesLabel(r.dates):dayLabel(r.start_date)+(r.start_date===r.end_date?"":" – "+dayLabel(r.end_date));
  const reference=r=>r.reference||"WFH-"+r.id;
  function dateCell(r){const full=period(r),n=el("td",full,"department-name");n.title=full;return n;}
  function detailFields(r,employee){
    const count=r.dates?.length||Math.round((Date.parse(r.end_date)-Date.parse(r.start_date))/86400000)+1;
    const duration=count+" "+(r.dates?.length||count===1?"":"calendar ")+(count===1?"day":"days");
    return [["Employee",employee],["Reference No.",reference(r)],["WFH date/s",period(r)],["Duration",duration],["Purpose",r.reason,true]];
  }
  function statusValue(status){return status==="declined"?"disapproved":status;}
  function renderReview(prefix,r,fields,employee){
    window.NcscFilingDisplay.renderRecordFields($(fields),detailFields(r,employee));
    const status=$(prefix+"-status");status.textContent=labels[r.status]||r.status;status.dataset.status=statusValue(r.status);
    $(prefix+"-filed").textContent=filedLabel(r.created_at);
    $(prefix+"-review-note-row").hidden=!r.review_note;$(prefix+"-review-note").textContent=r.review_note||"";
    const cancellation=r.cancellation_request,notice=$(prefix+"-cancellation");
    notice.hidden=!cancellation;
    if(cancellation){
      const decision=cancellation.decision;
      notice.textContent=(decision==="pending"?"Cancellation requested "+filedLabel(cancellation.requested_at)+(cancellation.deadline?" (seven-day deadline: "+filedLabel(cancellation.deadline)+")":""):decision==="auto_cancelled"?"Automatically cancelled "+filedLabel(cancellation.decided_at)+" after seven days":decision==="confirmed"?"Cancelled "+filedLabel(cancellation.decided_at):"Cancellation declined "+filedLabel(cancellation.decided_at))+". "+cancellation.reason+(cancellation.decision_note?" "+cancellation.decision_note:"");
    }else notice.textContent="";

  }
  function rowAction(label,cb,primary=false,admin=false){const n=button(label,cb,primary);n.className+=" row-action"+(admin?" admin-aja-review-action":"");n.dataset.actionKind=label.toLowerCase();n.setAttribute("aria-haspopup","dialog");return n;}
  const today=()=>new Intl.DateTimeFormat("en-CA",{timeZone:"Asia/Manila",year:"numeric",month:"2-digit",day:"2-digit"}).format(new Date());
  function el(tag,text,cls){const n=document.createElement(tag);if(text!=null)n.textContent=text;if(cls)n.className=cls;return n;}
  function button(label,cb,primary=false){const n=el("button",label,"button "+(primary?"primary":"outline"));n.type="button";n.onclick=cb;return n;}
  function statusNode(status){const n=el("span",labels[status]||status,"travel-status");n.dataset.status=statusValue(status);return n;}
  function tableEmpty(body,count,txt){const tr=el("tr"),td=el("td",txt,"table-empty");td.colSpan=count;tr.append(td);body.replaceChildren(tr);}
  function error(id,message=""){const n=$(id);if(!n)return;n.textContent=message;n.classList.toggle("hidden",!message);}
  function filtered(rows,prefix){const query=$(prefix+"-wfh-search").value.trim().toLowerCase(),status=$(prefix+"-wfh-filter").value;return rows.filter(r=>(status==="all"||r.status===status)&&[r.display_name,r.reason,reference(r),r.start_date,r.end_date,period(r)].some(x=>String(x||"").toLowerCase().includes(query)));}
  let employeeGeneration=0,employeePage="",employeeAccount=null,employeeCall=null,employeeNavigate=null,employeeToast=null,employeeRows=[],employeeData=null,employeeBusy=false,employeeLoadVersion=0,employeeLoading=false;
  const activeEmployee=token=>token===employeeGeneration&&!!employeeAccount&&employeePage.startsWith("wfh");
  const form=$("wfh-form");
  let selectedDates=[],selectedMode="single",monthCache=new Map();
  function calendarState(){
    // A newly opened picker must use fresh availability, including after HR changes.
    monthCache=new Map();
    return {dates:[...selectedDates],mode:selectedMode};
  }
  function monthReady(month){return monthCache.has(month)&&!monthCache.get(month).pending;}
  function monthFailed(month){return !!monthCache.get(month)?.failed;}
  function dateAvailability(day){return monthCache.get(day.slice(0,7))?.days?.[day]||{allowed:false,reason:monthFailed(day.slice(0,7))?"Calendar unavailable":"Checking work calendar"};}
  function ensureMonth(month){
    const cached=monthCache.get(month);if(cached)return cached.promise;
    const entry={pending:true};monthCache.set(month,entry);
    entry.promise=Promise.resolve().then(()=>employeeCall("wfh/calendar?month="+encodeURIComponent(month))).then(data=>{entry.days=data.days;}).catch(()=>{entry.failed=true;}).finally(()=>{entry.pending=false;});
    return entry.promise;
  }
  function commitDates(days,mode){
    selectedDates=[...new Set(days)].sort();selectedMode=selectedDates.length>1?mode:"single";
    error("wfh-form-error");
    if(form){window.renderFilingDateSelection?.("wfh",selectedDates,contiguous(selectedDates)?selectedMode:"multiple",commitDates);refreshForm();}
  }
  function refreshForm(){
    if(!form)return;
    const reason=form.elements.reason.value.trim(),days=selectedDates.length;
    const count=Number(days>0)+Number(!!reason);
    $("wfh-completion").textContent=count+" of 2";$("wfh-progress").value=count;
    const labels=selectedMode==="range"&&days>1&&contiguous(selectedDates)?[dayLabel(selectedDates[0])+" – "+dayLabel(selectedDates.at(-1))]:selectedDates.map(dayLabel);
    window.renderFilingSummaryDates?.($("wfh-summary-period"),labels);
    $("wfh-summary-reason").textContent=reason||"—";
    const chip=$("wfh-day-count");chip.textContent=days+" "+(days===1?"day":"days");chip.hidden=!days;
    $("wfh-submit").disabled=employeeBusy||!employeeAccount||count!==2||days>31||reason.length>500;
    $("wfh-clear").disabled=employeeBusy||count===0;
  }
  if(form){
    form.addEventListener("input",()=>{error("wfh-form-error");refreshForm();});
    form.addEventListener("reset",()=>queueMicrotask(()=>commitDates([],"single")));
    $("employee-wfh-toolbar").addEventListener("submit",e=>e.preventDefault());
    form.addEventListener("submit",async e=>{
      e.preventDefault();if(employeeBusy||$("wfh-submit").disabled)return;
      const token=employeeGeneration;employeeBusy=true;refreshForm();error("wfh-form-error");
      const feedback=window.beginActionFeedback?.("wfh-submit","Submitting…","Submitted");
      try{await employeeCall("wfh/requests",{dates:[...selectedDates],reason:form.elements.reason.value.trim()});if(!activeEmployee(token))return;await feedback?.success();if(!activeEmployee(token))return;feedback?.reset();employeeBusy=false;form.reset();employeeToast("Work-from-home filing submitted.");employeeNavigate("wfh-history");}
      catch(err){if(activeEmployee(token))error("wfh-form-error",err.message);}
      finally{feedback?.reset();if(activeEmployee(token)){employeeBusy=false;refreshForm();}}
    });
  }
  function employeeIdentity(){
    const acc=employeeAccount;for(const [id,value] of [["wfh-profile-name",acc?.name],["wfh-profile-position",acc?.position],["wfh-profile-department",acc?.department]])$(id).textContent=value||"—";
    $("wfh-profile-avatar").textContent=acc?.name?.split(",").map(p=>p.trim()[0]||"").join("").toUpperCase()||"—";
  }
  function renderAttendance(){
    const d=employeeData;if(!d||!$("wfh-clock-grid"))return;
    $("wfh-attendance-date").textContent=dayLabel(d.date);
    const pill=$("wfh-attendance-status");pill.textContent=d.authorized?"Authorized work from home":"No WFH authorization";pill.dataset.status=d.authorized?"approved":"cancelled";
    $("wfh-attendance-notice").textContent=d.reason||"Record the available time entry. The system records the actual time.";
    $("wfh-go-file").hidden=d.authorized;
    const grid=$("wfh-clock-grid");grid.replaceChildren();
    for(const [key,name] of Object.entries(slotNames)){
      const stamp=d.entries[key],cell=el("article",null,"wfh-clock-card");
      cell.append(el("span",name,"wfh-muted"),el("strong",stamp?stamp.slice(11,19):"—","wfh-clock-value"));
      const b=button(stamp?"Recorded":"Record",()=>employeeAction("wfh/punch",{slot:key},name+" recorded."),true);
      b.disabled=employeeBusy||!d.allowed_slots.includes(key);cell.append(b);grid.append(cell);
    }
    $("wfh-attendance-refresh").disabled=employeeBusy;
  }
  function renderEmployeeHistory(){
    const body=$("employee-wfh-rows");if(!body)return;
    const rows=filtered(employeeRows,"employee");window.closeFilingMenu?.();body.replaceChildren();$("employee-wfh-count").textContent=rows.length+" of "+employeeRows.length+" filings";
    if(!rows.length){tableEmpty(body,7,employeeRows.length?"No matching filings.":"No WFH filings yet.");return;}
    rows.forEach((r,i)=>{
      const tr=el("tr");tr.append(el("td",i+1,"id-cell travel-row-number"),el("td",reference(r),"id-cell travel-reference-cell"),el("td",filedLabel(r.created_at),"department-name"),dateCell(r),el("td",r.reason,"department-name"));
      const state=el("td");state.append(statusNode(r.status));tr.append(state);
      const action=el("td",null,"directory-action-cell");action.append(window.filingMenuButton(reference(r),employeeAccount,r.status,r.can_cancel,r.can_request_cancel,false,false,false,false,null,r));
      tr.append(action);tr.addEventListener("dblclick",e=>{if(!e.target.closest("button")&&!employeeDetail?.open)openEmployeeDetails(r);});body.append(tr);
    });
  }
  async function loadEmployee(quiet=false){
    if(!employeeAccount||!employeePage.startsWith("wfh")||(quiet&&(employeeLoading||employeeBusy||employeeDetail?.open||window.isWfhFilingActionOpen?.())))return;
    const token=employeeGeneration,version=++employeeLoadVersion;employeeLoading=true;
    try{
      const data=await employeeCall("wfh");
      if(!activeEmployee(token)||version!==employeeLoadVersion||(quiet&&(employeeBusy||employeeDetail?.open||window.isWfhFilingActionOpen?.())))return;
      const rows=data.requests||[],changed=JSON.stringify(employeeRows)!==JSON.stringify(rows);
      employeeData=data;employeeRows=rows;
      if(employeePage==="wfh")renderAttendance();
      if(employeePage==="wfh-history"&&(!quiet||changed))renderEmployeeHistory();
      if(employeePage==="wfh-file")refreshForm();
    }catch(err){
      if(!activeEmployee(token)||version!==employeeLoadVersion||quiet)return;
      if(employeePage==="wfh"){$("wfh-attendance-notice").textContent=err.message;$("wfh-clock-grid").replaceChildren();}
      else if(employeePage==="wfh-history")tableEmpty($("employee-wfh-rows"),7,err.message);
      else error("wfh-form-error",err.message);
    }finally{if(version===employeeLoadVersion)employeeLoading=false;}
  }
  async function employeeAction(path,payload,message){
    if(employeeBusy||!employeeAccount)return;const token=employeeGeneration;employeeBusy=true;
    if(employeePage==="wfh")renderAttendance();else renderEmployeeHistory();
    try{await employeeCall(path,payload);if(activeEmployee(token))employeeToast(message);}
    catch(err){if(activeEmployee(token))employeeToast(err.message,true);}
    finally{if(activeEmployee(token)){employeeBusy=false;await loadEmployee();}}
  }
  const employeeDetail=$("wfh-employee-dialog");
  let detailRecord=null;
  function openEmployeeDetails(r){
    if(employeeBusy)return;
    detailRecord=r;renderReview("wfh-detail",r,"wfh-employee-details",r.display_name||employeeAccount?.name);
    const b=$("wfh-detail-cancel");
    window.resetPreviewCancellation?.(b);b.textContent=r.can_request_cancel?"Request cancellation":"Cancel filing";b.disabled=false;
    b.hidden=!(r.can_cancel||r.can_request_cancel);$("wfh-detail-actions").hidden=b.hidden;employeeDetail.showModal();window.placeFilingToast?.();
  }
  async function cancelDetail(){
    const r=detailRecord,b=$("wfh-detail-cancel");
    if(employeeBusy||!r)return;
    if(r.can_request_cancel){window.requestWfhCancellation?.(r,b);return;}
    if(!r.can_cancel||!window.armPreviewCancellation?.(b,reference(r)))return;
    const token=employeeGeneration;employeeBusy=true;b.disabled=$("wfh-detail-close").disabled=true;
    const feedback=window.beginActionFeedback?.(b,"Cancelling…","Cancelled",true,true);
    try{
      await employeeCall("wfh/requests/"+r.id+"/cancel",{});
      if(!activeEmployee(token))return;
      await feedback?.success();if(!activeEmployee(token))return;
      feedback?.reset();employeeDetail.close();employeeToast("WFH filing cancelled.");await loadEmployee();
    }catch(err){if(activeEmployee(token))employeeToast(err.message,true);}
    finally{feedback?.reset();if(activeEmployee(token)){employeeBusy=false;b.disabled=$("wfh-detail-close").disabled=false;window.resetPreviewCancellation?.(b);}}
  }
  if(employeeDetail){
    $("wfh-detail-close").onclick=()=>{if(!employeeBusy)employeeDetail.close();};
    employeeDetail.addEventListener("cancel",e=>{if(employeeBusy)e.preventDefault();});
    $("wfh-detail-cancel").onclick=cancelDetail;
  }
  function cancellationFinished(){if(employeeDetail?.open)employeeDetail.close();detailRecord=null;return loadEmployee();}
  function resetEmployee(){
    employeeGeneration++;employeeLoadVersion++;employeeLoading=false;monthCache=new Map();selectedDates=[];selectedMode="single";employeePage="";employeeAccount=null;employeeData=null;employeeRows=[];employeeBusy=false;detailRecord=null;if(employeeDetail?.open)employeeDetail.close();
    if(form){form.reset();error("wfh-form-error");$("employee-wfh-search").value="";$("employee-wfh-filter").value="all";$("wfh-clock-grid").replaceChildren();$("employee-wfh-rows").replaceChildren();$("wfh-attendance-date").textContent="—";$("wfh-attendance-notice").textContent="";employeeIdentity();refreshForm();}
  }
  function enterEmployee(page,call,account,navigate,toast){
    if(!form)return;
    employeeGeneration++;employeeLoadVersion++;employeeLoading=false;employeePage=page;employeeCall=call;employeeAccount=account;employeeNavigate=navigate;employeeToast=toast;employeeBusy=false;detailRecord=null;if(employeeDetail?.open)employeeDetail.close();
    if(!account||!page.startsWith("wfh"))return;
    if(page==="wfh-file"){monthCache=new Map();employeeIdentity();window.renderFilingDateSelection?.("wfh",selectedDates,contiguous(selectedDates)?selectedMode:"multiple",commitDates);refreshForm();}
    if(page==="wfh-history"){$("employee-wfh-count").textContent="";tableEmpty($("employee-wfh-rows"),7,"Loading filings…");}
    if(page==="wfh"){$("wfh-clock-grid").replaceChildren();$("wfh-attendance-notice").textContent="Loading attendance…";$("wfh-attendance-date").textContent="—";$("wfh-attendance-status").textContent="Loading";}
    void loadEmployee();
  }
  if(form){
    $("wfh-attendance-refresh").onclick=()=>loadEmployee();
    
    $("wfh-go-file").onclick=()=>employeeNavigate("wfh-file");
    $("wfh-file-new").onclick=()=>employeeNavigate("wfh-file");
    $("employee-wfh-search").oninput=renderEmployeeHistory;
    $("employee-wfh-filter").onchange=renderEmployeeHistory;
  }
  let adminGeneration=0,adminApi=null,adminToast=null,adminActive=()=>false,adminRows=[],selected=null,adminBusy=false,adminLoadVersion=0,adminLoading=false;
  const dlg=$("hr-wfh-review");
  function renderAdmin(){
    const body=$("hr-wfh-rows");if(!body)return;
    const rows=filtered(adminRows,"hr");body.replaceChildren();$("hr-wfh-count").textContent=rows.length+" of "+adminRows.length+" filings";
    if(!rows.length){tableEmpty(body,8,adminRows.length?"No matching filings.":"No WFH filings yet.");return;}
    rows.forEach((r,i)=>{
      const tr=el("tr"),employee=el("td",null,"admin-aja-employee-cell");employee.append(el("strong",r.display_name),el("small",r.department||"—"));tr.append(el("td",i+1,"id-cell admin-aja-number-cell"),employee,el("td",reference(r),"id-cell admin-aja-reference-cell"),el("td",filedLabel(r.created_at),"department-name"),dateCell(r),el("td",r.reason,"department-name"));
      const status=el("td");status.append(statusNode(r.status));tr.append(status);
      const action=el("td",null,"directory-action-cell");action.append(rowAction(["pending","cancellation_pending"].includes(r.status)?"Review":"View",()=>openAdmin(r),["pending","cancellation_pending"].includes(r.status),true));tr.append(action);tr.addEventListener("dblclick",e=>{if(!e.target.closest("button")&&!dlg?.open)openAdmin(r);});body.append(tr);
    });
  }
  function openAdmin(r){
    if(!adminActive()||adminBusy)return;
    window.resetInlineDeclines?.(dlg);selected=r;for(const name of ["hr-wfh-close","hr-wfh-note","hr-wfh-decline","hr-wfh-approve"])$(name).disabled=false;
    renderReview("hr-wfh",r,"hr-wfh-details",r.display_name);
    const cancelling=r.status==="cancellation_pending",pending=r.status==="pending"||cancelling;
    $("hr-wfh-note").value="";$("hr-wfh-note-label").hidden=!pending;$("hr-wfh-actions").hidden=!pending;
    $("hr-wfh-confirm-wrap").hidden=!cancelling;$("hr-wfh-confirm").checked=false;$("hr-wfh-confirm").disabled=false;$("hr-wfh-approve").disabled=cancelling;
    error("hr-wfh-error");dlg.showModal();
  }
  function leaveAdmin(){adminGeneration++;adminLoadVersion++;adminLoading=false;adminRows=[];selected=null;adminBusy=false;if(dlg?.open)dlg.close();$("hr-wfh-rows")?.replaceChildren();}
  async function loadAdmin(quiet=false){
    if(!adminActive()||(quiet&&(adminLoading||adminBusy||dlg?.open)))return;
    const token=adminGeneration,version=++adminLoadVersion;adminLoading=true;
    try{
      const data=await adminApi("/api/wfh/requests",{cache:"no-store"});
      if(token!==adminGeneration||version!==adminLoadVersion||!adminActive()||(quiet&&(adminBusy||dlg?.open)))return;
      const rows=data.requests||[],changed=JSON.stringify(adminRows)!==JSON.stringify(rows);
      adminRows=rows;if(changed||!quiet)renderAdmin();
    }catch(err){if(token===adminGeneration&&version===adminLoadVersion&&adminActive()&&!quiet)tableEmpty($("hr-wfh-rows"),8,err.message);}
    finally{if(version===adminLoadVersion)adminLoading=false;}
  }
  function enterAdmin(api,toast,active){
    if(!dlg)return;leaveAdmin();adminApi=api;adminToast=toast;adminActive=active;$("hr-wfh-count").textContent="";tableEmpty($("hr-wfh-rows"),8,"Loading filings…");return loadAdmin();
  }
  async function reviewAdmin(action){
    if(adminBusy||!selected||!["pending","cancellation_pending"].includes(selected.status)||!adminActive())return;
    const cancelling=selected.status==="cancellation_pending",verified=$("hr-wfh-confirm").checked;
    if(cancelling&&action==="approved"&&!verified)return;
    const token=adminGeneration,id=selected.id,requestId=selected.cancellation_request?.id;adminBusy=true;$("hr-wfh-confirm").disabled=true;
    for(const name of ["hr-wfh-close","hr-wfh-note","hr-wfh-decline","hr-wfh-approve"])$(name).disabled=true;
    error("hr-wfh-error");dlg.setAttribute("aria-busy","true");
    const approved=action==="approved",feedback=window.beginActionFeedback?.(approved?"hr-wfh-approve":"hr-wfh-decline","Recording…",approved?(cancelling?"Cancelled":"Approved"):"Declined",!approved);
    try{
      const note=$("hr-wfh-note").value.trim();
      await adminApi("/api/wfh/requests/"+id+(cancelling?"/cancellation-review":"/review"),{method:"POST",body:JSON.stringify(cancelling?{request_id:requestId,decision:approved?"confirmed":"declined",verified_no_activity:!!verified,note}:{action,note})});
      if(token!==adminGeneration||!adminActive())return;
      await feedback?.success();if(token!==adminGeneration||!adminActive())return;
      feedback?.reset();dlg.close();selected=null;adminToast(cancelling?(approved?"WFH filing cancelled.":"Cancellation declined."):"Request "+action+".");await loadAdmin();
    }catch(err){if(token===adminGeneration&&adminActive())error("hr-wfh-error",err.message);}
    finally{feedback?.reset();if(token===adminGeneration){adminBusy=false;dlg.removeAttribute("aria-busy");for(const name of ["hr-wfh-close","hr-wfh-note","hr-wfh-decline","hr-wfh-approve"])$(name).disabled=false;$("hr-wfh-confirm").disabled=false;$("hr-wfh-approve").disabled=selected?.status==="cancellation_pending"&&!$("hr-wfh-confirm").checked;}}

  }
  if(dlg){
    $("hr-wfh-toolbar").addEventListener("submit",e=>e.preventDefault());
    $("hr-wfh-search").oninput=renderAdmin;$("hr-wfh-filter").onchange=renderAdmin;
    $("hr-wfh-close").onclick=()=>{if(!adminBusy)dlg.close();};
    dlg.addEventListener("cancel",e=>{if(adminBusy)e.preventDefault();});
    $("hr-wfh-confirm").onchange=()=>{$("hr-wfh-approve").disabled=adminBusy||!$("hr-wfh-confirm").checked;};
    $("hr-wfh-approve").onclick=()=>reviewAdmin("approved");
    window.bindInlineDecline?.({dialog:dlg,negative:$("hr-wfh-decline"),positive:$("hr-wfh-approve"),confirmation:"Confirm decline",submit:()=>reviewAdmin("declined"),busy:()=>adminBusy,verification:$("hr-wfh-confirm")});
  }
  function refreshFilings(){
    if(document.hidden)return;
    if(form&&employeePage==="wfh-history")void loadEmployee(true);
    if(dlg&&adminActive())void loadAdmin(true);
  }
  if(typeof window.setInterval==="function"){
    window.setInterval(refreshFilings,5000);
    document.addEventListener("visibilitychange",refreshFilings);
    window.addEventListener("focus",refreshFilings);
  }
  window.NcscWfhFilings={enterEmployee,resetEmployee,enterAdmin,leaveAdmin,calendarState,monthReady,monthFailed,dateAvailability,ensureMonth,commitDates,openEmployeeDetails,cancellationFinished,busy:()=>employeeBusy};
})();
