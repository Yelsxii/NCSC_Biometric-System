"use strict";
const test=require("node:test");
const assert=require("node:assert/strict");
const fs=require("node:fs");
const path=require("node:path");
const vm=require("node:vm");
const source=fs.readFileSync(path.join(__dirname,"../app/static/payroll-preview.js"),"utf8");

class Element {
  constructor(tag,text,cls){this.tag=tag;this.text=text??"";this.className=cls??"";this.children=[];this.events={};this.attrs={};this.hidden=false;this.disabled=false;}
  append(...children){this.children.push(...children);}
  replaceChildren(...children){this.children=children;}
  setAttribute(name,value){this.attrs[name]=String(value);}
  addEventListener(name,callback){this.events[name]=callback;}
  focus(){this.focused=true;}
  reset(){}
  click(){if(!this.disabled)return this.events.click?.();}
  showModal(){this.open=true;}
  close(){this.open=false;}
  get textContent(){return this.text+this.children.map(c=>c.textContent).join(" ");}
  set textContent(value){this.text=value;this.children=[];}
  all(){return [this,...this.children.flatMap(c=>c.all())];}
  querySelector(selector){
    if(selector.includes(" ")){const [ancestor,child]=selector.split(" ");return this.querySelector(ancestor)?.querySelector(child);}
    return this.all().find(el=>selector.startsWith("#")?el.id===selector.slice(1):
      selector.startsWith(".")?el.className.split(" ").includes(selector.slice(1)):
      selector==="[role=status]"?el.attrs.role==="status":el.tag===selector)||null;
  }
  contains(el){return this.all().includes(el);}
}

function setup({issue="",classification=false}={}){
  const row={name:"QA Employee",employee_no:"QA-001",position:"Sample position",sg:11,step:1,basic:"31705.00",
    gross:"33705.00",deductions:"3750.00",net:"29955.00",first:"14977.50",second:"14977.50",due:"29955.00",refund:"0.00",
    salary_check:{year:2026,status:"match",expected:"31705.00"},salary_history:[],
    issues:issue?[issue]:[],review_details:issue?[issue]:[],history_issue:null,
    workbook_items:[
      {amount:"31705.00"},{amount:null,blank:true},{amount:null,blank:true},{amount:null,blank:true},{amount:null,blank:true},{amount:"2000.00"}
    ],deduction_items:[{label:"BIR Tax",amount:"-",placeholder:"-"},
      {label:"GSIS (Policy)",amount:"100.00",classification_pending:classification},
      {label:"Unused loan",blank:true,amount:null}]
  };
  const data={month:"2026-12",rows:[row],warnings:[],review_count:row.issues.length,unresolved_amounts:0};
  const preparation=new Element("section"), registerScroll=new Element("table"), registerBack=new Element("button");
  preparation.hidden=true;registerScroll.scrollTop=45;registerScroll.scrollLeft=9;
  const elements={"payroll-result-title":new Element("h2"),"payroll-close-result":registerBack,
    "payroll-rows":{rows:[new Element("tr")]}};elements["payroll-rows"].rows[0].append(new Element("button"));
  const detailPage=new Element("dialog"),importDialog=new Element("dialog"),title=new Element("h2");
  const calls={slips:0,posts:[],warnings:[],importMonth:null};
  let release;
  const pending=new Promise(resolve=>{release=resolve;});
  const ctx={node:(tag,text,cls)=>new Element(tag,text,cls),q:id=>preparation.querySelector("#"+id)||elements[id],
    preparing:null,activeSource:{data},registerBack,preparation,registerScroll,detailPage,importDialog,title,
    selected:null,zoomMode:"fit",paperSelect:{},period:new Element("span"),stage:{},back:new Element("button"),result:{},
    allowed:()=>true,clearPayrollToast:()=>{},emptySlip:()=>{},warn:m=>calls.warnings.push(m),
    fmt:v=>v==null?"For verification":"₱"+Number(v).toLocaleString("en-PH",{minimumFractionDigits:2}),
    monthLabel:m=>m,registerInitials:()=>"QA",requestSlip:()=>{calls.slips++;},clearImport:()=>{},
    setAttendanceMonth:(_,m)=>{calls.importMonth=m;},session:{},generation:1,render:()=>{},
    window:{confirm:()=>true},api:async (url,opts)=>{calls.posts.push({url,body:JSON.parse(opts.body)});return pending;}
  };
  vm.createContext(ctx);
  const from=source.indexOf("function salaryPanel("),to=source.indexOf("function registerWarning(");
  const backFrom=source.indexOf("function backToRegister("),backTo=source.indexOf('back.addEventListener("click",backToRegister)',backFrom);
  vm.runInContext(source.slice(from,to)+source.slice(backFrom,backTo),ctx);
  return {row,data,ctx,calls,preparation,registerScroll,detailPage,importDialog,release,registerBack};
}

