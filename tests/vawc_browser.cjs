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
  const manual=process.argv.includes('--manual-demo');
  const demo=manual||process.argv.includes('--ongoing-demo'), headed=demo&&!manual&&!process.argv.includes('--headless');
  const bucket='wellness', leaveType='10-Day VAWC Leave';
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
    '    con.execute("INSERT INTO employees(employee_code,display_name,department) VALUES(?,?,?)",("987654","Fictional VAWC Tester","Test Division"))',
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
  if(demo)console.log('Starting isolated VAWC demo on '+base+' using temporary database.');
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
    if(manual){
      // Use an already approved, normally installed browser manually.
      // This mode does not spawn any browser executable.
      const json=async r=>{assert.ok(r.ok(),r.status()+' '+await r.text());return r.json();};
      const admin=await request.newContext({baseURL:base});
      try{
        employee=await request.newContext({baseURL:base});
        const al=await json(await admin.post('/api/login',{data:{username:'qa-admin',password}}));
        const el=await json(await employee.post('/api/employee-portal/login',{data:{username:'qa-employee',password}}));
        const eh={'X-CSRF-Token':el.csrf}, hr={'X-CSRF-Token':al.csrf};
        const ep='/api/employee-portal/leave/applications';
        const params={leave_type:leaveType,start_date:'2026-12-01',end_date:'2026-12-23',session:'full'};
        const full=await json(await employee.get('/api/employee-portal/leave/computation',{params}));
        assert.equal(full.working_days_provisional,false,'The fixture calendar must be confirmed.');
        assert.ok(full.chargeable_dates.length>=15,'Need fifteen scheduled working dates.');
        const original=full.chargeable_dates.slice(0,10),additional=full.chargeable_dates.slice(10,15);
        const first=await json(await employee.post(ep,{headers:eh,data:{leave_type:leaveType,start_date:original[0],end_date:original.at(-1),session:'full',commutation:'not_requested'}}));
        await json(await admin.post('/api/leave/applications/'+first.reference+'/review',{headers:hr,data:{action:'record_approved',signed_decision_verified:true,supporting_documents_verified:true}}));
        const before=await json(await employee.get(ep+'/'+first.reference));
        assert.equal(before.status,'approval_recorded');
        assert.equal(before.utilization_confirmed,false);
        const extensionQuote=await json(await employee.get('/api/employee-portal/leave/computation',{params:{...params,start_date:additional[0],end_date:additional.at(-1)}}));
        assert.equal(extensionQuote.vawc_context.remaining,0);
        assert.equal(extensionQuote.working_days,5);
        console.log('\n=== FICTIONAL VAWC DEMO READY ===');
        console.log('Employee URL: '+base+'/employee');
        console.log('Employee username: qa-employee');
        console.log('HR URL: '+base);
        console.log('HR username: qa-admin');
        console.log('Temporary password for both accounts: '+password);
        console.log('Original approved filing: '+first.reference+' | '+original[0]+' to '+original.at(-1)+' | 10 reserved days, not utilized.');
        console.log('File this extension: '+additional[0]+' to '+additional.at(-1)+' | Continuous | Full day | 5 working days.');
        console.log('Open the employee and HR pages in separate normal browser sessions using only these fictional accounts.');
        console.log('Press Enter here when finished to stop the isolated test server and clean up its temporary database.');
        await new Promise(r=>{process.stdin.resume();process.stdin.once('data',()=>{process.stdin.pause();r()});});
      }finally{await admin.dispose();}
      return;
    }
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
    if(demo){
      // The original ten basic days stay approved and unutilized. No production
      // DB, account, biometric connector, or ordinary credits are altered.
      const ep='/api/employee-portal/leave/applications';
      const params={leave_type:leaveType,start_date:'2026-12-01',end_date:'2026-12-23',session:'full'};
      const full=await json(await employee.get('/api/employee-portal/leave/computation',{params}));
      assert.equal(full.working_days_provisional,false,'The fixture calendar must be confirmed.');
      const dates=full.chargeable_dates;
      assert.ok(dates.length>=15,'Need fifteen scheduled working dates.');
      const original=dates.slice(0,10),additional=dates.slice(10,15);
      const payload=days=>({leave_type:leaveType,start_date:days[0],end_date:days.at(-1),session:'full',commutation:'not_requested'});
      const first=await json(await employee.post(ep,{headers:eh,data:payload(original)}));
      const approve=async(ref,extra={})=>json(await page.request.post(base+'/api/leave/applications/'+ref+'/review',{headers:hr,data:{action:'record_approved',signed_decision_verified:true,supporting_documents_verified:true,...extra}}));
      await approve(first.reference);
      const before=await json(await employee.get(ep+'/'+first.reference));
      assert.equal(before.status,'approval_recorded');
      assert.equal(before.utilization_confirmed,false);
      const out=resolve(root,'logs','vawc-demo');
      mkdirSync(out,{recursive:true});
      const shot=async(p,name)=>p.screenshot({path:join(out,name+'.png'),fullPage:true,animations:'disabled'});
      // Show the actual employee form, using its native date fields and quote.
      await empPage.locator('#leave-field-start_date').evaluate((el,v)=>{el.value=v;el.dispatchEvent(new Event('change',{bubbles:true}))},additional[0]);
      await empPage.locator('#leave-field-end_date').evaluate((el,v)=>{el.value=v;el.dispatchEvent(new Event('change',{bubbles:true}))},additional.at(-1));
      await empPage.waitForFunction(()=>document.querySelector('#leave-summary-days')?.textContent.trim()==='5'&&document.querySelector('#lc-employee-balance')?.textContent.includes('0'));
      await shot(empPage,'01-employee-extension-form');
      const second=await json(await employee.post(ep,{headers:eh,data:payload(additional)}));
      const detail=await json(await page.request.get(base+'/api/leave/applications/'+second.reference));
      assert.deepEqual(detail.vawc_review.basic_dates,[]);
      assert.deepEqual(detail.vawc_review.extension_dates,additional);
      await page.locator('[data-page="leave-management"]').click();
      await page.locator('#leave-list-panel:not([hidden])').waitFor();
      await page.locator('#leave-filter').evaluate(el=>{el.value='all';el.dispatchEvent(new Event('change',{bubbles:true}))});
      const row=page.locator('#leave-rows tr[data-leave-reference="'+second.reference+'"]');
      await row.getByText('For approval',{exact:true}).waitFor();
      await row.locator('button[data-action-kind]').click();
      await page.locator('#leave-review-dialog[open]').waitFor();
      await page.locator('#leave-form-preview-loading').waitFor({state:'hidden'});
      const pay=page.locator('#maternity-review-extension-pay-treatment');
      await pay.waitFor();
      await shot(page,'02-hr-extension-review');
      await pay.evaluate(el=>{el.value='vacation';el.dispatchEvent(new Event('change',{bubbles:true}))});
      await page.locator('#leave-certification-verified').check();
      await shot(page,'03-hr-authorized-treatment');
      const originalAfter=await json(await employee.get(ep+'/'+first.reference));
      assert.equal(originalAfter.status,'approval_recorded');
      assert.equal(originalAfter.utilization_confirmed,false);
      console.log('Fictional original approved: '+original[0]+' to '+original.at(-1)+' (10 days); extension: '+additional[0]+' to '+additional.at(-1)+' (5 days).');
      console.log('Screenshots: '+out);
      console.log('Original remains approved. Extension awaits HR decision. No actual utilization or VL/SL deduction recorded.');
      if(headed){
        await page.bringToFront();
        console.log('Inspect the two browser windows. You may approve the fictional extension. Press Enter in this terminal to close and erase the temporary test database.');
        await new Promise(r=>{process.stdin.resume();process.stdin.once('data',()=>{process.stdin.pause();r()});});
      }
      return;
    }
    await empPage.locator('#leave-solo-parent-arrangement-field').waitFor({state:'visible'});
    await empPage.locator('#leave-credit-summary').waitFor({state:'visible'});
    assert.equal(await empPage.locator('#leave-field-session option[value="am"]').evaluate(el=>el.disabled),true);
    assert.equal(await empPage.locator('#leave-field-session option[value="pm"]').evaluate(el=>el.disabled),true);
    await empPage.locator('#leave-details-field').waitFor({state:'hidden'});
    assert.equal(await empPage.locator('#leave-field-commutation option[value="requested"]').evaluate(el=>el.disabled),true);
    await empPage.locator('#leave-solo-parent-arrangement').evaluate(el=>{el.value='intermittent';el.dispatchEvent(new Event('change',{bubbles:true}))});
    assert.equal(await empPage.locator('#leave-field-end_date').locator('..').isHidden(),true);
    // Set native date inputs and dispatch the actual form events for continuous mode.
    // Intermittent picker is exercised on the current fixture month below.
    const now=new Intl.DateTimeFormat('en-CA',{timeZone:'Asia/Manila',year:'numeric',month:'2-digit',day:'2-digit'}).format(new Date());
    if(now.startsWith('2026-12')&&now.slice(8)>='04'){
      await empPage.locator('#leave-field-start_date-trigger').click();
      const days=empPage.locator('#leave-calendar-days button');
      await days.filter({hasText:/^1$/}).click();
      await days.filter({hasText:/^3$/}).click();
      await empPage.locator('#leave-date-apply').click();
      await empPage.waitForFunction(()=>document.querySelector('#leave-summary-days')?.textContent.trim()==='2');
      assert.equal(await empPage.locator('#leave-field-start_date').inputValue(),'2026-12-01');
      assert.equal(await empPage.locator('#leave-field-end_date').inputValue(),'2026-12-03');
      assert.match(await empPage.locator('#leave-paternity-late-note').innerText(),/supporting documents privately/i);
      assert.match(await empPage.locator('#lc-employee-balance-label').innerText(),/Estimated available/);
      assert.equal(await empPage.locator('#leave-submit').isDisabled(),false);
    }
    await selectType('Solo Parent Leave');
    assert.equal(await empPage.locator('#leave-solo-parent-arrangement').inputValue(),'continuous');
    assert.equal(await empPage.locator('#leave-field-start_date').inputValue(),'');
    assert.equal(await empPage.locator('#leave-field-end_date').inputValue(),'');
    if(now>'2026-12-03'){
      const ep='/api/employee-portal/leave/applications';
      const payload={leave_type:leaveType,start_date:'2026-12-01',end_date:'2026-12-03',session:'full',vawc_dates:['2026-12-01','2026-12-03'],commutation:'not_requested'};
      const submit=()=>employee.post(ep,{headers:eh,data:payload}).then(json);
      const own=ref=>employee.get(ep+'/'+ref).then(json);
      const review=(ref,action,extra)=>page.request.post(base+'/api/leave/applications/'+ref+'/review',{headers:hr,data:{action,...extra}});
      const quote=()=>employee.get('/api/employee-portal/leave/computation',{params:{leave_type:leaveType,start_date:'2026-12-07',end_date:'2026-12-07',session:'full'}}).then(json);
      const check=async(used,reserved)=>{
        const ctx=(await quote()).vawc_context;
        assert.deepEqual([ctx.used,ctx.reserved,ctx.remaining],[used,reserved,10-used-reserved]);
        const credits=await employee.get('/api/employee-portal/leave/credits?year=2026').then(json);
        assert.equal(credits.balances.find(b=>b.bucket==='vacation').snapshot.balance,321.968);
        assert.equal(credits.balances.find(b=>b.bucket==='sick').snapshot.balance,330.968);
      };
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
      const dtr=async covered=>{
        await page.locator('[data-page="employees"]').click();
        await page.locator('#register-month-trigger').click();
        await page.locator('#attendance-month-picker[open]').waitFor();
        const target=page.locator('[data-month-value="2026-12"]');
        if(!await target.count()){await page.locator('#month-year-trigger').click();await page.locator('[data-year-value="2026"]').click();}
        await target.click();
        await page.locator('#register-rows [data-employee="'+employeeCode+'"]').click();
        await page.locator('#employee-detail:not(.hidden)').waitFor();
        for(const day of ['01','02','03']){
          const row=page.locator('#daily-rows [data-date="2026-12-'+day+'"]');await row.waitFor();
          const leave=row.locator('.leave-status');
          assert.equal(await leave.count(),covered.includes(day)?1:0,'DTR coverage '+day);
          if(covered.includes(day))assert.equal((await leave.innerText()).trim(),'LEAVE');
          assert.doesNotMatch(await row.innerText(),/VAWC/i);
        }
        await nav();
      };
      const first=await submit();await check(0,2);
      const anonymous=await request.newContext({baseURL:base});
      const other=await request.newContext({baseURL:base});
      try{
        assert.equal((await anonymous.get('/api/leave/applications/'+first.reference)).status(),401);
        assert.equal((await anonymous.get(ep+'/'+first.reference+'/document')).status(),401);
        const otherLogin=await json(await other.post('/api/employee-portal/login',{data:{username:'qa-other',password}}));
        const otherHeaders={'X-CSRF-Token':otherLogin.csrf};
        assert.equal((await other.get(ep+'/'+first.reference)).status(),404);
        assert.equal((await other.get(ep+'/'+first.reference+'/document?download_ready=true')).status(),404);
        assert.equal((await other.post(ep+'/'+first.reference+'/cancel',{headers:otherHeaders,data:{expected_status:'pending'}})).status(),404);
        assert.equal((await other.get('/api/leave/applications/'+first.reference)).status(),401);
        assert.equal((await json(await other.get(ep))).applications.length,0);
        const ownResponse=await employee.get(ep+'/'+first.reference);
        assert.ok(ownResponse.headers()['cache-control'].includes('no-store'));
        const ownDetail=await json(ownResponse);
        assert.equal(ownDetail.reference,first.reference);
        assert.equal(ownDetail.vawc_review,undefined);
        assert.equal(ownDetail.details,'');
        const listResponse=await page.request.get(base+'/api/leave/applications');
        assert.ok(listResponse.headers()['cache-control'].includes('no-store'));
      }finally{await anonymous.dispose();await other.dispose();}
      console.log('VAWC confidential ownership, authentication, cancellation access and no-store checks passed.');
      assert.equal((await review(first.reference,'record_approved',{signed_decision_verified:true})).status(),422);
      await nav();await filter('all');await open(first.reference,'For approval');
      await page.locator('#leave-certification-verified').check();
      await page.locator('[data-leave-action="record_approved"]').click();
      await closed();
      assert.equal((await own(first.reference)).utilization_confirmed,true);
      await check(2,0);await dtr(['01','03']);
      assert.equal((await review(first.reference,'confirm_utilization',{utilization_verified:true})).status(),409);
      const voidFiling=async ref=>{
        await json(await employee.post('/api/employee-portal/filings/leave/'+ref+'/request-void',{headers:eh,data:{reason:'Fictional authorized correction'}}));
        await filter('void_pending');await open(ref,'Void requested');
        await page.locator('.filing-void-review input[type=checkbox]').check();
        await page.locator('.filing-void-review').getByRole('button',{name:'Approve void'}).click();await closed();
        assert.equal((await own(ref)).utilization_voided,true);
      };
      await voidFiling(first.reference);await check(0,0);await dtr([]);
      const second=await submit();
      await json(await review(second.reference,'record_approved',{signed_decision_verified:true,supporting_documents_verified:true}));
      await check(0,2);await filter('awaiting_utilization');await open(second.reference,'Awaiting utilization');
      await page.locator('.maternity-review-check input[value="2026-12-01"]').uncheck();
      await page.locator('#leave-outcome-verified').check();
      await page.locator('#leave-outcome-confirm').click();await closed();
      assert.deepEqual((await own(second.reference)).calculation.verified_utilization_dates,['2026-12-03']);
      await check(1,0);await dtr(['03']);
      await voidFiling(second.reference);await check(0,0);await dtr([]);
      const third=await submit();
      await json(await review(third.reference,'record_approved',{signed_decision_verified:true,supporting_documents_verified:true}));
      await json(await review(third.reference,'defer_leave',{utilization_verified:true}));
      await check(0,0);await dtr([]);
      console.log('Basic VAWC retrospective approval, partial utilization, duplicate posting, void, defer, unchanged VL/SL and neutral DTR checks passed.');
      const basic=await employee.post(ep,{headers:eh,data:{leave_type:leaveType,start_date:'2026-11-09',end_date:'2026-11-20',session:'full',commutation:'not_requested'}}).then(json);
      assert.equal(basic.calculation.working_days,10);
      await json(await review(basic.reference,'record_approved',{signed_decision_verified:true,supporting_documents_verified:true,utilization_verified:true}));
      await check(10,0);
      const earned=await submit();
      assert.equal((await review(earned.reference,'record_approved',{signed_decision_verified:true,supporting_documents_verified:true})).status(),422);
      await filter('all');await open(earned.reference,'For approval');
      assert.equal(await page.locator('#leave-review-dates').evaluate(el=>el.previousElementSibling.textContent),'Inclusive dates');
      assert.match(await page.locator('#leave-review-dates').innerText(),/Dec 1–3, 2026/);
      assert.equal(await page.locator('#leave-review-dates .aja-ticket-date-chip').count(),0);
      assert.equal(await page.locator('#leave-review-working-dates').isHidden(),false);
      assert.equal(await page.locator('#leave-review-working-dates-label').innerText(),'Selected working dates');
      assert.equal(await page.locator('#leave-review-working-dates-value .aja-ticket-date-chip').count(),2);
      const entitlement=page.locator('#leave-review-history .leave-preview-credit-group').filter({has:page.getByRole('heading',{name:'Leave entitlement',exact:true})});
      assert.equal(await entitlement.count(),1);
      assert.match(await entitlement.innerText(),/Basic paid days\s+0 days/);
      assert.match(await entitlement.innerText(),/Extension days\s+2 days/);
      assert.doesNotMatch(await entitlement.innerText(),/Estimated available days/);
      assert.match(await entitlement.innerText(),/Requested days\s+2 days/);
      assert.match(await entitlement.innerText(),/Estimated remaining\s+0 days/);
      assert.doesNotMatch(await entitlement.innerText(),/Verification|HR required/);
      const extensionPay=page.locator('#maternity-review-extension-pay-treatment');
      assert.equal(await extensionPay.count(),1);
      assert.equal(await extensionPay.locator('option[value=""]').textContent(),'Select pay treatment');
      assert.match(await page.locator('#leave-supporting-list').innerText(),/protection order or application certification/);
      assert.equal(await page.locator('#leave-supporting-list .leave-requirements-row').count(),1);
      assert.equal(await entitlement.locator('.vawc-extension-treatment').count(),1);
      assert.equal(await entitlement.locator('.vawc-extension-required-note').isVisible(),true);
      assert.equal(await entitlement.locator('.leave-review-required-field[data-required="true"]').count(),1);
      assert.match(await page.locator('#leave-supporting-list').innerText(),/authorized pay treatment/);
      await extensionPay.evaluate(el=>{el.value='vacation';el.dispatchEvent(new Event('change',{bubbles:true}));});
      assert.equal(await entitlement.locator('.leave-review-required-field[data-required="true"]').count(),0);
      assert.equal(await entitlement.locator('.vawc-extension-required-note').isVisible(),false);
      await page.locator('#leave-certification-verified').check();
      await page.locator('[data-leave-action="record_approved"]').click();await closed();
      const completed=await own(earned.reference);
      assert.equal(completed.utilization_confirmed,true);
      assert.deepEqual(completed.calculation.verified_credit_split,{sick:0,vacation:2,unpaid:0});
      assert.deepEqual(completed.calculation.verified_vawc_basic_dates,[]);
      assert.deepEqual(completed.calculation.verified_vawc_extension_dates,payload.vawc_dates);
      assert.equal((await quote()).vawc_context.used,10);
      const getCredits=()=>employee.get('/api/employee-portal/leave/credits?year=2026').then(json);
      assert.equal((await getCredits()).balances.find(b=>b.bucket==='vacation').snapshot.balance,319.968);
      assert.equal((await getCredits()).balances.find(b=>b.bucket==='sick').snapshot.balance,330.968);
      await dtr(['01','03']);
      await voidFiling(earned.reference);
      await check(10,0);await dtr([]);
      const unpaid=await submit();
      await json(await review(unpaid.reference,'record_approved',{signed_decision_verified:true,supporting_documents_verified:true,vawc_extension_pay:'unpaid'}));
      await json(await review(unpaid.reference,'confirm_utilization',{utilization_verified:true,actual_dates:['2026-12-03']}));
      assert.deepEqual((await own(unpaid.reference)).calculation.verified_credit_split,{sick:0,vacation:0,unpaid:1});
      await check(10,0);await dtr(['03']);
      await voidFiling(unpaid.reference);
      await check(10,0);await dtr([]);
      console.log('VAWC extension explicit authorization, earned VL posting, unpaid partial use, neutral DTR and reversal checks passed.');
      // An original approval reserves its basic entitlement even before use.
      // A later signed extension can mix treatments without posting credits.
      await voidFiling(basic.reference);
      await check(0,0);
      const original=await employee.post(ep,{headers:eh,data:{leave_type:leaveType,start_date:'2026-11-09',end_date:'2026-11-20',session:'full',commutation:'not_requested'}}).then(json);
      await json(await review(original.reference,'record_approved',{signed_decision_verified:true,supporting_documents_verified:true}));
      await check(0,10);
      const extra=await employee.post(ep,{headers:eh,data:{leave_type:leaveType,start_date:'2026-11-23',end_date:'2026-11-27',session:'full',commutation:'not_requested'}}).then(json);
      const extraDays=extra.calculation.chargeable_dates;
      assert.equal(extraDays.length,5);
      const signed={signed_decision_verified:true,supporting_documents_verified:true,vawc_extension_pay:'mixed'};
      const treatments=Object.fromEntries(extraDays.map((day,i)=>[day,['vacation','vacation','sick','vacation','unpaid'][i]]));
      assert.ok(!(await review(extra.reference,'record_approved',{...signed,vawc_extension_treatments:{[extraDays[0]]:'vacation'}})).ok());
      await filter('all');await open(extra.reference,'For approval');
      const mixedPay=page.locator('#maternity-review-extension-pay-treatment');
      await mixedPay.evaluate(el=>{el.value='mixed';el.dispatchEvent(new Event('change',{bubbles:true}));});
      const mixed=page.locator('.vawc-mixed-allocation');
      assert.equal(await mixed.locator('select').count(),5);
      assert.equal(await mixed.locator('.leave-review-required-field[data-required="true"]').count(),5);
      await page.locator('#leave-certification-verified').check();
      assert.equal(await page.locator('[data-leave-action="record_approved"]').isDisabled(),true);
      for(let i=0;i<extraDays.length;i++)await mixed.locator('select').nth(i).evaluate((el,value)=>{el.value=value;el.dispatchEvent(new Event('change',{bubbles:true}));},treatments[extraDays[i]]);
      assert.equal(await mixed.locator('.leave-review-required-field[data-required="true"]').count(),0);
      // Approval-only is intentional here: simulate an original approval
      // not yet utilized, independent of the date this CI job runs.
      await page.locator('#leave-review-dialog .preview-close').click();
      await closed();
      await json(await review(extra.reference,'record_approved',{...signed,vawc_extension_treatments:treatments}));
      await check(0,10);
      assert.equal((await review(extra.reference,'confirm_utilization',{utilization_verified:true,actual_dates:extraDays})).status(),409);
      await json(await review(original.reference,'confirm_utilization',{utilization_verified:true,actual_dates:original.calculation.chargeable_dates.slice(0,8)}));
      await check(8,0);
      assert.equal((await review(extra.reference,'confirm_utilization',{utilization_verified:true,actual_dates:extraDays})).status(),409);
      await filter('awaiting_utilization');await open(extra.reference,'Awaiting utilization');
      assert.match(await page.locator('.vawc-outcome-breakdown').innerText(),/Verify revised basic paid dates/);
      await page.locator('#leave-outcome-verified').check();
      await page.locator('#leave-outcome-confirm').click();await closed();
      const mixedDone=await own(extra.reference);
      assert.deepEqual(mixedDone.calculation.verified_vawc_basic_dates,extraDays.slice(0,2));
      assert.deepEqual(mixedDone.calculation.verified_vawc_extension_dates,extraDays.slice(2));
      assert.deepEqual(mixedDone.calculation.verified_credit_split,{sick:1,vacation:1,unpaid:1});
      assert.equal((await getCredits()).balances.find(b=>b.bucket==='vacation').snapshot.balance,320.968);
      assert.equal((await getCredits()).balances.find(b=>b.bucket==='sick').snapshot.balance,329.968);
      assert.equal((await quote()).vawc_context.used,10);
      assert.equal((await review(extra.reference,'confirm_utilization',{utilization_verified:true,actual_dates:extraDays})).status(),409);
      await voidFiling(extra.reference);await check(8,0);
      await voidFiling(original.reference);await check(0,0);
      console.log('VAWC mixed approval, original reservation, early posting block, released basic reallocation, exact split and linked reversal passed.');
      const cancel=ref=>employee.post(ep+'/'+ref+'/cancel',{headers:eh});
      const pending=await submit();await check(0,2);
      await json(await cancel(pending.reference));await check(0,0);
      assert.equal((await own(pending.reference)).status,'cancelled');
      const returned=await submit();
      await json(await review(returned.reference,'return',{note:'Correct requested dates.'}));await check(0,0);
      const denied=await submit();
      await json(await review(denied.reference,'record_disapproved',{signed_decision_verified:true}));await check(0,0);
      const approved=await submit();
      await json(await review(approved.reference,'record_approved',{signed_decision_verified:true,supporting_documents_verified:true}));
      await check(0,2);await dtr(['01','03']);
      await json(await cancel(approved.reference));
      assert.equal((await own(approved.reference)).cancellation_requested,true);
      await check(0,2);
      assert.equal((await review(approved.reference,'confirm_utilization',{utilization_verified:true})).status(),409);
      await json(await review(approved.reference,'decline_cancellation',{utilization_verified:true}));
      assert.equal((await own(approved.reference)).cancellation_requested,false);await check(0,2);
      await json(await cancel(approved.reference));
      await json(await review(approved.reference,'approve_cancellation',{utilization_verified:true}));
      await check(0,0);await dtr([]);
      const annual=await submit();
      await json(await review(annual.reference,'record_approved',{signed_decision_verified:true,supporting_documents_verified:true,utilization_verified:true}));
      const register=async year=>json(await page.request.get(base+'/api/leave/credits?employee_code='+employeeCode+'&year='+year));
      const current=(await register(2026)).case_benefits.find(g=>g.key==='vawc').annual_context;
      assert.deepEqual([current.used,current.reserved,current.remaining,current.verified],[2,0,8,false]);
      const next=(await register(2027)).case_benefits.find(g=>g.key==='vawc').annual_context;
      assert.deepEqual([next.used,next.reserved,next.remaining,next.verified],[0,0,10,false]);
      await voidFiling(annual.reference);await check(0,0);
      console.log('VAWC pending cancellation, return, disapproval, approved cancellation/decline, DTR and annual Credits register checks passed.');
    }
    assert.deepEqual(errors,[],'Unhandled browser errors: '+errors.join(' | '));
    console.log('VAWC employee picker, confidential filing guidance, estimate display and type reset passed.');
  }catch(e){
    console.error('Original VAWC test error:',e);
    if(stderr.trim())console.error('Isolated test server diagnostics:',stderr);
    throw e;
  }finally{await cleanup();}
})().catch(e=>{console.error(e);process.exitCode=1});
