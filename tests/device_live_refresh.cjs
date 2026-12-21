/* Execute the actual UI script with controlled requests, time, and DOM state.
 * No browser, office file, or device is used by these behavior checks. */
const { test } = require('node:test');
const assert = require('node:assert/strict');
const { readFileSync } = require('node:fs');
const { join } = require('node:path');
const vm = require('node:vm');
const { JSDOM, VirtualConsole } = require('jsdom');

const root = join(__dirname, '..');
const html = readFileSync(join(root, 'app/index.html'), 'utf8');
const settle = () => new Promise(resolve => setImmediate(resolve));
const response = (data, status = 200) => ({ok:status < 400,status,json:async()=>data});
function statusData(stamp = '2026-11-23 13:25:23', total = 4986) {
  return {host:'192.168.254.201',port:4370,probe_enabled:false,sync_enabled:true,
    message:'Local connector database',attendance_sync:{enabled:true,interval_seconds:60,
      connector_available:true,connector_message:'Available (local file)',
      total_imported:total,last_success_at:stamp,last_inserted:0,
      latest_result:'Success — No new records',last_error:''}};
}

async function app(t) {
  const timers = new Map(), calls = [], errors = [];
  let nextTimer = 0, reloads = 0, hidden = false;
  const virtualConsole = new VirtualConsole();
  virtualConsole.on('jsdomError', error => {
    if (/navigation/i.test(error.message)) reloads++;
    else errors.push(error.message);
  });
  // Real HTML, elements, attributes, selectors and dependency scripts.
  // Only network, timer scheduling, and browser layout APIs are controlled.
  const dom = new JSDOM(html, {url:'http://ncsc.test/',runScripts:'outside-only',
    pretendToBeVisual:true,virtualConsole});
  const {window} = dom, {document} = window;
  t.after(()=>{dom.window.close();assert.deepEqual(errors,[],'Unexpected DOM errors');});
  if(document.readyState!=='complete')
    await new Promise(resolve=>window.addEventListener('load',resolve,{once:true}));
  Object.defineProperty(document,'hidden',{configurable:true,get:()=>hidden});
  const elements = {get:id=>document.getElementById(id)};
  // jsdom has no layout engine or native popover state. The production code
  // falls back to native inputs when showPopover is unavailable.
  if(typeof window.ResizeObserver!=='function')
    window.ResizeObserver=class {observe(){} unobserve(){} disconnect(){}};
  if(typeof window.HTMLElement.prototype.showPopover!=='function'){
    const matches=window.Element.prototype.matches;
    window.Element.prototype.matches=function(selector){
      return selector===':popover-open'?false:matches.call(this,selector);
    };
  }
  const state = {data:statusData(),statusFetch:null,postFetch:null,registerFetch:null,detailFetch:null,revision:"1"};
  Object.assign(window,{Headers,FormData,AbortController,
    setInterval(){return 1;},clearInterval(){},
    setTimeout:(fn,delay)=>{timers.set(++nextTimer,{fn,delay});return nextTimer;},
    clearTimeout:id=>timers.delete(id),
    fetch:async(path,options)=>{
      calls.push({path,...options});
      if(path==='/api/device/status')
        return state.statusFetch ? state.statusFetch(options) : response(state.data);
      if(path==='/api/device/sync')
        return state.postFetch ? state.postFetch(options) : response({records_inserted:0});
      if(path==='/api/me')return response({username:'synthetic-admin',role:'admin',csrf:'test'});
      if(path==='/api/work-codes')return response({items:[]});
      if(path==='/api/attendance/refresh-state')return response({revision:state.revision});
      if(path.startsWith('/api/employee-register?'))return state.registerFetch?state.registerFetch():response({items:[]});
      if(path.startsWith('/api/dtr/monitor?'))return state.detailFetch?state.detailFetch():response(detailData());
      throw new Error('Unexpected request: '+path);
    }});
  const context=dom.getInternalVMContext();
  // Load deferred dependencies in their real page order up to app.js.
  // Later portal-specific scripts are covered by the real Chromium tests.
  let loadedApp=false;
  for(const script of document.querySelectorAll('script[src]')){
    const url=new URL(script.src);
    if(url.origin!==window.location.origin||!url.pathname.startsWith('/static/'))continue;
    const file=join(root,'app',url.pathname.slice(1));
    vm.runInContext(readFileSync(file,'utf8'),context,{filename:file});
    if(url.pathname==='/static/app.js'){loadedApp=true;break;}
  }
  assert.ok(loadedApp,'Actual application script was loaded');
  // The document was already loaded, so invoke the registered initializer once.
  await vm.runInContext('initialize()',context);
  await settle();
  assert.equal(vm.runInContext('session?.role',context),'admin','Admin initialized successfully');
  // Pin the fixture month independently of the date CI runs.
  vm.runInContext("setAttendanceMonth('register-month','2026-11');setAttendanceMonth('detail-month','2026-11')",context);
  const run = code=>vm.runInContext(code,context);
  const statusCalls=()=>calls.filter(x=>x.path==='/api/device/status');
  const tick=async(delay)=>{
    const id=delay===undefined?run("deviceRefreshTimer"):run("attendanceRefreshTimer");
    const item=timers.get(id);
    const timer=item&&(delay===undefined?item.delay===1000:item.delay===delay)?[id,item]:null;
    if(!timer)return false;
    timers.delete(timer[0]);timer[1].fn();await settle();return true;
  };
  return {state,calls,elements,timers,document,run,statusCalls,tick,
    reloads:()=>reloads,
    visible:async value=>{hidden=!value;document.dispatchEvent(new window.Event('visibilitychange'));await settle();}};
}