test("Review is a same-page step before rendering; close preview returns to preparation",()=>{
  const {row,data,ctx,calls,preparation,registerScroll,detailPage}=setup();
  ctx.details(row,data);
  assert.equal(calls.slips,0);
  ctx.openPreparation(row,data);
  assert.equal(registerScroll.hidden,true);
  assert.equal(preparation.hidden,false);
  assert.equal(detailPage.open,undefined);
  assert.equal(ctx.q("payroll-result-title").textContent,"Payroll details");
  assert.match(preparation.textContent,/Pay period.*Salary information.*31,705.00.*Matches schedule/);
  assert.match(preparation.textContent,/Payroll review.*Payment distribution.*14,977.50/);
  assert.doesNotMatch(preparation.textContent,/Validation|Salary matches schedule|Payroll totals balanced/);
  assert.ok(preparation.querySelector(".payroll-earnings-heading"));
  assert.ok(preparation.querySelector(".payroll-deduction-heading"));
  assert.match(preparation.querySelector(".payroll-rate-status").textContent,/Matches schedule/);
  assert.equal(preparation.querySelector(".payroll-rate-detail"),null);
  assert.doesNotMatch(preparation.textContent,/Scheduled:|Imported:/);
  assert.match(preparation.textContent,/Net pay 88.9%.*Deductions 11.1%/);
  assert.match(preparation.textContent,/BIR Tax.*-/);
  assert.doesNotMatch(preparation.textContent,/Unused loan/);
  assert.ok(preparation.querySelector(".payroll-salary-heading").querySelector("#payroll-salary-change"));
  assert.match(preparation.querySelector(".payroll-salary-heading").textContent,/Salary information.*Adjust/);
  assert.equal(preparation.querySelector("#payroll-prepare-preview").textContent,"View payslip");
  assert.ok(!preparation.querySelector("#payroll-salary-dialog").open);
  assert.equal(preparation.querySelector(".payroll-salary-inline"),null);
  assert.match(preparation.textContent,/Salary grade 11 Step 1/);
  const adjust=preparation.querySelector("#payroll-salary-change");
  adjust.click();
  assert.equal(preparation.querySelector("#payroll-salary-dialog").open,true);
  preparation.querySelector("#payroll-salary-close").click();
  assert.ok(!preparation.querySelector("#payroll-salary-dialog").open);
  assert.equal(preparation.querySelector("#payroll-salary-records-open"),null);
  preparation.querySelector("#payroll-prepare-preview").click();
  assert.equal(calls.slips,1);
  assert.equal(detailPage.open,true);
  assert.equal(ctx.zoomMode,"manual");
  assert.equal(ctx.zoomScale,.75);
  assert.equal(detailPage.textContent.includes("Record salary change"),false);
  ctx.backToRegister();
  assert.equal(detailPage.open,false);
  assert.equal(registerScroll.hidden,true);
  assert.equal(preparation.querySelector("#payroll-prepare-preview").focused,true);
  ctx.backToEmployeeList();
  assert.equal(preparation.hidden,true);
  assert.equal(registerScroll.hidden,false);
  assert.equal(registerScroll.scrollTop,45);
});

