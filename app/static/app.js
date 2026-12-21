'use strict';
/* NCSC records-first UI. All information comes from authenticated same-origin APIs. */
const $ = id => document.getElementById(id);
const esc = value => String(value ?? '').replace(/[&<>"']/g, c => ({
  '&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'
}[c]));
// Preserve DOM nodes if a live refresh produces identical markup.
const renderedMarkup = new WeakMap();
function setHtmlIfChanged(el, markup){
  const previous=renderedMarkup.get(el);
  if(previous && previous.markup===markup && previous.first===el.firstChild)return false;
  el.innerHTML=markup;
  renderedMarkup.set(el,{markup,first:el.firstChild});
  return true;
}
function setTextIfChanged(el,value){
  if(el.textContent!==value)el.textContent=value;
}
function setAttrIfChanged(el,name,value){
  if(el.getAttribute(name)!==value)el.setAttribute(name,value);
}
let session = null;
let currentPage = 'overview';
let selectedEmployee = null;
let selectedName = '';
let selectedDepartment = '';
let activeDtr = null;
let lastEmployeeRows = [];
let registerReady = false;
let registerInFlight = null;
let liveFilter = 'all';
let registerLiveAsOf = '';
let toastTimer = null;
let requestSerial = 0;
let rosterPreviewOkay = false;
let usbPreviewOkay = false;
let connectorReadPending = false;
const PROFILE_BATCH_SIZE = 50;
let profileCategory = 'All';
let profileRequest = 0;
let profileRows = null;
let profileArchived = false;
let profileMenuTrigger = null;
let profileMenuRow = null;
let profileArchiveBusy = false;
let profileArchiveContext = null;
const profileUndoNotices = new Map();
let profileSummary = null;
let profileFormToken = 0;
let profileShortcutBusy = false;
let profileEditing = null;
let profileVersion = null;
let profileSyncAuthorized = true;
let profileLockedCode = null;
let profileBaseline = null;
let profileSaving = false;
const profileSelectControls = new Map();
let profileReturn = null;
let detailRequest = 0;
let dayReviewContext = null;
let attendanceRefreshTimer = null;
let attendanceRefreshEpoch = 0;
const DEVICE_REFRESH_MS = 1000;
let deviceRefreshTimer = null;
let deviceRefreshEpoch = 0;
let deviceStatusRequest = null;
let deviceStatusController = null;
let workCodeRows = [];
const titles = {
  employees:'Employee Attendance',
  profiles:'Employees',
  activities:'AJA / Official Business',
  'travel-orders':'Travel Orders',
  'leave-management':'Leave Management',
  'work-calendar':'Work Calendar',
  'wfh-filings':'Work from Home',
  'payroll':'Payroll & Payslips',
  staff:'Biometric Management'
};
let activityRequest = 0;
const currentMonth = () => {
  const parts = new Intl.DateTimeFormat('en-CA',{timeZone:'Asia/Manila',year:'numeric',month:'2-digit'})
    .formatToParts(new Date());
  return parts.find(x=>x.type==='year').value + '-' + parts.find(x=>x.type==='month').value;
};

function dismissToast(){
  const node=$('toast');
  clearTimeout(toastTimer);
  if(node.classList.contains('hidden')||node.classList.contains('toast-leaving'))return;
  node.classList.add('toast-leaving');
  toastTimer=setTimeout(()=>{node.classList.add('hidden');node.classList.remove('toast-leaving');},200);
}
function toast(message, error=false) {
  const node=$('toast');
  clearTimeout(toastTimer);
  node.className='toast hidden';
  $('toast-message').textContent=String(message??'');
  node.dataset.tone=error?'error':'success';
  void node.offsetWidth;
  node.classList.remove('hidden');
  toastTimer=setTimeout(dismissToast,error?7000:4500);
}
async function api(path,options={}) {
  const headers = new Headers(options.headers||{});
  if (session?.csrf && options.method && options.method.toUpperCase()!=='GET')
    headers.set('X-CSRF-Token',session.csrf);
  if (options.body && !(options.body instanceof FormData)) headers.set('Content-Type','application/json');
  const response = await fetch(path,{credentials:'same-origin',...options,headers});
  const data = await response.json().catch(()=>({}));
  if (!response.ok) {
    if (response.status===401 && !path.endsWith('/login')) {session=null;showLogin();}
    const detail = Array.isArray(data.detail) ? data.detail.map(x=>x.msg).join('; ') : data.detail;
    throw new Error(String(detail||'Request failed ('+response.status+')'));
  }
  return data;
}
// Navigation only: tab-scoped, account-bound, never cache records, documents or credentials.
const workspaceLocationKey='ncsc-workspace-location-v1';
let restoringWorkspace=false;
const validWorkspaceMonth=value=>typeof value==='string'&&/^\d{4}-(0[1-9]|1[0-2])$/.test(value);
const workspacePageAllowed=page=>!!session&&Object.hasOwn(titles,page)&&
  (!['activities','travel-orders','leave-management','work-calendar','wfh-filings','payroll'].includes(page)||session.role==='admin')&&
  (page!=='payroll'||!!session.payroll_access);
function clearWorkspaceLocation(){try{window.sessionStorage.removeItem(workspaceLocationKey);}catch(_){}}
function readWorkspaceLocation(){
  try{
    const saved=JSON.parse(window.sessionStorage.getItem(workspaceLocationKey)||'null');
    return saved&&saved.username===session?.username&&saved.role===session?.role&&workspacePageAllowed(saved.page)?saved:null;
  }catch(_){return null;}
}
const workspaceScroll=value=>Number.isFinite(value)?Math.max(0,Math.min(value,1e7)):0;
function rememberWorkspaceLocation(){
  if(restoringWorkspace||!session?.username||!workspacePageAllowed(currentPage))return;
  try{
    const state={username:session.username,role:session.role,page:currentPage,mainScroll:$('main-content').scrollTop};
    if(currentPage==='employees'){
      Object.assign(state,{employee:selectedEmployee,registerMonth:$('register-month').value,detailMonth:$('detail-month').value,
        filter:liveFilter,search:$('employee-search').value,tableScroll:selectedEmployee?$('daily-table-wrap').scrollTop:$('attendance-register-panel').querySelector('.table-wrap').scrollTop});
      if(selectedEmployee&&$('dtr-preview-dialog').open)state.dtr={period:$('dtr-preview-period').value,paper:$('dtr-preview-paper').value};
      else if(selectedEmployee)state.offset=window.NcscInsights?.captureNavigation();
    }else if(currentPage==='profiles'){
      Object.assign(state,{archived:profileArchived,category:profileCategory,search:$('profile-search').value,tableScroll:$('employee-profile-panel').querySelector('.table-wrap').scrollTop});
    }else if(currentPage==='payroll')state.payroll=window.NcscPayroll?.captureNavigation();
    else if(currentPage==='leave-management')state.leave=window.NcscLeave?.captureNavigation();
    else if(currentPage==='work-calendar')state.calendar=window.NcscWorkCalendar?.captureNavigation();
    else if(currentPage==='activities')Object.assign(state,{archived:adminAjaArchived,search:$('admin-aja-search').value,filter:$('admin-aja-status-filter').value,reference:$('admin-aja-preview-dialog').open?adminAjaReview?.reference:null});
    else if(currentPage==='travel-orders')Object.assign(state,{archived:adminTravelArchived,search:$('admin-travel-search').value,filter:$('admin-travel-filter').value,reference:$('admin-travel-dialog').open?adminTravelSelected?.reference:null});
    if(['activities','travel-orders','leave-management'].includes(currentPage))state.listScroll=document.querySelector('[data-view="'+currentPage+'"] .table-wrap')?.scrollTop;
    window.sessionStorage.setItem(workspaceLocationKey,JSON.stringify(state));
  }catch(_){/* Storage blocked or unavailable: normal navigation still works. */}
}
function showLogin(){
  window.NcscWfhFilings?.leaveAdmin();
  clearWorkspaceLocation();
  window.NcscInsights?.reset();
  window.NcscPayroll?.reset();
  window.NcscWorkCalendar?.reset();
  window.NcscLeave?.reset();
  resetAdminTravel();resetAdminAja();
  closeProfileMenu();closeNewProfiles();profileArchived=false;profileArchiveBusy=false;profileArchiveContext=null;
  clearProfileUndoNotices();
  stopDeviceRefresh();
  stopAttendanceRefresh();
  cancelRegisterSearch();registerReady=false;lastEmployeeRows=[];registerLiveAsOf='';
  profileRequest++;profileRows=null;profileSummary=null;
  selectedEmployee=null;activeDtr=null;dayReviewContext=null;detailRequest++;
  document.querySelectorAll('dialog[open]').forEach(dialog=>dialog.close());
  $('login-view').classList.remove('hidden');
  $('workspace').classList.add('hidden');
  $('login-password').value='';
  $('login-password').type='password';
  $('toggle-password').setAttribute('aria-pressed','false');
  $('login-username').focus();
}
async function showApp({restore=false}={}){
  const saved=restore?readWorkspaceLocation():null;
  if(!saved)clearWorkspaceLocation();
  const account=session;
  $('login-view').classList.add('hidden');
  $('workspace').classList.remove('hidden');
  const canWrite=session.role==='admin';
  document.querySelector('[data-page="activities"]').hidden=!canWrite;
  document.querySelector('[data-page="travel-orders"]').hidden=!canWrite;
  document.querySelector('[data-page="leave-management"]').hidden=!canWrite;
  document.querySelector('[data-page="work-calendar"]').hidden=!canWrite;
  document.querySelector('[data-page="wfh-filings"]').hidden=!canWrite;
  const payrollNav=document.querySelector('[data-page="payroll"]');
  payrollNav.hidden=!canWrite||!session.payroll_access;
  payrollNav.dataset.tooltip="Payroll & Payslips";
  document.querySelectorAll('#usb-form button,#roster-form button')
    .forEach(el=>el.disabled=!canWrite);
  $('open-attendance-import').disabled=!canWrite;
  $('open-user-import').disabled=!canWrite;
  if(saved?.page==='profiles'){
    profileArchived=canWrite&&saved.archived===true;
    profileCategory=[...document.querySelectorAll('[data-profile-category]')].some(el=>el.dataset.profileCategory===saved.category)?saved.category:'All';
    $('profile-search').value=typeof saved.search==='string'?saved.search.slice(0,300):'';
  }
  updateProfileArchiveNavigation();
  setAttendanceMonth('register-month',validWorkspaceMonth(saved?.registerMonth)?saved.registerMonth:currentMonth());
  setAttendanceMonth('detail-month',validWorkspaceMonth(saved?.detailMonth)?saved.detailMonth:currentMonth());
  restoringWorkspace=!!saved;
  try{
    await navigate(saved?.page||'employees',saved);
    if(saved&&session===account&&currentPage===saved.page){
      $('main-content').scrollTop=workspaceScroll(saved.mainScroll);
      if(['activities','travel-orders','leave-management'].includes(currentPage)){const list=document.querySelector('[data-view="'+currentPage+'"] .table-wrap');if(list)list.scrollTop=workspaceScroll(saved.listScroll);}
      if(currentPage==='employees'&&selectedEmployee===saved.employee){
        const table=selectedEmployee?$('daily-table-wrap'):$('attendance-register-panel').querySelector('.table-wrap');
        table.scrollTop=workspaceScroll(saved.tableScroll);
        if(selectedEmployee&&activeDtr?.employee_code===selectedEmployee){
          if(saved.dtr){
            if(['a4','folio'].includes(saved.dtr.paper))$('dtr-preview-paper').value=saved.dtr.paper;
            openDtrFormPreview(false);
            if(['second','month'].includes(saved.dtr.period)&&$('dtr-preview-dialog').open){$('dtr-preview-period').value=saved.dtr.period;renderDtrPreview();}
          }else if(saved.offset)await window.NcscInsights?.restoreNavigation(saved.offset);
        }
      }else if(currentPage==='profiles')$('employee-profile-panel').querySelector('.table-wrap').scrollTop=workspaceScroll(saved.tableScroll);
      else if(currentPage==='activities'){
        const filter=$('admin-aja-status-filter');
        if([...filter.options].some(o=>o.value===saved.filter))filter.value=saved.filter;
        adminAjaFilterControl?.refresh();renderAdminAja();
        if(typeof saved.reference==='string'&&adminAjaRows.some(row=>row.reference===saved.reference))await openAdminAjaDocument(saved.reference,account,false);
      }else if(currentPage==='travel-orders'){
        const row=adminTravelRows.find(r=>r.reference===saved.reference);if(row)openAdminTravel(row,false);
      }
    }
  }catch(error){if(session===account)toast(error.message||'Unable to restore the previous view.',true);}
  finally{restoringWorkspace=false;}
}
function navigate(page,restored=null){
  if(window.NcscLeave?.busy()||adminTravelBulkBusy||window.NcscWorkCalendar?.busy())return;
  window.NcscLeave?.enter(page, true);
  if (!session || !Object.hasOwn(titles,page) || (['activities','travel-orders','leave-management','work-calendar','wfh-filings'].includes(page)&&session.role!=='admin')) return;
  if(page==="payroll"&&(session.role!=="admin"||!session.payroll_access)){
    toast("Payroll access requires a Regional Admin account.",true);
    return;
  }
  if(page!=="payroll")window.NcscPayroll?.reset();
  if(page!=="work-calendar"||currentPage==="work-calendar")window.NcscWorkCalendar?.reset();
  stopAdminAjaRefresh();closeAdminAjaFilter();adminWfhFilterControl?.close();
  closeProfileMenu();closeNewProfiles();
  cancelRegisterSearch();
  stopDeviceRefresh();
  stopAttendanceRefresh();
  if(page!=="wfh-filings")window.NcscWfhFilings?.leaveAdmin();
  currentPage=page;
  window.NcscInsights?.navigation();
  liveFilter='all';
  $('back-to-register').classList.add('hidden');
  document.querySelectorAll('[data-view]').forEach(node=>node.classList.toggle('hidden',node.dataset.view!==page));
  document.querySelectorAll('[data-page]').forEach(node=>{
    node.classList.toggle('active',node.dataset.page===page);
    if (node.dataset.page===page) node.setAttribute('aria-current','page');
    else node.removeAttribute('aria-current');
  });
  $('section-name').textContent=titles[page];
  document.title=titles[page]+' | NCSC Records';
  window.history.replaceState(null,'','#'+page);
  if (page==='employees') {
    $('employee-detail').classList.add('hidden');
    $('attendance-register-panel').classList.remove('hidden');
    selectedEmployee=null;activeDtr=null;
    if(restored){
      liveFilter=[...document.querySelectorAll('[data-live-filter]')].some(el=>el.dataset.liveFilter===restored.filter)?restored.filter:'all';
      $('employee-search').value=typeof restored.search==='string'?restored.search.slice(0,300):'';
    }
    if(registerReady)renderRegister();
    startAttendanceRefresh();
    if(typeof restored?.employee==='string'&&restored.employee.length<=128&&restored.employee)return openEmployee(restored.employee,{month:$('detail-month').value});
    return loadRegister();
  }
  if (page==='profiles') {startAttendanceRefresh();return loadProfiles();}
  if (page==='activities') {if(restored){adminAjaArchived=restored.archived===true;$('admin-aja-search').value=String(restored.search||'').slice(0,300);}startAdminAjaRefresh();return loadAdminAja();}
  if (page==='travel-orders') {if(restored){adminTravelArchived=restored.archived===true;$('admin-travel-search').value=String(restored.search||'').slice(0,300);const filter=$('admin-travel-filter');if([...filter.options].some(o=>o.value===restored.filter))filter.value=restored.filter;}adminTravelSelection?.reset();return loadAdminTravel();}
  if (page==='leave-management') return window.NcscLeave?.enter(page,false,restored?.leave);
  if (page==='wfh-filings') return window.NcscWfhFilings?.enterAdmin(api,toast,()=>currentPage==='wfh-filings'&&session?.role==='admin');
  if (page==='work-calendar') return window.NcscWorkCalendar?.load(validWorkspaceMonth(restored?.calendar?.month)?restored.calendar.month:undefined);
  if (page==='payroll') return window.NcscPayroll?.enter(restored?.payroll);
  if (page==='staff') {startDeviceRefresh();return loadDevice();}
}
function cancelRegisterSearch(){requestSerial++;registerInFlight?.controller.abort();registerInFlight=null;}
function updateRegisterSearchControl(){$('clear-employee-search').hidden=!$('employee-search').value;}
function applyRegisterFilters(){
  updateRegisterSearchControl();
  if(!session||currentPage!=='employees'||selectedEmployee)return;
  if(registerReady)renderRegister();
}
function registerDate(){
  const parts=new Intl.DateTimeFormat('en-CA',{timeZone:'Asia/Manila',year:'numeric',month:'2-digit',day:'2-digit'}).formatToParts(new Date());
  return ['year','month','day'].map(key=>parts.find(p=>p.type===key).value).join('-');
}
async function loadRegister({quiet=false}={}){
  updateRegisterSearchControl();
  if(!session||currentPage!=='employees'||selectedEmployee)return;
  const account=session;
  const month=$('register-month').value||currentMonth();
  if(registerInFlight&&registerInFlight.account===account&&registerInFlight.serial===requestSerial&&registerInFlight.month===month)return;
  registerInFlight?.controller.abort();
  const serial=++requestSerial,controller=new AbortController();
  const job={account,serial,month,controller};registerInFlight=job;
  const valid=()=>serial===requestSerial&&session===account&&currentPage==='employees'&&!selectedEmployee&&month===($('register-month').value||currentMonth());
  if(registerLiveAsOf&&registerLiveAsOf.slice(0,10)!==registerDate()){
    lastEmployeeRows=lastEmployeeRows.map(({live,...row})=>row);registerLiveAsOf='';
    if(registerReady)renderRegister();
  }
  try{
    const getRegister=live=>api('/api/employee-register?'+new URLSearchParams({month,live:String(live)}),{signal:controller.signal,cache:'no-store'});
    // First visit: render the lightweight directory before resolving today's evidence.
    // Later visits and periodic refreshes keep the existing rows visible.
    if(!registerReady){
      $('register-rows').innerHTML='<tr><td colspan="6" class="table-empty">Loading employees…</td></tr>';
      const directory=await getRegister(false);
      if(!valid())return;
      lastEmployeeRows=directory.items;registerReady=true;renderRegister();
    }
    if(!registerLiveAsOf){
      $('live-refresh-note').textContent='Updating live status…';$('live-refresh-note').hidden=false;
    }
    const result=await getRegister(true);
    if(!valid())return;
    lastEmployeeRows=result.items;registerReady=true;
    registerLiveAsOf=result.live_as_of||'';
    $('live-refresh-note').hidden=true;renderRegister();
    return true;
  }catch(error){
    if(!valid()||controller.signal.aborted)return;
    $('live-refresh-note').textContent=registerLiveAsOf?'Showing last available status after refresh failure':'Attendance refresh failed';$('live-refresh-note').hidden=false;
    if(!registerReady)$('register-rows').innerHTML='<tr><td colspan="6" class="table-empty">Unable to load employee attendance.</td></tr>';
    if(!quiet&&!registerReady)toast(error.message,true);
  }finally{
    if(registerInFlight===job)registerInFlight=null;
  }
}
// Presentation only: preserve known abbreviations and Roman regional numbers.
function displayTitle(value){
  const acronyms=new Set(['NCSC','AJA','AM','PM','HR','HRD','HRIS','HRMO','AFS','ORD','OPS','OPD','IT','ICT','GIP','COS','OJT','DTR','PDO','RO','TO','CSC','DOLE','DSWD','DBM','COA','BAC','GAD']);
  return String(value??'').replace(/\p{L}+/gu,word=>{
    const upper=word.toUpperCase();
    if(acronyms.has(upper)||/^(?:I|II|III|IV|V|VI|VII|VIII|IX|X|XI|XII|XIII|XIV|XV|XVI|XVII|XVIII)$/.test(upper))return upper;
    return word.charAt(0).toUpperCase()+word.slice(1).toLowerCase();
  });
}
function categoryBadge(value){
  const kind={COS:'cos',Permanent:'permanent',GIP:'gip',OJT:'ojt'}[value];
  return '<span class="tag employment-chip tag-'+(kind||'neutral')+'">'+esc(value||'Not Set')+'</span>';
}
function departmentParts(value){
  const raw=String(value||'').trim();
  const official={OPS:'Operations Division',AFS:'Administrative and Finance Section',ORD:'Office of the Regional Director'};
  const suffix=raw.match(/\s*\((OPS|AFS|ORD)\)\s*$/i);
  const key=(suffix?.[1]||raw).toUpperCase();
  const code=Object.keys(official).find(k=>k===key||official[k].toLowerCase()===raw.toLowerCase());
  return code?{name:official[code],code}:{name:raw?displayTitle(raw):'—',code:''};
}
function departmentLabel(value){
  return departmentParts(value).name;
}
function departmentCell(value){
  return '<span class="department-display"><span class="department-name">'+esc(departmentLabel(value))+'</span></span>';
}
function employeeCell(row){
  const name=row.display_name||'Name not synchronized';
  const source='';
  return '<div class="employee-cell"><span class="name-avatar" aria-hidden="true">'+esc(name.slice(0,1).toUpperCase())+
    '</span><span><strong>'+esc(name)+'</strong>'+source+(row.position?'<small>'+esc(row.position)+'</small>':'')+'</span></div>';
}
// Initials are derived from the synchronized display name, never a photo.
function registerInitials(value){
  const name=String(value||'').trim();
  if(!name || name.toLowerCase()==='name not synchronized')return '—';
  const words=s=>s.trim().split(/\s+/).filter(Boolean);
  const initial=s=>(s.match(/\p{L}/u)?.[0]||'').toUpperCase();
  const parts=name.split(',');
  const suffix=/^(?:jr|sr|ii|iii|iv|v)\.?$/i;
  if(parts.length>1 && parts[1].trim() && !suffix.test(parts[1].trim())){
    return initial(words(parts[1])[0]||'')+initial(words(parts[0])[0]||'')||'—';
  }
  const tokens=words(parts[0]);
  while(tokens.length>1 && suffix.test(tokens[tokens.length-1]))tokens.pop();
  return (initial(tokens[0]||'')+(tokens.length>1?initial(tokens[tokens.length-1]):''))||'—';
}
function registerNameCell(row){
  const name=profileDirectoryName(row);
  return '<div class="register-identity"><span class="name-avatar" aria-hidden="true">'+esc(registerInitials(name))+
    '</span><strong>'+esc(name)+'</strong></div>';
}
function liveTime(stamp){
    if(!stamp)return '—';
    const match=String(stamp).match(/(\d{2}):(\d{2}):(\d{2})/);
    if(!match)return '—';
    const h=Number(match[1]);
    return String(h%12||12).padStart(2,'0')+':'+match[2]+':'+match[3]+' '+(h<12?'AM':'PM');
}
function liveMatches(row,key){
    const status=row.live?.status||'pending';
    return key==='all'||(key==='other'?['review','offday'].includes(status):status===key);
}
function renderRegister(){
    const q=$('employee-search').value.trim().toLowerCase();
    const rows=lastEmployeeRows.filter(row=>liveMatches(row,liveFilter)&&(!q||[row.employee_code,row.display_name,profileDirectoryName(row),row.first_name,row.middle_name,row.last_name].some(value=>String(value??'').toLowerCase().includes(q))));
    const pending=lastEmployeeRows.some(row=>!row.live);
    document.querySelectorAll('[data-live-count]').forEach(el=>{setTextIfChanged(el,el.dataset.liveCount!=='all'&&pending?'—':String(lastEmployeeRows.filter(row=>liveMatches(row,el.dataset.liveCount)).length));});
    document.querySelectorAll('[data-live-filter]').forEach(el=>setAttrIfChanged(el,'aria-pressed',String(el.dataset.liveFilter===liveFilter)));

    document.querySelectorAll('.live-kpi').forEach(button=>{
      const total=lastEmployeeRows.length;
      const count=lastEmployeeRows.filter(row=>liveMatches(row,button.dataset.liveFilter)).length;
      setAttrIfChanged(button,'aria-label',button.querySelector('small').textContent+': '+(pending&&button.dataset.liveFilter!=='all'?'Updating':count+' of '+total+' employees'));
    });
    
    const total=rows.length;
    setTextIfChanged($('register-count'),total?total+(total===1?' employee':' employees'):'No employees found');
    setHtmlIfChanged($('register-rows'),rows.length?rows.map(row=>
      '<tr>'+
      '<td class="employee-name-cell">'+registerNameCell(row)+'</td>'+
      '<td>'+categoryBadge(row.employment_type)+'</td>'+
      '<td>'+departmentCell(row.department)+'</td>'+
      '<td><span class="live-status live-'+esc(row.live?.status||'pending')+'" title="'+esc(row.live?.reason||'Live status is being updated')+'">'+esc(displayTitle(row.live?.label||'Updating'))+'</span></td>'+
      '<td class="live-last-update'+(row.live?.last_update?' has-update':'')+'" title="'+esc([row.live?.at?liveTime(row.live.at):'',row.live?.reason||''].filter(Boolean).join(' · '))+'">'+esc(row.live?.last_update==='Scan received'&&row.live?.at?'Scan received '+liveTime(row.live.at):row.live?.last_update||'—')+'</td>'+
      '<td class="directory-action-cell"><button type="button" class="button primary row-action" data-employee="'+esc(row.employee_code)+'" aria-label="View attendance: '+esc(profileDirectoryName(row))+'">View attendance</button></td>'+
      '</tr>'
    ).join(''):'<tr><td colspan="6" class="table-empty">No employees found.</td></tr>');
}
async function openEmployee(code,{month=$('register-month').value}={}){
  if (!code || !session || currentPage!=='employees' || selectedEmployee) return;
  cancelRegisterSearch();
  selectedEmployee=code;
  const row=lastEmployeeRows.find(x=>x.employee_code===code);
  selectedName=profileDirectoryName(row||{});
  selectedDepartment=row?.department||'';
  $('detail-name').textContent=selectedName;
  $('detail-department').textContent=departmentLabel(selectedDepartment);
  $('detail-category').innerHTML=categoryBadge(row?.employment_type);
  setAttendanceMonth('detail-month',validWorkspaceMonth(month)?month:currentMonth());
  $('employee-detail').classList.remove('hidden');
  $('back-to-register').classList.remove('hidden');
  $('attendance-register-panel').classList.add('hidden');
  const loaded=await loadDetail();
  if(currentPage==='employees'&&selectedEmployee===code)$('main-content').scrollTop=0;
  return loaded;
}

