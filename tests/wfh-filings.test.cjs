const {test}=require("node:test");
const assert=require("node:assert/strict");
const fs=require("node:fs");
const path=require("node:path");
const vm=require("node:vm");
const src=file=>fs.readFileSync(path.join(__dirname,"../app",file),"utf8");
function element(tag="div"){
  return {tag,children:[],dataset:{},attributes:{},value:"",hidden:false,disabled:false,textContent:"",open:false,
    classList:{toggle(){}},append(...nodes){this.children.push(...nodes)},replaceChildren(...nodes){this.children=nodes},
    setAttribute(k,v){this.attributes[k]=v},removeAttribute(k){delete this.attributes[k]},addEventListener(type,handler){this["on"+type]=handler},focus(){},showModal(){this.open=true},close(){this.open=false},
    querySelector(selector){return this.children.find(x=>x.className?.includes(selector.slice(1)))}};
}
test("AJA application summary starts collapsed, expands all dates and preserves expansion during unrelated updates",()=>{
  const code=src("static/employee-portal.js"),start=code.indexOf("  const signature=JSON.stringify(labels);"),end=code.indexOf("\n}\nfunction updateSummary",start);
  assert(start>0&&end>start);
  const root=element(),context=vm.createContext({dateValues:root,labels:["Dec 1","Dec 2","Dec 3","Dec 4","Dec 5","Dec 6"],document:{createElement:element}});
  const update=()=>vm.runInContext("{"+code.slice(start,end)+"}",context);
  update();
  assert.equal(root.children.length,4);assert.equal(root.children[3].textContent,"+3 more");
  root.children[3].onclick();
  assert.equal(root.children.length,7);assert.equal(root.children[6].textContent,"Show less");
  update();assert.equal(root.children.length,7);
  root.children[6].onclick();assert.equal(root.children.length,4);
  context.labels=["Dec 7"];update();assert.equal(root.children.length,1);assert.equal(root.children[0].textContent,"Dec 7");
});
test("HR WFH page loads and approves independently of Work Calendar",async()=>{
  const nodes=new Map(),get=id=>{if(id==="wfh-form"||id==="wfh-withdraw-dialog"||id==="wfh-employee-dialog")return null;if(!nodes.has(id))nodes.set(id,element());return nodes.get(id);};
  get("hr-wfh-filter").value="all";
  const requests=[{id:7,display_name:"TEST EMPLOYEE",start_date:"2026-12-23",end_date:"2026-12-29",dates:["2026-12-23","2026-12-29"],created_at:"2026-12-21 08:00:00",reason:"Report",status:"pending"}];
  const calls=[];
  const context=vm.createContext({document:{getElementById:get,createElement:element},window:{},Intl,Date});
  vm.runInContext(src("static/filing-display.js"),context);
  vm.runInContext(src("static/wfh-filings.js"),context);
  const api=async(url,options)=>{calls.push(url);if(options?.method==="POST"){requests[0].status=JSON.parse(options.body).action;return {ok:true};}return {requests};};
  await context.window.NcscWfhFilings.enterAdmin(api,()=>{},()=>true);
  const body=get("hr-wfh-rows");
  assert.equal(body.children.length,1);assert.equal(body.children[0].children[6].children[0].textContent,"Pending approval");
  body.children[0].children[7].children[0].onclick();
  assert.equal(get("hr-wfh-review").open,true);
  assert.equal(body.children[0].children[4].textContent,"Dec 23, 29, 2026");
  assert.equal(get("hr-wfh-status").textContent,"Pending approval");
  assert.equal(get("hr-wfh-details").children[2].children[1].textContent,"Dec 23, 29, 2026");
  assert.equal(get("hr-wfh-details").children[3].children[1].textContent,"2 days");
  assert.equal(get("hr-wfh-details").children[4].dataset.wide,"true");
  await get("hr-wfh-approve").onclick();
  assert.deepEqual(calls,["/api/wfh/requests","/api/wfh/requests/7/review","/api/wfh/requests"]);
  assert.equal(body.children[0].children[6].children[0].textContent,"Approved");
  assert.equal(get("hr-wfh-review").open,false);
  body.children[0].children[7].children[0].onclick();
  assert.equal(get("hr-wfh-status").textContent,"Approved");
  assert.equal(get("hr-wfh-actions").hidden,true);
  assert.equal(get("hr-wfh-note-label").hidden,true);
});
test("WFH forms share the AJA date picker and no request list remains on Work Calendar",()=>{
  const employee=src("employee.html"),admin=src("index.html"),picker=src("static/leave-management.js");
  for(const name of ["wfh","wfh-file","wfh-history"])assert(employee.includes('data-page="'+name+'"')&&employee.includes('data-view="'+name+'"'));
  assert(employee.includes('id="wfh-date-trigger"')&&employee.includes('aria-controls="aja-date-picker"'));
  assert(src("static/employee-portal.js").includes("api.dateAvailability(d)?.allowed"));
  assert(admin.includes('data-page="wfh-filings"')&&admin.includes('data-view="wfh-filings"'));
  assert(!admin.includes('wc-wfh-requests'));assert(!src("static/work-calendar.js").includes('renderWfhRequests'));
});