test("New workbook deduction is flagged for source confirmation and zero entries may be hidden",()=>{
  const {row,data,ctx,preparation}=setup();
  row.new_deduction_columns=[{label:"Cooperative Loan",cell:"AD16"}];
  row.deduction_items.push({label:"Cooperative Loan",amount:"500.00",cell:"AD16",new_column:true});
  ctx.openPreparation(row,data);
  assert.match(preparation.textContent,/Cooperative Loan.*500.00.*New/);
  const ledgerRows=preparation.all().filter(el=>el.className.split(" ").includes("payroll-ledger-row"));
  assert.ok(ledgerRows.some(el=>el.textContent.includes("Cooperative Loan")));
  assert.ok(ledgerRows.every(el=>!("title" in el.attrs)));
  assert.match(preparation.textContent,/I have verified the new deductions against Accounting's workbook\./);
  assert.doesNotMatch(preparation.textContent,/AD16/);
  const confirm=preparation.querySelector(".payroll-prep-paycard").querySelector(".payroll-new-confirm");
  const pay=preparation.querySelector(".payroll-prep-paycard");
  assert.ok(pay.children.indexOf(confirm)>pay.children.indexOf(pay.querySelector(".payroll-cutoff-section")));
  assert.ok(pay.children.indexOf(confirm)<pay.children.indexOf(pay.querySelector("#payroll-prepare-preview")));
  assert.ok(confirm.querySelector(".admin-aja-check-visual"));
  assert.match(confirm.className,/admin-aja-verification/);
  assert.equal(preparation.querySelector(".payroll-prep-lines").querySelector(".payroll-new-confirm"),null);
  const checkbox=confirm.querySelector("input"),view=preparation.querySelector("#payroll-prepare-preview");
  assert.equal(checkbox.checked,false);
  assert.equal(row.new_deductions_confirmed,undefined);
  assert.equal(view.disabled,true);
  ctx.details(row,data);assert.equal(ctx.selected,null);
  checkbox.checked=true;checkbox.events.change();
  assert.equal(row.new_deductions_confirmed,true);
  assert.equal(view.disabled,false);
  checkbox.checked=false;checkbox.events.change();
  assert.equal(row.new_deductions_confirmed,false);
  assert.equal(view.disabled,true);
  checkbox.checked=true;checkbox.events.change();
  assert.equal(view.disabled,false);
  preparation.querySelector(".payroll-zero-toggle").click();
  assert.equal(preparation.querySelector(".payroll-zero-toggle").textContent,"Show zero amounts");
  assert.match(preparation.textContent,/GSIS \(Policy\)/);
});

test("Review identifies source corrections and keeps holds visible in preparation",()=>{
  const {row,data,ctx,calls,preparation,importDialog}=setup({issue:"Check I17 against approved salary",classification:true});
  ctx.openPreparation(row,data);
  assert.match(preparation.textContent,/Check I17 against approved salary/);
  const checks=preparation.querySelector(".payroll-prep-paycard").querySelector(".payroll-source-checks");
  assert.equal(checks.tag,"details");
  assert.ok(!checks.open);
  assert.equal(preparation.querySelector(".payroll-prep-review-panel"),null);
  assert.match(preparation.textContent,/GSIS Policy.*EML/);
  assert.match(preparation.textContent,/printing and downloading remain on hold/);
  preparation.querySelector("#payroll-correct-source").click();
  assert.equal(importDialog.open,true);
  assert.equal(calls.importMonth,data.month);
  assert.equal(calls.slips,0);
});

test("Optional approved salary record does not rewrite workbook values",async ()=>{
  const {row,data,ctx,calls,preparation,release,registerBack}=setup();
  ctx.openPreparation(row,data);
  const history=preparation.querySelector(".salary-review");
  const form=history.querySelector("form");
  assert.ok(!history.querySelector("dialog").open);
  preparation.querySelector("#payroll-salary-change").click();
  assert.equal(history.querySelector("dialog").open,true);
  assert.match(form.textContent,/Effective 2026-12-01/);
  assert.match(form.textContent,/correct and re-import the Accounting workbook/);
  const inputs=form.all().filter(el=>el.tag==="input");
  assert.equal(inputs.length,2);
  const submit=form.querySelector("#payroll-salary-save");
  assert.equal(submit.disabled,true);
  await form.events.submit({preventDefault(){}});
  assert.equal(calls.posts.length,0);
  inputs[0].value="15";inputs[0].events.input();
  assert.equal(submit.disabled,false);
  inputs[0].value="11";inputs[0].events.input();
  assert.equal(submit.disabled,true);
  inputs[0].value="33";inputs[1].value="3";inputs[1].events.input();
  assert.equal(submit.disabled,true);
  inputs[0].value="15";inputs[1].value="1";inputs[1].events.input();
  assert.equal(submit.disabled,false);
  const save=form.events.submit({preventDefault(){}});
  assert.equal(calls.posts.length,1);
  assert.equal(calls.posts[0].body.workbook_sg,11);
  assert.equal(calls.posts[0].body.sg,15);
  assert.equal(calls.posts[0].body.effective,undefined);
  assert.equal(calls.posts[0].body.reference,undefined);
  history.querySelector("#payroll-salary-close").click();
  assert.equal(history.querySelector("dialog").open,true);
  assert.equal(preparation.querySelector("#payroll-prepare-preview").disabled,true);
  assert.equal(registerBack.disabled,true);
  const issue="Check workbook grade";
  release({records:[{effective:"2026-12-01",sg:15,step:1,reference:"QA approval"}],history_issue:issue});
  await save;
  assert.equal(row.sg,11);
  assert.equal(row.basic,"31705.00");
  assert.equal(row.net,"29955.00");
  assert.equal(row.history_issue,issue);
  assert.match(preparation.textContent,/Salary record saved/);
  assert.ok(preparation.querySelector("#payroll-salary-records-open"));
  preparation.querySelector("#payroll-salary-records-open").click();
  assert.equal(preparation.querySelector("#payroll-salary-records").hidden,false);
  assert.match(preparation.textContent,/Check workbook grade/);
  assert.equal(preparation.querySelector("#payroll-prepare-preview").disabled,false);
  assert.equal(calls.slips,0);
});

test("Import uses the shared dialog header and close control",()=>{
  const html=fs.readFileSync(path.join(__dirname,"../app/index.html"),"utf8");
  const section=html.match(/<dialog\b[^>]*id="payroll-import-dialog"[\s\S]*?<\/dialog>/)?.[0];
  assert.ok(section);
  assert.match(section,/app-dialog-head/);
  assert.match(section,/preview-close/);
  assert.match(section,/app-dialog-footer/);
  const css=fs.readFileSync(path.join(__dirname,"../app/static/dtr-preview.css"),"utf8");
  assert.match(css,/#payroll-import-dialog/);
});

test("Salary adjustment uses shared controls and animated net progress",()=>{
  const {row,data,ctx,preparation}=setup();
  ctx.openPreparation(row,data);
  const dialog=preparation.querySelector("#payroll-salary-dialog");
  assert.match(dialog.className,/app-dialog edit-dialog/);
  assert.ok(dialog.querySelector(".preview-close"));
  assert.ok(dialog.querySelector(".app-dialog-footer"));
  assert.ok(preparation.querySelector(".leave-adjust-trigger"));
  const css=fs.readFileSync(path.join(__dirname,"../app/static/payroll-preview.css"),"utf8");
  assert.match(preparation.querySelector(".payroll-net-total").className,/live-kpi/);
  assert.match(css,/animation:payrollNetFill 1\.8s/);
  assert.match(css,/payroll-pay-bar>span:not\(\[data-empty=true\]\)::after/);
  assert.match(css,/:is\(\.payroll-month-card,\.payroll-ledger-heading\)\{[\s\S]*?border:1px solid rgba\(255,255,255,\.61\)/);
  assert.ok(preparation.querySelector(".payroll-earnings-heading").querySelector(".payroll-month-glass"));
  assert.ok(preparation.querySelector(".payroll-deduction-heading").querySelector(".payroll-month-glass"));
  assert.match(css,/payroll-earnings-heading\{/);
  assert.match(css,/payroll-deduction-heading\{/);
  assert.match(css,/prefers-reduced-motion:reduce.*payroll-pay-bar/);
});

test("Progress tracks the exact balanced net amount, without a marker for zero net",()=>{
  const {row,data,ctx,preparation}=setup();
  ctx.openPreparation(row,data);
  const fill=()=>preparation.querySelector(".payroll-pay-bar").querySelector("span");
  assert.equal(fill().attrs.style,"--payroll-net-share:"+(Number(row.net)/Number(row.gross)*100)+"%");
  row.net="0.00";row.deductions=row.gross;
  ctx.openPreparation(row,data);
  assert.equal(fill().attrs.style,"--payroll-net-share:0%");
  assert.equal(fill().attrs["data-empty"],"true");
  row.net=row.gross;row.deductions="0.00";
  ctx.openPreparation(row,data);
  assert.equal(fill().attrs.style,"--payroll-net-share:100%");
  assert.equal(fill().attrs["data-empty"],undefined);
});

test("Adjustment starts from the recorded grade when it differs from the workbook",()=>{
  const {row,data,ctx,preparation}=setup();
  row.salary_history=[{effective:"2027-01-01",sg:19,step:1,reference:"Future"},
    {effective:"2026-11-01",sg:14,step:2,reference:"Approved"}];
  ctx.openPreparation(row,data);
  preparation.querySelector("#payroll-salary-change").click();
  const form=preparation.querySelector("#payroll-salary-form");
  const [grade,step]=form.all().filter(e=>e.tag==="input");
  assert.equal(grade.value,"14");assert.equal(step.value,"2");
  assert.equal(form.querySelector("#payroll-salary-save").disabled,true);
  step.value="3";step.events.input();
  assert.equal(form.querySelector("#payroll-salary-save").disabled,false);
});

test("A workbook-period mismatch stays actionable in a compact collapsed warning",()=>{
  const {row,data,ctx,preparation}=setup();
  data.warnings=["Check D4 against the selected period (December 1-31, 2026)."];
  ctx.openPreparation(row,data);
  const checks=preparation.querySelector(".payroll-source-checks");
  assert.equal(checks.querySelector("summary").textContent,"Pay period mismatch · Export on hold");
  assert.doesNotMatch(checks.textContent,/Check D4/);
  assert.match(checks.textContent,/Check the workbook heading against the selected period/);
  assert.ok(checks.querySelector("#payroll-correct-source"));
});

test("Each employee review starts at the aligned scroll origin; zero rows remain readable",()=>{
  const {row,data,ctx,preparation}=setup();
  row.deduction_items.push({label:"QA Loan",amount:"0.00"});
  preparation.scrollTop=190;preparation.scrollLeft=7;
  ctx.openPreparation(row,data);
  const left=preparation.querySelector(".payroll-prep-left"),pay=preparation.querySelector(".payroll-prep-paycard");
  assert.equal(preparation.scrollTop,0);
  assert.equal(preparation.scrollLeft,0);
  assert.equal(left.scrollTop,0);
  assert.equal(pay.scrollTop,0);
  assert.match(preparation.querySelector(".payroll-ledger-zero").textContent,/QA Loan/);
  assert.ok(preparation.querySelector(".payroll-ledger-label"));
  left.scrollTop=190;
  ctx.backToEmployeeList();
  ctx.openPreparation(row,data);
  assert.equal(preparation.querySelector(".payroll-prep-left").scrollTop,0);
  const css=fs.readFileSync(path.join(__dirname,"../app/static/payroll-preview.css"),"utf8");
  assert.doesNotMatch(css,/payroll-prep-paycard[^\n]*position:sticky/);
  assert.match(css,/payroll-prep-left\{[^}]*overflow-y:auto/);
});

test("Shared month picker uses encoding-safe year navigation labels",()=>{
  const html=fs.readFileSync(path.join(__dirname,"../app/index.html"),"utf8");
  const app=fs.readFileSync(path.join(__dirname,"../app/static/app.js"),"utf8");
  assert.match(html,/id="month-year-prev" aria-label="Previous year">&#8249;<\/button>/);
  assert.match(html,/id="month-year-next" aria-label="Next year">&#8250;<\/button>/);
  assert.ok(app.includes("target==='payroll-month'?'Payroll month':'Reporting month'"));
});
