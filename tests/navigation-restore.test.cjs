const {test}=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const path=require('node:path');
const vm=require('node:vm');
const source=fs.readFileSync(path.join(__dirname,'../app/static/app.js'),'utf8');
const excerpt=(from,to)=>source.slice(source.indexOf(from),source.indexOf(to,source.indexOf(from)));
const code=excerpt("const workspaceLocationKey=","function showLogin()")+excerpt("async function showApp(","function cancelRegisterSearch()")+excerpt("async function openEmployee(","// One moving selection surface");
function harness(saved=null){
  const nodes=new Map(),storage=new Map(),calls=[];
  const el=id=>{
    if(!nodes.has(id))nodes.set(id,{value:'',scrollTop:0,open:false,hidden:false,dataset:{},classList:{add(){},remove(){},toggle(){}},setAttribute(){},removeAttribute(){},querySelector:()=>el(id+'-table'),options:[]});
    return nodes.get(id);
  };
  if(saved)storage.set('ncsc-workspace-location-v1',JSON.stringify(saved));
  const sessionStorage={getItem:k=>storage.get(k)||null,setItem:(k,v)=>storage.set(k,v),removeItem:k=>storage.delete(k)};
  const context=vm.createContext({
    session:{username:'qa',role:'admin',payroll_access:true},
    currentPage:'overview',selectedEmployee:null,activeDtr:null,selectedName:'',selectedDepartment:'',
    profileArchived:false,profileCategory:'All',adminAjaArchived:false,adminTravelArchived:false,
    adminAjaRows:[],adminTravelRows:[],adminAjaFilterControl:null,adminTravelSelection:null,
    adminTravelBulkBusy:false,registerReady:false,lastEmployeeRows:[],liveFilter:'all',
    titles:{employees:'Employee Attendance',profiles:'Employees',payroll:'Payroll',staff:'Biometric',activities:'AJA','travel-orders':'Travel','leave-management':'Leave','work-calendar':'Calendar'},
    window:{sessionStorage,history:{replaceState(){}}},document:{querySelector:()=>el('nav'),querySelectorAll:()=>[]},
    $:el,currentMonth:()=> '2026-12',setAttendanceMonth:(id,value)=>{el(id).value=value;},
    toast:(message)=>calls.push(['toast',message]),updateProfileArchiveNavigation(){},stopAdminAjaRefresh(){},closeAdminAjaFilter(){},
    closeProfileMenu(){},closeNewProfiles(){},cancelRegisterSearch(){},stopDeviceRefresh(){},stopAttendanceRefresh(){},startAttendanceRefresh(){},startDeviceRefresh(){},startAdminAjaRefresh(){},
    renderRegister(){},loadRegister:async()=>{calls.push(['register']);},loadProfiles:async()=>{calls.push(['profiles']);},loadDevice:async()=>{calls.push(['staff']);},loadAdminAja:async()=>{},loadAdminTravel:async()=>{},
    profileDirectoryName:()=>'',departmentLabel:()=>'',categoryBadge:()=>'',
    loadDetail:async()=>{calls.push(['detail',context.selectedEmployee,el('detail-month').value]);context.activeDtr={employee_code:context.selectedEmployee};return true;},
    openDtrFormPreview:()=>{el('dtr-preview-dialog').open=true;calls.push(['dtr']);},renderDtrPreview(){},
    renderAdminAja(){},openAdminAjaDocument:async()=>{},openAdminTravel(){},
  });
  vm.runInContext(code,context);
  return {context,el,calls,run:script=>vm.runInContext(script,context),storage};
}
test('refresh returns directly to the same employee and historical reporting month without reloading the register first',async()=>{
  const first=harness();
  await first.run("showApp()");
  first.el('register-month').value='2026-10';
  await first.run("openEmployee('025')");
  first.el('daily-table-wrap').scrollTop=470;
  first.run("rememberWorkspaceLocation()");
  const saved=JSON.parse(first.storage.get('ncsc-workspace-location-v1'));
  const fresh=harness(saved);
  await fresh.run("showApp({restore:true})");
  assert.equal(fresh.context.currentPage,'employees');
  assert.equal(fresh.context.selectedEmployee,'025');
  assert.equal(fresh.el('detail-month').value,'2026-10');
  assert.equal(fresh.el('daily-table-wrap').scrollTop,470);
  assert.deepEqual(fresh.calls,[['detail','025','2026-10']]);
});
test('refresh retains the selected module and does not restore another account or unauthorized payroll access',async()=>{
  const saved={username:'qa',role:'admin',page:'staff',mainScroll:42};
  const fresh=harness(saved);await fresh.run("showApp({restore:true})");
  assert.equal(fresh.context.currentPage,'staff');
  assert.deepEqual(fresh.calls,[['staff']]);
  const different=harness(saved);different.context.session.username='other';
  await different.run("showApp({restore:true})");
  assert.equal(different.context.currentPage,'employees');
  const denied=harness({...saved,page:'payroll'});denied.context.session.payroll_access=false;
  await denied.run("showApp({restore:true})");
  assert.equal(denied.context.currentPage,'employees');
});
test('refresh passes only navigation choices into archived payroll and leaves storage cleared on sign-out or fresh sign-in',async()=>{
  const saved={username:'qa',role:'admin',page:'payroll',payroll:{year:'2026',source:'archive-id',employee:'025',slip:true}};
  const fresh=harness(saved);
  let passed;
  fresh.context.window.NcscPayroll={enter:async value=>{passed=value;},reset(){}};
  await fresh.run("showApp({restore:true})");
  assert.equal(fresh.context.currentPage,'payroll');
  assert.equal(passed.source,'archive-id');
  assert.equal(passed.employee,'025');
  fresh.run("clearWorkspaceLocation()");
  assert.equal(fresh.storage.size,0);
  const restarted=harness(saved);
  await restarted.run("showApp()");
  assert.equal(restarted.context.currentPage,'employees');
  assert.equal(restarted.storage.size,0);
});
test('active offset or DTR preview restoration is invoked only after the employee data is loaded',async()=>{
  const base={username:'qa',role:'admin',page:'employees',employee:'025',registerMonth:'2026-11',detailMonth:'2026-11'};
  const offset=harness({...base,offset:{step:'report',policy:{employee_code:'025'}}});
  offset.context.window.NcscInsights={enable(){},navigation(){},restoreNavigation:async state=>{assert.equal(offset.context.activeDtr.employee_code,'025');offset.calls.push(['offset',state.step]);}};
  await offset.run("showApp({restore:true})");
  assert.deepEqual(offset.calls,[['detail','025','2026-11'],['offset','report']]);
  const dtr=harness({...base,dtr:{paper:'folio',period:'second'}});
  await dtr.run("showApp({restore:true})");
  assert.equal(dtr.el('dtr-preview-paper').value,'folio');
  assert.equal(dtr.el('dtr-preview-period').value,'second');
  assert.deepEqual(dtr.calls,[['detail','025','2026-11'],['dtr']]);
});