test('diagnostics update after a background import without reload, POST, or editor changes', async t=>{
  const ui=await app(t);
  await ui.run("navigate('staff')");
  assert.equal(ui.statusCalls().length,1);
  ui.elements.get('code-label').value='Unsaved administrator label';
  ui.elements.get('code-label').focus();
  ui.elements.get('code-rows').innerHTML='<tr><td>Existing work-code rows</td></tr>';
  ui.state.data=statusData('2026-11-23 13:26:23',4987);
  ui.state.data.attendance_sync.last_inserted=1;
  ui.state.data.attendance_sync.latest_result='Success — 1 new record';
  assert.equal(await ui.tick(),true);
  assert.equal(ui.elements.get('lan-last-sync').textContent,'2026-11-23 13:26:23');
  assert.equal(ui.elements.get('lan-total-records').textContent,'4,987');
  assert.equal(ui.elements.get('lan-sync').textContent,'On (every 60 seconds)');
  assert.equal(ui.elements.get('code-label').value,'Unsaved administrator label');
  assert.equal(ui.document.activeElement.id,'code-label');
  assert.equal(ui.elements.get('code-rows').innerHTML,'<tr><td>Existing work-code rows</td></tr>');
  assert.equal(ui.calls.filter(x=>x.path==='/api/work-codes').length,1);
  assert.equal(ui.calls.filter(x=>(x.method||'GET')!=='GET').length,0);
  assert.equal(ui.reloads(),0);
});

test('hidden tabs pause requests and refresh immediately on return', async t=>{
  const ui=await app(t);
  await ui.run("navigate('staff')");
  await ui.visible(false);
  assert.equal(await ui.tick(),false);
  assert.equal(ui.statusCalls().length,1);
  ui.state.data=statusData('2026-11-23 13:27:23');
  await ui.visible(true);
  assert.equal(ui.statusCalls().length,2);
  assert.equal(ui.elements.get('lan-last-sync').textContent,'2026-11-23 13:27:23');
  assert.equal(await ui.tick(),true);
  assert.equal(ui.statusCalls().length,3);
});

test('leaving the page or logging out cancels refreshes; re-entry starts one timer', async t=>{
  const ui=await app(t);
  await ui.run("navigate('staff')");
  await ui.run("navigate('employees')");
  assert.equal(await ui.tick(),false);
  await ui.run("navigate('staff')");
  ui.run('startDeviceRefresh();startDeviceRefresh()');
  assert.equal([...ui.timers.values()].filter(x=>x.delay===1000).length,1);
  ui.run('session=null;showLogin()');
  assert.equal(await ui.tick(),false);
});

