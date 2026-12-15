(() => {
"use strict";
const q=id=>document.getElementById(id), form=q("payroll-preview-form");
let generation=0, pending=null;
function reset(){
  generation++; pending?.abort(); pending=null;
  form.reset(); q("payroll-result").hidden=true; q("payroll-detail").hidden=true;
  q("payroll-error").hidden=true; q("payroll-error").textContent="";
  for(const id of ["payroll-summary","payroll-warnings","payroll-rows","payroll-detail-content"])q(id).replaceChildren();
  q("payroll-preview-submit").disabled=false;
  q("payroll-preview-submit").textContent="Review payroll";
}
const node=(tag,text,cls)=>{const el=document.createElement(tag);if(text!=null)el.textContent=text;if(cls)el.className=cls;return el;};
const fmt=value=>Number(value).toLocaleString("en-PH",{style:"currency",currency:"PHP"});
function enter(){reset();q("payroll-month").value=new Intl.DateTimeFormat("sv-SE",{timeZone:"Asia/Manila",year:"numeric",month:"2-digit"}).format(new Date()).slice(0,7);}
function details(row){
  const holder=q("payroll-detail-content");holder.replaceChildren();
  holder.append(node("p",row.name+" · "+row.employee_no),node("p","Source row "+row.source_row+" · "+row.position,"payroll-muted"));
  const grid=node("dl",null,"payroll-breakdown");
  const items=[["Basic salary",row.basic],["LWOP (source sign)",row.earnings[1]],["Adjusted salary (source)",row.earnings[2]],["RA",row.earnings[3]],["TA",row.earnings[4]],["PERA",row.earnings[5]],...row.deduction_items.map(x=>[x.label+" (column "+x.column+")",x.amount]),["Refund",row.refund],["Net salary",row.net],["First cutoff",row.first],["Second cutoff",row.second]];
  for(const [label,amount] of items){grid.append(node("dt",label),node("dd",fmt(amount)));}
  holder.append(grid);
  for(const issue of row.issues)holder.append(node("p",issue,"payroll-warning"));
  q("payroll-detail").hidden=false;
}
function render(data){
  const summary=q("payroll-summary");summary.replaceChildren();
  for(const [label,value] of [["Employees",data.rows.length],["Rows requiring review",data.review_count],["Selected payroll month",data.month]]){
    const card=node("div",null,"payroll-kpi");card.append(node("span",label),node("strong",String(value)));summary.append(card);
  }
  const warnings=q("payroll-warnings");warnings.replaceChildren(node("p","Source period: "+(data.source_period||"Not found"),"payroll-muted"));
  for(const issue of data.warnings)warnings.append(node("p",issue,"payroll-warning"));
  const tbody=q("payroll-rows");tbody.replaceChildren();
  for(const row of data.rows){
    const tr=node("tr"),employee=node("td");employee.append(node("strong",row.name),node("small",row.employee_no));tr.append(employee);
    for(const val of [row.sg??"—",row.step??"—",...["basic","gross","deductions","net","first","second"].map(k=>fmt(row[k]))])tr.append(node("td",String(val)));
    const action=node("td"),button=node("button",row.issues.length?"Review":"View","button outline");button.type="button";button.addEventListener("click",()=>details(row));action.append(button);tr.append(action);tbody.append(tr);
  }
  q("payroll-result").hidden=false;
}
form.addEventListener("submit",async event=>{
  event.preventDefault();const payload=new FormData(form);
  pending?.abort(); const serial=++generation, controller=new AbortController();pending=controller;
  q("payroll-result").hidden=true;q("payroll-detail").hidden=true;q("payroll-error").hidden=true;
  for(const id of ["payroll-summary","payroll-warnings","payroll-rows","payroll-detail-content"])q(id).replaceChildren();
  const button=q("payroll-preview-submit");button.disabled=true;button.textContent="Checking…";
  try{
    const data=await api("/api/payroll/preview",{method:"POST",body:payload,signal:controller.signal});
    if(serial===generation&&currentPage==="payroll"&&session?.payroll_access)render(data);
  }catch(e){
    if(serial===generation&&e.name!=="AbortError"){q("payroll-error").textContent=e.message;q("payroll-error").hidden=false;}
  }finally{if(serial===generation){pending=null;button.disabled=false;button.textContent="Review payroll";}}
});
q("payroll-clear").addEventListener("click",enter);
for(const id of ["payroll-month","payroll-file"])q(id).addEventListener("change",()=>{
  generation++;pending?.abort();pending=null;q("payroll-result").hidden=true;q("payroll-detail").hidden=true;q("payroll-error").hidden=true;
  for(const k of ["payroll-summary","payroll-warnings","payroll-rows","payroll-detail-content"])q(k).replaceChildren();
  q("payroll-preview-submit").disabled=false;q("payroll-preview-submit").textContent="Review payroll";
});
window.NcscPayroll={enter,reset};
})();