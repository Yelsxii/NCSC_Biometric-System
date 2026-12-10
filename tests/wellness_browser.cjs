/* Focused browser regression: fictional employee, real isolated API/ledger/DTR.
   The production Form 6 template is installed locally and not in Git.
   Replace only its raster preview transport with two fixture images; all
   filing details, decisions, credits and attendance use the real server. */
const {chromium,request}=require('playwright');
const assert=require('node:assert/strict');
const {spawn}=require('node:child_process');
const {mkdtempSync,rmSync}=require('node:fs');
const {tmpdir}=require('node:os');
const {join,resolve}=require('node:path');
const {randomBytes}=require('node:crypto');
const net=require('node:net');
(async()=>{
  const emergency=process.env.QA_LEAVE_TYPE==='emergency';
  const bucket=emergency?'emergency':'wellness', leaveType=emergency?'Special Emergency (Calamity) Leave':'Wellness Leave';
  const root=resolve(__dirname,'..'),tmp=mkdtempSync(join(tmpdir(),bucket+'-browser-'));
  const listener=net.createServer();await new Promise(r=>listener.listen(0,'127.0.0.1',r));
  const port=listener.address().port;await new Promise(r=>listener.close(r));
  const base='http://127.0.0.1:'+port,password=randomBytes(24).toString('hex'),employeeCode='987654';
  const env={...process.env,SECRET_KEY:randomBytes(40).toString('hex'),DATABASE_PATH:join(tmp,'test.sqlite3'),
    QA_PASSWORD:password,QA_PORT:String(port),QA_LEAVE_BUCKET:bucket,K14_ATTENDANCE_SYNC_ENABLED:'false',
    K14_CONNECTOR_DB:join(tmp,'connector.sqlite3'),K14_LAN_PROBE_ENABLED:'false'};
  const python=process.env.TEST_PYTHON||join(root,'.venv',process.platform==='win32'?'Scripts/python.exe':'bin/python');
  const server=spawn(python,['-u','-c',[
    'import os, uvicorn',
    'from app.db import initialize, connect',
    'from app.security import hash_password',
    'initialize()',
    'with connect() as con:',
    '    pw=hash_password(os.environ["QA_PASSWORD"])',
    '    actor=con.execute("INSERT INTO users(username,password_hash,role) VALUES(?,?,?)",("qa-admin",pw,"admin")).lastrowid',
    '    con.execute("INSERT INTO employees(employee_code,display_name,department) VALUES(?,?,?)",("987654","Fictional Wellness Tester","Test Division"))',
    '    con.execute("INSERT INTO employee_profiles(employee_code,first_name,last_name,employment_type,position,registered_by) VALUES(?,?,?,?,?,?)",("987654","Fictional","Tester","Permanent","Officer",actor))',
    '    con.execute("INSERT INTO employee_portal_accounts(employee_code,username,password_hash) VALUES(?,?,?)",("987654","qa-employee",pw))',
    '    con.execute("INSERT INTO leave_credit_entries(employee_code,bucket,credit_year,balance_units,as_of,reference,recorded_by) VALUES(?,?,?,?,?,?,?)",("987654",os.environ["QA_LEAVE_BUCKET"],2026,5000,"2026-07-31","Fictional baseline",actor))',
    'uvicorn.run("app.main:app",host="127.0.0.1",port=int(os.environ["QA_PORT"]),log_level="error")'
  ].join('\n')],{cwd:root,env,stdio:['ignore','pipe','pipe']});
  let stderr='',browser,employee;server.stderr.on('data',x=>stderr+=x);server.on('error',x=>stderr+=x.message);
  try{
    let ready=false;
    for(let i=0;i<100;i++){try{if((await fetch(base)).ok){ready=true;break}}catch(_){}await new Promise(r=>setTimeout(r,150))}
    assert.ok(ready,'Server failed to start: '+stderr);
    browser=await chromium.launch({headless:true,...(process.env.TEST_CHROMIUM?{executablePath:process.env.TEST_CHROMIUM}:{})});
    const page=await browser.newPage({viewport:{width:1440,height:900}});
    const errors=[];page.on('pageerror',e=>errors.push(e.message));page.setDefaultTimeout(18000);
    const json=async r=>{assert.ok(r.ok(),r.status()+' '+await r.text());return r.json()};
    const pixel='iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+jRZkAAAAASUVORK5CYII=';
    await page.route('**/api/leave/applications/*/document',async route=>{
      const detail=await route.fetch({url:route.request().url().replace(/\/document$/,'')});
      if(!detail.ok()){await route.fulfill({response:detail});return}
      await route.fulfill({json:{filing:await detail.json(),previews:[pixel,pixel],warnings:[]}});
    });
    await page.goto(base);
    await page.locator('#login-username').fill('qa-admin');await page.locator('#login-password').fill(password);
    const loginPromise=page.waitForResponse(r=>r.url().endsWith('/api/login')&&r.request().method()==='POST');
    await page.locator('#login-submit').click();const hr={'X-CSRF-Token':(await json(await loginPromise)).csrf};
    await page.locator('#workspace:not(.hidden)').waitFor();
    employee=await request.newContext({baseURL:base});
    const el=await json(await employee.post('/api/employee-portal/login',{data:{username:'qa-employee',password}}));
    const eh={'X-CSRF-Token':el.csrf};
    const file=async()=>{const r=await json(await employee.post('/api/employee-portal/leave/applications',{headers:eh,data:{leave_type:leaveType,start_date:'2026-12-01',end_date:'2026-12-03',session:'full',commutation:'not_requested',...(emergency?{calamity_date:'2026-11-30',details:'Fictional storm clean-up in Test Town'}:{})}}));return r.reference};
    const decision=async(ref,action,extra={})=>json(await page.request.post(base+'/api/leave/applications/'+ref+'/review',{headers:hr,data:{action,...extra}}));
    const nav=async()=>{await page.locator('[data-page="leave-management"]').click();await page.locator('#leave-list-panel:not([hidden])').waitFor()};
    const row=ref=>page.locator('#leave-rows tr[data-leave-reference="'+ref+'"]');
    const waitStatus=async(ref,label)=>{await row(ref).getByText(label,{exact:true}).waitFor()};
    const filter=async value=>page.locator('#leave-filter').evaluate((el,v)=>{el.value=v;el.dispatchEvent(new Event('change',{bubbles:true}))},value);
    const open=async ref=>{await row(ref).locator('button[data-action-kind]').click();await page.locator('#leave-review-dialog[open]').waitFor();await page.locator('#leave-form-preview-loading').waitFor({state:'hidden'})};
    const closed=async()=>page.locator('#leave-review-dialog').waitFor({state:'hidden'});
    const card=async(balance,reserved)=>{
      await page.locator('#leave-credit-open').click();
      await page.waitForFunction(code=>[...document.querySelector('#lc-employee').options].some(o=>o.value===code),employeeCode);
      await page.locator('#lc-employee').evaluate((el,v)=>{if(el.value!==v){el.value=v;el.dispatchEvent(new Event('change',{bubbles:true}))}},employeeCode);
      // If the register is still loading, its normal selection has priority.
      await page.waitForFunction(code=>document.querySelector('#lc-employee').value===code,employeeCode);
      const c=page.locator('#lc-balances [data-bucket="'+bucket+'"]');await c.waitFor();
      await page.waitForFunction(({n,bucket})=>document.querySelector('#lc-balances [data-bucket="'+bucket+'"] .kpi-text strong')?.textContent.trim()===String(n),{n:balance,bucket});
      assert.equal(await c.locator('.lc-credit-reservation').count(),reserved?1:0);
      if(reserved)assert.equal(await c.locator('.lc-credit-reservation').innerText(),reserved+' reserved');
      await page.locator('#lc-close').click();
    };
    const dtr=async(covered)=>{
      await page.locator('[data-page="employees"]').click();
      // The list's existing month picker controls the employee detail month.
      await page.locator('#register-month-trigger').click();
      await page.locator('#attendance-month-picker[open]').waitFor();
      const target=page.locator('[data-month-value="2026-12"]');
      if(!await target.count()){await page.locator('#month-year-trigger').click();await page.locator('[data-year-value="2026"]').click()}
      await target.click();
      await page.locator('#register-rows [data-employee="'+employeeCode+'"]').click();
      await page.locator('#employee-detail:not(.hidden)').waitFor();
      for(const d of ['01','02','03']){
        const r=page.locator('#daily-rows [data-date="2026-12-'+d+'"]');await r.waitFor();
        assert.equal(await r.locator('.leave-status').filter({hasText:leaveType.toUpperCase()}).count(),covered.includes(d)?1:0,'DTR date '+d);
      }
      await nav();
    };
    const ref=await file();await decision(ref,'record_approved',{signed_decision_verified:true,...(emergency?{supporting_documents_verified:true}:{})});
    await nav();await filter('awaiting_utilization');await waitStatus(ref,'Awaiting utilization');
    await card(5,3);await open(ref);
    await page.locator('.leave-adjust-trigger').click();
    const tiles=page.locator('.leave-adjust-date');assert.equal(await tiles.count(),3);await tiles.nth(1).click();
    assert.equal(await tiles.nth(1).getAttribute('aria-pressed'),'false');
    // Wait through a real poll and ensure the selected dates were not reset.
    await page.waitForResponse(r=>r.url().endsWith('/api/leave/applications')&&r.request().method()==='GET');
    assert.equal(await tiles.nth(1).getAttribute('aria-pressed'),'false');
    // Employee requests cancellation while HR is reviewing. No stale decision.
    await json(await employee.post('/api/employee-portal/leave/applications/'+ref+'/cancel',{headers:eh,data:{expected_status:'approval_recorded'}}));
    await closed();await filter('cancellation_requested');await waitStatus(ref,'Cancellation pending');
    await open(ref);await page.locator('#leave-outcome-verified').check();await page.locator('#leave-outcome-decline').click();await closed();
    await filter('awaiting_utilization');await waitStatus(ref,'Awaiting utilization');
    await open(ref);await page.locator('.leave-adjust-trigger').click();await tiles.nth(1).click();
    await page.locator('#leave-outcome-verified').check();await page.locator('#leave-outcome-confirm').click();await closed();
    await filter('utilization_confirmed');await waitStatus(ref,'Utilization confirmed');
    await card(3,0);await dtr(['01','03']);
    await json(await employee.post('/api/employee-portal/filings/leave/'+ref+'/request-void',{headers:eh,data:{reason:'Fictional correction'}}));
    await filter('void_pending');await waitStatus(ref,'Void requested');await open(ref);
    await page.locator('.filing-void-review input[type=checkbox]').check();
    await page.locator('.filing-void-review').getByRole('button',{name:'Approve void'}).click();await closed();
    await filter('voided');await waitStatus(ref,'Voided');await card(5,0);await dtr([]);
    const deferred=await file();await decision(deferred,'record_approved',{signed_decision_verified:true,...(emergency?{supporting_documents_verified:true}:{})});
    await filter('awaiting_utilization');await waitStatus(deferred,'Awaiting utilization');
    await card(5,3);await open(deferred);await page.locator('#leave-defer-start').click();await page.locator('#leave-defer-confirm').click();await closed();
    await filter('deferred');await waitStatus(deferred,'Deferred');await card(5,0);await dtr([]);
    assert.deepEqual(errors,[],'Unhandled browser errors: '+errors.join(' | '));
    console.log(leaveType+' browser workflow passed (real API and DTR; fixture Form 6 preview images).');
  }finally{if(employee)await employee.dispose();if(browser)await browser.close();server.kill('SIGTERM');rmSync(tmp,{recursive:true,force:true})}
})().catch(e=>{console.error(e);process.exitCode=1});