// One moving selection surface; resize tracking keeps it aligned after counts,
// responsive wrapping, or the directory being shown again.
let profileTabIndicatorObserver=null;
let profileTabIndicatorFrame=0;
function positionProfileTabIndicator(tabs=document.querySelector('#employee-profile-panel .category-tabs')){
  const active=tabs?.querySelector('.category-tab.active');
  if(!tabs||!active||!tabs.getClientRects().length||!active.offsetWidth){
    if(tabs)tabs.classList.remove('indicator-ready','indicator-animate');
    return;
  }
  const style=getComputedStyle(active);
  tabs.style.setProperty('--profile-indicator-x',active.offsetLeft+'px');
  tabs.style.setProperty('--profile-indicator-y',active.offsetTop+'px');
  tabs.style.setProperty('--profile-indicator-w',active.offsetWidth+'px');
  tabs.style.setProperty('--profile-indicator-h',active.offsetHeight+'px');
  tabs.style.setProperty('--profile-indicator-accent',style.getPropertyValue('--filter-accent').trim());
  tabs.style.setProperty('--profile-indicator-tint',style.getPropertyValue('--filter-hover').trim());
  if(!tabs.classList.contains('indicator-ready')){
    tabs.classList.add('indicator-ready');
    // Commit the initial position before allowing subsequent movement.
    void tabs.offsetWidth;
    tabs.classList.add('indicator-animate');
  }
}
function queueProfileTabIndicator(){
  if(profileTabIndicatorFrame)return;
  profileTabIndicatorFrame=requestAnimationFrame(()=>{
    profileTabIndicatorFrame=0;
    positionProfileTabIndicator();
  });
}
function updateProfileTabs(){
  const tabs=document.querySelector('#employee-profile-panel .category-tabs');
  const buttons=tabs?.querySelectorAll('[data-profile-category]')||[];
  buttons.forEach(node=>{
    const active=node.dataset.profileCategory===profileCategory;
    node.classList.toggle('active',active);node.setAttribute('aria-pressed',String(active));
  });
  if(tabs&&!profileTabIndicatorObserver&&typeof ResizeObserver==='function'){
    profileTabIndicatorObserver=new ResizeObserver(queueProfileTabIndicator);
    profileTabIndicatorObserver.observe(tabs);
    buttons.forEach(node=>profileTabIndicatorObserver.observe(node));
  }
  queueProfileTabIndicator();
}
// Shared directory and attendance presentation. Keep stored full names and
// profile fields intact for editing, identity matching and official documents.
function profileDirectoryName(row){
  const clean=value=>String(value??'').trim().replace(/\s+/g,' ');
  const first=clean(row.first_name),last=clean(row.last_name);
  if(!first||!last){
    const fallback=clean(row.display_name);
    return fallback?fallback.toUpperCase():'Name not synchronized';
  }
  const middle=clean(row.middle_name).match(/\p{L}/u)?.[0];
  const suffix=clean(row.suffix);
  return (last+', '+[first,middle?middle+'.':'',suffix].filter(Boolean).join(' ')).toUpperCase();
}
function closeNewProfiles(restoreFocus=false){
  const panel=$('profile-new-section'),trigger=$('profile-new-trigger');
  if(panel.matches(':popover-open'))panel.hidePopover();
  trigger.setAttribute('aria-expanded','false');
  if(restoreFocus&&!trigger.hidden)trigger.focus({preventScroll:true});
}
function positionNewProfiles(){
  const panel=$('profile-new-section'),trigger=$('profile-new-trigger');
  if(!panel.matches(':popover-open'))return;
  const r=trigger.getBoundingClientRect(),margin=8,gap=7;
  const below=Math.max(0,innerHeight-r.bottom-gap-margin),above=Math.max(0,r.top-gap-margin);
  panel.style.maxHeight='';
  const up=panel.offsetHeight>below&&above>below;
  panel.dataset.direction=up?'up':'down';
  panel.style.maxHeight=Math.max(0,up?above:below)+'px';
  panel.style.left=Math.max(margin,Math.min(r.right-panel.offsetWidth,innerWidth-panel.offsetWidth-margin))+'px';
  panel.style.top=Math.max(margin,up?r.top-gap-panel.offsetHeight:r.bottom+gap)+'px';
}
function toggleNewProfiles(){
  const panel=$('profile-new-section'),trigger=$('profile-new-trigger');
  if(currentPage!=='profiles'||profileArchived||!session)return;
  if(panel.matches(':popover-open')){closeNewProfiles(true);return;}
  closeProfileMenu();panel.showPopover();positionNewProfiles();
  trigger.setAttribute('aria-expanded','true');
  (panel.querySelector('[data-profile-complete]')||$('profile-new-close')).focus({preventScroll:true});
}
function renderNewProfiles(){
  const panel=$('profile-new-section'),list=$('profile-new-list'),trigger=$('profile-new-trigger');
  const pending=profileArchived?[]:(profileRows||[]).filter(row=>!row.profile_complete);
  trigger.hidden=profileArchived;
  if(profileArchived)closeNewProfiles();
  $('profile-new-dot').hidden=!pending.length;
  setTextIfChanged($('profile-new-count'),String(pending.length));
  setAttrIfChanged(trigger,'aria-label','New employees, '+pending.length+' awaiting profile completion');
  trigger.classList.toggle('has-new',pending.length>0);
  const markup=pending.map(row=>{
    const name=profileDirectoryName(row),code=esc(row.employee_code);
    const identity='<span class="profile-new-avatar" aria-hidden="true">'+esc(registerInitials(name))+'</span><span class="profile-new-copy"><strong>'+esc(name)+'</strong><small>Biometric ID: '+code+'</small></span>';
    return '<article class="profile-new-card">'+(session?.role==='admin'?'<button type="button" class="profile-new-entry" data-profile-complete="'+code+'" aria-label="Complete profile for '+esc(name)+'">'+identity+'<svg class="profile-new-chevron" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="m9 6 6 6-6 6"/></svg></button><button type="button" class="profile-new-more" data-profile-more="'+code+'" aria-haspopup="true" aria-expanded="false" aria-controls="profile-action-menu" aria-label="Actions for '+esc(name)+'"><svg viewBox="0 0 24 24" fill="currentColor" aria-hidden="true"><circle cx="5" cy="12" r="1.8"/><circle cx="12" cy="12" r="1.8"/><circle cx="19" cy="12" r="1.8"/></svg></button>':'<div class="profile-new-entry">'+identity+'</div>')+'</article>';
  }).join('');
  if(setHtmlIfChanged(list,markup||'<div class="profile-new-empty">'+(profileRows?'No new employees.':'Waiting for employee directory…')+'</div>'))positionNewProfiles();
}
function updateProfileArchiveNavigation(){
  const admin=session?.role==='admin';
  $('profile-archive-back').hidden=!admin||!profileArchived;
  $('profile-archive-toggle').hidden=!admin||profileArchived;
  $('profile-archive-toggle').setAttribute('aria-pressed',String(profileArchived));
  $('profile-directory-title').textContent=profileArchived?'Archived employees':'Employee directory';
}
function renderProfiles(){
  closeProfileMenu();
  updateProfileTabs();
  updateProfileArchiveNavigation();
  renderNewProfiles();
  if(!profileRows||!profileSummary)return;
  const directory=profileArchived?profileRows:profileRows.filter(row=>row.profile_complete);
  const q=$('profile-search').value.trim().toLowerCase();
  const rows=directory.filter(row=>(profileCategory==='All'||row.employment_type===profileCategory)&&(!q||[row.directory_id,row.display_name,profileDirectoryName(row),row.first_name,row.middle_name,row.last_name,row.position,row.department].some(v=>String(v??'').toLowerCase().includes(q))));
  $('profile-total-badge').textContent=directory.length;
  for(const kind of ['COS','Permanent','GIP','OJT'])$('profile-'+kind.toLowerCase()+'-badge').textContent=profileSummary.categories[kind]||0;
  $('profile-summary').textContent=rows.length+' '+(profileArchived?(rows.length===1?'archived employee':'archived employees'):(rows.length===1?'completed profile':'completed profiles'));
  $('profile-count').textContent=rows.length?('Showing '+rows.length+' of '+directory.length+' employees'):'No matching employees';
    setHtmlIfChanged($('profile-rows'),rows.length?rows.map(row=>
      '<tr><td class="id-cell">'+esc(row.directory_id)+'</td><td class="employee-name-cell"><div class="register-identity"><span class="name-avatar" aria-hidden="true">'+esc(registerInitials(profileDirectoryName(row)))+'</span><span><strong>'+esc(profileDirectoryName(row))+'</strong></span></div></td><td class="profile-position-cell">'+(String(row.position||'').trim()?esc(row.position):'<span class="position-unset">—</span>')+'</td><td>'+categoryBadge(row.employment_type)+'</td><td>'+departmentCell(row.department)+'</td>'+
      '<td class="directory-action-cell">'+(session.role==='admin'?'<button type="button" class="profile-more" data-profile-more="'+esc(row.employee_code)+'" aria-haspopup="true" aria-expanded="false" aria-controls="profile-action-menu" aria-label="Actions for '+esc(profileDirectoryName(row))+'"><svg viewBox="0 0 24 24" fill="currentColor" aria-hidden="true"><circle cx="5" cy="12" r="1.8"/><circle cx="12" cy="12" r="1.8"/><circle cx="19" cy="12" r="1.8"/></svg></button>':'—')+'</td></tr>'
    ).join(''):'<tr><td colspan="6" class="table-empty">'+(profileArchived&&!directory.length?'No archived employees.':'No matching employees.')+'</td></tr>');
}
async function loadProfiles({quiet=false}={}){
  const serial=++profileRequest,account=session,archived=profileArchived;
  const valid=()=>serial===profileRequest&&currentPage==='profiles'&&session===account&&archived===profileArchived;
  updateProfileArchiveNavigation();
  updateProfileTabs();
  if(profileRows){if(!quiet)renderProfiles();}
  else {
    renderNewProfiles();
    $('profile-summary').textContent=profileArchived?'Loading archived employees…':'Loading employees…';
    $('profile-count').textContent='— employees';
    for(const kind of ['total','cos','permanent','gip','ojt'])$('profile-'+kind+'-badge').textContent='0';
    $('profile-rows').innerHTML='<tr><td colspan="6" class="table-empty">Loading employees…</td></tr>';
  }
  try{
    const getPage=page=>api('/api/employee-profiles?'+new URLSearchParams({q:'',category:'All',status:'All',archived:String(archived),page:String(page),limit:String(PROFILE_BATCH_SIZE)}));
    const first=await getPage(1);
    if(!valid())return;
    const all=[...first.items];
    const pages=Math.max(1,Math.ceil(first.total/PROFILE_BATCH_SIZE));
    for(let page=2;page<=pages;page++){
      const next=await getPage(page);
      if(!valid())return;
      all.push(...next.items);
    }
    // The endpoint already sorts by name; display numbering is separate from device keys.
    const unique=[...new Map(all.map(row=>[row.employee_code,row])).values()];
    if(quiet && (profileMenuTrigger || profileArchiveBusy || document.querySelector('dialog[open]')))return;
    let directoryNumber=0;
    profileRows=unique.map(row=>({...row,directory_id:archived||row.profile_complete?++directoryNumber:null}));
    profileSummary=first.summary;renderProfiles();
    return true;
  }catch(error){
    if(!valid())return;
    if(!profileRows)$('profile-rows').innerHTML='<tr><td colspan="6" class="table-empty">Unable to load employees.</td></tr>';
    if(!quiet)toast(error.message,true);
  }
}
function closeProfileMenu(restoreFocus=false){
  const menu=$('profile-action-menu');
  if(menu?.matches(':popover-open'))menu.hidePopover();
  if(profileMenuTrigger){
    profileMenuTrigger.setAttribute('aria-expanded','false');
    if(restoreFocus&&profileMenuTrigger.isConnected)profileMenuTrigger.focus({preventScroll:true});
  }
  profileMenuTrigger=null;profileMenuRow=null;
}
function positionDirectoryActionMenu(trigger,menu){
  const rect=trigger.getBoundingClientRect(),w=menu.offsetWidth,h=menu.offsetHeight;
  menu.style.left=Math.max(8,Math.min(window.innerWidth-w-8,rect.right-w))+'px';
  menu.style.top=Math.max(8,rect.bottom+h+8<=window.innerHeight?rect.bottom+6:rect.top-h-6)+'px';
}
function openProfileMenu(trigger){
  if(session?.role!=='admin'||profileArchiveBusy)return;
  if(profileMenuTrigger===trigger){closeProfileMenu(true);return;}
  closeProfileMenu();
  const row=profileRows?.find(item=>item.employee_code===trigger.dataset.profileMore);
  if(!row)return;
  const menu=$('profile-action-menu'),edit=$('profile-menu-edit'),remove=$('profile-menu-delete');
  profileMenuTrigger=trigger;profileMenuRow=row;
  edit.hidden=profileArchived;
  edit.querySelector('span').textContent=row.profile_complete?'Edit profile':'Complete profile';
  remove.querySelector('span').textContent=profileArchived?'Restore':'Archive';
  remove.classList.toggle('restore-action',profileArchived);
  menu.showPopover();
  positionDirectoryActionMenu(trigger,menu);
  trigger.setAttribute('aria-expanded','true');
  (profileArchived?remove:edit).focus({preventScroll:true});
}
function changeProfileArchive(){
  const row=profileMenuRow,archived=profileArchived,account=session;
  if(!row||account?.role!=='admin'||profileArchiveBusy)return;
  closeProfileMenu(true);closeNewProfiles();
  profileArchiveContext={row,archived,account};
  const dialog=$('profile-archive-dialog');
  dialog.dataset.action=archived?'restore':'delete';
  $('profile-archive-heading').textContent=archived?'Restore employee?':'Archive employee?';
  $('profile-archive-name').textContent=row.display_name||row.employee_code;
  $('profile-archive-description').textContent=archived?'This employee will return to the active Employees directory.':'This employee will be removed from the active directory. Attendance is preserved and the employee can be restored.';
  $('confirm-profile-archive').textContent=archived?'Restore':'Archive';
  $('profile-archive-error').classList.add('hidden');
  dialog.showModal();
  $('cancel-profile-archive').focus({preventScroll:true});
}
function openPermanentEmployeeDelete(){
  const row=profileMenuRow,account=session,archived=profileArchived;
  if(!row||!row.delete_token||account?.role!=='admin'||profileArchiveBusy)return;
  closeProfileMenu(true);closeNewProfiles();
  profileArchiveContext={row,archived,account,permanent:true};
  const dialog=$('profile-archive-dialog');
  dialog.dataset.action='delete';
  $('profile-archive-heading').textContent='Delete employee permanently?';
  $('profile-archive-name').textContent=(row.display_name||'Employee')+' (Biometric ID '+row.employee_code+')';
  $('profile-archive-description').textContent='This permanently removes this profile, attendance, leave, AJA, travel orders and related local records. The ID can be reused after device removal. This action cannot be undone.';
  $('confirm-profile-archive').textContent='Delete permanently';
  $('profile-archive-error').classList.add('hidden');
  dialog.showModal();
  $('cancel-profile-archive').focus({preventScroll:true});
}
function setProfileArchiveBusy(busy){
  profileArchiveBusy=busy;
  for(const id of ['cancel-profile-archive','confirm-profile-archive'])$(id).disabled=busy;
  $('profile-archive-dialog').setAttribute('aria-busy',String(busy));
  for(const notice of profileUndoNotices.values())notice.button.disabled=busy;
}
function dismissProfileUndo(code,expected=null,immediate=false){
  const notice=profileUndoNotices.get(code);
  if(!notice||(expected&&notice!==expected))return;
  profileUndoNotices.delete(code);clearTimeout(notice.timer);
  notice.button.disabled=true;
  if(immediate){notice.node.remove();return;}
  notice.node.classList.add('is-leaving');
  setTimeout(()=>notice.node.remove(),200);
}
function clearProfileUndoNotices(){
  for(const code of [...profileUndoNotices.keys()])dismissProfileUndo(code,null,true);
  $('profile-undo-stack').replaceChildren();
  setProfileArchiveBusy(false);
}
function showProfileUndo(row,account){
  if(session!==account)return;
  const code=row.employee_code;
  dismissProfileUndo(code,null,true);
  const node=document.createElement('div');node.className='profile-undo-notice';
  node.innerHTML='<span class="undo-icon" aria-hidden="true"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="m5 12 4 4L19 6"/></svg></span><div class="undo-copy" role="status" aria-live="polite"><strong>Employee removed</strong><span></span></div><button type="button"><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M9 14 4 9l5-5M4 9h9a6 6 0 0 1 0 12"/></svg>Undo</button><span class="undo-progress" aria-hidden="true"></span>';
  const name=row.display_name||code;
  node.querySelector('.undo-copy span').textContent=name;
  const button=node.querySelector('button');
  button.setAttribute('aria-label','Undo removal of '+name);
  button.disabled=profileArchiveBusy;
  const notice={node,button,account,deadline:Date.now()+5000,timer:null};
  profileUndoNotices.set(code,notice);
  $('profile-undo-stack').append(node);
  notice.timer=setTimeout(()=>dismissProfileUndo(code,notice),5000);
  button.addEventListener('click',()=>void undoProfileArchive(code,notice));
}
async function refreshProfileArchiveDirectory(){
  profileRows=null;profileSummary=null;
  if(currentPage==='profiles')await loadProfiles();
}
async function confirmProfileArchive(){
  const context=profileArchiveContext;
  if(!context||context.account!==session||session?.role!=='admin'||profileArchiveBusy)return;
  const {row,archived,account,permanent}=context,dialog=$('profile-archive-dialog');
  setProfileArchiveBusy(true);
  $('profile-archive-error').classList.add('hidden');
  $('confirm-profile-archive').textContent=archived?'Restoring…':'Deleting…';
  try{
    if(permanent){
      await api('/api/employee-profiles/'+encodeURIComponent(row.employee_code)+'/permanent-delete',{method:'POST',body:JSON.stringify({token:row.delete_token,confirmation:'DELETE'})});
    }else{
      await api('/api/employee-profiles/'+encodeURIComponent(row.employee_code)+(archived?'/restore':''),{method:archived?'POST':'DELETE'});
    }
    if(session!==account)return;
    dismissProfileUndo(row.employee_code,null,true);
    dialog.close();
    await refreshProfileArchiveDirectory();
    if(session!==account)return;
    if(permanent)toast('Employee permanently deleted.');else if(archived)toast('Employee restored.');else showProfileUndo(row,account);
  }catch(error){
    if(session===account){$('profile-archive-error').textContent=error.message;$('profile-archive-error').classList.remove('hidden');}
  }finally{
    if(session===account){setProfileArchiveBusy(false);$('confirm-profile-archive').textContent=permanent?'Delete permanently':archived?'Restore':'Archive';}
  }
}
async function undoProfileArchive(code,notice){
  if(profileUndoNotices.get(code)!==notice||notice.account!==session||session?.role!=='admin')return;
  if(Date.now()>=notice.deadline){dismissProfileUndo(code,notice);return;}
  if(profileArchiveBusy)return;
  const account=session;
  setProfileArchiveBusy(true);
  dismissProfileUndo(code,notice);
  try{
    await api('/api/employee-profiles/'+encodeURIComponent(code)+'/restore',{method:'POST'});
    if(session!==account)return;
    await refreshProfileArchiveDirectory();
    if(session===account)toast('Employee restored.');
  }catch(error){
    if(session===account)toast('Could not undo removal. Restore the employee from Archived employees. '+error.message,true);
  }finally{if(session===account)setProfileArchiveBusy(false);}
}
function refreshProfileSelects(){
  for(const control of profileSelectControls.values())control.refresh();
}
function closeProfileSelects(){
  for(const control of profileSelectControls.values())control.close();
}
function focusProfileField(id){
  (profileSelectControls.get(id)?.trigger||$(id)).focus();
}
// One placement policy for profile dropdowns. Use below-first with a
// bounded scrollable list for long editable menus; flip only if two rows
// cannot fit in the viewport below the control.
function placeProfileMenu(anchor,menu,{maxHeight=Infinity,preferBelow=false,exactWidth=false,viewport=false}={}){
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
// Editable position combobox. No native datalist or browser-stored employee history.
function initializePositionCombo(){
  const input=$('profile-position'),field=input.closest('.profile-select-field');
  const anchor=input.closest('.profile-position-control'),toggle=anchor.querySelector('button');
  const menu=document.createElement('div');
  if(typeof menu.showPopover!=='function')return; // Plain editable input fallback.
  const presets=[...$('profile-position-options').content.querySelectorAll('option')].map(o=>o.value);
  menu.id='profile-position-menu';menu.className='profile-select-menu profile-position-menu';
  menu.setAttribute('popover','manual');menu.setAttribute('role','listbox');
  menu.setAttribute('aria-labelledby','profile-position-label');field.append(menu);
  input.setAttribute('role','combobox');input.setAttribute('aria-autocomplete','list');
  input.setAttribute('aria-haspopup','listbox');input.setAttribute('aria-controls',menu.id);
  input.setAttribute('aria-expanded','false');toggle.setAttribute('aria-controls',menu.id);
  toggle.setAttribute('aria-expanded','false');toggle.hidden=false;anchor.classList.add('enhanced');
  let choices=[],active=-1;
  const opened=()=>menu.matches(':popover-open');
  const key=s=>String(s||'').trim().toLowerCase();
  function setActive(index){
    active=index;
    choices.forEach((node,i)=>node.toggleAttribute('data-keyboard-active',i===active));
    if(active>=0&&choices[active]){
      input.setAttribute('aria-activedescendant',choices[active].id);
      choices[active].scrollIntoView({block:'nearest'});
    }else input.removeAttribute('aria-activedescendant');
  }
  function choose(value){
    input.value=value;
    input.dispatchEvent(new Event('change',{bubbles:true}));
    close();input.focus({preventScroll:true});
  }
  function render(){
    const typed=input.value.trim(),q=key(typed);
    const values=new Map();
    for(const value of [typed,...presets,...(profileRows||[]).map(row=>row.position)]){
      if(key(value)&&!values.has(key(value)))values.set(key(value),String(value).trim());
    }
    const matches=[...values.values()];
    menu.replaceChildren();choices=[];active=-1;input.removeAttribute('aria-activedescendant');
    matches.forEach((value,i)=>{
      const button=document.createElement('button');button.type='button';button.tabIndex=-1;
      button.id=menu.id+'-option-'+i;button.setAttribute('role','option');
      button.setAttribute('aria-selected',String(key(value)===q));
      const label=document.createElement('span');label.textContent=value;
      button.append(label);
      // Retain the typed value as a selectable custom title.
      if(key(value)===q&&!presets.some(p=>key(p)===q)){
        const custom=document.createElement('span');custom.className='position-custom-caption';custom.textContent='Custom';button.append(custom);
      }
      button.addEventListener('pointerdown',event=>event.preventDefault());
      button.addEventListener('click',()=>choose(value));
      menu.append(button);choices.push(button);
    });
    menu.scrollTop=0;
  }
  function place(){placeProfileMenu(anchor,menu,{maxHeight:168,preferBelow:true,exactWidth:true});}
  function close(){
    if(opened())menu.hidePopover();
    input.setAttribute('aria-expanded','false');toggle.setAttribute('aria-expanded','false');
    toggle.setAttribute('aria-label','Show position suggestions');
    input.removeAttribute('aria-activedescendant');active=-1;
  }
  function open(){
    if(!opened())closeProfileSelects();
    render();
    if(!opened())menu.showPopover();
    place();input.setAttribute('aria-expanded','true');toggle.setAttribute('aria-expanded','true');
    toggle.setAttribute('aria-label','Hide position suggestions');
  }
  toggle.setAttribute('aria-haspopup','listbox');
  toggle.addEventListener('pointerdown',event=>event.preventDefault());
  toggle.addEventListener('keydown',event=>{
    if(event.key==='ArrowDown'||event.key==='ArrowUp'){
      event.preventDefault();input.focus({preventScroll:true});if(!opened())open();
      if(choices.length)setActive(event.key==='ArrowDown'?0:choices.length-1);
    }
  });
  toggle.addEventListener('click',()=>{
    if(opened())close();else{input.focus({preventScroll:true});open();}
  });
  // Typing or clicking the editable text never opens suggestions.
  input.addEventListener('pointerdown',()=>close());
  input.addEventListener('input',()=>close());
  input.addEventListener('blur',()=>close());
  input.addEventListener('keydown',event=>{
    if(event.isComposing)return;
    if(event.key==='ArrowDown'||event.key==='ArrowUp'){
      if(!opened())return;
      event.preventDefault();
      if(choices.length)setActive(active<0?(event.key==='ArrowDown'?0:choices.length-1):
        Math.max(0,Math.min(choices.length-1,active+(event.key==='ArrowDown'?1:-1))));
    }else if(event.key==='Enter'&&opened()){
      event.preventDefault();if(active>=0&&choices[active])choices[active].click();else close();
    }else if(event.key==='Escape'&&opened()){
      event.preventDefault();event.stopPropagation();close();
    }else if(event.key==='Tab')close();
  });
  menu.addEventListener('toggle',()=>{
    if(!opened()){input.setAttribute('aria-expanded','false');toggle.setAttribute('aria-expanded','false');input.removeAttribute('aria-activedescendant');}
  });
  profileSelectControls.set(input.id,{trigger:input,anchor,menu,refresh:close,close});
}
function initializeProfileSelects(){
  for(const id of ['profile-type','profile-department']){
    const select=$(id),field=select.closest('.profile-select-field');
    const trigger=document.createElement('button'),menu=document.createElement('div');
    if(typeof menu.showPopover!=='function')continue; // Native select fallback.
    trigger.type='button';trigger.className='profile-select-trigger';trigger.id=id+'-trigger';
    trigger.setAttribute('aria-haspopup','listbox');trigger.setAttribute('aria-expanded','false');
    trigger.setAttribute('aria-labelledby',id+'-label '+id+'-value');
    trigger.setAttribute('aria-controls',id+'-menu');
    trigger.innerHTML='<span id="'+id+'-value"></span><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="m6 9 6 6 6-6"/></svg>';
    menu.id=id+'-menu';menu.className='profile-select-menu';menu.setAttribute('popover','manual');
    menu.setAttribute('role','listbox');menu.setAttribute('aria-labelledby',id+'-label');
    const options=[...select.options].filter(option=>option.value).map(option=>{
      const button=document.createElement('button');button.type='button';button.setAttribute('role','option');button.tabIndex=-1;button.dataset.value=option.value;
      if(id==='profile-type')button.dataset.category=option.value;
      const label=document.createElement('span');label.textContent=option.textContent;
      button.append(label);
      menu.append(button);
      button.addEventListener('click',()=>{
        select.value=option.value;select.dispatchEvent(new Event('change',{bubbles:true}));
        close(true);
      });
      return button;
    });
    function refresh(){
      trigger.querySelector('span').textContent=select.selectedOptions[0]?.textContent||select.options[0].textContent;
      trigger.dataset.empty=String(!select.value);
      if(id==='profile-type')trigger.dataset.category=select.value;
      for(const button of options)button.setAttribute('aria-selected',String(button.dataset.value===select.value));
    }
    function place(){placeProfileMenu(trigger,menu);}
    function close(restoreFocus=false){
      if(menu.matches(':popover-open'))menu.hidePopover();
      trigger.setAttribute('aria-expanded','false');
      if(restoreFocus)trigger.focus({preventScroll:true});
    }
    function open(direction=1){
      if(menu.matches(':popover-open'))return;
      closeProfileSelects();refresh();menu.showPopover();place();
      trigger.setAttribute('aria-expanded','true');
      (options.find(b=>b.dataset.value===select.value)||options[direction<0?options.length-1:0])?.focus({preventScroll:true});
    }
    trigger.addEventListener('click',()=>{if(menu.matches(':popover-open'))close(true);else open();});
    trigger.addEventListener('keydown',event=>{
      if(['ArrowDown','ArrowUp'].includes(event.key)){event.preventDefault();open(event.key==='ArrowUp'?-1:1);}
      else if(event.key==='Escape'&&menu.matches(':popover-open')){event.preventDefault();event.stopPropagation();close(true);}
    });
    menu.addEventListener('keydown',event=>{
      const index=options.indexOf(document.activeElement);
      if(['ArrowDown','ArrowUp','Home','End'].includes(event.key)){
        event.preventDefault();
        const next=event.key==='Home'?0:event.key==='End'?options.length-1:Math.max(0,Math.min(options.length-1,index+(event.key==='ArrowDown'?1:-1)));
        options[next]?.focus();
      }else if(event.key==='Escape'){event.preventDefault();event.stopPropagation();close(true);}
      else if(event.key==='Tab'){close(true);}
    });
    menu.addEventListener('toggle',()=>trigger.setAttribute('aria-expanded',String(menu.matches(':popover-open'))));
    select.addEventListener('change',refresh);
    select.addEventListener('invalid',event=>{
      event.preventDefault();trigger.setAttribute('aria-invalid','true');trigger.focus();
      $('profile-error').textContent=id==='profile-type'?'Select an employee category.':'Select a department / unit.';
      $('profile-error').classList.remove('hidden');
    });
    field.append(trigger,menu);field.classList.add('enhanced');select.tabIndex=-1;
    field.querySelector('label').htmlFor=trigger.id;
    profileSelectControls.set(id,{trigger,menu,refresh,close});refresh();
  }
  initializePositionCombo();
  // Manual popovers keep the trigger click from being swallowed by the
  // browser's automatic light-dismiss. Explicit outside clicks still close.
  document.addEventListener('pointerdown',event=>{
    for(const control of profileSelectControls.values()){
      if(control.menu.matches(':popover-open')&&!(control.anchor||control.trigger).contains(event.target)&&!control.menu.contains(event.target))control.close();
    }
  },true);
  $('profile-dialog').addEventListener('cancel',event=>{
    if([...profileSelectControls.values()].some(c=>c.menu.matches(':popover-open'))){event.preventDefault();closeProfileSelects();}
  });
  window.addEventListener('resize',closeProfileSelects);
  $('profile-dialog').querySelector('.app-dialog-body').addEventListener('scroll',closeProfileSelects,{passive:true});
}
// Profile-specific inline validation; native required/maxlength constraints
// remain as semantics and the API continues to enforce its own validation.
const profileValidationFields=['profile-id','profile-first','profile-last','profile-middle','profile-suffix','profile-type','profile-department','profile-position'];
// The modal accepts an initial, but existing full middle names remain intact
// when an administrator edits only unrelated profile fields.
let profileOriginalMiddleName='';
// Preserve the stored overtime-credit choice for GIP; OJT always counts all validated rendered hours.
let profileInternshipOvertime=false;
function normalizeProfileMiddleInitial(value){
  const match=String(value??'').trim().normalize('NFC').match(/^(\p{L})\.?$/u);
  if(!match)return '';
  const letter=match[1].toUpperCase();
  return /^\p{L}$/u.test(letter)?letter+'.':'';
}
function profileMiddleInitialFromStored(value){
  const letter=String(value??'').normalize('NFC').match(/\p{L}/u)?.[0]||'';
  return normalizeProfileMiddleInitial(letter);
}
function profileMiddleValue(){
  const initial=normalizeProfileMiddleInitial($('profile-middle').value);
  return profileEditing&&initial&&initial===profileMiddleInitialFromStored(profileOriginalMiddleName)
    ?profileOriginalMiddleName:initial;
}
function profileFieldMessage(id){
  const field=$(id),value=field.value.trim();
  if(id==='profile-id'){
    if(profileLockedCode)return '';
    return /^[A-Za-z0-9._-]{1,64}$/.test(value)?'':'Enter a valid biometric ID.';
  }
  if(id==='profile-middle'){
    if(!value)return 'Middle Initial is required.';
    return normalizeProfileMiddleInitial(value)?'':'Enter one letter, e.g. V or V.';
  }
  const labels={'profile-first':'First name','profile-last':'Last name','profile-suffix':'Suffix','profile-position':'Position'};
  if(labels[id]){
    if(!value&&field.required)return labels[id]+' is required.';
    if(value.length>field.maxLength)return labels[id]+' is too long.';
    if(/[\x00-\x1f]/.test(value))return 'Remove unsupported characters.';
    return '';
  }
  if(!value||![...field.options].some(option=>option.value===value&&option.value!==''&&!option.disabled))
    return id==='profile-type'?'Select an employee category.':'Select a department / unit.';
  return '';
}
function setProfileFieldError(id,message){
  const field=$(id),trigger=profileSelectControls.get(id)?.trigger;
  const container=field.closest('.profile-select-field')||field.closest('label');
  let error=$(id+'-error');
  if(!error){
    error=document.createElement('div');error.id=id+'-error';error.className='profile-field-error';error.setAttribute('aria-live','polite');
    error.innerHTML='<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" aria-hidden="true"><circle cx="12" cy="12" r="9"/><path d="M12 7v6M12 16h.01"/></svg><span></span>';
    container.append(error);
  }
  error.querySelector('span').textContent=message;error.hidden=!message;
  for(const node of [field,trigger].filter(Boolean)){
    if(message){node.setAttribute('aria-invalid','true');node.setAttribute('aria-describedby',error.id);}
    else{node.removeAttribute('aria-invalid');node.removeAttribute('aria-describedby');}
  }
}
function resetProfileValidation(){
  for(const id of profileValidationFields)setProfileFieldError(id,'');
}
function validateProfileForm(){
  let first=null;
  for(const id of profileValidationFields){
    const message=profileFieldMessage(id);setProfileFieldError(id,message);
    if(message&&!first)first=id;
  }
  if(first){closeProfileSelects();focusProfileField(first);return false;}
  return true;
}
function internshipProfileFields(){
  const type=$('profile-type').value,enabled=['OJT','GIP'].includes(type);
  $('profile-internship').hidden=!enabled;
  if(!enabled)return null;
  const dailyLabel=$('intern-daily-label'),label=type==='OJT'?'Expected daily hours (estimate)':'Daily regular credit limit (hours)';
  if(dailyLabel.textContent!==label)dailyLabel.textContent=label;
  const hours=$('intern-hours').value,start=$('intern-start').value,target=$('intern-target').value,daily=$('intern-daily').value;
  if(!hours&&!start&&!target)return null;
  return {required_minutes:Math.round(Number(hours)*60),start_date:start,target_date:target||null,daily_limit_minutes:Math.round(Number(daily)*60),include_overtime:profileInternshipOvertime};
}
function validInternshipFields(){
  const value=internshipProfileFields();
  return !value||(value.required_minutes>=1&&value.required_minutes<=600000&&Boolean(value.start_date)&&(!value.target_date||value.target_date>=value.start_date)&&value.daily_limit_minutes>=60&&value.daily_limit_minutes<=1440);
}
function profileState(){
  const state=profileValidationFields.map(id=>id==='profile-middle'?(normalizeProfileMiddleInitial($(id).value)||$(id).value.trim()):$(id).value.trim().replace(/\s+/g,' '));
  return JSON.stringify([...state,profileSyncAuthorized,internshipProfileFields()]);
}
function profileNameLength(){
  return ['profile-first','profile-middle','profile-last','profile-suffix']
    .map(id=>id==='profile-middle'?profileMiddleValue():$(id).value.trim().replace(/\s+/g,' ')).filter(Boolean).join(' ').length;
}
function refreshProfileSave(){
  const changed=!profileEditing||profileState()!==profileBaseline;
  const valid=profileValidationFields.every(id=>!profileFieldMessage(id))&&profileNameLength()<=140&&validInternshipFields();
  $('save-profile').disabled=profileSaving||!changed||!valid;
}
function setProfileSaving(busy){
  profileSaving=busy;
  const dialog=$('profile-dialog');
  dialog.toggleAttribute('aria-busy',busy);
  if(busy)dialog.setAttribute('aria-busy','true');
  $('cancel-profile').disabled=busy;
  $('close-profile').disabled=busy;
  refreshProfileSave();
}
function initializeProfileValidation(){
  for(const id of profileValidationFields){
    const field=$(id);
    const update=()=>{
      if(field.getAttribute('aria-invalid')==='true')setProfileFieldError(id,profileFieldMessage(id));
      refreshProfileSave();
    };
    field.addEventListener('input',update);field.addEventListener('change',update);
    if(id==='profile-middle')field.addEventListener('blur',()=>{
      const initial=normalizeProfileMiddleInitial(field.value);
      if(initial)field.value=initial;
      update();
    });
  }
  for(const id of ['intern-hours','intern-start','intern-target','intern-daily']){
    $(id).addEventListener('input',refreshProfileSave);$(id).addEventListener('change',refreshProfileSave);
  }
  resetProfileValidation();
}
async function openProfile(code=null){
  if(!code||session?.role!=='admin')return;
  const token=++profileFormToken,owner=session,originPage=currentPage;
  profileReturn={page:currentPage,employee:selectedEmployee,month:$('detail-month').value};
  profileEditing=null;profileVersion=null;profileSyncAuthorized=true;profileLockedCode=null;profileBaseline=null;profileOriginalMiddleName='';profileInternshipOvertime=false;
  $('profile-dialog').dataset.profileMode=code?'edit':'register';
  $('profile-form').reset();$('profile-first').placeholder='';$('profile-id').readOnly=false;$('profile-id-display').textContent='';
  resetProfileValidation();
  $('profile-error').classList.add('hidden');setProfileSaving(false);
  $('profile-heading').textContent='Register employee';$('save-profile').textContent='Register employee';
  try{
    if(code){
      const data=await api('/api/employee-profiles/'+encodeURIComponent(code));
      if(token!==profileFormToken || session!==owner || currentPage!==originPage || session?.role!=='admin')return;
      profileEditing=data.profile_complete?code:null;profileVersion=data.version;
      const internship=data.internship;
      if(internship){
        $('intern-hours').value=String(internship.required_minutes/60);$('intern-start').value=internship.start_date;
        $('intern-target').value=internship.target_date||'';$('intern-daily').value=String(internship.daily_limit_minutes/60);
        profileInternshipOvertime=Boolean(internship.include_overtime);
      }
      profileLockedCode=code;$('profile-id').value=code;$('profile-id').readOnly=true;$('profile-id-display').textContent=code;
      for(const [field,key] of [['first','first_name'],['middle','middle_name'],['last','last_name'],['suffix','suffix'],['type','employment_type'],['department','department'],['position','position']])
        $('profile-'+field).value=data[key]||'';
      profileOriginalMiddleName=data.profile_complete?String(data.middle_name||''):'';
      $('profile-middle').value=profileMiddleInitialFromStored(data.middle_name);
      const department=String(data.department||'').trim().toLowerCase();
      const official=[...$('profile-department').options].find(option=>{
        if(!option.value)return false;
        const full=option.value.toLowerCase(),code=full.match(/\(([^)]+)\)$/)?.[1];
        return department===full||department===code||department===full.replace(/\s*\([^)]+\)$/,'');
      });
      $('profile-department').value=official?.value||'';
      // Existing explicitly paused profiles stay paused; new confirmed profiles default to collection.
      profileSyncAuthorized=data.profile_complete?data.sync_authorized:true;
      if(!data.profile_complete && data.suggested_name){
        for(const [field,key] of [['first','first_name'],['middle','middle_name'],['last','last_name'],['suffix','suffix']]){
          const node=$('profile-'+field);node.value=field==='middle'?profileMiddleInitialFromStored(data.suggested_name[key]):(data.suggested_name[key]||'');
        }
        if(data.suggested_name.first_initial){
          $('profile-first').placeholder='Enter first name';
        }
      }
      $('profile-heading').textContent=data.profile_complete?'Edit employee profile':'Complete employee profile';
      $('save-profile').textContent=data.profile_complete?'Save changes':'Complete profile';
    }
    refreshProfileSelects();
    window.NcscLeave?.refreshSharedPickers();
    profileBaseline=profileState();
    refreshProfileSave();
    $('profile-dialog').showModal();
    focusProfileField(code?($('profile-first').value&&$('profile-last').value?'profile-type':'profile-first'):'profile-id');
  }catch(error){toast(error.message,true);}
}
async function saveProfile(event){
  event.preventDefault();
  if(session?.role!=='admin'||profileSaving)return;
  refreshProfileSave();
  if($('save-profile').disabled)return;
  $('profile-error').classList.add('hidden');
  if(!validateProfileForm())return;
  const account=session,code=profileLockedCode??$('profile-id').value.trim();
  const payload={};
  for(const [field,key] of [['first','first_name'],['middle','middle_name'],['last','last_name'],['suffix','suffix'],['type','employment_type'],['department','department'],['position','position']])
    payload[key]=$('profile-'+field).value.trim();
  payload.middle_name=profileMiddleValue();
  payload.sync_authorized=profileSyncAuthorized;
  if(['OJT','GIP'].includes(payload.employment_type))payload.internship=internshipProfileFields();
  if([payload.first_name,payload.middle_name,payload.last_name,payload.suffix].filter(Boolean).join(' ').length>140){
    setProfileFieldError('profile-last','The complete name must be at most 140 characters.');focusProfileField('profile-last');return;
  }
  // Saving a fixed existing identity is the administrator's approval.
  // Manual entry of an otherwise unverified ID still needs explicit confirmation.
  if(!profileLockedCode && !window.confirm('Confirm that this biometric ID is already enrolled on the K14 and the employee name is correct.'))return;
  payload.device_enrollment_confirmed=true;
  const editing=profileEditing;
  if(editing)payload.version=profileVersion;else payload.employee_code=code;
  setProfileSaving(true);$('profile-error').classList.add('hidden');
  const feedback=beginActionFeedback('save-profile',editing?'Saving…':'Completing…',editing?'Saved':'Completed');
  try{
    const saved=await api('/api/employee-profiles'+(editing?'/'+encodeURIComponent(editing):''),{method:editing?'PUT':'POST',body:JSON.stringify(payload)});
    if(session!==account)return;
    await feedback.success();if(session!==account)return;feedback.reset();
    $('profile-dialog').close();
    const backup=saved?.manual_dtr_sync;
    const imported=(backup?.new_days||0)+(backup?.filled_days||0);
    const message=editing?'Employee profile updated.':'Employee profile completed.';
    toast(message+(imported?' Manual DTR backup synchronized.':backup?.live_refresh_requested?' Checking manual DTR backup.':''));
    if(!editing){profileCategory='All';profileArchived=false;profileRows=null;profileSummary=null;$('profile-search').value='';}
    if(profileReturn?.page==='employees'){
      const previous=profileReturn;
      await loadRegister();
      if(previous.employee){await openEmployee(previous.employee);setAttendanceMonth('detail-month',previous.month);await loadDetail();}
    }else if(profileReturn?.page==='staff'){await loadDevice();}else await navigate('profiles');
  }catch(error){
    if(session===account){$('profile-error').textContent=error.message;$('profile-error').classList.remove('hidden');}
  }finally{feedback.reset();setProfileSaving(false);}
}
function editIcon(){
  return '<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" aria-hidden="true"><path d="m15 5 4 4M4 20l4-1 12-12a2.8 2.8 0 0 0-4-4L4 15z"/></svg>';
}
function plannedAjaPeriods(day){
  // Expected times are display-only; never fill regular attendance slots.
  return (day.aja_filing_records||[])
    .filter(f=>!f.actual&&['scheduled','awaiting_completion'].includes(f.state)&&(f.departure||f.return_time))
    .map(f=>({planned:true,reference:f.reference,
      out:f.departure?{time:f.departure,origin:'Expected departure'}:null,
      in:f.return_time?{time:f.return_time,origin:'Expected return'}:null}));
}
function activityScanCell(day){
  const original=day.aja_periods||[];
  const filed=(day.aja_filing_records||[]).filter(f=>f.actual&&f.state==='verified'&&f.return_time&&day.date+' '+f.return_time+':00'<=manilaClock());
  const allowed=!day.travel_order&&!day.leave_status&&!day.documented_status&&!(day.remark_issues||[]).length&&!(day.source_conflicts||[]).length;
  const verified=allowed?filed.map(f=>({out:{time:f.departure,origin:'Verified AJA filing'},in:{time:f.return_time,origin:'Verified AJA filing'},review:false})):[];
  const periods=original.length?original:verified.length?verified:allowed?plannedAjaPeriods(day):[];
  return ['out','in'].map(key=>'<td class="activity-evidence aja-'+key+'">'+(periods.length?periods.map(period=>{
    const entry=period[key];
    if(period.planned){
      const hint=[entry?.origin||'Expected time not specified',period.reference,'Schedule only — not an actual attendance punch'].filter(Boolean).join(' · ');
      return '<div class="aja-time '+(entry?'aja-planned':'aja-missing')+'" title="'+esc(hint)+'">'+(entry?'<span class="time-value">'+esc(entry.time.slice(0,5))+'</span>':'<span class="no-time">—</span>')+'</div>';
    }
    return '<div class="aja-time '+(entry?'has-aja':'aja-missing')+'" title="'+esc((entry?.origin||'Missing entry')+(period.review?' (needs review)':''))+'">'+(entry?'<span class="time-value">'+esc(entry.time)+'</span>':period.review?'<span class="no-time">—</span>':'—')+'</div>';
  }).join(''):'<span class="empty-cell">—</span>')+'</td>').join('');
}
function travelLabel(day){
  return day.travel_reference?'Travel Order No.: '+day.travel_reference:'Travel Order';
}
function regularReviewCandidates(day){
  // Keep the existing admin-initiated four-punch review for raw/unclassified
  // codes; explicitly classified official activity scans are never included.
  return day.scans.filter(event=>
    !['AJA','Travel Order','Fieldwork','Official Business'].includes(event.activity_type));
}
function provisionalOrdinarySlots(day){
  // Show evidence-only previews when exactly four unambiguous non-activity
  // source scans exist; never alter a review or calculate attendance credit.
  const candidates=regularReviewCandidates(day);
  if(candidates.length!==4 || day.is_future)return null;
  const stamps=candidates.map(event=>event.happened_at);
  if(new Set(stamps).size!==4)return null;
  const ordered=[...candidates].sort((a,b)=>a.happened_at.localeCompare(b.happened_at));
  // Provisional only; the administrator is still responsible for confirming slots.
  return Object.fromEntries(['am_in','am_out','pm_in','pm_out'].map((key,i)=>[key,ordered[i]]));
}
function unassignedPunches(day){
  const assigned=new Set(Object.values(day.slots).filter(Boolean).map(event=>event.id));
  const other=day.scans.filter(event=>!assigned.has(event.id) &&
    !['AJA','Travel Order'].includes(event.activity_type));
  if(!other.length)return '';
  return '<span class="raw-punch-evidence" title="Original biometric timestamps, not automatically approved for AM/PM">' +
    '<b>Biometric scans ('+other.length+')</b> '+other.map(event=>
    '<span class="raw-punch-time">'+esc(event.happened_at.slice(11,16))+'</span>').join('')+
    '</span>';
}
function durationText(seconds){
  if (!Number.isFinite(seconds)) return '—';
  const whole=Math.trunc(Math.abs(seconds));
  const hours=Math.floor(whole/3600), minutes=Math.floor(whole%3600/60), remainder=whole%60;
  return (seconds<0?'-':'')+[hours,minutes,remainder].map(part=>String(part).padStart(2,'0')).join(':');
}
function attendanceTimeCells(day){
  // Older standalone activity credits have no invented clock times. Keep
  // four regular slots visible so HR can enter the actual approved times.
  if(day.official_activity)return ['am_in','am_out','pm_in','pm_out'].map(key=>slotCell(day,key)).join('');
  if(day.travel_order){
    return '<td colspan="4" class="time-slot slot-travel"><span class="travel-status" title="'+esc((day.travel_source_references||[]).join(' · ')||travelLabel(day))+'">'+esc(travelLabel(day).toUpperCase())+'</span></td>';
  }
  if(day.documented_status){
    return '<td colspan="4" class="time-slot '+(day.documented_status==='ABSENT'?'slot-missing':'slot-leave')+'"><span class="leave-status">'+esc(day.documented_status.toUpperCase())+'</span></td>';
  }
  if(day.leave_status){
    return '<td colspan="4" class="time-slot slot-leave"><span class="leave-status">'+esc(day.leave_status.toUpperCase())+'</span></td>';
  }
  if(['am','pm'].includes(day.rehabilitation_covered_session)){
    const session=day.rehabilitation_covered_session,slots=day.display_slots||{};
    if(!slots[session+'_in']&&!slots[session+'_out']){
      const leave='<td colspan="2" class="time-slot slot-leave"><span class="leave-status">REHAB. PRIVILEGE ('+session.toUpperCase()+')</span></td>';
      return session==='am'?leave+slotCell(day,'pm_in')+slotCell(day,'pm_out'):slotCell(day,'am_in')+slotCell(day,'am_out')+leave;
    }
  }
  if(day.aja_covered_slots?.includes('pm_in') && day.aja_covered_slots?.includes('pm_out')){
    const period=day.aja_periods?.[0], start=period?.out?.time, end=period?.in?.time;
    return slotCell(day,'am_in')+slotCell(day,'am_out')+
      '<td colspan="2" class="time-slot slot-aja slot-aja-covered" title="Documented AJA covers both PM slots; no office return recorded"><span class="aja-coverage-status">AJA COVERAGE</span>'+(start&&end?'<span class="aja-coverage-caption">Until '+esc(end.slice(0,5))+'</span>':'')+'</td>';
  }
  if(day.work_offday&&!day.has_attendance_entries&&!day.scans?.length&&!Object.values(day.display_slots||{}).some(Boolean))return '<td colspan="4" class="time-slot slot-calendar slot-neutral"><span class="calendar-status">'+esc(day.work_calendar_remark.toUpperCase())+'</span></td>';
  const holiday=day.calendar?.holiday_name;
  const calendarLabel=holiday||(day.is_weekend?(day.day==='Sat'?'Saturday':'Sunday'):'');
  // Merge only confirmed empty calendar days. Never hide recorded punches,
  // approved time entries, AJA evidence, or unresolved review indicators.
  if(calendarLabel && day.has_attendance_entries===false &&
      day.display_remark===calendarLabel && !(day.remark_issues||[]).length &&
      !(day.scans||[]).length && !Object.values(day.display_slots||day.slots||{}).some(Boolean) &&
      !(day.aja_periods||[]).length){
    return '<td colspan="4" class="time-slot slot-calendar '+(holiday?'slot-holiday':'slot-neutral')+'"><span class="calendar-status">'+esc(calendarLabel.toUpperCase())+'</span></td>';
  }
  return ['am_in','am_out','pm_in','pm_out'].map(key=>slotCell(day,key)).join('');
}
function manilaClock(){return new Intl.DateTimeFormat('sv-SE',{timeZone:'Asia/Manila',year:'numeric',month:'2-digit',day:'2-digit',hour:'2-digit',minute:'2-digit',second:'2-digit',hourCycle:'h23'}).format(new Date());}
function embeddedAja(day,key){
  // Use the IN cell as the period's AJA coverage marker. Keep regular OUT
  // clocks normal, except an AM OUT at departure or covered by a cross-noon AJA.
  if(day.travel_order||day.leave_status||day.is_future)return [];
  const slots=day.display_slots||{},clock=slots[key]?.happened_at?.slice(11,19);
  if(!clock)return [];
  const prefix=key.slice(0,2), start=slots[prefix+'_in']?.happened_at?.slice(11,19),end=slots[prefix+'_out']?.happened_at?.slice(11,19);
  const now=manilaClock();
  return (day.aja_periods||[]).filter(p=>{
    if(p.review||!p.out?.time||!p.in?.time||p.out.time>=p.in.time||day.date+' '+p.in.time>now)return false;
    const a=p.out.time,b=p.in.time;
    // Strict overlap excludes a morning pair ending exactly at AJA departure.
    const overlap=start&&end&&start<end&&a<end&&start<b;
    const endpoint=(a<=clock&&clock<=b)||clock.slice(0,5)===a.slice(0,5)||clock.slice(0,5)===b.slice(0,5);
    if(key==='pm_out')return false;
    if(key==='am_out')return clock.slice(0,5)===a.slice(0,5)||(a<'12:00:00'&&b>'12:00:00'&&a<=clock&&clock<=b);
    return overlap||endpoint;
  });
}
function slotCell(day,key){
  const event=day.display_slots?day.display_slots[key]:(day.slots[key]||provisionalOrdinarySlots(day)?.[key]);
  const suggestion=day.historical_suggestions?.[key];
  if(!event&&suggestion){
    return '<td class="time-slot slot-suggested" title="'+esc('Original biometric scan '+suggestion.time+'; device state '+suggestion.device_slot.replace('_',' ').toUpperCase()+'; proposed placement only. HR confirmation required.')+'"><span class="time-value">'+esc(suggestion.time)+'</span><span class="suggested-caption">Suggested</span></td>';
  }
  const origin=event?.origin||(day.slots[key]?'reviewed':'biometric');
  const tone=day.tone==='holiday'?'holiday':
    event?(day.monitoring?.remarks==='Future entry'&&event.happened_at>manilaClock()?'neutral':origin==='manual_sheet'?'sheet':(origin==='reviewed'||origin==='hr_approved'||origin==='remote')?'entry':'provisional'):
      (day.is_future||day.is_weekend?'neutral':'missing');
  const label=origin==='manual_sheet'?'Sheet':origin==='reviewed'?'HR':'Bio';
  const hint=event?event.happened_at.slice(11)+' · '+(origin==='manual_sheet'?'Manual DTR source':origin==='reviewed'?'Reviewed selection':origin==='hr_approved'?'HR-approved adjustment':origin==='remote'?'Remote attendance recorded through the employee portal':'Original biometric time; observed AM/PM placement')+
    (event.verified_slot&&origin!=='remote'?' · Device state: '+event.verified_slot.replace('_',' ').toUpperCase():'')+
    (event.work_code_conflict?' · Work code conflict':event.work_code_pending?' · Work code awaiting synchronization':event.work_code!==undefined&&event.work_code!==''?' · Work code '+event.work_code:event.k14_state_pending?' · Work code not yet available':''):'No entry';
  const aja=embeddedAja(day,key);
  const ajaHint=aja.length?'Regular clock retained; attendance period includes AJA '+aja.map(p=>p.out.time.slice(0,5)+'–'+p.in.time.slice(0,5)).join(' · '):'';
  const departure=aja.some(p=>p.out.time.slice(0,5)===event?.happened_at?.slice(11,16));
  return '<td class="time-slot slot-'+(aja.length?'aja slot-aja-inline':tone)+'" data-origin="'+esc(event?origin:'')+'" title="'+esc([hint,ajaHint].filter(Boolean).join(' · '))+'">'+(event?
    '<span class="time-value">'+esc(event.happened_at.slice(11,19))+'</span>'+(departure?'<span class="aja-coverage-caption">AJA OUT</span>':aja.length?'<span class="aja-coverage-caption">AJA coverage</span>':''):
    '<span class="no-time">—</span>')+'</td>';
}
function filingAttendanceRemark(day, baseStatus){
  const labels={scheduled:'Scheduled AJA',pending_authorization:'AJA pending authorization',awaiting_completion:'AJA awaiting completion',awaiting_verification:'AJA awaiting verification',verified:'AJA completed',document_verified:'AJA document verified',cancellation_pending:'AJA cancellation pending'};
  const records=day.aja_filing_records||[];
  if(!records.length)return {label:baseStatus,kind:'',hint:'',indicator:false};
  const hint=records.map(f=>[f.reference,labels[f.state]||'AJA filing',[f.departure,f.return_time].filter(Boolean).join(' – ')].filter(Boolean).join(' · ')).join(' | ');
  const hasEvidence=day.has_attendance_entries||(day.scans||[]).length||Object.values(day.display_slots||{}).some(Boolean);
  const preserve=day.official_activity||day.activity_label||day.travel_order||day.leave_status||day.documented_status||day.calendar?.holiday_name||day.is_weekend||(day.remark_issues||[]).length||(day.source_conflicts||[]).length;
  const generic=['Upcoming','No entry','AJA'].includes(baseStatus);
  const states=[...new Set(records.map(f=>f.state))];
  const state=states[0];
  const canReplace=!preserve&&generic&&(!hasEvidence||baseStatus==='AJA')&&(baseStatus!=='No entry'||!states.includes('pending_authorization'));
  if(canReplace){
    const label=states.length===1?(labels[state]||'AJA filing'):'AJA filings ('+records.length+')';
    return {label,kind:states.length===1&&state==='cancellation_pending'?'conflict':'aja',hint,indicator:false};
  }
  return {label:baseStatus,kind:'',hint,indicator:true};
}
async function loadDetail({quiet=false,refreshInternship=false}={}){
  if (!selectedEmployee) return;
  const serial=++detailRequest,month=$('detail-month').value||currentMonth(),code=selectedEmployee;
  if(!quiet&&(!activeDtr||activeDtr.employee_code!==code||activeDtr.month!==month))$('daily-rows').innerHTML='<tr><td colspan="13" class="table-empty">Loading attendance…</td></tr>';
  try{
    const data=await api('/api/dtr/monitor?'+new URLSearchParams({employee_code:code,month}));
    if(serial!==detailRequest || code!==selectedEmployee || month!==$('detail-month').value || currentPage!=='employees' || !session)return;
    if(quiet && document.querySelectorAll('dialog[open]').length)return;
    activeDtr=data;
    window.NcscInsights?.updateInternship(data,{force:refreshInternship});
    selectedName=profileDirectoryName(data);
    setTextIfChanged($('detail-name'),selectedName);
    setAttrIfChanged($('detail-name'),'title',data.name_source==='device'?'Name synchronized from K14 device; HR profile is separate':'Employee attendance');
    setTextIfChanged($('detail-department'),departmentLabel(data.department));
    setHtmlIfChanged($('detail-category'),categoryBadge(data.employment_type));
    const scroll=$('daily-table-wrap').scrollTop;
    const changed=setHtmlIfChanged($('daily-rows'),data.days.map(day=>{
      const metrics=day.monitoring||{total_seconds:day.daily_total_seconds,undertime_seconds:day.review.undertime_minutes===null?null:day.review.undertime_minutes*60,overtime_seconds:null,remarks:'For review'};
      const calendarLabel=day.calendar.holiday_name||(day.is_weekend?(day.day==='Sat'?'Saturday':'Sunday'):'');
      const ut=displayUndertimeSeconds(day);
      const estimatedUt=['documented_partial','documented_conflict'].includes(metrics.undertime_origin);
      const utTone=ut==null?'duration-muted':ut>0?'duration-positive':'duration-muted';
      const otTone=metrics.overtime_seconds>0?'duration-positive':'duration-muted';
      const status=metrics.remarks;
      const baseStatus=day.travel_order
        ? (day.display_remark||(['Source difference','Future entry'].includes(status)?'Review':'Travel Order'))
        : (day.display_remark||(!day.has_attendance_entries&&calendarLabel?calendarLabel:status==='Source difference'?'Review':status));
      const filingRemark=filingAttendanceRemark(day,baseStatus);
      const visibleStatus=filingRemark.label;
      const pendingScan=(day.scans||[]).filter(x=>x.source==='k14_live'&&x.work_code_pending&&!x.work_code_conflict&&x.happened_at).map(x=>x.happened_at).sort().pop();
      const pendingBadge=pendingScan?'<span class="monitor-remark remark-progress" title="Biometric scan received. Attendance classification and work code are awaiting confirmation.">Scan '+esc(pendingScan.slice(11,19))+'</span>':'';
      const unassigned=day.display_unassigned_count??day.unassigned_count;
      const assignedIds=new Set(Object.values(day.display_slots||{}).filter(Boolean).map(x=>x.id));
      const rawHint=day.scans.filter(x=>!assignedIds.has(x.id)&&!['AJA','Travel Order','Fieldwork','Official Business'].includes(x.activity_type)).map(x=>x.happened_at.slice(11,19)+(x.k14_punch_type!=null?' · State '+x.k14_punch_type:'')).join(' | ');
      const sourceLabels={am_in:'AM In',am_out:'AM Out',pm_in:'PM In',pm_out:'PM Out'};
      const differences=(day.source_differences||[]).map(key=>sourceLabels[key]||key);
      const detail=[estimatedUt?'Undertime based on recorded hours; verify before final DTR':status,day.official_activity_name,...(day.remark_issues||[]),
        (day.missing_entries||[]).length?'Missing: '+day.missing_entries.join(', '):'',
        differences.length?'Biometric preferred over sheet: '+differences.join(', '):'',
        day.calendar.holiday_name,day.is_weekend?(day.day==='Sat'?'Saturday':'Sunday'):'',day.review.remark, day.review.official_activity?[day.review.official_activity.document,day.review.official_activity.reference].filter(Boolean).join(' · '):'',
        unassigned?'Unassigned punches: '+(rawHint||unassigned):'',filingRemark.hint].filter(Boolean).join(' · ');
      const kind=filingRemark.kind|| (day.official_activity?'complete':day.activity_label?(metrics.complete?(metrics.undertime_seconds>0?'undertime':metrics.overtime_seconds>0?'overtime':'complete'):'missing'):day.documented_status?(day.documented_status==='ABSENT'?'missing':'leave'):day.leave_status?'leave':['Complete','Present'].includes(visibleStatus)?'complete':['Undertime','Undertime (provisional)'].includes(visibleStatus)?'undertime':visibleStatus==='Undertime for review'?'conflict':visibleStatus==='Overtime'?'overtime':['Travel Order','Scheduled Travel Order'].includes(visibleStatus)?'travel':visibleStatus==='AJA'?'aja':visibleStatus==='In progress'?'progress':visibleStatus==='Invalid time sequence'?'missing':visibleStatus==='Incomplete AJA'?'aja':visibleStatus==='Travel Order conflict'?'travel':visibleStatus==='Hours for review'?'pending':(day.remark_issues||[]).length||/^(Missing |Incomplete|Review|Future entry|For review)/.test(visibleStatus)?'conflict':visibleStatus==='No entry'?'missing':!day.has_attendance_entries&&day.calendar.holiday_name?'holiday':['Saturday','Sunday','Weekend'].includes(visibleStatus)?'weekend':'pending');
      return '<tr class="day-row day-'+esc(day.tone)+'" data-date="'+esc(day.date)+'">'+
        '<td class="dtr-date'+(day.is_weekend&&!day.calendar.holiday_name?' calendar-weekend':'')+'"'+(calendarLabel?' title="'+esc(calendarLabel)+'"':'')+'><strong>'+esc(day.date.slice(8))+'</strong><span>'+esc(day.day)+'</span></td>'+
        attendanceTimeCells(day)+
        '<td class="daily-total-value" title="'+esc(estimatedUt?'Documented complete pairs only; missing or unmatched punches need verification':metrics.metrics_origin==='template_recalculated'?'Recalculated using the existing DTR template and resolved attendance times':metrics.metrics_origin==='manual_sheet'?'Manual DTR calculated result':metrics.metrics_origin==='official_activity'?'HR-authorized official activity hours':'Elapsed AM + PM time; '+(metrics.total_seconds??'unknown')+' seconds')+'">'+durationText(metrics.total_seconds)+'</td>'+
        '<td class="undertime-value '+utTone+'" title="'+esc(day.leave_status?'Not applicable on recorded leave':metrics.undertime_origin==='rehabilitation_adjusted'?'Undertime based only on remaining required work after authorized rehabilitation':day.aja_covered_slots?.length&&ut==null?'AJA coverage recorded; hours not automatically credited':calendarLabel?'Not applicable on weekends and holidays':ut==null?'For review':estimatedUt?'Based on recorded hours; verify missing or unmatched punches before payroll':metrics.undertime_origin==='reviewed'?'Saved HR undertime override':metrics.undertime_origin==='template_recalculated'?'Recalculated from resolved DTR time entries':'Available DTR undertime')+'">'+(ut==null?'—':Math.floor(ut/3600))+'</td>'+
        '<td class="undertime-value '+utTone+'">'+(ut==null?'—':String(Math.floor(ut%3600/60)).padStart(2,'0'))+'</td>'+
        '<td class="overtime-value '+otTone+'" title="'+esc(metrics.metrics_origin==='template_recalculated'?'Recalculated DTR excess hours; not payroll overtime approval':'Manual DTR overtime result')+'">'+durationText(metrics.overtime_seconds)+'</td>'+
        activityScanCell(day)+'<td class="day-activities">'+(visibleStatus?'<span title="'+esc(detail===visibleStatus||detail.startsWith(visibleStatus+' · ')?detail:[visibleStatus,detail].filter(Boolean).join(' · '))+'" class="monitor-remark remark-'+kind+'">' +esc(visibleStatus==='Undertime (provisional)'?'Undertime':visibleStatus)+(filingRemark.indicator?'<svg class="filing-remark-icon" viewBox="0 0 16 16" fill="none" stroke="currentColor" stroke-width="1.3" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="3" y="4" width="10" height="9" rx="2"/><path d="M6 4V2.5h4V4M3 8h10"/></svg>':'')+'</span>':pendingBadge?'':'<span class="empty-cell">—</span>')+pendingBadge+'</td>'+
        '<td class="day-action"><button type="button" class="button outline edit-day" data-edit-day="'+esc(day.date)+'" aria-label="'+(session.role==='admin'?'Edit':'View')+' attendance for '+esc(day.date)+'">'+editIcon()+(session.role==='admin'?'Edit':'View')+'</button></td></tr>';
    }).join(''));
    if(changed)$('daily-table-wrap').scrollTop=scroll;
    return true;
  }catch(error){
    if(serial!==detailRequest || code!==selectedEmployee || currentPage!=='employees' || !session)return;
    if(!quiet){$('daily-rows').innerHTML='<tr><td colspan="13" class="table-empty">Unable to load attendance.</td></tr>';toast(error.message,true);}
  }
}
const REVIEW_CLOCKS=['am_in','am_out','pm_in','pm_out','aja_out','aja_in'];
let pickerTarget=null;
function clockInput(key){return $('clock-'+key.replaceAll('_','-'));}
function normalizedClock(value){
  const raw=value.trim();
  if(!raw)return '';
  const m=/^([01]\d|2[0-3]):([0-5]\d)(?::([0-5]\d))?$/.exec(raw);
  return m?m[1]+':'+m[2]+':'+(m[3]||'00'):null;
}
function reviewUndertimeValue(hours,minutes){
  return hours===''&&minutes===''?null:Number(hours||0)*60+Number(minutes||0);
}
function dayReviewHasChanges(context){
  if(!context)return false;
  if(context.day.travel_order){
    return !$('review-reference').disabled&&$('review-reference').value.trim()!==context.initialTravelReference.trim();
  }
  if(REVIEW_CLOCKS.some(key=>{
    const input=clockInput(key);
    return !input.disabled&&normalizedClock(input.value)!==context.initialClocks[key];
  }))return true;
  if(!$('review-ut-hours').disabled&&!$('review-ut-minutes').disabled&&
    reviewUndertimeValue($('review-ut-hours').value,$('review-ut-minutes').value)!==
    reviewUndertimeValue(context.initialUndertime.hours,context.initialUndertime.minutes))return true;
  return !$('review-official-name').disabled&&$('review-official-name').value.trim()!==(context.day.review.official_activity?.name||'');
}
function syncDayReviewSave(){
  const context=dayReviewContext;
  $('save-day-review').disabled=!context||context.account!==session||session?.role!=='admin'||Boolean(context.saving)||!dayReviewHasChanges(context);
}
function clockAdjustments(context){
  const approved={...(context.day.review.approved_times||{})};
  for(const key of REVIEW_CLOCKS){
    const input=clockInput(key);
    if(input.disabled)continue;
    const value=normalizedClock(input.value);
    if(value===null)return null;
    if(value===context.initialClocks[key])continue;
    if(value)approved[key]=value;else delete approved[key];
  }
  return approved;
}
function closeClockPicker(){
  if(pickerTarget)document.querySelector('[data-clock-pick="'+pickerTarget+'"]')?.setAttribute('aria-expanded','false');
  pickerTarget=null;$('clock-picker').classList.add('hidden');
}
function openClockPicker(id){
  const input=$('clock-'+id);
  if(input.disabled)return;
  if(pickerTarget===id){closeClockPicker();return;}
  closeClockPicker();pickerTarget=id;
  document.querySelector('[data-clock-pick="'+id+'"]').setAttribute('aria-expanded','true');
  const parts=(normalizedClock(input.value)||'00:00:00').split(':');
  ['hour','minute','second'].forEach((k,i)=>{$('picker-'+k).value=parts[i];});
  $('clock-picker-title').textContent=input.closest('.clock-field').querySelector('label').textContent;
  $('clock-picker').classList.remove('hidden');
  $('picker-hour').focus();$('picker-hour').select();
}
function applyClockPicker(clear=false){
  if(!pickerTarget)return;
  const values=['hour','minute','second'].map(k=>$('picker-'+k).value.trim());
  if(!clear && values.some((v,i)=>! /^\d{1,2}$/.test(v)||Number(v)>(i===0?23:59))){
    $('day-review-error').textContent='Choose a valid 24-hour time.';$('day-review-error').classList.remove('hidden');return;
  }
  const input=$('clock-'+pickerTarget);
  input.value=clear?'':values.map(v=>v.padStart(2,'0')).join(':');
  input.setCustomValidity('');closeClockPicker();
  $('day-review-error').classList.add('hidden');input.focus();syncDayReviewSave();
}
// The table and editor share effective undertime, not merely the stored override.
function displayUndertimeSeconds(day){
  if(day.work_offday||day.calendar.holiday_name||day.travel_order||(day.is_weekend&&!day.work_plan?.modified))return null;
  if(day.monitoring)return day.monitoring.undertime_seconds??null;
  const reviewed=day.review.undertime_minutes;
  return reviewed==null?null:reviewed*60;
}
function openDayReview(date){
  const day=activeDtr?.days.find(x=>x.date===date);
  if(!day || !session)return;
  dayReviewContext={code:selectedEmployee,month:activeDtr.month,day,account:session,initialClocks:{}};
  const editable=session.role==='admin';
  $('day-review-form').reset();closeClockPicker();$('day-review-error').classList.add('hidden');
  $('day-review-heading').textContent=editable?(day.travel_order?'Edit Travel Order':'Edit attendance'):'Attendance entries';
  $('day-review-context').textContent=selectedName+' · '+date+' ('+day.day+')';
  const periods=day.aja_periods||[];
  for(const key of REVIEW_CLOCKS){
    const isAja=key.startsWith('aja_');
    const entry=isAja?(periods.length===1?periods[0][key.slice(4)]:null):day.display_slots?.[key];
    const input=clockInput(key);
    input.value=normalizedClock(isAja?entry?.time||'':entry?.happened_at.slice(11,19)||'')||'';
    input.setCustomValidity('');
    input.title=entry?.origin==='hr_approved'?'HR-approved adjustment':entry?.origin==='manual_sheet'?'DTR source':entry?.origin==='biometric'?'Biometric entry':'';
    dayReviewContext.initialClocks[key]=input.value;
    input.disabled=!editable||(isAja&&periods.length>1);
    document.querySelector('[data-clock-pick="'+key.replaceAll('_','-')+'"]').disabled=input.disabled;
  }
  const suggested=Object.entries(day.historical_suggestions||{});
  $('review-historical-suggestions').classList.toggle('hidden',!editable||!suggested.length);
  $('review-historical-suggestions').disabled=!editable||!suggested.length;
  $('review-historical-suggestions').textContent='Use suggested biometric '+(suggested.length===1?'entry':'entries');
  $('review-aja-hint').textContent=periods.length>1?'Multiple AJA periods — review separately.':'';
  $('review-aja-hint').classList.toggle('hidden',periods.length<=1);
  const offday=day.is_weekend||Boolean(day.calendar.holiday_name);
  const seconds=displayUndertimeSeconds(day);
  const minutes=seconds==null?null:Math.floor(seconds/60);
  $('review-ut-hours').value=minutes===null?'':Math.floor(minutes/60);
  $('review-ut-minutes').value=minutes===null?'':minutes%60;
  dayReviewContext.initialUndertime={hours:$('review-ut-hours').value,minutes:$('review-ut-minutes').value};
  const fullTravel=day.travel_order===true;
  const editRef=fullTravel;
  $('review-reference').value=fullTravel?(day.travel_reference||''):'';
  dayReviewContext.initialTravelReference=$('review-reference').value;
  $('review-travel-reference').classList.toggle('hidden',!editRef);
  $('review-reference').disabled=!editable||!editRef;
  $('review-reference').required=editable&&editRef;
  $('review-reference').title=fullTravel?(day.travel_source_references||[]).join(' · '):'';
  for(const id of ['review-ut-hours','review-ut-minutes']){
    $(id).disabled=!editable||offday;
    $(id).title=offday?'Not applicable on weekends and holidays':'';
  }
  $('save-day-review').classList.toggle('hidden',!editable);
  $('review-time-section').classList.toggle('hidden',fullTravel);
  $('review-travel-info').classList.toggle('hidden',!fullTravel);
  $('review-travel-info').textContent=fullTravel?'Full-day Travel Order':'';
  const activity=day.review.official_activity;
  const showActivity=!fullTravel&&!day.is_future&&(editable||Boolean(activity));
  $('review-official-section').classList.toggle('hidden',!showActivity);
  $('review-official-name').value=activity?.name||'';
  $('review-official-name').disabled=!editable||!showActivity;
  const legacyCredit=activity?.credited_minutes;
  $('review-legacy-activity-hint').classList.toggle('hidden',legacyCredit==null);
  $('review-legacy-activity-hint').textContent=legacyCredit==null?'':'Prior credit: '+Math.floor(legacyCredit/60)+'h '+String(legacyCredit%60).padStart(2,'0')+'m · Enter AM/PM times';
  syncDayReviewSave();
  $('day-review-dialog').showModal();
}
function useHistoricalSuggestions(){
  const context=dayReviewContext;
  if(!context||context.account!==session||session.role!=='admin')return;
  context.acceptedHistorical={};
  for(const [key,suggestion] of Object.entries(context.day.historical_suggestions||{})){
    const input=clockInput(key);
    if(input.disabled||input.value)continue;
    input.value=suggestion.time;
    context.acceptedHistorical[key]=suggestion;
  }
  $('review-historical-suggestions').disabled=true;syncDayReviewSave();
}
async function saveDayReview(event){
  event.preventDefault();
  const context=dayReviewContext;
  if(!context || context.account!==session || session.role!=='admin'||context.saving||!dayReviewHasChanges(context)){syncDayReviewSave();return;}
  const payload={version:context.day.review.version};
  for(const key of REVIEW_CLOCKS.slice(0,4))payload[key]=context.day.slots[key]?.id||null;
  let regularChanged=false;
  if(!context.day.travel_order){
    const approved=clockAdjustments(context);
    if(approved===null){
      $('day-review-error').textContent='Use HH:MM or HH:MM:SS (24-hour time).';$('day-review-error').classList.remove('hidden');return;
    }
    const before=context.day.review.approved_times||{};
    regularChanged=REVIEW_CLOCKS.slice(0,4).some(k=>approved[k]!==before[k]);
    for(const key of REVIEW_CLOCKS.slice(0,4))if(approved[key]&&approved[key]!==before[key])payload[key]=null;
    // Explicitly accepted suggestions save the original punch ID, not a
    // fabricated manual timestamp. A subsequently edited clock remains a
    // normal HR adjustment, and cancelling the dialog writes nothing.
    for(const [key,suggestion] of Object.entries(context.acceptedHistorical||{})){
      if(normalizedClock(clockInput(key).value)===suggestion.time){
        payload[key]=suggestion.id;
        delete approved[key];
        regularChanged=true;
      }
    }
    payload.approved_times=approved;
  }
  const h=$('review-ut-hours').value,m=$('review-ut-minutes').value;
  // Display source-derived values without silently converting them into overrides.
  const undertimeUnchanged=reviewUndertimeValue(h,m)===reviewUndertimeValue(context.initialUndertime.hours,context.initialUndertime.minutes);
  payload.undertime_minutes=context.day.is_weekend||context.day.calendar.holiday_name||context.day.travel_order
    ?context.day.review.undertime_minutes
    :undertimeUnchanged?(regularChanged?null:context.day.review.undertime_minutes)
    :reviewUndertimeValue(h,m);
  payload.activity_type=context.day.review.activity_type;
  payload.activity_reference=context.day.review.activity_reference;
  if(context.day.travel_order && $('review-reference').value.trim()!==context.initialTravelReference){
    payload.activity_type='Travel Order';
    payload.activity_reference=$('review-reference').value.trim();
  }
  payload.remark=context.day.review.remark;
  // The activity is only a remark. Existing credits from the old editor
  // remain unchanged until HR replaces them with four approved clock entries.
  if(!$('review-official-name').disabled){
    const name=$('review-official-name').value.trim();
    const previous=context.day.review.official_activity;
    payload.official_activity=name?{name,document:previous?.document||'',reference:previous?.reference||'',credited_minutes:null}:null;
    if(name&&previous?.credited_minutes!=null){
      const values=REVIEW_CLOCKS.slice(0,4).map(key=>normalizedClock(clockInput(key).value));
      if(values.some(Boolean)){
        if(!values.every(Boolean)){
          $('day-review-error').textContent='Enter all four AM/PM times to replace the previously credited activity hours.';
          $('day-review-error').classList.remove('hidden');return;
        }
        // Reuse original punches where they match the approved entries; save
        // explicitly entered manual times as HR adjustments, never as scans.
        for(const [i,key] of REVIEW_CLOCKS.slice(0,4).entries()){
          const entry=context.day.display_slots?.[key];
          if(entry?.id&&entry.happened_at.slice(11,19)===values[i]){
            payload[key]=entry.id;delete payload.approved_times[key];
          }else{
            payload[key]=null;payload.approved_times[key]=values[i];
          }
        }
        if(undertimeUnchanged)payload.undertime_minutes=null;
      }else payload.official_activity.credited_minutes=previous.credited_minutes;
    }
  }
  context.saving=true;syncDayReviewSave();$('day-review-error').classList.add('hidden');
  const feedback=beginActionFeedback('save-day-review','Saving…','Saved');
  try{
    const result=await api('/api/attendance/'+encodeURIComponent(context.code)+'/'+context.day.date,{method:'PUT',body:JSON.stringify(payload)});
    if(context.account!==session)return;
    if(result?.changed===false){
      feedback.reset();$('day-review-dialog').close();toast('No changes to save.');return;
    }
    await feedback.success();if(context.account!==session)return;feedback.reset();
    $('day-review-dialog').close();toast('Attendance review saved.');
    if(selectedEmployee===context.code && $('detail-month').value===context.month)await loadDetail({quiet:true,refreshInternship:true});
  }catch(error){if(context.account===session){$('day-review-error').textContent=error.message;$('day-review-error').classList.remove('hidden');}}
  finally{feedback.reset();context.saving=false;syncDayReviewSave();}
}
function calendarDateChanged(){
  const day=activeDtr?.days.find(x=>x.date===$('calendar-date').value);
  $('calendar-name').value=day?.calendar.holiday_name||'';$('calendar-error').classList.add('hidden');
}
function openCalendar(){
  if(!activeDtr || session?.role!=='admin')return;
  $('calendar-date').innerHTML=activeDtr.days.map(day=>'<option value="'+day.date+'">'+day.date+' ('+day.day+')</option>').join('');
  calendarDateChanged();$('calendar-dialog').showModal();
}
async function saveCalendar(event){
  event.preventDefault();
  if(!activeDtr || session?.role!=='admin'||$('save-calendar').disabled)return;
  const day=activeDtr.days.find(x=>x.date===$('calendar-date').value),account=session;
  if(!day)return;
  $('save-calendar').disabled=true;$('calendar-error').classList.add('hidden');
  const feedback=beginActionFeedback('save-calendar','Saving…','Saved');
  try{
    await api('/api/attendance-calendar/'+day.date,{method:'PUT',body:JSON.stringify({version:day.calendar.version,holiday_name:$('calendar-name').value.trim()})});
    if(session!==account)return;
    await feedback.success();if(session!==account)return;feedback.reset();
    $('calendar-dialog').close();toast('Attendance calendar updated.');await loadDetail({quiet:true});
  }catch(error){if(session===account){$('calendar-error').textContent=error.message;$('calendar-error').classList.remove('hidden');}}
  finally{feedback.reset();$('save-calendar').disabled=false;}
}
function stopAttendanceRefresh(){attendanceRefreshEpoch++;clearTimeout(attendanceRefreshTimer);attendanceRefreshTimer=null;}
const ATTENDANCE_REFRESH_MS=1000, ATTENDANCE_FULL_REFRESH_MS=30000;
function startAttendanceRefresh(){
  stopAttendanceRefresh();
  const epoch=attendanceRefreshEpoch;
  const active=()=>epoch===attendanceRefreshEpoch&&['employees','profiles'].includes(currentPage)&&session&&!document.hidden;
  const canRefresh=()=>active()&&!document.querySelector('dialog[open]')&&(currentPage!=='profiles'||(!profileMenuTrigger&&!profileArchiveBusy));
  const viewKey=()=>currentPage==='profiles'?'profiles:'+profileArchived:('employees:'+String(selectedEmployee||'')+':'+($(selectedEmployee?'detail-month':'register-month').value||currentMonth()));
  let lastRevision=null,lastFull=0,lastView=null;
  const tick=async()=>{
    if(!active())return;
    const started=performance.now();
    try{
      if(canRefresh()){
        const view=viewKey();
        let revision=null;
        const controller=new AbortController();
        const timeout=setTimeout(()=>controller.abort(),10000);
        try{revision=(await api('/api/attendance/refresh-state',{cache:'no-store',signal:controller.signal})).revision||null;}
        catch(error){/* A failed lightweight check must not prevent normal refresh. */}
        finally{clearTimeout(timeout);}
        if(canRefresh()&&view===viewKey()&&(!revision||revision!==lastRevision||view!==lastView||Date.now()-lastFull>=ATTENDANCE_FULL_REFRESH_MS)){
          const success=currentPage==='profiles'?await loadProfiles({quiet:true}):selectedEmployee?await loadDetail({quiet:true}):await loadRegister({quiet:true});
          if(success&&canRefresh()&&view===viewKey()){lastRevision=revision;lastFull=Date.now();lastView=view;}
        }
      }
    }finally{
      if(active())attendanceRefreshTimer=setTimeout(tick,Math.max(100,ATTENDANCE_REFRESH_MS-(performance.now()-started)));
    }
  };
  if(active())attendanceRefreshTimer=setTimeout(tick,ATTENDANCE_REFRESH_MS);
}
function deviceRefreshAllowed(){
  return Boolean(session && currentPage==='staff' && !document.hidden);
}
function deviceRefreshMessage(message){
  if($('lan-live-status').textContent!==message)$('lan-live-status').textContent=message;
}
function stopDeviceRefresh(){
  deviceRefreshEpoch++;
  clearTimeout(deviceRefreshTimer);
  deviceRefreshTimer=null;
  deviceStatusController?.abort();
}
function startDeviceRefresh(){
  stopDeviceRefresh();
  if(!deviceRefreshAllowed())return;
  const epoch=deviceRefreshEpoch;
  const tick=async()=>{
    deviceRefreshTimer=null;
    if(epoch!==deviceRefreshEpoch || !deviceRefreshAllowed())return;
    await refreshDeviceStatus({quiet:true});
    if(epoch===deviceRefreshEpoch && deviceRefreshAllowed())
      deviceRefreshTimer=setTimeout(tick,DEVICE_REFRESH_MS);
  };
  deviceRefreshTimer=setTimeout(tick,DEVICE_REFRESH_MS);
}
function renderDeviceStatus(data){
    $('lan-ip').textContent=data.host;
    $('lan-port').textContent=data.port??'—';
    $('lan-badge').textContent=data.sync_enabled?'Connector sync on':'Not synchronized';
    $('lan-message').textContent=data.message;
    const sync=data.attendance_sync||{};
    $('lan-sync').textContent=sync.in_progress?'Import in progress':
      (sync.enabled?'On (every '+sync.interval_seconds+' seconds)':'Off (manual reads available)');
    $('lan-connector').textContent=sync.connector_available?(sync.source_mode==='bionet'?'ZKBio Time.Net':'Available (local file)'):'Unavailable';
    $('lan-connector').title=sync.connector_message||'';
    $('lan-total-records').textContent=Number(sync.total_imported||0).toLocaleString();
    $('lan-probe-status').textContent=data.probe_enabled?'Enabled':'Disabled';
    $('lan-last-sync').textContent=sync.last_success_at||'—';
    $('lan-new-records').textContent=sync.last_inserted==null?'—':String(sync.last_inserted);
    $('lan-sync-result').textContent=sync.latest_result||'Not yet synchronized';
    $('lan-sync-error').textContent=[data.configuration_error,sync.last_error,
      sync.connector_available?'':sync.connector_message].filter(Boolean).filter((value,index,items)=>items.indexOf(value)===index).join(' ');
    $('probe-lan').disabled=session.role!=='admin'||!data.probe_enabled;
    $('sync-connector').disabled=session.role!=='admin'||connectorReadPending;
    window.NcscInsights?.renderBiometric(data);
}
async function refreshDeviceStatus({quiet=false,fresh=false}={}){
  // Keep one status request in flight. A manual read waits, then fetches fresh.
  while(deviceStatusRequest){
    await deviceStatusRequest;
    if(!fresh)return;
  }
  if(!deviceRefreshAllowed())return;
  const epoch=deviceRefreshEpoch,account=session;
  const controller=new AbortController();
  deviceStatusController=controller;
  const timeout=setTimeout(()=>controller.abort(),15000);
  const stillCurrent=()=>epoch===deviceRefreshEpoch && session===account && deviceRefreshAllowed();
  const request=(async()=>{
    try{
      const data=await api('/api/device/status',{signal:controller.signal,cache:'no-store'});
      if(!stillCurrent())return;
      renderDeviceStatus(data);
      deviceRefreshMessage('Automatic status updates.');
      window.NcscInsights?.deviceError(false);
    }catch(error){
      if(!stillCurrent())return;
      deviceRefreshMessage('Live status temporarily unavailable. Retrying automatically.');
      window.NcscInsights?.deviceError(true);
      if(!quiet)toast(error.name==='AbortError'?'Status request timed out. Retrying automatically.':error.message,true);
    }
  })();
  deviceStatusRequest=request;
  try{await request;}
  finally{
    clearTimeout(timeout);
    if(deviceStatusRequest===request)deviceStatusRequest=null;
    if(deviceStatusController===controller)deviceStatusController=null;
  }
}
async function loadDevice(){
  const epoch=deviceRefreshEpoch,account=session;
  try{
    await refreshDeviceStatus({fresh:true});
    if(epoch!==deviceRefreshEpoch || session!==account || currentPage!=='staff')return;
    const codes=await api('/api/work-codes');
    if(epoch!==deviceRefreshEpoch || session!==account || currentPage!=='staff')return;
    workCodeRows=codes.items;
    $('code-rows').innerHTML=codes.items.length?codes.items.map(row=>
      '<tr><td>'+esc(row.device_id)+'</td><td><span class="code-pill">'+esc(row.work_code)+'</span></td>'+
      '<td>'+esc(row.activity_type)+'</td><td><span class="direction-pill '+(row.direction==='IN'?'direction-in':row.direction==='OUT'?'direction-out':'direction-unmapped')+'">'+esc(row.direction||'Unspecified')+'</span></td><td>'+esc(row.label||'Unmapped')+'</td>'+
      '<td>'+Number(row.scan_count||0)+'</td>'+
      '<td class="directory-action-cell">'+(session.role==='admin'?'<button class="text-link" type="button" data-map-code="'+
      esc(row.device_id)+'|'+esc(row.work_code)+'">Edit mapping</button>':'')+'</td></tr>'
    ).join(''):'<tr><td colspan="7">No device work codes recorded yet.</td></tr>';
  }catch(error){toast(error.message,true);}
}
async function syncConnector(){
  if(connectorReadPending)return;
  connectorReadPending=true;
  $('sync-connector').disabled=true;
  try{
    const data=await api('/api/device/sync',{method:'POST'});
    const added=data.records_inserted;
    toast(added===0?'Success — No new records':'Success — '+added+' new record'+(added===1?'':'s')+'.');
    await loadDevice();
  }catch(error){
    toast(error.message,true);
    try{await loadDevice();}catch(_){}
  }finally{connectorReadPending=false;$('sync-connector').disabled=session?.role!=='admin';}
}
async function probeDevice(){
  $('probe-lan').disabled=true;
  try{
    const data=await api('/api/device/probe',{method:'POST'});
    $('lan-message').textContent=data.detail;
    toast(data.detail, data.result==='tcp_unconfirmed');
  }catch(error){toast(error.message,true);}
  finally{$('probe-lan').disabled=session.role!=='admin';}
}
function uploadBody(file){const form=new FormData();form.append('file',file);return form;}
async function processUsb(previewOnly){
  const file=$('usb-file').files[0];
  if (!file){toast('Select a USB attendance file first.',true);return;}
  if (file.size>2*1024*1024){toast('File is larger than 2 MB.',true);return;}
  if (!previewOnly && !usbPreviewOkay){toast('Preview the file before importing.',true);return;}
  const busyDialog=$('attendance-import-dialog');
  if(busyDialog.getAttribute('aria-busy')==='true')return;
  busyDialog.setAttribute('aria-busy','true');
  const owner=session,feedback=previewOnly?null:beginActionFeedback($('usb-form').querySelector('button[type=submit]'),'Merging…','Merged');
  try{
    const result=await api(previewOnly?'/api/imports/preview':'/api/imports',
      {method:'POST',body:uploadBody(file)});
    const output=$('usb-result');
    output.classList.remove('hidden');
    output.className='upload-result '+(previewOnly?'import-preview':'import-success');
    if (previewOnly){
      usbPreviewOkay=result.format==='source'&&!result.already_imported;
      if(result.already_imported)output.className='upload-result import-warning';
      output.textContent=result.format==='report'
        ?'Excel report preview only. It cannot create raw scan events. Use the staff import for names.'
        :'Preview: '+result.rows+' scans · '+result.employees+' IDs · '+result.earliest+' to '+result.latest+
         (result.already_imported?' · File already imported':'');
    }else{
      output.textContent='Merge complete · '+result.inserted+' new scans added · '+result.duplicates+' duplicate scans skipped.';
      usbPreviewOkay=false;
      if(owner===session)await feedback?.success();if(owner!==session)return;feedback?.reset();
      toast('Attendance import completed.');loadRegister();
    }
  }catch(error){toast(error.message,true);}
  finally{feedback?.reset();busyDialog.removeAttribute('aria-busy');}
}
async function processRoster(previewOnly){
  const file=$('roster-file').files[0];
  if (!file){toast('Select a staff file first.',true);return;}
  if (file.name.toLowerCase().includes('fp10')){toast('Do not upload fingerprint templates.',true);return;}
  if (!previewOnly && !rosterPreviewOkay){toast('Preview the staff file first.',true);return;}
  const busyDialog=$('user-import-dialog');
  if(busyDialog.getAttribute('aria-busy')==='true')return;
  busyDialog.setAttribute('aria-busy','true');
  const owner=session,feedback=previewOnly?null:beginActionFeedback($('roster-form').querySelector('button[type=submit]'),'Synchronizing…','Synchronized');
  try{
    const result=await api(previewOnly?'/api/employees/import/preview':'/api/employees/import',
      {method:'POST',body:uploadBody(file)});
    const output=$('roster-result');
    output.classList.remove('hidden');
    rosterPreviewOkay=previewOnly;
    output.className='upload-result '+(previewOnly?'import-preview':'import-success');
    output.textContent=(previewOnly?'Preview':'User sync complete')+': '+result.total+
      ' staff · New '+result.counts.new+' · Fill '+result.counts.fill+
      ' · Conflicts '+result.counts.conflict+' (not overwritten)';
    if(!previewOnly){rosterPreviewOkay=false;if(owner===session)await feedback?.success();if(owner!==session)return;feedback?.reset();toast('Device user names synchronized from file.');}
  }catch(error){toast(error.message,true);}
  finally{feedback?.reset();busyDialog.removeAttribute('aria-busy');}
}
function updateCodeDirectionVisibility(){
  const permitted=['AJA','Travel Order'].includes($('code-activity').value);
  $('code-direction-field').classList.toggle('hidden',!permitted);
  $('code-direction-help').classList.toggle('hidden',!permitted);
  if(!permitted)$('code-direction').value='Unspecified';
}
function openCodeEditor(device,code){
  const saved=workCodeRows.find(row=>row.device_id===device && row.work_code===code);
  $('code-device').value=device;
  $('code-number').value=code;
  $('code-label').value=saved?.label||'';
  $('code-activity').value=saved?.activity_type||'Unclassified';
  $('code-direction').value=saved?.direction||'Unspecified';
  updateCodeDirectionVisibility();
  $('code-dialog').showModal();
}
async function saveCode(event){
  event.preventDefault();
  const device=$('code-device').value,code=$('code-number').value;
  const busyDialog=$('code-dialog'),owner=session;
  if(busyDialog.getAttribute('aria-busy')==='true')return;
  busyDialog.setAttribute('aria-busy','true');
  const feedback=beginActionFeedback($('code-form').querySelector('button[type=submit]'),'Saving…','Saved');
  try{
    await api('/api/work-codes/'+encodeURIComponent(device)+'/'+encodeURIComponent(code),{
      method:'PUT',body:JSON.stringify({
        label:$('code-label').value,
        activity_type:$('code-activity').value,
        direction:$('code-direction').value
      })
    });
    if(owner!==session)return;await feedback.success();if(owner!==session)return;feedback.reset();
    $('code-dialog').close();toast('IN/OUT code mapping saved locally. K14 device unchanged.');loadDevice();
    if(selectedEmployee && currentPage==='employees')void loadDetail({quiet:true});
  }catch(error){toast(error.message,true);}
  finally{feedback.reset();busyDialog.removeAttribute('aria-busy');}
}
const attendanceMonthNames=Array.from({length:12},(_,i)=>new Intl.DateTimeFormat('en-US',{month:'short',timeZone:'UTC'}).format(new Date(Date.UTC(2020,i,1))));
const attendanceMonthFull=new Intl.DateTimeFormat('en-US',{month:'long',year:'numeric',timeZone:'UTC'});
function setAttendanceMonth(id,value){
  const input=$(id);
  input.value=value;
  const selected=input.value||currentMonth();
  const [year,month]=selected.split('-').map(Number);
  const text=attendanceMonthFull.format(new Date(Date.UTC(year,month-1,1)));
  const trigger=$(id+'-trigger');
  trigger.querySelector('.month-trigger-value').textContent=text;
  trigger.setAttribute('aria-label',(id==='payroll-month'?'Payroll month: ':'Reporting month: ')+text);
}
function initializeAttendanceMonthPicker(){
  const dialog=$('attendance-month-picker'),grid=$('month-picker-grid'),yearGrid=$('month-year-grid'),yearTrigger=$('month-year-trigger');
  const minYear=1900,maxYear=2100,yearsPerPage=12;
  let target=null,year=0,anchor=null,yearMode=false,yearPage=minYear;
  const pageFor=value=>minYear+Math.floor((value-minYear)/yearsPerPage)*yearsPerPage;
  function render(){
    $('month-year-value').textContent=String(year);
    yearTrigger.setAttribute('aria-expanded',String(yearMode));
    yearTrigger.setAttribute('aria-label',yearMode?'Return to month selection':'Choose year: '+year);
    yearTrigger.title=yearMode?'Double-click to return to months':'Double-click to choose year';
    $('month-year-prev').setAttribute('aria-label',yearMode?'Previous years':'Previous year');
    $('month-year-next').setAttribute('aria-label',yearMode?'Next years':'Next year');
    $('month-year-prev').disabled=yearMode?yearPage<=minYear:year<=minYear;
    $('month-year-next').disabled=yearMode?yearPage+yearsPerPage>maxYear:year>=maxYear;
    grid.hidden=yearMode;yearGrid.hidden=!yearMode;
    if(yearMode){
      yearGrid.replaceChildren(...Array.from({length:Math.min(yearsPerPage,maxYear-yearPage+1)},(_,index)=>{
        const value=yearPage+index,b=document.createElement('button');
        b.type='button';b.textContent=String(value);b.dataset.yearValue=String(value);
        b.setAttribute('aria-pressed',String(value===year));return b;
      }));
      return;
    }
    const current=currentMonth(),selected=$(target).value;
    grid.replaceChildren(...attendanceMonthNames.map((name,index)=>{
      const value=String(year)+'-'+String(index+1).padStart(2,'0');
      const b=document.createElement('button');b.type='button';b.textContent=name;
      b.dataset.monthValue=value;b.setAttribute('aria-pressed',String(value===selected));
      b.setAttribute('aria-label',attendanceMonthFull.format(new Date(Date.UTC(year,index,1))));
      if(value===current)b.classList.add('is-current');
      return b;
    }));
  }
  function position(){
    if(!anchor||!dialog.open)return;
    NCSCPickerPosition.place(anchor,dialog,{gap:8,minVisible:120});
  }
  function focusGrid(active){
    (active.querySelector('[aria-pressed="true"]')||active.firstElementChild)?.focus();
  }
  function switchMode(next){
    yearMode=next;if(next)yearPage=pageFor(year);
    render();position();focusGrid(next?yearGrid:grid);
  }
  function choose(value){
    if(!target)return;
    const id=target,previous=$(id).value;
    setAttendanceMonth(id,value);dialog.close();
    if($(id).value!==previous)$(id).dispatchEvent(new Event('change',{bubbles:true}));
  }
  document.querySelectorAll('[data-month-target]').forEach(b=>b.addEventListener('click',()=>{
    target=b.dataset.monthTarget;anchor=b;year=Number(($(target).value||currentMonth()).slice(0,4));
    $('month-picker-title').textContent=target==='payroll-month'?'Payroll month':'Reporting month';
    yearMode=false;render();anchor.setAttribute('aria-expanded','true');dialog.showModal();position();
    focusGrid(grid);
  }));
  // Mouse users double-click the plain year; keyboard and touch users
  // retain an accessible single activation without a visible chevron.
  let yearPointerType='mouse';
  yearTrigger.addEventListener('pointerdown',e=>{yearPointerType=e.pointerType||'mouse';});
  yearTrigger.addEventListener('click',e=>{
    if(e.detail===0||(yearPointerType==='touch'&&e.detail===1))switchMode(!yearMode);
  });
  yearTrigger.addEventListener('dblclick',e=>{
    if(yearPointerType!=='touch'){e.preventDefault();switchMode(!yearMode);}
  });
  grid.addEventListener('click',e=>{const b=e.target.closest('[data-month-value]');if(b)choose(b.dataset.monthValue);});
  yearGrid.addEventListener('click',e=>{const b=e.target.closest('[data-year-value]');if(b){year=Number(b.dataset.yearValue);switchMode(false);}});
  for(const active of [grid,yearGrid])active.addEventListener('keydown',e=>{
    const buttons=[...active.querySelectorAll('button')],i=buttons.indexOf(document.activeElement);
    const delta={ArrowLeft:-1,ArrowRight:1,ArrowUp:-4,ArrowDown:4}[e.key];
    if(i>=0&&delta!==undefined){e.preventDefault();buttons[(i+delta+buttons.length)%buttons.length].focus();}
  });
  function step(direction){
    if(yearMode){
      const next=yearPage+direction*yearsPerPage;
      if(next>=minYear&&next<=maxYear){yearPage=next;render();position();}
    }else if(year+direction>=minYear&&year+direction<=maxYear){year+=direction;render();position();}
  }
  $('month-year-prev').addEventListener('click',()=>step(-1));
  $('month-year-next').addEventListener('click',()=>step(1));
  dialog.addEventListener('cancel',e=>{if(yearMode){e.preventDefault();switchMode(false);}});
  dialog.addEventListener('close',()=>{if(anchor){anchor.setAttribute('aria-expanded','false');if(anchor.getClientRects().length)anchor.focus();}target=null;anchor=null;});
  window.addEventListener('resize',position);
}
// A deliberate backdrop click dismisses a modal, never a click on its padding
// or a selection/drag that began inside it.
// Reuse explicit row actions without intercepting links, buttons or inputs.
function bindRowShortcut(host,selector,allowed,activate){
  function action(event){
    if(event.target.closest('.directory-action-cell,button,a,input,select,textarea,[contenteditable]'))return null;
    const row=event.target.closest('tr');
    const trigger=row?.querySelector(selector);
    return trigger&&!trigger.disabled&&allowed()?trigger:null;
  }
  host.addEventListener('dblclick',event=>{
    const trigger=action(event);if(!trigger)return;
    event.preventDefault();void activate(trigger);
  });
  host.addEventListener('mousedown',event=>{
    if(event.button===0&&event.detail===2&&action(event))event.preventDefault();
  });
}
function initializeModalDismissal(){
  function outside(dialog,event){
    if(event.target!==dialog)return false;
    const r=dialog.getBoundingClientRect();
    return event.clientX<r.left||event.clientX>=r.right||event.clientY<r.top||event.clientY>=r.bottom;
  }
  document.querySelectorAll('dialog').forEach(dialog=>{
    let start=null,endOutside=false;
    const reset=()=>{start=null;endOutside=false;};
    dialog.addEventListener('pointerdown',event=>{
      reset();
      if(event.isPrimary&&event.button===0&&outside(dialog,event))
        start={id:event.pointerId,x:event.clientX,y:event.clientY};
    });
    dialog.addEventListener('pointerup',event=>{
      endOutside=!!start&&event.pointerId===start.id&&outside(dialog,event)&&
        Math.hypot(event.clientX-start.x,event.clientY-start.y)<=10;
    });
    dialog.addEventListener('pointercancel',reset);
    dialog.addEventListener('close',reset);
    dialog.addEventListener('click',event=>{
      const dismiss=dialog.open&&start&&endOutside&&outside(dialog,event);
      reset();
      if(!dismiss)return;
      if(dialog.matches('[aria-busy="true"]')||(dialog.id==='day-review-dialog'&&dayReviewContext?.saving)||dialog.querySelector('[aria-busy="true"],#save-calendar:disabled'))return;
      if(dialog.id==='dtr-preview-dialog')closeDtrPreview();
      else dialog.close();
    });
  });
}
async function initialize(){
  initializeAdminAja();
  initializeAttendanceMonthPicker();
  initializeModalDismissal();
  window.addEventListener('pagehide',rememberWorkspaceLocation);
  initializeProfileSelects();
  initializeProfileValidation();
  document.addEventListener('visibilitychange',()=>{
    if(!document.hidden)updateWorkspaceClock();
    if(document.hidden){
      stopDeviceRefresh();
      stopAttendanceRefresh();
    }else if(deviceRefreshAllowed()){
      startDeviceRefresh();
      void refreshDeviceStatus({quiet:true,fresh:true});
    }
    if(!document.hidden && session && currentPage==='profiles'){
      startAttendanceRefresh();
      if(!profileMenuTrigger&&!document.querySelector('dialog[open]'))void loadProfiles({quiet:true});
    }
    if(!document.hidden && session && currentPage==='employees'){
      startAttendanceRefresh();
      if(!document.querySelectorAll('dialog[open]').length){
        if(selectedEmployee)void loadDetail({quiet:true});else void loadRegister({quiet:true});
      }
    }
  });
  const clockDate = new Intl.DateTimeFormat('en-PH',{
    weekday:'short',day:'numeric',month:'short',year:'numeric',timeZone:'Asia/Manila'
  });
  const clockTime = new Intl.DateTimeFormat('en-PH',{
    hour:'2-digit',minute:'2-digit',second:'2-digit',hour12:true,timeZone:'Asia/Manila'
  });
  function updateWorkspaceClock(){
    const now=new Date();
    setTextIfChanged($('today'),clockDate.format(now));
    setTextIfChanged($('live-time'),clockTime.format(now));
    setAttrIfChanged($('live-time'),'datetime',now.toISOString());
  }
  updateWorkspaceClock();
  window.setInterval(updateWorkspaceClock,1000);
  $('login-form').addEventListener('submit',async event=>{
    event.preventDefault();
    $('login-error').classList.add('hidden');
    $('login-submit').disabled=true;
    try{
      session=await api('/api/login',{method:'POST',body:JSON.stringify({
        username:$('login-username').value,password:$('login-password').value
      })});
      $('login-form').reset();await showApp();
    }catch(error){
      $('login-error').textContent=error.message;$('login-error').classList.remove('hidden');
    }finally{$('login-submit').disabled=false;}
  });
  const signOut=async()=>{
    try{await api('/api/logout',{method:'POST'});session=null;showLogin();}
    catch(error){toast(error.message,true);}
  };
  $('logout-sidebar').addEventListener('click',signOut);
  document.querySelectorAll('[data-page],[data-go]').forEach(node=>
    node.addEventListener('click',()=>navigate(node.dataset.page||node.dataset.go)));
  $('employee-filter').addEventListener('submit',e=>{e.preventDefault();applyRegisterFilters();});
  document.querySelectorAll('[data-live-filter]').forEach(button=>button.addEventListener('click',()=>{
    liveFilter=button.dataset.liveFilter;
    $('employee-search').value='';
    updateRegisterSearchControl();
    renderRegister();
    $('attendance-register-panel').querySelector('.table-wrap').scrollTop=0;
  }));
  const kpiStrip=document.querySelector('.live-kpi-strip');
  kpiStrip.addEventListener('wheel',e=>{
    if(kpiStrip.scrollWidth>kpiStrip.clientWidth && Math.abs(e.deltaY)>Math.abs(e.deltaX)){
      e.preventDefault();
      kpiStrip.scrollLeft+=e.deltaY*(e.deltaMode===1?16:e.deltaMode===2?kpiStrip.clientWidth:1);
    }
  },{passive:false});
  $('employee-search').addEventListener('input',applyRegisterFilters);
  $('clear-employee-search').addEventListener('click',()=>{$('employee-search').value='';applyRegisterFilters();$('employee-search').focus();});
  $('register-month').addEventListener('change',()=>{applyRegisterFilters();void loadRegister({quiet:true});});
  $('close-profile').addEventListener('click',()=>$('profile-dialog').close());
  $('cancel-profile').addEventListener('click',()=>$('profile-dialog').close());
  $('profile-dialog').addEventListener('cancel',event=>{if(profileSaving)event.preventDefault();});
  $('profile-dialog').addEventListener('close',()=>{closeProfileSelects();window.NcscLeave?.closeSharedPickers();profileFormToken++;});
  $('toast-dismiss').addEventListener('click',dismissToast);
  $('profile-form').addEventListener('submit',saveProfile);
  $('profile-filter').addEventListener('submit',event=>{event.preventDefault();renderProfiles();});
  $('profile-search').addEventListener('input',renderProfiles);
  document.querySelectorAll('[data-profile-category]').forEach(node=>node.addEventListener('click',()=>{
    profileCategory=node.dataset.profileCategory;renderProfiles();
    $('employee-profile-panel').querySelector('.table-wrap').scrollTop=0;
  }));
  $('profile-rows').addEventListener('click',event=>{
    const button=event.target.closest('[data-profile-more]');if(button)openProfileMenu(button);
  });
  async function editDirectoryProfile(code){
    if(!code||session?.role!=='admin'||currentPage!=='profiles'||profileArchived||profileArchiveBusy||profileShortcutBusy||$('profile-dialog').open||$('profile-archive-dialog').open)return;
    closeProfileMenu();closeNewProfiles();profileShortcutBusy=true;
    try{await openProfile(code);}finally{profileShortcutBusy=false;}
  }
  $('profile-new-trigger').addEventListener('click',toggleNewProfiles);
  $('profile-new-close').addEventListener('click',()=>closeNewProfiles(true));
  document.addEventListener('pointerdown',event=>{
    if(!event.target.closest('#profile-new-section,#profile-new-trigger,#profile-action-menu'))closeNewProfiles();
  });
  document.addEventListener('keydown',event=>{
    if(event.key==='Escape'&&!profileMenuTrigger&&$('profile-new-section').matches(':popover-open')){event.preventDefault();closeNewProfiles(true);}
  });
  window.addEventListener('resize',()=>{closeProfileMenu();closeNewProfiles();});
  $('profile-new-list').addEventListener('click',event=>{
    const complete=event.target.closest('[data-profile-complete]');
    if(complete){void editDirectoryProfile(complete.dataset.profileComplete);return;}
    const more=event.target.closest('[data-profile-more]');
    if(more)openProfileMenu(more);
  });
  $('profile-menu-edit').addEventListener('click',()=>{const code=profileMenuRow?.employee_code;closeProfileMenu();void editDirectoryProfile(code);});
  bindRowShortcut($('profile-rows'),'[data-profile-more]',()=>session?.role==='admin'&&currentPage==='profiles'&&!profileArchived&&!profileArchiveBusy&&!profileShortcutBusy&&!$('profile-dialog').open&&!$('profile-archive-dialog').open,trigger=>editDirectoryProfile(trigger.dataset.profileMore));
  $('profile-menu-delete').addEventListener('click',changeProfileArchive);
  $('profile-menu-permanent').addEventListener('click',openPermanentEmployeeDelete);
  const archiveDialog=$('profile-archive-dialog');
  $('confirm-profile-archive').addEventListener('click',confirmProfileArchive);
  $('cancel-profile-archive').addEventListener('click',()=>{if(!profileArchiveBusy)archiveDialog.close();});
  archiveDialog.addEventListener('cancel',event=>{if(profileArchiveBusy)event.preventDefault();});
  archiveDialog.addEventListener('close',()=>{profileArchiveContext=null;});
  function navigateProfileArchive(archived){
    if(session?.role!=='admin'||profileArchiveBusy||profileShortcutBusy||profileArchived===archived)return;
    closeProfileMenu();closeNewProfiles();profileArchived=archived;profileRows=null;profileSummary=null;profileCategory='All';$('profile-search').value='';
    updateProfileArchiveNavigation();
    void loadProfiles();
  }
  $('profile-archive-toggle').addEventListener('click',()=>navigateProfileArchive(true));
  $('profile-archive-back').addEventListener('click',()=>navigateProfileArchive(false));
  document.addEventListener('pointerdown',event=>{if(profileMenuTrigger&&!event.target.closest('#profile-action-menu,[data-profile-more]'))closeProfileMenu();});
  document.addEventListener('keydown',event=>{
    if(!profileMenuTrigger)return;
    if(event.key==='Escape'){event.preventDefault();closeProfileMenu(true);}
    else if(event.key==='ArrowDown'||event.key==='ArrowUp'){event.preventDefault();const items=[...$('profile-action-menu').querySelectorAll('button:not([hidden])')];items[(items.indexOf(document.activeElement)+(event.key==='ArrowDown'?1:items.length-1)+items.length)%items.length]?.focus();}
    else if(event.key==='Tab')closeProfileMenu();
  });
  window.addEventListener('resize',()=>closeProfileMenu());
  document.addEventListener('scroll',()=>closeProfileMenu(),true);
  $('register-rows').addEventListener('click',e=>{
    const row=e.target.closest('[data-employee]');if(row)openEmployee(row.dataset.employee);
  });
  bindRowShortcut($('register-rows'),'[data-employee]',()=>!!session&&currentPage==='employees'&&!selectedEmployee,trigger=>openEmployee(trigger.dataset.employee));
  $('back-to-register').addEventListener('click',()=>{
    $('employee-detail').classList.add('hidden');selectedEmployee=null;activeDtr=null;detailRequest++;
    $('back-to-register').classList.add('hidden');
    $('attendance-register-panel').classList.remove('hidden');
    void loadRegister({quiet:true});
  });
  initDtrPreview();
  $('dtr-form-preview').addEventListener('click',openDtrFormPreview);
  $('detail-month').addEventListener('change',()=>{setAttendanceMonth('register-month',$('detail-month').value);loadDetail();});
  $('daily-rows').addEventListener('click',event=>{
    const button=event.target.closest('[data-edit-day]');if(button)openDayReview(button.dataset.editDay);
  });
  $('day-review-form').addEventListener('submit',saveDayReview);
  $('day-review-form').addEventListener('input',syncDayReviewSave);
  $('day-review-form').addEventListener('change',syncDayReviewSave);
  $('review-historical-suggestions').addEventListener('click',useHistoricalSuggestions);
  $('close-day-review').addEventListener('click',()=>$('day-review-dialog').close());
  $('cancel-day-review').addEventListener('click',()=>$('day-review-dialog').close());
  $('day-review-dialog').addEventListener('close',()=>{closeClockPicker();dayReviewContext=null;});
  document.querySelectorAll('[data-clock-pick]').forEach(button=>button.addEventListener('click',()=>openClockPicker(button.dataset.clockPick)));
  REVIEW_CLOCKS.forEach(key=>{
    const input=clockInput(key);
    input.addEventListener('input',()=>{input.setCustomValidity('');});
    input.addEventListener('blur',()=>{const value=normalizedClock(input.value);if(value!==null)input.value=value;});
  });
  // Treat the 24-hour picker as three keyboard-navigable time segments.
  const pickerParts=['hour','minute','second'].map(part=>$('picker-'+part));
  function focusPickerPart(index){
    const next=pickerParts[index];
    if(next){next.focus();next.select();}
  }
  pickerParts.forEach((node,index)=>{
    node.addEventListener('input',event=>{
      if(event.isComposing)return;
      const digits=node.value.replace(/\D/g,'').slice(0,2);
      if(node.value!==digits)node.value=digits;
      // Leave invalid values in place for correction; Apply still validates.
      if(digits.length===2 && Number(digits)<=(index===0?23:59) && index<pickerParts.length-1){
        focusPickerPart(index+1);
      }
    });
    node.addEventListener('keydown',event=>{
      if(event.isComposing || event.altKey || event.ctrlKey || event.metaKey || event.shiftKey)return;
      if(event.key==='ArrowLeft' || event.key==='ArrowRight'){
        event.preventDefault();
        focusPickerPart(index+(event.key==='ArrowLeft'?-1:1));
      }
    });
  });
  document.querySelectorAll('[data-clock-step]').forEach(button=>button.addEventListener('click',()=>{
    const part=button.dataset.clockStep,node=$('picker-'+part),limit=part==='hour'?24:60;
    const value=Number(node.value)||0;
    node.value=String((value+Number(button.dataset.delta)+limit)%limit).padStart(2,'0');
  }));
  $('clock-picker-close').addEventListener('click',closeClockPicker);
  $('clock-picker-apply').addEventListener('click',()=>applyClockPicker());
  $('clock-picker-clear').addEventListener('click',()=>applyClockPicker(true));
  $('open-calendar')?.addEventListener('click',openCalendar);
  $('calendar-date').addEventListener('change',calendarDateChanged);
  $('calendar-form').addEventListener('submit',saveCalendar);
  $('close-calendar').addEventListener('click',()=>$('calendar-dialog').close());
  $('cancel-calendar').addEventListener('click',()=>$('calendar-dialog').close());
  $('open-attendance-import').addEventListener('click',()=>{
    $('usb-form').reset();$('usb-file-name').textContent='No file selected';
    usbPreviewOkay=false;$('usb-result').classList.add('hidden');
    $('attendance-import-dialog').showModal();
  });
  $('close-attendance-import').addEventListener('click',()=>$('attendance-import-dialog').close());
  $('open-user-import').addEventListener('click',()=>{
    $('roster-form').reset();$('roster-file-name').textContent='No file selected';
    rosterPreviewOkay=false;$('roster-result').classList.add('hidden');
    $('user-import-dialog').showModal();
  });
  $('close-user-import').addEventListener('click',()=>$('user-import-dialog').close());
  $('toggle-password').addEventListener('click',()=>{
    const input=$('login-password'),btn=$('toggle-password');
    const visible=input.type==='password';
    input.type=visible?'text':'password';
    btn.setAttribute('aria-pressed',String(visible));
    btn.setAttribute('aria-label',visible?'Hide password':'Show password');
  });
  $('usb-file').addEventListener('change',()=>{
    usbPreviewOkay=false;$('usb-result').classList.add('hidden');
    $('usb-file-name').textContent=$('usb-file').files[0]?.name||'No file selected';
  });
  $('usb-preview').addEventListener('click',()=>processUsb(true));
  $('usb-form').addEventListener('submit',e=>{e.preventDefault();processUsb(false);});
  $('roster-file').addEventListener('change',()=>{
    rosterPreviewOkay=false;$('roster-result').classList.add('hidden');
    $('roster-file-name').textContent=$('roster-file').files[0]?.name||'No file selected';
  });
  $('roster-preview').addEventListener('click',()=>processRoster(true));
  $('roster-form').addEventListener('submit',e=>{e.preventDefault();processRoster(false);});
  $('probe-lan').addEventListener('click',probeDevice);
  $('sync-connector').addEventListener('click',syncConnector);
  $('code-rows').addEventListener('click',e=>{
    const node=e.target.closest('[data-map-code]');if(!node)return;
    const [device,code]=node.dataset.mapCode.split('|');openCodeEditor(device,code);
  });
  $('code-activity').addEventListener('change',updateCodeDirectionVisibility);
  $('close-code').addEventListener('click',()=>$('code-dialog').close());
  $('code-form').addEventListener('submit',saveCode);
  try{session=await api('/api/me');await showApp({restore:true});}
  catch(_){session=null;showLogin();}
}

