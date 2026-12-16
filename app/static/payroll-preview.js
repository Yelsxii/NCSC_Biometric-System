(() => {
"use strict";
const q=id=>document.getElementById(id), form=q("payroll-preview-form");
let generation=0, pending=null, archiveGeneration=0, archivePending=null, activeFeedback=null;
function clearFeedback(){activeFeedback?.reset();activeFeedback=null;q("payroll-preview-submit").disabled=false;q("payroll-preview-submit").removeAttribute("aria-busy");}
function reset(){
  generation++; pending?.abort(); pending=null;clearFeedback();
  archiveGeneration++;archivePending?.abort();archivePending=null;
  q("payroll-history-rows").replaceChildren();q("payroll-history-count").textContent="";q("payroll-history-note").textContent="";
  form.reset();q("payroll-file-name").textContent="Choose workbook"; q("payroll-result").hidden=true; if(q("payroll-detail").open)q("payroll-detail").close();if(q("payroll-guide").open)q("payroll-guide").close();
  q("payroll-error").hidden=true; q("payroll-error").textContent="";
  for(const id of ["payroll-summary","payroll-warnings","payroll-rows","payroll-detail-content"])q(id).replaceChildren();
  q("payroll-preview-submit").disabled=false;
  q("payroll-preview-submit").textContent="Review payroll";
}
const node=(tag,text,cls)=>{const el=document.createElement(tag);if(text!=null)el.textContent=text;if(cls)el.className=cls;return el;};
const fmt=value=>Number(value).toLocaleString("en-PH",{style:"currency",currency:"PHP"});
function enter(){reset();setAttendanceMonth("payroll-month",currentMonth());void loadHistory();}
function details(row){
  const holder=q("payroll-detail-content");holder.replaceChildren();
  holder.append(node("p",row.name+" · "+row.employee_no),node("p","Source row "+row.source_row+" · "+row.position,"payroll-muted"));
  const grid=node("dl",null,"payroll-breakdown");
  const items=[["Basic salary",row.basic],["LWOP (source sign)",row.earnings[1]],["Adjusted salary (source)",row.earnings[2]],["RA",row.earnings[3]],["TA",row.earnings[4]],["PERA",row.earnings[5]],...row.deduction_items.map(x=>[x.label+" (column "+x.column+")",x.amount]),["Refund",row.refund],["Net salary",row.net],["First cutoff",row.first],["Second cutoff",row.second]];
  for(const [label,amount] of items){grid.append(node("dt",label),node("dd",fmt(amount)));}
  holder.append(grid);
  for(const issue of row.issues)holder.append(node("p",issue,"payroll-warning"));
  if(!q("payroll-detail").open)q("payroll-detail").showModal();
}
function render(data){
  const summary=q("payroll-summary");summary.replaceChildren();
  for(const [label,value] of [["Employees",data.rows.length],["Rows requiring review",data.review_count],["Selected payroll month",data.month]]){
    const card=node("div",null,"live-kpi kpi-all"),glass=node("span",null,"kpi-glass-flow"),copy=node("span",null,"kpi-text");glass.setAttribute("aria-hidden","true");copy.append(node("small",label),node("strong",String(value)));card.append(glass,copy);summary.append(card);
  }
  const warnings=q("payroll-warnings");warnings.replaceChildren(node("p","Source period: "+(data.source_period||"Not found"),"payroll-muted"));
  for(const issue of data.warnings)warnings.append(node("p",issue,"payroll-warning"));
  const tbody=q("payroll-rows");tbody.replaceChildren();
  for(const row of data.rows){
    const tr=node("tr"),employee=node("td");employee.append(node("strong",row.name),node("small",row.employee_no));tr.append(employee);
    for(const val of [row.sg??"—",row.step??"—",...["basic","gross","deductions","net","first","second"].map(k=>fmt(row[k]))])tr.append(node("td",String(val)));
    const action=node("td",null,"directory-action-cell"),button=node("button",row.issues.length?"Review":"View","button row-action");button.type="button";button.addEventListener("click",()=>details(row));action.append(button);tr.append(action);tbody.append(tr);
  }
  q("payroll-result").hidden=false;
}
form.addEventListener("submit",async event=>{
  event.preventDefault();const payload=new FormData(form);
  pending?.abort(); const serial=++generation, controller=new AbortController();pending=controller;
  q("payroll-result").hidden=true;if(q("payroll-detail").open)q("payroll-detail").close();q("payroll-error").hidden=true;
  for(const id of ["payroll-summary","payroll-warnings","payroll-rows","payroll-detail-content"])q(id).replaceChildren();
  const button=q("payroll-preview-submit");button.disabled=true;button.setAttribute("aria-busy","true");const feedback=beginActionFeedback(button,"Checking payroll…","Review ready");activeFeedback=feedback;
  try{
    const data=await api("/api/payroll/preview",{method:"POST",body:payload,signal:controller.signal});
    if(serial===generation&&currentPage==="payroll"&&session?.payroll_access){render(data);await feedback.success();}
  }catch(e){
    if(serial===generation&&e.name!=="AbortError"){q("payroll-error").textContent=e.message;q("payroll-error").hidden=false;}
  }finally{feedback.reset();if(activeFeedback===feedback)activeFeedback=null;if(serial===generation){pending=null;button.disabled=false;button.removeAttribute("aria-busy");}}
});
q("payroll-clear").addEventListener("click",enter);
q("payroll-file-trigger").addEventListener("click",()=>q("payroll-file").click());
q("payroll-file").addEventListener("change",()=>{q("payroll-file-name").textContent=q("payroll-file").files[0]?.name||"Choose workbook";});
for(const id of ["payroll-detail-close","payroll-detail-back"])q(id).addEventListener("click",()=>q("payroll-detail").close());
q("payroll-guide-open").addEventListener("click",()=>q("payroll-guide").showModal());
for(const id of ["payroll-guide-close","payroll-guide-back"])q(id).addEventListener("click",()=>q("payroll-guide").close());
q("payroll-close-result").addEventListener("click",()=>{generation++;pending?.abort();pending=null;clearFeedback();q("payroll-result").hidden=true;q("payroll-detail-content").replaceChildren();for(const id of ["payroll-summary","payroll-warnings","payroll-rows"])q(id).replaceChildren();});
q("payroll-history-refresh").addEventListener("click",loadHistory);
for(const id of ["payroll-month","payroll-file"])q(id).addEventListener("change",()=>{
  generation++;pending?.abort();pending=null;clearFeedback();q("payroll-result").hidden=true;if(q("payroll-detail").open)q("payroll-detail").close();q("payroll-error").hidden=true;
  for(const k of ["payroll-summary","payroll-warnings","payroll-rows","payroll-detail-content"])q(k).replaceChildren();
  q("payroll-preview-submit").disabled=false;q("payroll-preview-submit").textContent="Review payroll";
});
function historyMessage(message){const tr=node("tr"),td=node("td",message,"table-empty");td.colSpan=4;tr.append(td);q("payroll-history-rows").replaceChildren(tr);}
async function loadHistory(){
  const serial=++archiveGeneration,account=session;archivePending?.abort();const controller=new AbortController();archivePending=controller;
  const valid=()=>serial===archiveGeneration&&currentPage==="payroll"&&session===account&&session?.payroll_access;
  const refresh=q("payroll-history-refresh");refresh.disabled=true;refresh.setAttribute("aria-busy","true");
  try{
    const data=await api("/api/payroll/history",{signal:controller.signal});
    if(!valid())return;
    const tbody=q("payroll-history-rows");tbody.replaceChildren();
    const periods=new Set(data.items.map(x=>x.month)).size;
    q("payroll-history-count").textContent=periods+" "+(periods===1?"period":"periods");
    q("payroll-history-note").textContent=data.items.length?"Archived originals are retained without changes.":"Place authorized historical workbooks in the local payroll archive to populate this register.";
    if(!data.items.length)historyMessage("No historical payroll workbooks available.");
    for(const item of data.items){
      const tr=node("tr"),period=attendanceMonthFull.format(new Date(item.month+"-01T00:00:00Z"));
      tr.append(node("td",period),node("td",item.special?"Special payroll":"Monthly payroll"));
      const status=node("td"),tag=node("span",item.special?"Separate review":"Source available","tag tag-neutral");tag.dataset.special=String(item.special);status.append(tag);tr.append(status);
      const td=node("td",null,"directory-action-cell"),actions=node("div",null,"payroll-history-actions");
      if(!item.special){const view=node("button","Review","button row-action");view.type="button";view.addEventListener("click",()=>reviewHistory(item));actions.append(view);}
      const download=node("a","Download","button outline");download.href="/api/payroll/history/"+encodeURIComponent(item.id)+"/file";download.setAttribute("download","");actions.append(download);td.append(actions);tr.append(td);tbody.append(tr);
    }
  }catch(e){if(valid()&&e.name!=="AbortError"){historyMessage("Historical payroll could not be loaded.");q("payroll-history-note").textContent=e.message;}}
  finally{if(serial===archiveGeneration){archivePending=null;refresh.disabled=false;refresh.removeAttribute("aria-busy");}}
}
async function reviewHistory(item){
  clearFeedback();pending?.abort();const serial=++generation,controller=new AbortController();pending=controller;const account=session;
  q("payroll-result").hidden=true;q("payroll-error").hidden=true;if(q("payroll-detail").open)q("payroll-detail").close();
  for(const id of ["payroll-summary","payroll-warnings","payroll-rows","payroll-detail-content"])q(id).replaceChildren();
  setAttendanceMonth("payroll-month",item.month);q("payroll-file").value="";q("payroll-file-name").textContent="Choose workbook";
  try{const data=await api("/api/payroll/history/"+encodeURIComponent(item.id)+"/preview",{signal:controller.signal});
    if(serial===generation&&currentPage==="payroll"&&session===account){render(data);q("payroll-result").scrollIntoView({block:"nearest",behavior:"smooth"});}
  }catch(e){if(serial===generation&&e.name!=="AbortError"){q("payroll-error").textContent=e.message;q("payroll-error").hidden=false;}}
  finally{if(serial===generation)pending=null;}
}
window.NcscPayroll={enter,reset};
})();