test("Shared date picker supports WFH Single, Multiple and Range with unavailable dates omitted",async()=>{
  const code=src("static/employee-portal.js"),start=code.indexOf("async function selectDate(date)"),end=code.indexOf("function placeCalendar()",start);
  const context=vm.createContext({Date,window:{NcscWfhFilings:{dateAvailability:d=>({allowed:!["2026-12-24","2026-12-25"].includes(d)}),ensureMonth:async()=>{},monthFailed:()=>false}},calendarOwner:"wfh",rangeLoading:false,calendarRevision:0,dateMode:"single",draftDates:[],rangeStart:null,calendarRender:()=>{},isoDay:d=>d.toISOString().slice(0,10)});
  vm.runInContext(code.slice(start,end),context);
  await context.selectDate("2026-12-23");assert.deepEqual(Array.from(context.draftDates),["2026-12-23"]);
  await context.selectDate("2026-12-24");assert.deepEqual(Array.from(context.draftDates),["2026-12-23"]);
  context.dateMode="multiple";await context.selectDate("2026-12-28");assert.deepEqual(Array.from(context.draftDates),["2026-12-23","2026-12-28"]);
  context.dateMode="range";context.draftDates=[];await context.selectDate("2026-12-23");await context.selectDate("2026-12-26");
  assert.deepEqual(Array.from(context.draftDates),["2026-12-23","2026-12-26"]);assert.equal(context.rangeLoading,false);
});