/* Admin-only employee AJA monitor. No unsigned filing is posted to attendance. */
let adminAjaArchived=false,hrArchiveSelection=null,hrAjaBulkRestoring=false;
let adminAjaRows=[],adminAjaReady=false,adminAjaTimer=null,adminAjaRequest=0,adminAjaLoading=false,adminAjaFilterControl=null,adminAjaBusy=false;
let adminAjaPages=[],adminAjaPage=0,adminAjaZoom=1,adminAjaFit=true,adminAjaReview=null,adminAjaReviewSaving=false,adminAjaPreviewRequest=null;
const adminAjaApi='/api/admin/aja/filings';
const ajaStatusLabels={pending_authorization:'Pending authorization',authorized:'Authorized',authorization_denied:'Not authorized',scheduled:'Scheduled',awaiting_completion:'Awaiting completion',plan_cancelled:'Plan cancelled',awaiting_signatures:'Awaiting signatures',approved:'Approved',returned:'Returned',disapproved:'Disapproved',cancelled:'Cancelled',cancellation_pending:'Cancellation pending',void_pending:'Void requested',voided:'Voided'};
function ajaStatusLabel(status){return ajaStatusLabels[status]||'For review';}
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

function adminAjaAllowed(){return session?.role==='admin'&&currentPage==='activities';}
function stopAdminAjaRefresh(){clearInterval(adminAjaTimer);adminAjaTimer=null;adminAjaRequest++;adminAjaLoading=false;}
function startAdminAjaRefresh(){
  stopAdminAjaRefresh();
  adminAjaTimer=setInterval(()=>{if(adminAjaAllowed()&&!document.hidden&&!adminAjaFilterControl?.isOpen()&&!adminAjaBusy&&!$('admin-aja-preview-dialog').open)void loadAdminAja(true);},5000);
}
function resetAdminAja(){
  stopAdminAjaRefresh();closeAdminAjaFilter();closeAdminAjaPreview();
  adminAjaArchived=false;updateHrArchiveNavigation();
  adminAjaRows=[];adminAjaReady=false;adminAjaBusy=false;adminAjaReviewSaving=false;hrAjaBulkRestoring=false;hrArchiveSelection?.reset();
  $('admin-aja-search').value='';syncAjaStatusFilter($('admin-aja-status-filter'),[],ajaStatusLabel);adminAjaFilterControl?.refresh();$('admin-aja-rows').replaceChildren();$('admin-aja-count').textContent='';adminAjaMessage('');
}
function adminAjaMessage(message){const node=$('admin-aja-message');node.textContent=message;node.classList.toggle('hidden',!message);}
function adminAjaDate(iso){
  const value=String(iso||'');const date=new Date(value+'T00:00:00Z');
  return Number.isNaN(date.getTime())?'—':new Intl.DateTimeFormat('en-US',{month:'short',day:'numeric',year:'numeric',timeZone:'UTC'}).format(date);
}
function adminAjaFiled(value){
  const raw=String(value||'').trim();const date=new Date(/^\d{4}-\d{2}-\d{2} \d{2}:\d{2}:\d{2}$/.test(raw)?raw.replace(' ','T')+'Z':raw);
  return Number.isNaN(date.getTime())?'—':new Intl.DateTimeFormat('en-US',{month:'short',day:'numeric',year:'numeric',timeZone:'Asia/Manila'}).format(date);
}
function adminAjaTime(value){
  if(!/^([01]\d|2[0-3]):[0-5]\d$/.test(value||''))return '—';
  const [h,m]=value.split(':').map(Number);return String(h%12||12).padStart(2,'0')+':'+String(m).padStart(2,'0')+' '+(h<12?'AM':'PM');
}
// Match the available HR controls, not the unread state or the display label.
function adminAjaActionLabel(f){
  return f.can_authorize||f.status==='awaiting_signatures'||f.status==='cancellation_pending'||f.void_requested?'Review':'View';
}
function renderAdminAja(){
  const term=$('admin-aja-search').value.trim().toLowerCase();
  const scoped=adminAjaRows.filter(f=>!!f.archived===adminAjaArchived);
  const filter=syncAjaStatusFilter($('admin-aja-status-filter'),scoped,ajaStatusLabel);
  const unreadCount=scoped.filter(f=>f.unread).length;
  adminAjaFilterControl?.refresh();
  const rows=scoped.filter(f=>matchesAjaStatusFilter(f,filter,ajaStatusLabel)&&(!term||[f.employee_name,f.employee_code,f.department,f.reference,f.destination,f.origin,f.purpose,ajaStatusLabel(f.status,f),adminAjaFiled(f.filed_at),...f.days.map(d=>adminAjaDate(d.date))].join(' ').toLowerCase().includes(term)));
  const markup=rows.map((f,i)=>{const action=adminAjaActionLabel(f);return '<tr'+(f.unread?' class="admin-aja-unread"':'')+'><td class="id-cell admin-aja-number-cell">'+(i+1)+'</td><td class="admin-aja-employee-cell"><strong>'+esc(f.employee_name)+'</strong><small>'+esc(f.department||'—')+'</small></td><td class="id-cell admin-aja-reference-cell">'+esc(f.reference)+'</td><td class="department-name">'+esc(adminAjaFiled(f.filed_at))+'</td><td class="department-name">'+esc(f.days.map(d=>adminAjaDate(d.date)).join('; '))+'</td><td class="department-name">'+esc(f.destination)+'</td><td><span class="admin-aja-status-chip" data-status="'+esc(f.status)+'" data-cancellation-kind="'+esc(ajaCancellationKind(f))+'">'+esc(ajaStatusLabel(f.status,f))+'</span></td><td class="directory-action-cell"><button type="button" class="button '+(action==='Review'?'primary':'outline')+' row-action admin-aja-review-action" data-action-kind="'+action.toLowerCase()+'" data-admin-aja-reference="'+esc(f.reference)+'" aria-haspopup="dialog" aria-controls="admin-aja-preview-dialog" aria-label="'+action+' '+(f.unread?'unread ':'')+'filing '+esc(f.reference)+'">' +action+'</button></td></tr>';}).join('');
  setHtmlIfChanged($('admin-aja-rows'),markup||'<tr><td colspan="8" class="table-empty">'+(term||filter!=='all'?'No matching filings.':(adminAjaArchived?'No archived filings.':'No AJA filings yet.'))+'</td></tr>');
  $('admin-aja-count').textContent=rows.length+' of '+scoped.length+' filings'+(unreadCount?' · '+unreadCount+' unread':'');
  hrArchiveSelection?.sync();
}
async function loadAdminAja(quiet=false){
  if(!adminAjaAllowed()||adminAjaLoading||hrAjaBulkRestoring)return;
  const owner=session,request=++adminAjaRequest;adminAjaLoading=true;
  if(!adminAjaReady){$('admin-aja-rows').innerHTML='<tr><td colspan="8" class="table-empty">Loading filings…</td></tr>';}
  else if(!quiet){renderAdminAja();}
  try{
    const data=await api(adminAjaApi,{cache:'no-store'});
    if(owner!==session||request!==adminAjaRequest||!adminAjaAllowed())return;
    if(adminAjaBusy||$('admin-aja-preview-dialog').open)return;
    const changed=!adminAjaReady||JSON.stringify(adminAjaRows)!==JSON.stringify(data.filings);adminAjaRows=data.filings;adminAjaReady=true;if(changed||!quiet)renderAdminAja();adminAjaMessage('');
  }catch(error){if(owner===session&&request===adminAjaRequest&&adminAjaAllowed()){if(!adminAjaReady){$('admin-aja-rows').innerHTML='<tr><td colspan="8" class="table-empty">Could not load filings.</td></tr>';}adminAjaMessage(adminAjaReady?'Refresh failed. Showing last loaded filings. '+error.message:error.message);}}
  finally{if(request===adminAjaRequest)adminAjaLoading=false;}
}
function closeAdminAjaFilter(){adminAjaFilterControl?.close();}
function initializeDirectorySelect({selectId,prefix,labelId,fallback='All filings'}){
  const select=$(selectId),field=select.closest('.profile-select-field');
  const trigger=document.createElement('button'),menu=document.createElement('div');
  if(typeof menu.showPopover!=='function')return;
  trigger.type='button';trigger.id=prefix+'-trigger';trigger.className='profile-select-trigger';
  trigger.setAttribute('aria-haspopup','listbox');trigger.setAttribute('aria-expanded','false');
  trigger.setAttribute('aria-labelledby',labelId+' '+prefix+'-value');
  trigger.setAttribute('aria-controls',prefix+'-menu');
  trigger.innerHTML='<span id="'+prefix+'-value"></span><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="m6 9 6 6 6-6"/></svg>';
  menu.id=prefix+'-menu';menu.className='profile-select-menu';menu.setAttribute('popover','manual');
  menu.setAttribute('role','listbox');menu.setAttribute('aria-labelledby',labelId);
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
    const value=select.selectedOptions[0]?.textContent||fallback;
    setTextIfChanged(trigger.querySelector('span'),value);
    options.forEach((button,i)=>{setTextIfChanged(button,select.options[i].textContent);setAttrIfChanged(button,'aria-selected',String(button.dataset.value===select.value));});
  }
  function close(restore=false){if(isOpen())menu.hidePopover();trigger.setAttribute('aria-expanded','false');if(restore)trigger.focus({preventScroll:true});}
  function open(){
    if(isOpen())return;refresh();menu.showPopover();placeProfileMenu(trigger,menu,{viewport:true,exactWidth:true,maxHeight:300});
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
  $(labelId).htmlFor=trigger.id;
  refresh();return {refresh,close,isOpen};
}
let adminWfhFilterControl=null;
function initializeAdminAjaFilter(){adminAjaFilterControl=initializeDirectorySelect({selectId:'admin-aja-status-filter',prefix:'admin-aja-filter',labelId:'admin-aja-filter-label'});adminWfhFilterControl=initializeDirectorySelect({selectId:'hr-wfh-filter',prefix:'hr-wfh-filter',labelId:'hr-wfh-filter-label'});$('hr-wfh-toolbar')?.addEventListener('submit',e=>e.preventDefault());}
function clearAdminAjaPreview(){
  adminAjaPreviewRequest?.abort();adminAjaPreviewRequest=null;
  const dialog=$('admin-aja-preview-dialog');dialog.classList.remove('is-loading');dialog.removeAttribute('aria-busy');$('admin-aja-loading').hidden=true;
  adminAjaPages=[];adminAjaReview=null;dialog.querySelector('.filing-void-review')?.remove();$('admin-aja-archive-row').hidden=true;$('admin-aja-paper').removeAttribute('src');$('admin-aja-preview-details').replaceChildren();$('admin-aja-authorization-summary').replaceChildren();$('admin-aja-authorization-summary').hidden=true;$('admin-aja-review-result').replaceChildren();
}
function closeAdminAjaPreview(){
  const dialog=$('admin-aja-preview-dialog');if(adminAjaReviewSaving&&session)return;if(dialog.open)dialog.close();clearAdminAjaPreview();
}
function applyAdminAjaZoom(){
  const stage=$('admin-aja-stage');if(!$('admin-aja-preview-dialog').open)return;
  if(adminAjaFit){
    const style=getComputedStyle(stage),px=value=>parseFloat(value)||0;
    const width=stage.clientWidth-px(style.paddingLeft)-px(style.paddingRight);
    const height=stage.clientHeight-px(style.paddingTop)-px(style.paddingBottom);
    if(width>0&&height>0)adminAjaZoom=Math.min(width/816,height/1248,1);
  }
  adminAjaZoom=Math.max(.12,adminAjaZoom);
  $('admin-aja-paper').style.width=Math.round(816*adminAjaZoom)+'px';
  $('admin-aja-paper').style.height=Math.round(1248*adminAjaZoom)+'px';
  $('admin-aja-zoom-value').textContent=Math.round(adminAjaZoom*100)+'%';
  $('admin-aja-zoom-fit').setAttribute('aria-pressed',String(adminAjaFit));
}
function showAdminAjaPage(index){
  if(!adminAjaPages.length)return;
  adminAjaPage=Math.max(0,Math.min(adminAjaPages.length-1,index));
  $('admin-aja-paper').src='data:image/png;base64,'+adminAjaPages[adminAjaPage];
  $('admin-aja-page-nav').classList.toggle('hidden',adminAjaPages.length<2);
  $('admin-aja-page-count').textContent=(adminAjaPage+1)+' / '+adminAjaPages.length;
  $('admin-aja-page-prev').disabled=adminAjaPage===0;$('admin-aja-page-next').disabled=adminAjaPage===adminAjaPages.length-1;
  $('admin-aja-stage').scrollTop=0;$('admin-aja-stage').scrollLeft=0;applyAdminAjaZoom();requestAnimationFrame(applyAdminAjaZoom);
}
function adminAjaReviewError(message){
  const node=$('admin-aja-review-error');node.textContent=message;node.classList.toggle('hidden',!message);
}
function updateAdminAjaReviewButtons(){
  const pending=adminAjaReview?.status==='awaiting_signatures',verified=$('admin-aja-verified').checked;
  $('admin-aja-approve').disabled=!pending||!verified||adminAjaReviewSaving;
  $('admin-aja-disapprove').disabled=!pending||!verified||adminAjaReviewSaving;
  $('admin-aja-verified').disabled=adminAjaReviewSaving;
  const cancelPending=adminAjaReview?.status==='cancellation_pending';
  $('admin-aja-cancel-confirm').disabled=!cancelPending||!$('admin-aja-cancel-verified').checked||adminAjaReviewSaving;
  $('admin-aja-cancel-decline').disabled=!cancelPending||adminAjaReviewSaving;
  $('admin-aja-cancel-verified').disabled=adminAjaReviewSaving;
  const authReady=!!adminAjaReview?.can_authorize&&$('admin-aja-auth-confirmed').checked&&!adminAjaReviewSaving;
  $('admin-aja-auth-approve').disabled=!authReady;$('admin-aja-auth-deny').disabled=!authReady;
  $('admin-aja-auth-confirmed').disabled=adminAjaReviewSaving;
  $('admin-aja-preview-back').disabled=adminAjaReviewSaving;
  $('admin-aja-modal-archive').disabled=adminAjaReviewSaving;
}
function displayAdminAjaReview(f,animateVerification=false){
  resetInlineDeclines($('admin-aja-preview-dialog'));
  adminAjaReview=f;
  updateHrModalArchive(f);
  const status=$('admin-aja-review-status');status.dataset.status=f.status;status.dataset.cancellationKind=ajaCancellationKind(f);status.textContent=ajaStatusLabel(f.status,f);
  $('admin-aja-preview-reference').textContent=f.reference;
  $('admin-aja-preview-filed').textContent=adminAjaFiled(f.filed_at);
  const details=document.createElement('div');details.className='admin-aja-schedule';
  const caption=document.createElement('span');caption.textContent='Official business date(s)';details.append(caption);
  for(const day of f.days){
    const line=document.createElement('div');line.className='admin-aja-review-field';
    const date=document.createElement('strong'),time=document.createElement('span');
    date.textContent=adminAjaDate(day.date);time.textContent=(f.is_plan?'Expected: ':'')+adminAjaTime(day.departure)+' – '+adminAjaTime(day.return_time);line.append(date,time);
    const evidence=f.actual_evidence?.find(e=>e.date===day.date);
    if(evidence){
      const source=document.createElement('small');source.className='aja-evidence-detail';
      const label=e=>e?.source==='biometric'?'Biometric'+(e.timestamp?' ('+e.timestamp.slice(11,19)+')':''):'Employee declaration';
      source.textContent='OUT: '+label(evidence.departure)+' · IN: '+label(evidence.return_time);
      line.append(source);
      if(evidence.reason){const reason=document.createElement('small');reason.className='aja-evidence-detail';reason.textContent='Reason: '+evidence.reason;line.append(reason);}
    }
    details.append(line);
  }
  const notice=$('admin-aja-preview-note');notice.textContent='';notice.hidden=true;
  const authorization=$('admin-aja-authorization-summary');authorization.replaceChildren();
  const message=ajaAuthorizationMessage(f),authorizationNote=meaningfulAjaNote(f.authorization?.remarks);
  if(message){const title=document.createElement('p');title.textContent=message;authorization.append(title);}
  if(authorizationNote){const note=document.createElement('p');note.textContent=authorizationNote;authorization.append(note);}
  authorization.hidden=!authorization.childElementCount;
  $('admin-aja-preview-details').replaceChildren(details);
  const pending=f.status==='awaiting_signatures',cancelPending=f.status==='cancellation_pending';
  $('admin-aja-review-form').classList.toggle('hidden',!pending);
  $('admin-aja-verified-label').textContent=f.actual_evidence?'I verified prior permission and the completed signed documents.':'I have verified the signed document.';
  $('admin-aja-authorization-form').classList.toggle('hidden',!f.can_authorize);
  $('admin-aja-auth-confirmed').checked=false;$('admin-aja-auth-error').classList.add('hidden');
  const cancelForm=$('admin-aja-cancel-form');cancelForm.classList.toggle('hidden',!cancelPending);
  $('admin-aja-cancel-verified').checked=false;$('admin-aja-cancel-error').classList.add('hidden');
  if(cancelPending){
    const reason=$('admin-aja-cancel-reason'),note=meaningfulAjaNote(f.cancellation_request?.reason);
    reason.textContent=note;reason.hidden=!note;
    $('admin-aja-cancel-date').textContent='Requested '+adminAjaFiled(f.cancellation_request.requested_at)+(f.cancellation_request.deadline?' (seven-day deadline: '+adminAjaFiled(f.cancellation_request.deadline)+')':'');
  }
  const result=$('admin-aja-review-result');result.classList.toggle('hidden',pending||cancelPending||!!f.can_authorize);result.replaceChildren();
  if(!pending&&!cancelPending&&!f.can_authorize){
    if(f.status==='approved'){
      const mark=document.createElement('div');mark.className='admin-aja-verified-result'+(animateVerification?' is-new':'');
      mark.innerHTML='<svg viewBox="0 0 32 32" aria-hidden="true"><circle class="admin-verified-ring" cx="16" cy="16" r="13" pathLength="1"/><path class="admin-verified-check" d="m10 16 4 4 8-9" pathLength="1"/></svg><div class="admin-aja-verified-copy"><strong>Verified</strong><span></span></div>';
      mark.querySelector('span').textContent=adminAjaFiled(f.reviewed_at);
      result.append(mark);
    }else if(f.status==='cancelled'){
      result.append(renderAjaCancellation(f,adminAjaFiled));
    }else if(f.reviewed_at&&!f.is_plan){
      const when=document.createElement('p');when.textContent='Recorded '+adminAjaFiled(f.reviewed_at);result.append(when);
    }
    if(meaningfulAjaNote(f.review_remarks)){const note=document.createElement('p');note.textContent=f.review_remarks;result.append(note);}
    if(f.cancellation_request&&f.status!=='cancelled'){
      const request=f.cancellation_request,reason=meaningfulAjaNote(request.reason);
      if(request.decision==='declined'){const note=document.createElement('p');note.textContent='Cancellation request declined '+adminAjaFiled(request.decided_at);result.append(note);}
      if(reason){const note=document.createElement('p');note.textContent='Cancellation reason: '+reason;result.append(note);}
    }
  }
  result.classList.toggle('hidden',!result.childElementCount);
  const voidOwner=session;
  FilingVoid.reviewPanel($('admin-aja-preview-dialog').querySelector('.admin-aja-review-panel'),'aja',f,(path,body)=>api(path,{method:'POST',body:JSON.stringify(body)}),decision=>{if(voidOwner!==session)return;if(adminAjaReview?.reference===f.reference)closeAdminAjaPreview();toast(decision==='approved'?'AJA voided.':'Void request declined.');void loadAdminAja();});
  $('admin-aja-verified').checked=false;adminAjaReviewError('');updateAdminAjaReviewButtons();
}
async function openAdminAjaDocument(reference,owner,markSeen=true){
  clearAdminAjaPreview();
  const dialog=$('admin-aja-preview-dialog'),controller=new AbortController();
  adminAjaPreviewRequest=controller;dialog.classList.add('is-loading');dialog.setAttribute('aria-busy','true');$('admin-aja-loading').hidden=false;
  dialog.showModal();
  let data;
  try{
    data=await api(adminAjaApi+'/'+encodeURIComponent(reference)+'/document',{signal:controller.signal,cache:'no-store'});
    if(controller!==adminAjaPreviewRequest||!dialog.open||owner!==session||!adminAjaAllowed())return;
  }catch(error){
    if(controller.signal.aborted||controller!==adminAjaPreviewRequest||!dialog.open)return;
    closeAdminAjaPreview();throw error;
  }finally{
    if(controller===adminAjaPreviewRequest){adminAjaPreviewRequest=null;dialog.classList.remove('is-loading');dialog.removeAttribute('aria-busy');$('admin-aja-loading').hidden=true;}
  }
  adminAjaPages=data.previews;$('admin-aja-preview-context').textContent=data.filing.employee_name;
  const planned=!!data.filing.is_plan;
  $('admin-aja-paper').hidden=false;$('admin-aja-zoom-controls').hidden=false;
  $('admin-aja-page-nav').classList.toggle('hidden',adminAjaPages.length<2);
  displayAdminAjaReview(data.filing);
  adminAjaZoom=.75;adminAjaFit=false;showAdminAjaPage(0);
  // Acknowledge only a successfully opened version of the document.
  if(markSeen&&data.filing.event_version){
    try{
      const seen=await api(adminAjaApi+'/'+encodeURIComponent(reference)+'/seen',{method:'POST',body:JSON.stringify({event_version:data.filing.event_version})});
      if(owner===session&&adminAjaAllowed()){
        adminAjaRows=adminAjaRows.map(row=>row.reference===reference&&row.event_version===data.filing.event_version?{...row,...seen}:row);
        renderAdminAja();
      }
    }catch(error){if(owner===session&&adminAjaAllowed())adminAjaMessage('Could not mark filing as read. '+error.message);}
  }
}

