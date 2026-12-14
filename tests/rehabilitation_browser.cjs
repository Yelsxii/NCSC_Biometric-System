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
  const bucket='wellness', leaveType='Rehabilitation Privilege';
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
    '    con.execute("INSERT INTO employees(employee_code,display_name,department) VALUES(?,?,?)",("987654","Fictional rehabilitation Tester","Test Division"))',
    '    con.execute("INSERT INTO employee_profiles(employee_code,first_name,last_name,employment_type,position,registered_by) VALUES(?,?,?,?,?,?)",("987654","Fictional","Tester","Permanent","Officer",actor))',
    '    con.execute("INSERT INTO employee_portal_accounts(employee_code,username,password_hash) VALUES(?,?,?)",("987654","qa-employee",pw))',
    '    con.execute("INSERT INTO employees(employee_code,display_name,department) VALUES(?,?,?)",("987655","Fictional Other Tester","Test Division"))',
    '    con.execute("INSERT INTO employee_profiles(employee_code,first_name,last_name,employment_type,position,registered_by) VALUES(?,?,?,?,?,?)",("987655","Other","Tester","Permanent","Officer",actor))',
    '    con.execute("INSERT INTO employee_portal_accounts(employee_code,username,password_hash) VALUES(?,?,?)",("987655","qa-other",pw))',
    '    if os.environ["QA_LEAVE_BUCKET"] not in ("emergency","vacation"): con.execute("INSERT INTO leave_credit_entries(employee_code,bucket,credit_year,balance_units,as_of,reference,recorded_by) VALUES(?,?,?,?,?,?,?)",("987654",os.environ["QA_LEAVE_BUCKET"],2026,5000,"2026-07-31","Fictional baseline",actor))',
    '    con.execute("INSERT INTO leave_credit_entries(employee_code,bucket,credit_year,balance_units,as_of,reference,recorded_by) VALUES(?,?,?,?,?,?,?)",("987654","sick",0,330968,"2026-07-31","Fictional SL baseline",actor))',
    '    con.execute("INSERT INTO leave_credit_entries(employee_code,bucket,credit_year,balance_units,as_of,reference,recorded_by) VALUES(?,?,?,?,?,?,?)",("987654","vacation",0,321968,"2026-07-31","Fictional VL baseline",actor))',
    '    if os.environ["QA_LEAVE_BUCKET"] == "vacation": con.execute("INSERT INTO leave_forced_certifications(employee_code,credit_year,as_of,used_units,protected_units,obligation,closed,forfeited_units,reference,recorded_by) VALUES(?,?,?,?,?,?,?,?,?,?)",("987654",2026,"2026-07-31",2000,0,"required",0,0,"Fictional FL baseline",actor))',
    '    for day, start in [("2026-11-03","13:00"),("2026-11-04","13:30")]: con.execute("INSERT INTO attendance_day_reviews(employee_code,attendance_date,approved_times,reviewed_by) VALUES(?,?,?,?)",("987654",day,json.dumps({"pm_in":start,"pm_out":"17:00"}),actor))',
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
    const dayNow=new Intl.DateTimeFormat('en-CA',{timeZone:'Asia/Manila',year:'numeric',month:'2-digit',day:'2-digit'}).format(new Date());
    assert.ok(dayNow>'2026-12-03','Fixture requires a completed December 2026 period.');
    await empPage.locator('#leave-calamity-field').waitFor({state:'visible'});
    assert.match(await empPage.locator('#leave-calamity-date-label').innerText(),/Actual accident date/);
    await setField('leave-calamity-date','2026-11-01');
    await setField('leave-field-session','am');
    assert.equal(await empPage.locator('#leave-field-session option[value="am"]').evaluate(el=>el.disabled),false);
    await setField('leave-field-start_date','2026-11-03');
    assert.equal(await empPage.locator('#leave-field-end_date').isDisabled(),false);
    await setField('leave-field-end_date','2026-11-05');
    await empPage.waitForFunction(()=>document.querySelector('#leave-summary-days')?.textContent.trim()==='1.5'&&!document.querySelector('#leave-submit').disabled);
    assert.equal(await empPage.locator('#leave-field-end_date').inputValue(),'2026-11-05');
    assert.match(await empPage.locator('#leave-half-day-hint').innerText(),/every scheduled working date/);
    assert.equal(await empPage.locator('#leave-summary-rehabilitation-pay,#leave-summary-rehabilitation-charge').count(),0,'Fixed pay and deduction information belongs in the policy notes, not extra summary fields.');
    const submitted=empPage.waitForResponse(r=>r.url().endsWith(ep)&&r.request().method()==='POST');
    await empPage.locator('#leave-submit').click();
    const first=await json(await submitted);
    assert.equal(first.session,'am');
    assert.equal(first.calculation.working_days,1.5);
    assert.equal(first.calculation.chargeable_dates.length,3);
    const nav=async()=>{await page.locator('[data-page="leave-management"]').click();await page.locator('#leave-list-panel:not([hidden])').waitFor();};
    const filter=async value=>page.locator('#leave-filter').evaluate((el,v)=>{el.value=v;el.dispatchEvent(new Event('change',{bubbles:true}))},value);
    const open=async(ref,label)=>{
      const row=page.locator('#leave-rows tr[data-leave-reference="'+ref+'"]');
      await row.getByText(label,{exact:true}).waitFor();
      await row.locator('button[data-action-kind]').click();
      await page.locator('#leave-review-dialog[open]').waitFor();
      await page.locator('#leave-form-preview-loading').waitFor({state:'hidden'});
    };
    const closed=()=>page.locator('#leave-review-dialog').waitFor({state:'hidden'});
    const credits=()=>employee.get('/api/employee-portal/leave/credits').then(json);
    const register=year=>page.request.get(base+'/api/leave/credits?employee_code='+employeeCode+'&year='+year).then(json);
    const assertBalances=async()=>{
      const b=(await credits()).balances;
      assert.equal(b.find(x=>x.bucket==='vacation').snapshot.balance,321.968);
      assert.equal(b.find(x=>x.bucket==='sick').snapshot.balance,330.968);
    };
    const dtr=month=>page.request.get(base+'/api/dtr/monitor?employee_code='+employeeCode+'&month='+month).then(json);
    const halfRecord=(d,day)=>d.days.find(x=>x.date===day);
    assert.equal((await review(first.reference,'record_approved',{signed_decision_verified:true})).status(),422);
    await nav();await filter('all');await open(first.reference,'For approval');
    await page.locator('#leave-certification-verified').check();
    await page.locator('[data-leave-action="record_approved"]').click();await closed();
    let completed=await own(first.reference);
    assert.equal(completed.utilization_confirmed,true);
    assert.equal(completed.calculation.verified_utilization_days,1.5);
    assert.equal(completed.calculation.rehabilitation_nonaccrual_session,'am');
    await assertBalances();
    let dt=await dtr('2026-11');
    for(const day of ['03','04','05']){
      const row=halfRecord(dt,'2026-11-'+day);
      assert.equal(row.rehabilitation_leave_partial,true);
      assert.equal(row.rehabilitation_authorized_minutes,240);
      assert.equal(row.monitoring.undertime_seconds,day==='03'?0:day==='04'?1800:null,'Only remaining verified PM duty counts');
      assert.equal(row.rehabilitation_covered_session,'am');
      assert.match(row.display_remark,/Rehabilitation Privilege/);
    }
    const html=await page.evaluate(data=>{
      const row=data.days.find(x=>x.date==='2026-11-03');
      return {monitor:attendanceTimeCells(row),print:dtrPrintRows(data,'Permanent')};
    },dt);
    assert.match(html.monitor,/colspan="2"[^>]*>.*REHAB\. PRIVILEGE \(AM\)/);
    assert.match(html.monitor,/13:00/);
    assert.match(html.monitor,/17:00/);
    assert.match(html.print,/REHAB\. PRIVILEGE \(AM\)/);
    const intermittent={leave_type:leaveType,start_date:'2026-12-01',end_date:'2026-12-03',session:'pm',rehabilitation_accident_date:'2026-11-01',rehabilitation_dates:['2026-12-01','2026-12-03'],commutation:'not_requested'};
    await empPage.locator('[data-page="leave"]').click();
    await selectType(leaveType);
    await setField('leave-calamity-date','2026-11-01');
    await setField('leave-solo-parent-arrangement','intermittent');
    await setField('leave-field-session','pm');
    assert.equal(await empPage.locator('#leave-field-session option[value="pm"]').evaluate(el=>el.disabled),false);
    if(dayNow.startsWith('2026-12')){
      await empPage.locator('#leave-field-start_date-trigger').click();
      const days=empPage.locator('#leave-calendar-days button');
      await days.filter({hasText:/^1$/}).click();
      await days.filter({hasText:/^3$/}).click();
      await empPage.locator('#leave-date-apply').click();
      await empPage.waitForFunction(()=>document.querySelector('#leave-summary-days')?.textContent.trim()==='1'&&!document.querySelector('#leave-submit').disabled);
      assert.equal(await empPage.locator('#leave-field-end_date').inputValue(),'2026-12-03');
    }
    const second=await employee.post(ep,{headers:eh,data:intermittent}).then(json);
    const detail=await page.request.get(base+'/api/leave/applications/'+second.reference).then(json);
    assert.equal(detail.rehabilitation_prior_filings[0].relation,'same_accident_date');
    assert.equal(detail.rehabilitation_prior_filings[0].working_days,1.5);
    assert.equal(second.calculation.working_days,1);
    assert.equal((await employee.post(ep,{headers:eh,data:intermittent})).status(),409);
    assert.equal((await employee.post(ep,{headers:eh,data:{...intermittent,rehabilitation_dates:['2026-12-01','2026-12-02']}})).status(),422);
    await json(await review(second.reference,'record_approved',decision));
    await nav();await filter('awaiting_utilization');await open(second.reference,'Awaiting utilization');
    const checks=page.locator('#leave-review-history label.maternity-review-check input[type="checkbox"]');
    assert.equal(await checks.count(),2);
    await checks.nth(0).uncheck();
    await page.locator('#leave-outcome-verified').check();
    await page.locator('#leave-outcome-confirm').click();await closed();
    completed=await own(second.reference);
    assert.deepEqual(completed.calculation.verified_utilization_dates,['2026-12-03']);
    assert.equal(completed.calculation.verified_utilization_days,.5);
    assert.equal((await review(second.reference,'confirm_utilization',{utilization_verified:true})).status(),409);
    dt=await dtr('2026-12');
    assert.ok(!halfRecord(dt,'2026-12-01').rehabilitation_leave_partial);
    assert.equal(halfRecord(dt,'2026-12-03').rehabilitation_leave_partial,true);
    const groups=(await register(2027)).case_benefits;
    const rehab=groups.find(g=>g.key==='rehabilitation');
    assert.equal(rehab.nonaccrual_periods.length,2);
    assert.ok(rehab.filings.some(f=>f.reference===first.reference));
    await json(await review(second.reference,'void_completed_leave',{signed_decision_verified:true,utilization_verified:true,note:'Authorized correction of verified utilization.'}));
    assert.equal((await own(second.reference)).utilization_voided,true);
    assert.equal((await register(2026)).case_benefits.find(g=>g.key==='rehabilitation').nonaccrual_periods.length,1);
    assert.ok(!halfRecord(await dtr('2026-12'),'2026-12-03').rehabilitation_leave_partial);
    const unused=await employee.post(ep,{headers:eh,data:intermittent}).then(json);
    await json(await review(unused.reference,'record_approved',decision));
    await json(await employee.post(ep+'/'+unused.reference+'/cancel',{headers:eh}));
    assert.equal((await review(unused.reference,'confirm_utilization',{utilization_verified:true})).status(),409);
    await json(await review(unused.reference,'decline_cancellation',{utilization_verified:true}));
    await json(await review(unused.reference,'defer_leave',{utilization_verified:true,note:'Verified wholly unused.'}));
    assert.equal((await own(unused.reference)).status,'deferred');
    await assertBalances();
    assert.deepEqual(errors,[],'Unhandled browser errors: '+errors.join(' | '));
    console.log('Rehabilitation recurring continuous/intermittent AM/PM filing, signed review, actual utilization, DTR, cross-year Credits history, void and defer passed.');
  }catch(e){
    console.error('Rehabilitation test error:',e);
    if(stderr.trim())console.error('Isolated test server diagnostics:',stderr);
    throw e;
  }finally{await cleanup();}
})().catch(e=>{console.error(e);process.exitCode=1});