test("Shared compact filing dates retain all exact days, month boundaries and years",()=>{
  const context=vm.createContext({window:{},Intl,Date,document:{createElement:element}});
  vm.runInContext(src("static/filing-display.js"),context);
  const label=context.window.NcscFilingDisplay.selectedDatesLabel;
  assert.equal(label(["2026-12-29","2026-12-23","2026-12-23"]),"Dec 23, 29, 2026");
  assert.equal(label(["2026-12-23","2026-12-24","2026-12-29","2027-01-04"]),"Dec 23–24, 29, 2026 / Jan 4, 2027");
  assert.equal(label(["2026-12-31","2027-01-01"]),"Dec 31, 2026 / Jan 1, 2027");
  assert.equal(label(["2026-11-30","2026-12-01","2026-12-02"]),"Nov 30, Dec 1–2, 2026");
});
test("WFH and Travel history dialogs share the same presentation and rendering",()=>{
  const css=src("static/dtr-preview.css");
  for(const [file,travel,wfh] of [["index.html","admin-travel-dialog","hr-wfh-review"],["employee.html","travel-draft-dialog","wfh-employee-dialog"]]){
    const page=src(file),extract=id=>page.match(new RegExp('<dialog id="'+id+'"[^>]*>[\\s\\S]*?</dialog>'))?.[0];
    const dialogs=[extract(travel),extract(wfh)];
    for(const body of dialogs){
      assert(body);
      for(const cls of ["travel-review-dialog","travel-draft-header export-preview-toolbar","travel-dialog-close","dtr-workspace travel-preview-workspace","travel-record-sheet","travel-dialog-details","preview-controls travel-preview-panel","travel-dialog-context","travel-draft-footer filing-paired-actions"])assert(body.includes(cls),cls);
    }
    assert(css.includes("#"+wfh));
    assert(page.includes("/static/filing-display.js"));
  }
  assert(!src("static/wfh-filings.css").includes(".wfh-review-details"));
  assert(src("static/app.js").includes("NcscFilingDisplay.renderRecordFields"));
  assert(src("static/employee-portal.js").includes("NcscFilingDisplay.renderRecordFields"));
  assert(src("static/leave-management.js").includes("NcscFilingDisplay.selectedDatesLabel"));
});
test("Employee WFH uses the shared three-dot menu and confirms cancellation with feedback",async()=>{
  const nodes=new Map(),get=id=>{if(id==="hr-wfh-review")return null;if(!nodes.has(id))nodes.set(id,element());return nodes.get(id);};
  const form=get("wfh-form");form.elements={reason:{value:""}};form.reset=()=>{};
  get("employee-wfh-filter").value="all";
  const rows=[
    {id:1,display_name:"TEST EMPLOYEE",start_date:"2026-12-23",end_date:"2026-12-29",dates:["2026-12-23","2026-12-29"],created_at:"2026-12-21 10:00:00",reason:"Report",status:"pending",can_cancel:true},
    {id:2,display_name:"TEST EMPLOYEE",start_date:"2026-12-28",end_date:"2026-12-28",dates:["2026-12-28"],created_at:"2026-12-21 10:00:00",reason:"Report",status:"approved",review_note:"Confirmed"}
  ];
  const calls=[],feedback=[],context=vm.createContext({document:{getElementById:get,createElement:element},window:{},Date,Intl,queueMicrotask});
  context.window.filingMenuButton=(...args)=>{const n=element("button");n.className="profile-more aja-filing-action";n.onclick=()=>context.window.NcscWfhFilings.openEmployeeDetails(args.at(-1));return n;};
  context.window.armPreviewCancellation=(button,ref)=>{if(button.dataset.confirm===ref)return true;button.dataset.confirm=ref;return false;};
  context.window.resetPreviewCancellation=button=>delete button.dataset.confirm;
  context.window.beginActionFeedback=(button,loading,success)=>{feedback.push(loading);return {success:async()=>feedback.push(success),reset(){}}};
  vm.runInContext(src("static/filing-display.js"),context);
  vm.runInContext(src("static/wfh-filings.js"),context);
  context.window.NcscWfhFilings.enterEmployee("wfh-history",async(path,payload)=>{
    calls.push(path);if(payload){rows[0].status="cancelled";rows[0].can_cancel=false;}return {requests:rows};
  },{name:"TEST EMPLOYEE"},()=>{},()=>{});
  await new Promise(setImmediate);
  const table=get("employee-wfh-rows"),open=i=>table.children[i].children[6].children[0].onclick();
  open(0);
  assert.equal(get("wfh-employee-dialog").open,true);
  assert.equal(get("wfh-detail-status").textContent,"Pending approval");
  assert.equal(get("wfh-employee-details").children[2].children[1].textContent,"Dec 23, 29, 2026");
  assert.equal(table.children[0].children[6].children[0].className,"profile-more aja-filing-action");
  await get("wfh-detail-cancel").onclick();assert(!calls.includes("wfh/requests/1/cancel"));
  await get("wfh-detail-cancel").onclick();
  assert(calls.includes("wfh/requests/1/cancel"));
  assert.deepEqual(feedback,["Cancelling…","Cancelled"]);
  assert.equal(table.children[0].children[5].children[0].textContent,"Cancelled");
  open(1);
  assert.equal(get("wfh-detail-status").textContent,"Approved");
  assert.equal(get("wfh-detail-review-note").textContent,"Confirmed");
  assert.equal(get("wfh-detail-actions").hidden,true);
});