async function submitAdminAjaReview(decision){
  const f=adminAjaReview,owner=session;
  if(!f||f.status!=='awaiting_signatures'||!adminAjaAllowed()||adminAjaReviewSaving)return;
  if(!['approved','disapproved'].includes(decision))return;
  const verified=$('admin-aja-verified').checked;
  if(!verified){adminAjaReviewError('Confirm the signed document first.');return;}
  adminAjaReviewSaving=true;adminAjaReviewError('');
  const dialog=$('admin-aja-preview-dialog');dialog.setAttribute('aria-busy','true');updateAdminAjaReviewButtons();
  const feedback=beginActionFeedback(decision==='approved'?'admin-aja-approve':'admin-aja-disapprove',decision==='approved'?'Verifying…':'Recording…',decision==='approved'?'Verified':'Disapproved',decision!=='approved');
  try{
    const result=await api(adminAjaApi+'/'+encodeURIComponent(f.reference)+'/review',{method:'POST',body:JSON.stringify({decision,authorized_decision_verified:verified,prior_permission_verified:!!f.actual_evidence&&verified})});
    if(owner!==session||!adminAjaAllowed())return;
    adminAjaRows=adminAjaRows.map(row=>row.reference===f.reference?{...row,...result.filing}:row);
    renderAdminAja();await feedback.success();if(owner!==session||!adminAjaAllowed())return;
    feedback.reset();displayAdminAjaReview(result.filing);toast(decision==='approved'?'Signed AJA verified.':'Disapproval recorded.');
  }catch(error){if(owner===session)adminAjaReviewError(error.message);}
  finally{feedback.reset();adminAjaReviewSaving=false;dialog.removeAttribute('aria-busy');updateAdminAjaReviewButtons();}
}
async function submitAdminAjaAuthorization(decision){
  const f=adminAjaReview,owner=session;
  if(!f?.can_authorize||!adminAjaAllowed()||adminAjaReviewSaving)return;
  const confirmed=$('admin-aja-auth-confirmed').checked;
  if(!confirmed)return;
  const error=$('admin-aja-auth-error');error.classList.add('hidden');adminAjaReviewSaving=true;updateAdminAjaReviewButtons();
  const dialog=$('admin-aja-preview-dialog');dialog.setAttribute('aria-busy','true');
  const feedback=beginActionFeedback(decision==='authorized'?'admin-aja-auth-approve':'admin-aja-auth-deny',decision==='authorized'?'Authorizing…':'Recording…',decision==='authorized'?'Authorized':'Declined',decision!=='authorized');
  try{
    const result=await api(adminAjaApi+'/'+encodeURIComponent(f.reference)+'/authorization',{method:'POST',body:JSON.stringify({decision,permission_verified:confirmed})});
    if(owner!==session||!adminAjaAllowed())return;
    adminAjaRows=adminAjaRows.map(row=>row.reference===f.reference?{...row,...result.filing}:row);
    renderAdminAja();await feedback.success();if(owner!==session||!adminAjaAllowed())return;
    feedback.reset();displayAdminAjaReview(result.filing);toast(decision==='authorized'?'Authorization recorded.':'Authorization denial recorded.');
  }catch(err){if(owner===session){error.textContent=err.message;error.classList.remove('hidden');}}
  finally{feedback.reset();adminAjaReviewSaving=false;dialog.removeAttribute('aria-busy');updateAdminAjaReviewButtons();}
}
async function submitAdminAjaCancellation(decision){
  const f=adminAjaReview,owner=session;
  if(!f||f.status!=='cancellation_pending'||!adminAjaAllowed()||adminAjaReviewSaving)return;
  if(!['confirmed','declined'].includes(decision))return;
  const verified=$('admin-aja-cancel-verified').checked;
  if(decision==='confirmed'&&!verified)return;
  const errorNode=$('admin-aja-cancel-error');
  adminAjaReviewSaving=true;errorNode.classList.add('hidden');
  const dialog=$('admin-aja-preview-dialog');dialog.setAttribute('aria-busy','true');updateAdminAjaReviewButtons();
  const feedback=beginActionFeedback(decision==='confirmed'?'admin-aja-cancel-confirm':'admin-aja-cancel-decline',decision==='confirmed'?'Confirming…':'Recording…',decision==='confirmed'?'Cancellation confirmed':'Cancellation declined',decision==='confirmed');
  try{
    const result=await api(adminAjaApi+'/'+encodeURIComponent(f.reference)+'/cancellation-review',{method:'POST',body:JSON.stringify({request_id:f.cancellation_request.id,decision,verified_no_activity:verified})});
    if(owner!==session||!adminAjaAllowed())return;
    adminAjaRows=adminAjaRows.map(row=>row.reference===f.reference?{...row,...result.filing}:row);
    renderAdminAja();await feedback.success();if(owner!==session||!adminAjaAllowed())return;
    feedback.reset();displayAdminAjaReview(result.filing);toast(decision==='confirmed'?'AJA cancellation confirmed.':'Cancellation request declined.');
  }catch(error){if(owner===session){errorNode.textContent=error.message;errorNode.classList.remove('hidden');}}
  finally{feedback.reset();adminAjaReviewSaving=false;dialog.removeAttribute('aria-busy');updateAdminAjaReviewButtons();}
}
async function runAdminAjaAction(trigger){
  if(!adminAjaAllowed()||adminAjaBusy||trigger.disabled||$('admin-aja-preview-dialog').open)return;
  const owner=session,reference=trigger.dataset.adminAjaReference;
  closeAdminAjaFilter();adminAjaBusy=true;trigger.disabled=true;trigger.setAttribute('aria-busy','true');adminAjaMessage('');
  try{await openAdminAjaDocument(reference,owner);}
  catch(error){if(owner===session&&adminAjaAllowed())adminAjaMessage(error.message);}
  finally{adminAjaBusy=false;trigger.disabled=false;trigger.removeAttribute('aria-busy');}
}

