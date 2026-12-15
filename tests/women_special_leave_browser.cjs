const {chromium,request}=require('playwright');
const assert=require('node:assert/strict');
const {spawn}=require('node:child_process');
const {mkdtempSync,rmSync,mkdirSync}=require('node:fs');
const {tmpdir}=require('node:os');
const {join,resolve}=require('node:path');
const {randomBytes}=require('node:crypto');
const net=require('node:net');
(async()=>{
  const emergency=false,mandatory=false;
  const manual=false;
  const demo=false, headed=false;
  const bucket='wellness', leaveType='Special Leave Benefits for Women';
  const root=resolve(__dirname,'..'),tmp=mkdtempSync(join(tmpdir(),bucket+'-browser-'));
  const listener=net.createServer();await new Promise(r=>listener.listen(0,'127.0.0.1',r));
  const port=listener.address().port;await new Promise(r=>listener.close(r));
  const base='http://127.0.0.1:'+port,password=randomBytes(24).toString('hex'),employeeCode='987654';
  const env={...process.env,SECRET_KEY:randomBytes(40).toString('hex'),DATABASE_PATH:join(tmp,'test.sqlite3'),
    QA_PASSWORD:password,QA_PORT:String(port),QA_LEAVE_BUCKET:bucket,K14_ATTENDANCE_SYNC_ENABLED:'false',
    K14_CONNECTOR_DB:join(tmp,'connector.sqlite3'),K14_LAN_PROBE_ENABLED:'false'};
  const python=process.env.TEST_PYTHON||join(root,'.venv',process.platform==='win32'?'Scripts/python.exe':'bin/python');
  const server=spawn(python,['-u','-c',[
    'import os, uvicorn, json',
    'from app.db import initialize, connect',
    'from app.security import hash_password',
    'initialize()',
    'with connect() as con:',
    '    pw=hash_password(os.environ["QA_PASSWORD"])',
    '    actor=con.execute("INSERT INTO users(username,password_hash,role) VALUES(?,?,?)",("qa-admin",pw,"admin")).lastrowid',
    '    con.execute("INSERT INTO employees(employee_code,display_name,department) VALUES(?,?,?)",("987654","Fictional Medical Leave Tester","Test Division"))',
    '    con.execute("INSERT INTO employee_profiles(employee_code,first_name,last_name,employment_type,position,registered_by) VALUES(?,?,?,?,?,?)",("987654","Fictional","Tester","Permanent","Officer",actor))',
    '    con.execute("INSERT INTO employee_portal_accounts(employee_code,username,password_hash) VALUES(?,?,?)",("987654","qa-employee",pw))',
    '    con.execute("INSERT INTO employees(employee_code,display_name,department) VALUES(?,?,?)",("987655","Fictional Other Tester","Test Division"))',
    '    con.execute("INSERT INTO employee_profiles(employee_code,first_name,last_name,employment_type,position,registered_by) VALUES(?,?,?,?,?,?)",("987655","Other","Tester","Permanent","Officer",actor))',
    '    con.execute("INSERT INTO employee_portal_accounts(employee_code,username,password_hash) VALUES(?,?,?)",("987655","qa-other",pw))',
    '    if os.environ["QA_LEAVE_BUCKET"] not in ("emergency","vacation"): con.execute("INSERT INTO leave_credit_entries(employee_code,bucket,credit_year,balance_units,as_of,reference,recorded_by) VALUES(?,?,?,?,?,?,?)",("987654",os.environ["QA_LEAVE_BUCKET"],2026,5000,"2026-07-31","Fictional baseline",actor))',
    '    con.execute("INSERT INTO leave_credit_entries(employee_code,bucket,credit_year,balance_units,as_of,reference,recorded_by) VALUES(?,?,?,?,?,?,?)",("987654","sick",0,330968,"2026-07-31","Fictional SL baseline",actor))',
    '    con.execute("INSERT INTO leave_credit_entries(employee_code,bucket,credit_year,balance_units,as_of,reference,recorded_by) VALUES(?,?,?,?,?,?,?)",("987654","vacation",0,321968,"2026-07-31","Fictional VL baseline",actor))',
    '    if os.environ["QA_LEAVE_BUCKET"] == "vacation": con.execute("INSERT INTO leave_forced_certifications(employee_code,credit_year,as_of,used_units,protected_units,obligation,closed,forfeited_units,reference,recorded_by) VALUES(?,?,?,?,?,?,?,?,?,?)",("987654",2026,"2026-07-31",2000,0,"required",0,0,"Fictional FL baseline",actor))',
    'uvicorn.run("app.main:app",host="127.0.0.1",port=int(os.environ["QA_PORT"]),log_level="error")'
  ].join('\n')],{cwd:root,env,stdio:['ignore','pipe','pipe']});
  let stderr='',browser,employee;server.stderr.on('data',x=>stderr+=x);server.on('error',x=>stderr+=x.message);
  server.stdout.resume();
  const serverClosed=new Promise(resolve=>server.once('close',resolve));
  if(demo)console.log('Starting isolated rehabilitation demo on '+base+' using temporary database.');
  const cleanup=async()=>{
    try{if(employee)await employee.dispose();}catch(e){console.warn('Employee session cleanup:',e.message);}
    try{if(browser)await browser.close();}catch(e){console.warn('Browser cleanup:',e.message);}
    if(server.exitCode===null&&server.signalCode===null)server.kill('SIGTERM');
    let timer;
    try{
      await Promise.race([serverClosed,new Promise((_,reject)=>{timer=setTimeout(()=>reject(new Error('Test server did not close within 10 seconds.')),10000);})]);
    }catch(e){console.warn(e.message);return;}
    finally{clearTimeout(timer);}
    try{rmSync(tmp,{recursive:true,force:true,maxRetries:12,retryDelay:250});}
    catch(e){console.warn('Temporary demo folder cleanup failed: '+tmp+' ('+e.code+'). No live database was targeted.');}
  };
  try{
    let ready=false;
    for(let i=0;i<100;i++){try{if((await fetch(base)).ok){ready=true;break}}catch(_){}await new Promise(r=>setTimeout(r,150))}
    assert.ok(ready,'Server failed to start: '+stderr);
    browser=await chromium.launch({headless:!headed,...(process.env.TEST_CHROMIUM?{executablePath:process.env.TEST_CHROMIUM}:{})});
    const page=await browser.newPage({viewport:{width:1440,height:900}});
    const errors=[];page.on('pageerror',e=>errors.push(e.message));page.setDefaultTimeout(18000);
    const json=async r=>{assert.ok(r.ok(),r.status()+' '+await r.text());return r.json()};
    const pixel='iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAQAAAC1HAwCAAAAC0lEQVR42mP8/x8AAwMCAO+jRZkAAAAASUVORK5CYII=';
    if(!demo)await page.route('**/api/leave/applications/*/document',async route=>{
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
    const empPage=await browser.newPage({viewport:{width:1440,height:900}});
    empPage.on('pageerror',e=>errors.push(e.message));
    await empPage.goto(base+'/employee');
    await empPage.locator('#login-username').fill('qa-employee');
    await empPage.locator('#login-password').fill(password);
    await empPage.locator('#login-submit').click();
    await empPage.locator('[data-doc-toggle="leave"]').click();
    await empPage.locator('[data-page="leave"]').click();
    const selectType=type=>empPage.locator('#leave-field-leave_type').evaluate((el,value)=>{el.value=value;el.dispatchEvent(new Event('change',{bubbles:true}))},type);
    await selectType(leaveType);


    const ep='/api/employee-portal/leave/applications';
    const own=ref=>employee.get(ep+'/'+ref).then(json);
    const review=(ref,action,extra={})=>page.request.post(base+'/api/leave/applications/'+ref+'/review',{headers:hr,data:{action,...extra}});
    const decision={signed_decision_verified:true,supporting_documents_verified:true};
    const setField=(id,value)=>empPage.locator('#'+id).evaluate((el,v)=>{el.value=v;el.dispatchEvent(new Event('change',{bubbles:true}));},value);
    await empPage.locator('#leave-calamity-field').waitFor({state:'visible'});
    assert.match(await empPage.locator('#leave-calamity-date-label').innerText(),/surgery date/i);
    assert.equal(await empPage.locator('#leave-field-session').evaluate(el=>el.closest('.leave-duration-field').hidden),true);
    assert.equal(await empPage.locator('#leave-field-session option[value="am"]').evaluate(el=>el.disabled),true);
    await setField('leave-calamity-date','2026-11-09');
    await setField('leave-field-start_date','2026-11-09');
    await setField('leave-field-end_date','2026-11-13');
    await empPage.locator('[name="details"]').fill('Synthetic medical certificate');
    await empPage.waitForFunction(()=>document.querySelector('#leave-summary-days')?.textContent.trim()==='5'&&!document.querySelector('#leave-submit').disabled);
    assert.equal(await empPage.locator('#leave-field-start_date').getAttribute('min'),'2026-11-09');
    assert.equal(await empPage.locator('#leave-field-end_date').getAttribute('max'),'2027-01-07');
    assert.match(await empPage.locator('#lc-employee-heading').innerText(),/Calendar-day entitlement/);
    assert.match(await empPage.locator('#lc-employee-balance').innerText(),/60/);
    assert.match(await empPage.locator('#lc-employee-remainder').innerText(),/55/);
    const submitted=empPage.waitForResponse(r=>r.url().endsWith(ep)&&r.request().method()==='POST');
    await empPage.locator('#leave-submit').click();
    const first=await json(await submitted);
    assert.equal(first.calculation.women_surgery_date,'2026-11-09');
    assert.equal(first.calculation.summary_days,5);
    assert.equal(first.calculation.women_verified,false);
    const annual=async year=>(await page.request.get(base+'/api/leave/credits?employee_code='+employeeCode+'&year='+year).then(json)).case_benefits.find(g=>g.key==='women').annual_context;
    assert.equal((await annual(2026)).reserved,5);
    assert.equal((await review(first.reference,'record_approved',{signed_decision_verified:true})).status(),422);
    await page.locator('[data-page="leave-management"]').click();
    await page.locator('#leave-list-panel:not([hidden])').waitFor();
    await page.locator('#leave-filter').evaluate(el=>{el.value='all';el.dispatchEvent(new Event('change',{bubbles:true}))});
    const row=page.locator('#leave-rows tr[data-leave-reference="'+first.reference+'"]');
    await row.getByText('For approval',{exact:true}).waitFor();
    await row.locator('button[data-action-kind]').click();
    await page.locator('#leave-review-dialog[open]').waitFor();
    await page.locator('#leave-form-preview-loading').waitFor({state:'hidden'});
    await page.locator('#leave-certification-verified').check();
    await page.locator('[data-leave-action="record_approved"]').click();
    await page.locator('#leave-review-dialog').waitFor({state:'hidden'});
    const completed=await own(first.reference);
    assert.equal(completed.utilization_confirmed,true);
    assert.equal(completed.calculation.women_verified,true);
    assert.equal(completed.calculation.verified_utilization_days,5);
    assert.equal((await annual(2026)).approved,5);
    assert.equal((await annual(2026)).reserved,0);
    const invalid={leave_type:leaveType,start_date:'2026-01-01',end_date:'2026-03-01',women_surgery_date:'2026-01-01',details:'Synthetic',session:'full',commutation:'not_requested'};
    assert.equal((await employee.post(ep,{headers:eh,data:invalid})).status(),422);
    assert.equal((await employee.post(ep,{headers:eh,data:{...invalid,end_date:'2026-01-01',session:'am'}})).status(),422);
    const balances=(await employee.get('/api/employee-portal/leave/credits').then(json)).balances;
    assert.equal(balances.find(x=>x.bucket==='vacation').snapshot.balance,321.968);
    assert.equal(balances.find(x=>x.bucket==='sick').snapshot.balance,330.968);
    const dtr=await page.request.get(base+'/api/dtr/monitor?employee_code='+employeeCode+'&month=2026-11').then(json);
    const day=dtr.days.find(x=>x.date==='2026-11-09');
    assert.match(day.display_remark,/Leave/i);
    assert.ok(!JSON.stringify(day).includes(leaveType));
    // Approval-only historical fixture exercises the separate utilization path.
    const submitPeriod=(start,end)=>employee.post(ep,{headers:eh,data:{...invalid,start_date:start,end_date:end,women_surgery_date:start}}).then(json);
    const checkAnnual=async(approved,reserved)=>{
      const value=await annual(2026);
      assert.deepEqual([value.approved,value.reserved,value.remaining],[approved,reserved,60-approved-reserved]);
    };
    const early=await submitPeriod('2026-11-16','2026-11-20');
    await checkAnnual(5,5);
    await json(await review(early.reference,'record_approved',decision));
    await checkAnnual(10,0);
    assert.equal((await own(early.reference)).can_defer,false);
    assert.equal((await review(early.reference,'defer_leave',{utilization_verified:true,note:'Synthetic unused period'})).status(),409);
    await checkAnnual(10,0);
    assert.equal((await review(early.reference,'confirm_utilization',{utilization_verified:true,actual_dates:['2026-11-17']})).status(),422);
    // Use real authorized review API for exact dates; this is not a payroll decision.
    await json(await review(early.reference,'confirm_utilization',{utilization_verified:true,actual_dates:['2026-11-16','2026-11-17']}));
    const used=await own(early.reference);
    assert.equal(used.calculation.women_early_return,true);
    assert.equal(used.calculation.verified_utilization_days,2);
    await checkAnnual(10,0); // retain the approved paid grant, not merely worked-calendar absences
    assert.equal((await review(early.reference,'confirm_utilization',{utilization_verified:true})).status(),409);
    const afterEarly=await page.request.get(base+'/api/dtr/monitor?employee_code='+employeeCode+'&month=2026-11').then(json);
    assert.match(afterEarly.days.find(x=>x.date==='2026-11-16').display_remark,/Leave/i);
    assert.doesNotMatch(afterEarly.days.find(x=>x.date==='2026-11-18').display_remark||'',/Leave/i);
    // Subsequent medically supported filing reserves only remaining annual capacity.
    const later=await submitPeriod('2026-12-01','2026-12-04');
    await checkAnnual(10,4);
    await json(await employee.post(ep+'/'+later.reference+'/cancel',{headers:eh}));
    await checkAnnual(10,0);
    // An authorized correction (not ordinary defer or early-return refund).
    await json(await employee.post('/api/employee-portal/filings/leave/'+early.reference+'/request-void',{headers:eh,data:{reason:'Fictional authorized correction'}}));
    const pendingVoid=await own(early.reference);
    assert.equal(pendingVoid.void_requested,true);
    await checkAnnual(10,0);
    await json(await review(early.reference,'void_completed_leave',{signed_decision_verified:true,utilization_verified:true,void_request_id:pendingVoid.void_request_id,note:'Fictional authorized correction'}));
    assert.equal((await own(early.reference)).utilization_voided,true);
    await checkAnnual(5,0);
    assert.equal((await review(early.reference,'void_completed_leave',{signed_decision_verified:true,utilization_verified:true,note:'Duplicate correction'})).status(),409);
    const afterVoid=await page.request.get(base+'/api/dtr/monitor?employee_code='+employeeCode+'&month=2026-11').then(json);
    assert.doesNotMatch(afterVoid.days.find(x=>x.date==='2026-11-16').display_remark||'',/Leave/i);
    const finalBalances=(await employee.get('/api/employee-portal/leave/credits').then(json)).balances;
    assert.equal(finalBalances.find(x=>x.bucket==='vacation').snapshot.balance,321.968);
    assert.equal(finalBalances.find(x=>x.bucket==='sick').snapshot.balance,330.968);
    console.log('SLBW early return, defer rejection, subsequent reservation, cancellation and authorized void accounting passed.');
    assert.deepEqual(errors,[]);
    console.log('Women special leave: visible date limits, full-day controls, annual reservation, HR review, retrospective utilization, confidential DTR and unchanged VL/SL passed.');
  }catch(e){
    console.error('Special leave test error:',e);
    if(stderr.trim())console.error('Isolated test server diagnostics:',stderr);
    throw e;
  }finally{await cleanup();}
})().catch(e=>{console.error(e);process.exitCode=1});