test("WFH submit uses the existing action feedback and directly files the selected dates",async()=>{
  const nodes=new Map(),get=id=>{if(id==="hr-wfh-review")return null;if(!nodes.has(id))nodes.set(id,element());return nodes.get(id);};
  const form=get("wfh-form");form.elements={reason:{value:"Report"}};form.reset=()=>{form.elements.reason.value="";};
  const calls=[],feedback=[],navigations=[],context=vm.createContext({document:{getElementById:get,createElement:element},window:{},Date,Intl,queueMicrotask});
  context.window.beginActionFeedback=(id,loading,success)=>{feedback.push([id,loading]);return {success:async()=>feedback.push(success),reset(){}}};
  vm.runInContext(src("static/filing-display.js"),context);vm.runInContext(src("static/wfh-filings.js"),context);
  context.window.NcscWfhFilings.enterEmployee("wfh-file",async(path,payload)=>{calls.push([path,payload]);return {requests:[]};},{name:"Employee"},page=>navigations.push(page),()=>{});
  context.window.NcscWfhFilings.commitDates(["2026-12-23","2026-12-29"],"multiple");
  assert.equal(get("wfh-submit").disabled,false);
  await form.onsubmit({preventDefault(){}});
  assert.equal(calls[1][0],"wfh/requests");assert.deepEqual(Array.from(calls[1][1].dates),["2026-12-23","2026-12-29"]);assert.deepEqual(feedback,[["wfh-submit","Submitting…"],"Submitted"]);assert.deepEqual(navigations,["wfh-history"]);
});
test("HR WFH cancellation uses verified cancellation endpoint and shared status",async()=>{
  const nodes=new Map(),get=id=>{if(id==="wfh-form"||id==="wfh-employee-dialog")return null;if(!nodes.has(id))nodes.set(id,element());return nodes.get(id);};
  get("hr-wfh-filter").value="all";
  const row={id:7,display_name:"Employee",start_date:"2026-12-23",end_date:"2026-12-23",dates:["2026-12-23"],created_at:"2026-12-21 08:00:00",reason:"Report",status:"cancellation_pending",cancellation_request:{id:3,reason:"Unused",decision:"pending",requested_at:"2026-12-21 09:00:00",deadline:"2026-12-28T09:00:00+00:00"}};
  const calls=[],context=vm.createContext({document:{getElementById:get,createElement:element},window:{},Intl,Date});
  vm.runInContext(src("static/filing-display.js"),context);vm.runInContext(src("static/wfh-filings.js"),context);
  await context.window.NcscWfhFilings.enterAdmin(async(url,options)=>{if(options?.method==="POST"){calls.push([url,JSON.parse(options.body)]);row.status="cancelled";}return {requests:[row]};},()=>{},()=>true);
  get("hr-wfh-rows").children[0].children[7].children[0].onclick();
  assert.equal(get("hr-wfh-confirm-wrap").hidden,false);assert.equal(get("hr-wfh-approve").disabled,true);
  await get("hr-wfh-approve").onclick();assert.equal(calls.length,0);
  get("hr-wfh-confirm").checked=true;get("hr-wfh-confirm").onchange();
  await get("hr-wfh-approve").onclick();assert.equal(calls[0][0],"/api/wfh/requests/7/cancellation-review");assert.equal(calls[0][1].verified_no_activity,true);assert.equal(calls[0][1].request_id,3);
});

test("Remote attendance has shared KPI cards, upcoming dates, and a private history table",async()=>{
  const nodes=new Map(),get=id=>{if(id==="hr-wfh-review")return null;if(!nodes.has(id))nodes.set(id,element());return nodes.get(id);};
  const form=get("wfh-form");form.elements={reason:{value:""}};form.reset=()=>{};
  const calls=[],context=vm.createContext({document:{getElementById:get,createElement:element},window:{renderFilingSummaryDates(n,labels){n.replaceChildren(...labels.map(v=>({textContent:v})));}},Date,Intl,queueMicrotask});
  vm.runInContext(src("static/filing-display.js"),context);vm.runInContext(src("static/wfh-filings.js"),context);
  context.window.NcscWfhFilings.enterEmployee("wfh",async(path)=>{calls.push(path);return {date:"2026-12-21",authorized:true,entries:{am_in:"2026-12-21 08:00:00"},allowed_slots:["am_out"],upcoming_dates:["2026-12-23"],history:[{date:"2026-12-21",entries:{am_in:"2026-12-21 08:00:00"}}]};},{name:"Employee"},()=>{},()=>{});
  await new Promise(setImmediate);
  assert.deepEqual(calls,["wfh/attendance"]);
  const cards=get("wfh-clock-grid").children.map(x=>x.children[0]);
  assert.equal(cards.length,4);assert.equal(cards[0].className,"live-kpi kpi-in");assert.equal(cards[0].disabled,true);assert.equal(cards[1].disabled,false);
  assert.equal(cards[0].children[1].children[1].textContent,"08:00:00");
  assert.equal(get("wfh-upcoming-dates").children[0].textContent,"Dec 23, 2026");
  assert.deepEqual(get("wfh-attendance-rows").children[0].children.map(x=>x.textContent),["Dec 21, 2026","08:00:00","—","—","—"]);
  assert(!src("employee.html").includes('id="wfh-attendance-refresh"'));
  assert(!src("employee.html").includes('id="wfh-go-file"'));
});
