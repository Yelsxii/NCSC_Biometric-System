const {test}=require("node:test");
const assert=require("node:assert/strict");
const fs=require("node:fs");
const path=require("node:path");
const vm=require("node:vm");
const src=file=>fs.readFileSync(path.join(__dirname,"../app",file),"utf8");
function element(tag="div"){
  return {tag,children:[],dataset:{},attributes:{},value:"",hidden:false,disabled:false,textContent:"",open:false,
    classList:{toggle(){}},append(...nodes){this.children.push(...nodes)},replaceChildren(...nodes){this.children=nodes},
    setAttribute(k,v){this.attributes[k]=v},addEventListener(){},focus(){},showModal(){this.open=true},close(){this.open=false},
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
  const requests=[{id:7,display_name:"TEST EMPLOYEE",start_date:"2026-12-22",end_date:"2026-12-23",created_at:"2026-12-21 08:00:00",reason:"Report",status:"pending"}];
  const calls=[];
  const context=vm.createContext({document:{getElementById:get,createElement:element},window:{},Intl,Date});
  vm.runInContext(src("static/wfh-filings.js"),context);
  const api=async(url,options)=>{calls.push(url);if(options?.method==="POST"){requests[0].status=JSON.parse(options.body).action;return {ok:true};}return {requests};};
  await context.window.NcscWfhFilings.enterAdmin(api,()=>{},()=>true);
  const body=get("hr-wfh-rows");
  assert.equal(body.children.length,1);assert.equal(body.children[0].children[6].children[0].textContent,"Pending approval");
  body.children[0].children[7].children[0].onclick();
  assert.equal(get("hr-wfh-review").open,true);
  await get("hr-wfh-approve").onclick();
  assert.deepEqual(calls,["/api/wfh/requests","/api/wfh/requests/7/review","/api/wfh/requests"]);
  assert.equal(body.children[0].children[6].children[0].textContent,"Approved");
  assert.equal(get("hr-wfh-review").open,false);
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