async function changeSelectedHrAja(references,archived){
  if(!adminAjaAllowed()||adminAjaArchived===archived||adminAjaBusy||adminAjaReviewSaving)return references;
  const owner=session,previous=adminAjaRows,targets=new Set(references.filter(ref=>previous.some(f=>f.reference===ref&&!!f.archived!==archived&&(!archived||hrModalArchiveState(f).allowed))));
  const failed=references.filter(ref=>!targets.has(ref)),verb=archived?'archived':'restored',action=archived?'archive':'restore';
  adminAjaBusy=true;hrAjaBulkRestoring=true;adminAjaRequest++;adminAjaLoading=false;
  adminAjaRows=previous.map(f=>targets.has(f.reference)?{...f,archived,hr_archived:archived}:f);renderAdminAja();
  try{
    for(const ref of targets){
      if(owner!==session)return references;
      try{const saved=await api(adminAjaApi+'/'+encodeURIComponent(ref)+'/archive',{method:'POST',body:JSON.stringify({archived})});if(saved.archived!==archived)throw Error('Archive change not confirmed.');}
      catch(error){failed.push(ref);}
    }
    if(owner!==session)return references;
    const failedSet=new Set(failed);
    adminAjaRows=adminAjaRows.map(f=>failedSet.has(f.reference)&&targets.has(f.reference)?previous.find(old=>old.reference===f.reference):f);
    const count=references.length-failed.length;
    toast(failed.length?(count?count+' '+verb+'. '+failed.length+' could not be '+verb+'.':'Could not '+action+' selected filings.'):count===1?'Filing '+verb+'.':count+' filings '+verb+'.',!!failed.length);
    return failed;
  }finally{
    if(owner===session){adminAjaBusy=false;hrAjaBulkRestoring=false;renderAdminAja();if(adminAjaAllowed())void loadAdminAja(true);}
  }
}
function updateHrArchiveNavigation(){
  hrArchiveSelection?.sync();
  $('admin-aja-archive-back').hidden=!adminAjaArchived;
  $('admin-aja-archive-toggle').hidden=adminAjaArchived;
  $('admin-aja-history-title').textContent=adminAjaArchived?'Archived AJA Filings':'AJA / Official Business';
}
function hrModalArchiveState(f){
  // Never use the employee's archived flag for HR actions.
  const allowed=['approved','cancelled','plan_cancelled','authorization_denied','disapproved','returned','voided'].includes(f.status);
  return {allowed,archived:allowed&&f.hr_archived===true};
}
function updateHrModalArchive(f){
  const state=hrModalArchiveState(f),row=$('admin-aja-archive-row'),button=$('admin-aja-modal-archive');
  row.hidden=!state.allowed;
  button.dataset.action=state.archived?'restore':'archive';
  button.querySelector('span').textContent=state.archived?'Restore':'Archive';
}
function navigateHrArchive(archived){
  if((adminAjaBusy&&!hrAjaBulkRestoring)||adminAjaReviewSaving)return;
  adminAjaArchived=archived;closeAdminAjaFilter();$('admin-aja-search').value='';$('admin-aja-status-filter').value='all';updateHrArchiveNavigation();renderAdminAja();if(!hrAjaBulkRestoring)void loadAdminAja(true);
}
async function changeHrArchive(){
  const f=adminAjaReview,owner=session;
  if(!f||adminAjaBusy||adminAjaReviewSaving||!adminAjaAllowed())return;
  const state=hrModalArchiveState(f);if(!state.allowed)return;
  const reference=f.reference,archived=!state.archived,previous=adminAjaRows;
  adminAjaBusy=true;adminAjaRequest++;adminAjaLoading=false;
  closeAdminAjaPreview();
  adminAjaRows=previous.map(r=>r.reference===reference?{...r,archived}:r);renderAdminAja();
  try{
    const saved=await api(adminAjaApi+'/'+encodeURIComponent(reference)+'/archive',{method:'POST',body:JSON.stringify({archived})});
    if(owner!==session)return;
    if(saved.archived!==archived)throw Error('Archive change not confirmed.');
    toast(archived?'Filing archived.':'Filing restored.');
  }catch(error){
    if(owner===session){adminAjaRows=previous;renderAdminAja();toast(error.message,true);}
  }finally{
    if(owner===session){adminAjaBusy=false;if(adminAjaAllowed())void loadAdminAja(true);}
  }
}

