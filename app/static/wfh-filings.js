(() => {
  "use strict";
  const $=id=>document.getElementById(id);
  const labels={pending:"Pending approval",approved:"Approved",declined:"Declined",cancelled:"Withdrawn"};
  const slotNames={am_in:"AM IN",am_out:"AM OUT",pm_in:"PM IN",pm_out:"PM OUT"};
  const dayLabel=value=>value?new Intl.DateTimeFormat("en-US",{month:"short",day:"numeric",year:"numeric",timeZone:"UTC"}).format(new Date(value.slice(0,10)+"T00:00:00Z")):"—";
  const filedLabel=value=>value?new Intl.DateTimeFormat("en-US",{month:"short",day:"numeric",year:"numeric",timeZone:"Asia/Manila"}).format(new Date(value.replace(" ","T")+"Z")):"—";
  const period=r=>dayLabel(r.start_date)+(r.start_date===r.end_date?"":" – "+dayLabel(r.end_date));
  const today=()=>new Intl.DateTimeFormat("en-CA",{timeZone:"Asia/Manila",year:"numeric",month:"2-digit",day:"2-digit"}).format(new Date());
  function el(tag,text,cls){const n=document.createElement(tag);if(text!=null)n.textContent=text;if(cls)n.className=cls;return n;}
  function button(label,cb,primary=false){const n=el("button",label,"button "+(primary?"primary":"outline"));n.type="button";n.onclick=cb;return n;}
  function statusNode(status){const n=el("span",labels[status]||status,"travel-status");n.dataset.status=status==="declined"?"disapproved":status;return n;}
  function tableEmpty(body,count,txt){const tr=el("tr"),td=el("td",txt,"wfh-empty");td.colSpan=count;tr.append(td);body.replaceChildren(tr);}
  function error(id,message=""){const n=$(id);if(!n)return;n.textContent=message;n.classList.toggle("hidden",!message);}
  function filtered(rows,prefix){const query=$(prefix+"-wfh-search").value.trim().toLowerCase(),status=$(prefix+"-wfh-filter").value;return rows.filter(r=>(status==="all"||r.status===status)&&[r.display_name,r.reason,r.start_date,r.end_date].some(x=>String(x||"").toLowerCase().includes(query)));}
  let employeeGeneration=0,employeePage="",employeeAccount=null,employeeCall=null,employeeNavigate=null,employeeToast=null,employeeRows=[],employeeData=null,employeeBusy=false;
  const activeEmployee=token=>token===employeeGeneration&&!!employeeAccount&&employeePage.startsWith("wfh");
  const form=$("wfh-form");
  function refreshForm(){
    if(!form)return;
    const f=form.elements,from=f.start_date.value,through=f.end_date.value,reason=f.reason.value.trim();
    const min=employeeData?.date||today();
    f.start_date.min=min;f.end_date.min=from&&from>=min?from:min;
    if(from){const max=new Date(from+"T00:00:00Z");max.setUTCDate(max.getUTCDate()+30);f.end_date.max=max.toISOString().slice(0,10);}else f.end_date.removeAttribute("max");
    const count=Number(!!from)+Number(!!through)+Number(!!reason),days=from&&through?Math.round((Date.parse(through)-Date.parse(from))/86400000)+1:0;
    $("wfh-completion").textContent=count+" of 3";$("wfh-progress").value=count;
    $("wfh-summary-period").textContent=from&&through?period({start_date:from,end_date:through}):from?dayLabel(from):"—";
    $("wfh-summary-reason").textContent=reason||"—";
    const chip=$("wfh-day-count");chip.textContent=days+" calendar "+(days===1?"day":"days");chip.hidden=days<=0||days>31;
    $("wfh-submit").disabled=employeeBusy||!employeeAccount||count!==3||from<min||days<1||days>31||reason.length>500;
    $("wfh-clear").disabled=employeeBusy||count===0;
    window.NcscLeave?.refreshSharedPickers();
  }
  // The existing picker dispatches change, while text entry dispatches input.
  if(form){
    form.addEventListener("input",()=>{error("wfh-form-error");refreshForm();});
    form.addEventListener("change",e=>{
      if(e.target===form.elements.start_date&&form.elements.end_date.value&&form.elements.start_date.value&&(form.elements.end_date.value<form.elements.start_date.value||(Date.parse(form.elements.end_date.value)-Date.parse(form.elements.start_date.value))/86400000>30))form.elements.end_date.value="";
      error("wfh-form-error");refreshForm();
    });
    form.addEventListener("reset",()=>queueMicrotask(refreshForm));
    form.addEventListener("submit",async e=>{
      e.preventDefault();if(employeeBusy||$("wfh-submit").disabled)return;
      const token=employeeGeneration;employeeBusy=true;refreshForm();error("wfh-form-error");
      try{await employeeCall("wfh/requests",Object.fromEntries(new FormData(form)));if(!activeEmployee(token))return;employeeBusy=false;form.reset();employeeToast("Work-from-home request submitted.");employeeNavigate("wfh-history");}
      catch(err){if(activeEmployee(token))error("wfh-form-error",err.message);}
      finally{if(activeEmployee(token)){employeeBusy=false;refreshForm();}}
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
    const rows=filtered(employeeRows,"employee");body.replaceChildren();
    if(!rows.length){tableEmpty(body,6,employeeRows.length?"No matching filings.":"No WFH filings yet.");return;}
    rows.forEach((r,i)=>{
      const tr=el("tr");for(const value of [i+1,filedLabel(r.created_at),period(r),r.reason])tr.append(el("td",value));
      const state=el("td");state.append(statusNode(r.status));tr.append(state);
      const action=el("td");action.append(button("View",()=>openEmployeeDetails(r)));
      tr.append(action);body.append(tr);
    });
  }
  async function loadEmployee(){
    if(!employeeAccount||!employeePage.startsWith("wfh"))return;
    const token=employeeGeneration;
    try{const data=await employeeCall("wfh");if(!activeEmployee(token))return;employeeData=data;employeeRows=data.requests||[];if(employeePage==="wfh")renderAttendance();if(employeePage==="wfh-history")renderEmployeeHistory();if(employeePage==="wfh-file")refreshForm();}
    catch(err){if(!activeEmployee(token))return;if(employeePage==="wfh"){$("wfh-attendance-notice").textContent=err.message;$("wfh-clock-grid").replaceChildren();}else if(employeePage==="wfh-history")tableEmpty($("employee-wfh-rows"),6,err.message);else error("wfh-form-error",err.message);}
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
    detailRecord=r;const info=$("wfh-employee-details");info.replaceChildren();
    for(const [label,value] of [["Date filed",filedLabel(r.created_at)],["WFH period",period(r)],["Reason / planned work",r.reason],["Status",labels[r.status]],["Review note",r.review_note]]){if(label==="Review note"&&!value)continue;const div=el("div");div.append(el("dt",label),el("dd",value||"—"));info.append(div);}
    $("wfh-detail-withdraw").hidden=r.status!=="pending";$("wfh-detail-withdraw").closest(".app-dialog-footer").hidden=r.status!=="pending";employeeDetail.showModal();
  }
  if(employeeDetail){
    $("wfh-detail-close").onclick=()=>employeeDetail.close();
    $("wfh-detail-withdraw").onclick=()=>{if(!detailRecord)return;employeeDetail.close();openWithdrawal(detailRecord);};
  }
  const withdrawal=$("wfh-withdraw-dialog");
  let withdrawRecord=null;
  function openWithdrawal(r){withdrawRecord=r;$("wfh-withdraw-period").textContent=period(r);withdrawal.showModal();}
  if(withdrawal){
    $("wfh-withdraw-close").onclick=$("wfh-withdraw-cancel").onclick=()=>withdrawal.close();
    $("wfh-withdraw-confirm").onclick=()=>{const r=withdrawRecord;withdrawal.close();withdrawRecord=null;if(r)employeeAction("wfh/requests/"+r.id+"/cancel",{},"Request withdrawn.");};
  }
  function resetEmployee(){
    employeeGeneration++;employeePage="";employeeAccount=null;employeeData=null;employeeRows=[];employeeBusy=false;withdrawRecord=null;detailRecord=null;if(employeeDetail?.open)employeeDetail.close();if(withdrawal?.open)withdrawal.close();
    if(form){form.reset();error("wfh-form-error");$("employee-wfh-search").value="";$("employee-wfh-filter").value="all";$("wfh-clock-grid").replaceChildren();$("employee-wfh-rows").replaceChildren();$("wfh-attendance-date").textContent="—";$("wfh-attendance-notice").textContent="";employeeIdentity();refreshForm();}
  }
  function enterEmployee(page,call,account,navigate,toast){
    if(!form)return;
    employeeGeneration++;employeePage=page;employeeCall=call;employeeAccount=account;employeeNavigate=navigate;employeeToast=toast;employeeBusy=false;withdrawRecord=null;detailRecord=null;if(employeeDetail?.open)employeeDetail.close();if(withdrawal?.open)withdrawal.close();
    if(!account||!page.startsWith("wfh"))return;
    if(page==="wfh-file"){employeeIdentity();refreshForm();}
    if(page==="wfh-history")tableEmpty($("employee-wfh-rows"),6,"Loading filings…");
    if(page==="wfh"){$("wfh-clock-grid").replaceChildren();$("wfh-attendance-notice").textContent="Loading attendance…";$("wfh-attendance-date").textContent="—";$("wfh-attendance-status").textContent="Loading";}
    void loadEmployee();
  }
  if(form){
    $("wfh-attendance-refresh").onclick=loadEmployee;
    $("employee-wfh-refresh").onclick=loadEmployee;
    $("wfh-go-file").onclick=()=>employeeNavigate("wfh-file");
    $("wfh-file-new").onclick=()=>employeeNavigate("wfh-file");
    $("employee-wfh-search").oninput=renderEmployeeHistory;
    $("employee-wfh-filter").onchange=renderEmployeeHistory;
  }
  let adminGeneration=0,adminApi=null,adminToast=null,adminActive=()=>false,adminRows=[],selected=null,adminBusy=false;
  const dlg=$("hr-wfh-review");
  function renderAdmin(){
    const body=$("hr-wfh-rows");if(!body)return;
    const rows=filtered(adminRows,"hr");body.replaceChildren();
    if(!rows.length){tableEmpty(body,7,adminRows.length?"No matching filings.":"No WFH filings yet.");return;}
    rows.forEach((r,i)=>{
      const tr=el("tr");tr.append(el("td",i+1),el("td",r.display_name),el("td",filedLabel(r.created_at)),el("td",period(r)),el("td",r.reason));
      const status=el("td");status.append(statusNode(r.status));tr.append(status);
      const action=el("td");action.append(button(r.status==="pending"?"Review":"View",()=>openAdmin(r),r.status==="pending"));tr.append(action);body.append(tr);
    });
  }
  function openAdmin(r){
    if(!adminActive()||adminBusy)return;
    selected=r;for(const name of ["hr-wfh-close","hr-wfh-note","hr-wfh-decline","hr-wfh-approve"])$(name).disabled=false;const info=$("hr-wfh-details");info.replaceChildren();
    for(const [label,value] of [["Employee",r.display_name],["Date filed",filedLabel(r.created_at)],["WFH period",period(r)],["Reason / planned work",r.reason],["Status",labels[r.status]],["Review note",r.review_note]]){if(label==="Review note"&&!value)continue;const div=el("div");div.append(el("dt",label),el("dd",value||"—"));info.append(div);}
    $("hr-wfh-note").value="";$("hr-wfh-note-label").hidden=r.status!=="pending";$("hr-wfh-actions").hidden=r.status!=="pending";error("hr-wfh-error");dlg.showModal();
  }
  function leaveAdmin(){adminGeneration++;adminRows=[];selected=null;adminBusy=false;if(dlg?.open)dlg.close();$("hr-wfh-rows")?.replaceChildren();}
  async function loadAdmin(){
    const token=adminGeneration;const b=$("hr-wfh-refresh");b.disabled=true;
    try{const data=await adminApi("/api/wfh/requests",{cache:"no-store"});if(token!==adminGeneration||!adminActive())return;adminRows=data.requests||[];renderAdmin();}
    catch(err){if(token===adminGeneration&&adminActive())tableEmpty($("hr-wfh-rows"),7,err.message);}
    finally{if(token===adminGeneration)b.disabled=false;}
  }
  function enterAdmin(api,toast,active){
    if(!dlg)return;leaveAdmin();adminApi=api;adminToast=toast;adminActive=active;tableEmpty($("hr-wfh-rows"),7,"Loading filings…");return loadAdmin();
  }
  async function reviewAdmin(action){
    if(adminBusy||!selected||selected.status!=="pending"||!adminActive())return;
    const token=adminGeneration,id=selected.id;adminBusy=true;
    for(const name of ["hr-wfh-close","hr-wfh-note","hr-wfh-decline","hr-wfh-approve"])$(name).disabled=true;
    error("hr-wfh-error");
    try{await adminApi("/api/wfh/requests/"+id+"/review",{method:"POST",body:JSON.stringify({action,note:$("hr-wfh-note").value.trim()})});if(token!==adminGeneration||!adminActive())return;dlg.close();selected=null;adminToast("Request "+action+".");await loadAdmin();}
    catch(err){if(token===adminGeneration&&adminActive())error("hr-wfh-error",err.message);}
    finally{if(token===adminGeneration){adminBusy=false;for(const name of ["hr-wfh-close","hr-wfh-note","hr-wfh-decline","hr-wfh-approve"])$(name).disabled=false;}}
  }
  if(dlg){
    $("hr-wfh-refresh").onclick=loadAdmin;$("hr-wfh-search").oninput=renderAdmin;$("hr-wfh-filter").onchange=renderAdmin;
    $("hr-wfh-close").onclick=()=>{if(!adminBusy)dlg.close();};$("hr-wfh-review-form").onsubmit=e=>e.preventDefault();
    dlg.addEventListener("cancel",e=>{if(adminBusy)e.preventDefault();});
    $("hr-wfh-approve").onclick=()=>reviewAdmin("approved");$("hr-wfh-decline").onclick=()=>reviewAdmin("declined");
  }
  window.NcscWfhFilings={enterEmployee,resetEmployee,enterAdmin,leaveAdmin};
})();