test('slow status requests never overlap', async t=>{
  const ui=await app(t);
  await ui.run("navigate('staff')");
  let finish;
  ui.state.statusFetch=()=>new Promise(resolve=>{finish=resolve;});
  await ui.tick();
  assert.equal(ui.statusCalls().length,2);
  assert.equal(await ui.tick(),false);
  ui.run('refreshDeviceStatus({quiet:true})');
  await settle();
  assert.equal(ui.statusCalls().length,2);
  finish(response(statusData('2026-11-23 13:28:23')));
  await settle();
  assert.equal(ui.elements.get('lan-last-sync').textContent,'2026-11-23 13:28:23');
  assert.equal([...ui.timers.values()].filter(x=>x.delay===1000).length,1);
});

test('late responses from an old page cannot repaint diagnostics', async t=>{
  const ui=await app(t);
  await ui.run("navigate('staff')");
  let finish,signal;
  ui.state.statusFetch=options=>{
    signal=options.signal;
    return new Promise(resolve=>{finish=resolve;});
  };
  await ui.tick();
  await ui.run("navigate('employees')");
  assert.equal(signal.aborted,true);
  finish(response(statusData('2099-01-01 00:00:00')));
  await settle();
  assert.equal(ui.elements.get('lan-last-sync').textContent,'2026-11-23 13:25:23');
  assert.equal(await ui.tick(),false);
});

test('temporary failures keep the last result, retry quietly, and recover', async t=>{
  const ui=await app(t);
  await ui.run("navigate('staff')");
  ui.state.statusFetch=()=>Promise.reject(new Error('offline'));
  await ui.tick();
  assert.equal(ui.elements.get('lan-last-sync').textContent,'2026-11-23 13:25:23');
  assert.match(ui.elements.get('lan-live-status').textContent,/Retrying automatically/);
  assert.equal(ui.elements.get('toast-message').textContent,'');
  ui.state.statusFetch=null;
  ui.state.data=statusData('2026-11-23 13:29:23');
  await ui.tick();
  assert.equal(ui.elements.get('lan-last-sync').textContent,'2026-11-23 13:29:23');
  assert.match(ui.elements.get('lan-live-status').textContent,/updates automatically/);
});

test('session expiration stops polling and returns to login', async t=>{
  const ui=await app(t);
  await ui.run("navigate('staff')");
  ui.state.statusFetch=()=>response({detail:'Sign in required'},401);
  await ui.tick();
  assert.equal(ui.run('session'),null);
  assert.equal(ui.elements.get('workspace').classList.contains('hidden'),true);
  assert.equal(await ui.tick(),false);
});

test('a hung request times out, preserves the display, and retries', async t=>{
  const ui=await app(t);
  await ui.run("navigate('staff')");
  let signal;
  ui.state.statusFetch=options=>{
    signal=options.signal;
    return new Promise((resolve,reject)=>signal.addEventListener('abort',()=>{
      const error=new Error('Timed out');error.name='AbortError';reject(error);
    }));
  };
  await ui.tick();
  const timeout=[...ui.timers].find(([,x])=>x.delay===15000);
  assert.ok(timeout);
  ui.timers.delete(timeout[0]);timeout[1].fn();await settle();
  assert.equal(signal.aborted,true);
  assert.equal(ui.elements.get('lan-last-sync').textContent,'2026-11-23 13:25:23');
  assert.match(ui.elements.get('lan-live-status').textContent,/Retrying automatically/);
  ui.state.statusFetch=null;
  await ui.tick();
  assert.equal(ui.statusCalls().length,3);
});

test('live status does not re-enable the manual button during an import', async t=>{
  const ui=await app(t);
  await ui.run("navigate('staff')");
  let finish;
  ui.state.postFetch=()=>new Promise(resolve=>{finish=resolve;});
  const manual=ui.run('syncConnector()');
  await settle();
  assert.equal(ui.elements.get('sync-connector').disabled,true);
  await ui.tick();
  assert.equal(ui.elements.get('sync-connector').disabled,true);
  finish(response({records_inserted:0}));
  await manual;
  assert.equal(ui.elements.get('sync-connector').disabled,false);
});