let adminTravelRows=[],adminTravelVersion=0,adminTravelReady=false,adminTravelBusy=false,adminTravelSelected=null;
let adminTravelArchived=false,adminTravelSelection=null,adminTravelBulkBusy=false;
const adminTravelArchiveEligible=r=>["approved","disapproved","cancelled","voided"].includes(r.status);
const adminTravelLabels={pending:'Pending verification',approved:'Verified',cancellation_pending:'Cancellation pending',disapproved:'Declined',cancelled:'Cancelled',void_pending:'Void requested',voided:'Voided'};
function adminTravelPeriod(r){return r.start_date===r.end_date?adminAjaDate(r.start_date):adminAjaDate(r.start_date)+' – '+adminAjaDate(r.end_date);}
function renderAdminTravel(){
  const host=$('admin-travel-rows'),term=$('admin-travel-search').value.trim().toLowerCase(),filter=$('admin-travel-filter').value;
  const scoped=adminTravelRows.filter(r=>!!r.archived===adminTravelArchived);
  const rows=scoped.filter(r=>(filter==='all'||r.status===filter)&&[r.employee_name,r.order_number,formatTravelOrderNumber(r.order_number),r.reference,r.destination,r.purpose].join(' ').toLowerCase().includes(term));
  host.replaceChildren();if(!rows.length){const td=host.insertRow().insertCell();td.colSpan=8;td.className='table-empty';td.textContent=adminTravelReady?(adminTravelArchived?'No matching archived Travel Orders.':'No matching Travel Orders.'):'Loading Travel Orders…';}
  rows.forEach((r,i)=>{const tr=host.insertRow();tr.dataset.travelReference=r.reference;tr.classList.toggle('admin-aja-unread',!!r.unread);
    const number=tr.insertCell();number.className='id-cell admin-aja-number-cell';number.textContent=i+1;
    const employee=tr.insertCell(),name=document.createElement('strong'),dept=document.createElement('small');employee.className='admin-aja-employee-cell';name.textContent=r.employee_name;dept.textContent=r.department||'—';employee.append(name,dept);
    [formatTravelOrderNumber(r.order_number),adminAjaFiled(r.filed_at),adminTravelPeriod(r),r.destination].forEach((value,index)=>{const cell=tr.insertCell();cell.className=index===0?'id-cell admin-aja-reference-cell':'department-name';cell.textContent=value;});
    const badge=document.createElement('span');badge.className='travel-status';badge.dataset.status=r.status;badge.textContent=adminTravelLabels[r.status]||r.status;tr.insertCell().append(badge);
    const cell=tr.insertCell(),btn=document.createElement('button');cell.className='directory-action-cell';btn.type='button';btn.className='button '+(r.status==='pending'||r.status==='cancellation_pending'||r.void_requested?'primary':'outline')+' row-action admin-aja-review-action';btn.dataset.actionKind=r.status==='pending'||r.status==='cancellation_pending'||r.void_requested?'review':'view';btn.textContent=r.status==='pending'||r.status==='cancellation_pending'||r.void_requested?'Review':'View';btn.addEventListener('click',()=>openAdminTravel(r));cell.append(btn);tr.addEventListener('dblclick',e=>{if(!e.target.closest('button')&&!$('admin-travel-dialog').open)openAdminTravel(r);});
  });const unread=scoped.filter(r=>r.unread).length;$('admin-travel-count').textContent=rows.length+' of '+scoped.length+' filings'+(unread?' · '+unread+' unread':'');
  $('admin-travel-archive-back').hidden=!adminTravelArchived;$('admin-travel-archive-toggle').hidden=adminTravelArchived;
  $('admin-travel-history-title').textContent=adminTravelArchived?'Archived Travel Orders':'Travel Orders';adminTravelSelection?.sync();
}
let adminTravelRefreshes=0;
async function loadAdminTravel(quiet=false){
  if(session?.role!=='admin'||currentPage!=='travel-orders'||(quiet&&(adminTravelRefreshes||adminTravelBusy||$('admin-travel-dialog').open)))return;
  const owner=session,version=++adminTravelVersion;if(!quiet)renderAdminTravel();adminTravelRefreshes++;
  try{const data=await api('/api/admin/travel/orders',{cache:'no-store'});if(owner!==session||version!==adminTravelVersion||currentPage!=='travel-orders'||(quiet&&(adminTravelBusy||$('admin-travel-dialog').open)))return;const changed=!adminTravelReady||JSON.stringify(adminTravelRows)!==JSON.stringify(data.orders);adminTravelRows=data.orders;adminTravelReady=true;if(changed||!quiet)renderAdminTravel();}
  catch(err){if(owner===session&&version===adminTravelVersion&&!quiet){adminTravelReady=true;renderAdminTravel();toast(err.message,true);}}
  finally{adminTravelRefreshes--;}
}
function resetAdminTravel(){
  adminTravelVersion++;adminTravelRows=[];adminTravelReady=false;adminTravelSelected=null;adminTravelArchived=false;adminTravelBusy=false;adminTravelBulkBusy=false;adminTravelSelection?.reset();
  $('admin-travel-search').value='';$('admin-travel-filter').value='all';renderAdminTravel();
}
function openAdminTravel(r,markSeen=true){
  if(adminTravelBusy)return;resetInlineDeclines($('admin-travel-dialog'));adminTravelSelected=r;
  const details=$('admin-travel-dialog-details');details.replaceChildren();
  const days=Math.round((Date.parse(r.end_date)-Date.parse(r.start_date))/86400000)+1;
  for(const [label,value] of [['Employee',r.employee_name],['Travel Order No.',formatTravelOrderNumber(r.order_number)],['Travel period',adminTravelPeriod(r)],['Duration',days+' '+(days===1?'day':'days')],['Destination',r.destination],['Purpose',r.purpose]]){
    const item=document.createElement('div'),dt=document.createElement('dt'),dd=document.createElement('dd');item.dataset.field=label;dt.textContent=label;dd.textContent=value;item.append(dt,dd);details.append(item);
  }
  $('admin-travel-dialog-filed').textContent=adminAjaFiled(r.filed_at);
  const status=$('admin-travel-dialog-status');status.hidden=false;status.dataset.status=r.status;status.textContent=adminTravelLabels[r.status];
  const cancelPending=r.status==='cancellation_pending',pending=r.status==='pending'||cancelPending;
  const notice=$('admin-travel-dialog-notice'),request=r.cancellation_request;
  notice.hidden=!request;notice.textContent=request?(request.decision==='auto_cancelled'?'Automatically cancelled '+adminAjaFiled(request.decided_at)+' after seven days':request.decision==='pending'?'Cancellation requested '+adminAjaFiled(request.requested_at)+(request.deadline?' (seven-day deadline: '+adminAjaFiled(request.deadline)+')':''):request.decision==='confirmed'?'Cancellation confirmed '+adminAjaFiled(request.decided_at):'Cancellation declined')+'. Reason: '+request.reason:'';
  $('admin-travel-confirm-wrap').lastElementChild.textContent=cancelPending?'I confirmed the entire travel did not proceed.':'Issued Travel Order checked.';
  $('admin-travel-approve').textContent=cancelPending?'Approve':'Verify';$('admin-travel-confirm-wrap').hidden=!pending;$('admin-travel-confirm').checked=false;
  $('admin-travel-footer').hidden=!pending;$('admin-travel-approve').hidden=!pending;$('admin-travel-approve').disabled=true;$('admin-travel-decline').hidden=!pending;
  const voidOwner=session;
  FilingVoid.reviewPanel($('admin-travel-dialog').querySelector('.travel-preview-panel'),'travel',r,(path,body)=>api(path,{method:'POST',body:JSON.stringify(body)}),decision=>{if(voidOwner!==session)return;if(adminTravelSelected?.reference===r.reference)$('admin-travel-dialog').close();toast(decision==='approved'?'Travel Order voided.':'Void request declined.');void loadAdminTravel();});
  $('admin-travel-dialog').showModal();
  if(markSeen&&r.unread){
    const owner=session;
    void api('/api/admin/filings/travel/'+encodeURIComponent(r.reference)+'/seen',{method:'POST',body:JSON.stringify({})}).then(()=>{
      if(owner!==session)return;
      adminTravelVersion++;adminTravelRows=adminTravelRows.map(row=>row.reference===r.reference?{...row,unread:false}:row);renderAdminTravel();
    }).catch(err=>{if(owner===session)toast(err.message,true);});
  }
}
async function reviewAdminTravel(decision){
  const r=adminTravelSelected,owner=session;if(!r||!['pending','cancellation_pending'].includes(r.status)||adminTravelBusy||decision==='approved'&&!$('admin-travel-confirm').checked)return;
  const cancelling=r.status==='cancellation_pending';
  adminTravelBusy=true;$('admin-travel-confirm').disabled=true;$('admin-travel-approve').disabled=true;$('admin-travel-decline').disabled=true;
  const dialog=$('admin-travel-dialog');dialog.setAttribute('aria-busy','true');
  const feedback=beginActionFeedback(decision==='approved'?'admin-travel-approve':'admin-travel-decline',decision==='approved'?'Verifying…':'Recording…',decision==='approved'?(cancelling?'Cancelled':'Verified'):'Declined',decision!=='approved');
  try{const result=await api('/api/admin/travel/orders/'+encodeURIComponent(r.reference)+(cancelling?'/cancellation-review':'/review'),{method:'POST',body:JSON.stringify(cancelling?{decision:decision==='approved'?'confirmed':'declined',request_id:r.cancellation_request.id,verified_no_activity:$('admin-travel-confirm').checked}:{decision,issued_order_verified:$('admin-travel-confirm').checked})});if(owner!==session)return;adminTravelVersion++;adminTravelRows=adminTravelRows.map(x=>x.reference===r.reference?result.order:x);adminTravelSelected=result.order;renderAdminTravel();
    await feedback.success();if(owner!==session)return;
    feedback.reset();dialog.close();toast(cancelling?(decision==='approved'?'Travel Order cancelled.':'Cancellation request declined.'):(decision==='approved'?'Travel Order verified.':'Travel Order declined.'));}
  catch(err){if(owner===session){toast(err.message,true);void loadAdminTravel(true);}}
  finally{feedback.reset();dialog.removeAttribute('aria-busy');adminTravelBusy=false;$('admin-travel-confirm').disabled=false;$('admin-travel-approve').disabled=!$('admin-travel-confirm').checked;$('admin-travel-decline').disabled=false;}
}
async function changeSelectedHrTravel(references,archived){
  if(session?.role!=='admin'||currentPage!=='travel-orders'||adminTravelBusy||adminTravelArchived===archived)return references;
  const owner=session,failed=[],targets=references.filter(ref=>adminTravelRows.some(r=>r.reference===ref&&!!r.archived!==archived&&(!archived||adminTravelArchiveEligible(r))));
  failed.push(...references.filter(ref=>!targets.includes(ref)));
  adminTravelBusy=true;adminTravelBulkBusy=true;adminTravelVersion++;adminTravelSelection?.sync();
  try{
    for(const ref of targets){
      if(owner!==session)return references;
      try{
        const saved=await api('/api/admin/travel/orders/'+encodeURIComponent(ref)+'/archive',{method:'POST',body:JSON.stringify({archived})});
        if(owner!==session)return references;
        if(saved.archived!==archived)throw Error('Archive change not confirmed.');
        adminTravelRows=adminTravelRows.map(r=>r.reference===ref?{...r,archived}:r);
      }catch(e){failed.push(ref);}
    }
    if(owner!==session)return references;
    const count=references.length-failed.length,verb=archived?'archived':'restored';
    toast(failed.length?(count+' '+verb+'. '+failed.length+' could not be '+verb+'.'):count===1?'Travel Order '+verb+'.':count+' Travel Orders '+verb+'.',!!failed.length);
    return failed;
  }finally{
    if(owner===session){adminTravelBusy=false;adminTravelBulkBusy=false;renderAdminTravel();void loadAdminTravel(true);}
  }
}
function navigateHrTravelArchive(archived){
  if(adminTravelBusy)return;
  adminTravelArchived=archived;adminTravelSelection?.reset();
  $('admin-travel-search').value='';$('admin-travel-filter').value='all';
  renderAdminTravel();void loadAdminTravel(true);
}
function initializeAdminTravel(){
  adminTravelSelection=createAjaArchiveSelection({host:$('admin-travel-rows'),archived:()=>adminTravelArchived,busy:()=>adminTravelBusy,reference:row=>row.dataset.travelReference,restore:refs=>changeSelectedHrTravel(refs,false),archive:refs=>changeSelectedHrTravel(refs,true),eligible:ref=>adminTravelRows.some(r=>r.reference===ref&&!r.archived&&adminTravelArchiveEligible(r))});
  $('admin-travel-archive-toggle').addEventListener('click',()=>navigateHrTravelArchive(true));
  $('admin-travel-archive-back').addEventListener('click',()=>navigateHrTravelArchive(false));
  $('admin-travel-toolbar').addEventListener('submit',e=>e.preventDefault());
  $('admin-travel-search').addEventListener('input',renderAdminTravel);$('admin-travel-filter').addEventListener('change',renderAdminTravel);
  $('admin-travel-dialog-close').addEventListener('click',()=>{if(!adminTravelBusy)$('admin-travel-dialog').close();});
  $('admin-travel-dialog').addEventListener('cancel',e=>{if(adminTravelBusy)e.preventDefault();});
  $('admin-travel-confirm').addEventListener('change',()=>{$('admin-travel-approve').disabled=adminTravelBusy||!$('admin-travel-confirm').checked;});
  $('admin-travel-approve').addEventListener('click',()=>reviewAdminTravel('approved'));
  bindInlineDecline({dialog:$('admin-travel-dialog'),negative:$('admin-travel-decline'),positive:$('admin-travel-approve'),confirmation:'Confirm decline',submit:()=>reviewAdminTravel('disapproved'),busy:()=>adminTravelBusy,verification:$('admin-travel-confirm')});
  const refreshTravel=()=>{if(!document.hidden&&!adminTravelBusy&&!$('admin-travel-dialog').open)void loadAdminTravel(true);};
  setInterval(refreshTravel,5000);document.addEventListener('visibilitychange',refreshTravel);window.addEventListener('focus',refreshTravel);
}
function initializeAdminAja(){
  hrArchiveSelection=createAjaArchiveSelection({host:$('admin-aja-rows'),archived:()=>adminAjaArchived,busy:()=>adminAjaBusy||adminAjaReviewSaving,reference:row=>row.querySelector('[data-admin-aja-reference]')?.dataset.adminAjaReference,restore:refs=>changeSelectedHrAja(refs,false),archive:refs=>changeSelectedHrAja(refs,true),eligible:ref=>{const f=adminAjaRows.find(row=>row.reference===ref);return !!f&&!f.archived&&hrModalArchiveState(f).allowed;}});
  initializeAdminTravel();
  $('admin-aja-archive-toggle').addEventListener('click',()=>navigateHrArchive(true));
  $('admin-aja-archive-back').addEventListener('click',()=>navigateHrArchive(false));
  $('admin-aja-modal-archive').addEventListener('click',()=>void changeHrArchive());
  initializeAdminAjaFilter();
  $('admin-aja-toolbar').addEventListener('submit',e=>e.preventDefault());
  $('admin-aja-search').addEventListener('input',()=>{closeAdminAjaFilter();renderAdminAja();});
  $('admin-aja-status-filter').addEventListener('change',renderAdminAja);
  $('admin-aja-auth-confirmed').addEventListener('change',updateAdminAjaReviewButtons);
  $('admin-aja-auth-approve').addEventListener('click',()=>submitAdminAjaAuthorization('authorized'));
  bindInlineDecline({dialog:$('admin-aja-preview-dialog'),negative:$('admin-aja-auth-deny'),positive:$('admin-aja-auth-approve'),confirmation:'Confirm decline',submit:()=>submitAdminAjaAuthorization('denied'),busy:()=>adminAjaReviewSaving,verification:$('admin-aja-auth-confirmed')});
  $('admin-aja-cancel-verified').addEventListener('change',updateAdminAjaReviewButtons);
  $('admin-aja-cancel-confirm').addEventListener('click',()=>submitAdminAjaCancellation('confirmed'));
  $('admin-aja-cancel-decline').addEventListener('click',()=>submitAdminAjaCancellation('declined'));
  $('admin-aja-rows').addEventListener('click',e=>{const trigger=e.target.closest('[data-admin-aja-reference]');if(trigger)void runAdminAjaAction(trigger);});
  bindRowShortcut($('admin-aja-rows'),'[data-admin-aja-reference]',()=>adminAjaAllowed()&&!adminAjaBusy&&!$('admin-aja-preview-dialog').open,runAdminAjaAction);
  document.querySelector('#aja-filings-panel .table-wrap').addEventListener('scroll',closeAdminAjaFilter,{passive:true});
  window.addEventListener('resize',()=>{closeAdminAjaFilter();if(adminAjaFit)applyAdminAjaZoom();});
  if(typeof ResizeObserver!=='undefined'){
    const observer=new ResizeObserver(()=>{if(adminAjaFit&&$('admin-aja-preview-dialog').open)applyAdminAjaZoom();});
    observer.observe($('admin-aja-stage'));
  }
  document.addEventListener('visibilitychange',()=>{if(!document.hidden&&adminAjaAllowed()&&!adminAjaBusy&&!$('admin-aja-preview-dialog').open){closeAdminAjaFilter();void loadAdminAja(true);}});
  $('admin-aja-preview-back').addEventListener('click',closeAdminAjaPreview);
  $('admin-aja-preview-dialog').addEventListener('cancel',e=>{if(adminAjaReviewSaving)e.preventDefault();});
  $('admin-aja-preview-dialog').addEventListener('close',()=>{if(!$('admin-aja-preview-dialog').open){clearAdminAjaPreview();if(adminAjaAllowed()&&!adminAjaBusy)void loadAdminAja(true);}});
  $('admin-aja-page-prev').addEventListener('click',()=>showAdminAjaPage(adminAjaPage-1));
  $('admin-aja-page-next').addEventListener('click',()=>showAdminAjaPage(adminAjaPage+1));
  $('admin-aja-zoom-out').addEventListener('click',()=>{adminAjaFit=false;adminAjaZoom=Math.max(.12,adminAjaZoom-.15);applyAdminAjaZoom();});
  $('admin-aja-zoom-in').addEventListener('click',()=>{adminAjaFit=false;adminAjaZoom=Math.min(2,adminAjaZoom+.15);applyAdminAjaZoom();});
  $('admin-aja-zoom-fit').addEventListener('click',()=>{adminAjaFit=true;applyAdminAjaZoom();});
  $('admin-aja-verified').addEventListener('change',updateAdminAjaReviewButtons);
  $('admin-aja-approve').addEventListener('click',()=>submitAdminAjaReview('approved'));
  bindInlineDecline({dialog:$('admin-aja-preview-dialog'),negative:$('admin-aja-disapprove'),positive:$('admin-aja-approve'),confirmation:'Confirm disapproval',submit:()=>submitAdminAjaReview('disapproved'),busy:()=>adminAjaReviewSaving,verification:$('admin-aja-verified')});
}

document.addEventListener('DOMContentLoaded',initialize);