function detailData(time='08:00:07', month='2026-11'){
  const event={id:1,happened_at:month+'-02 '+time,work_code:'0',status_code:'9'};
  return {display_name:'Synthetic Employee',department:'Test Unit',employment_type:'COS',month,
    days:[{date:month+'-02',day:'Mon',tone:'entry',is_future:false,is_weekend:false,
      slots:{am_in:event,am_out:null,pm_in:null,pm_out:null},scans:[event],unassigned_count:0,
      calendar:{holiday_name:'',version:0},display_activities:[],daily_total_seconds:null,
      review:{version:1,undertime_minutes:null,remark:'',activity_type:'',activity_reference:''}}]};
}

test('monthly attendance updates quietly and retains the table scroll position',async t=>{
  const ui=await app(t);
  await ui.run("openEmployee('1')");
  ui.elements.get('daily-table-wrap').scrollTop=230;
  ui.state.detailFetch=()=>response(detailData('08:01:09'));
  assert.equal(await ui.tick(1000),true);
  assert.match(ui.elements.get('daily-rows').innerHTML,/08:01/);
  assert.equal(ui.elements.get('daily-table-wrap').scrollTop,230);
  assert.equal(ui.calls.filter(x=>(x.method||'GET')!=='GET').length,0);
  assert.equal(ui.reloads(),0);
});

test('attendance refresh pauses for an open editor and while the tab is hidden',async t=>{
  const ui=await app(t);
  await ui.run("openEmployee('1')");
  const before=ui.calls.filter(x=>x.path.startsWith('/api/dtr/monitor?')).length;
  ui.elements.get('day-review-dialog').setAttribute('open','');
  ui.elements.get('clock-am-in').value='08:03:25';
  await ui.tick(1000);
  assert.equal(ui.calls.filter(x=>x.path.startsWith('/api/dtr/monitor?')).length,before);
  assert.equal(ui.elements.get('clock-am-in').value,'08:03:25');
  await ui.visible(false);
  assert.equal(await ui.tick(1000),false);
  ui.elements.get('day-review-dialog').removeAttribute('open');
  await ui.visible(true);
  assert.equal(ui.calls.filter(x=>x.path.startsWith('/api/dtr/monitor?')).length,before+1);
});

test('late monthly responses cannot replace another month or a closed employee view',async t=>{
  const ui=await app(t);
  await ui.run("openEmployee('1')");
  let finish;
  ui.state.detailFetch=()=>new Promise(resolve=>{finish=resolve;});
  await ui.tick(1000);
  ui.elements.get('detail-month').value='2026-12';
  ui.elements.get('daily-rows').innerHTML='<tr><td>New month display</td></tr>';
  finish(response(detailData('09:00:00')));await settle();
  assert.equal(ui.elements.get('daily-rows').innerHTML,'<tr><td>New month display</td></tr>');
  await ui.run("navigate('staff')");
  const before=ui.calls.filter(x=>x.path.startsWith('/api/dtr/monitor?')).length;
  await ui.tick(1000);
  assert.equal(ui.calls.filter(x=>x.path.startsWith('/api/dtr/monitor?')).length,before);
});

test('attendance refresh retains evidence through temporary errors and retries',async t=>{
  const ui=await app(t);
  await ui.run("openEmployee('1')");
  const before=ui.elements.get('daily-rows').innerHTML;
  ui.state.detailFetch=()=>{throw new Error('Temporary connection failure');};
  await ui.tick(1000);
  assert.equal(ui.elements.get('daily-rows').innerHTML,before);
  ui.state.detailFetch=()=>response(detailData('08:02:10'));
  await ui.tick(1000);
  assert.match(ui.elements.get('daily-rows').innerHTML,/08:02/);
});

test('unchanged attendance revision avoids rebuilding the DTR; new punches refresh it',async t=>{
  const ui=await app(t);
  await ui.run("openEmployee('1')");
  await ui.tick(1000);
  const before=ui.calls.filter(x=>x.path.startsWith('/api/dtr/monitor?')).length;
  await ui.tick(1000);
  assert.equal(ui.calls.filter(x=>x.path.startsWith('/api/dtr/monitor?')).length,before);
  ui.state.revision='2';
  ui.state.detailFetch=()=>response(detailData('08:05:05'));
  await ui.tick(1000);
  assert.equal(ui.calls.filter(x=>x.path.startsWith('/api/dtr/monitor?')).length,before+1);
  assert.match(ui.elements.get('daily-rows').innerHTML,/08:05/);
});
