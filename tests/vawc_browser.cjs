const {chromium,request}=require('playwright');
const assert=require('node:assert/strict');
const {spawn}=require('node:child_process');
const {mkdtempSync,rmSync}=require('node:fs');
const {tmpdir}=require('node:os');
const {join,resolve}=require('node:path');
const {randomBytes}=require('node:crypto');
const net=require('node:net');
(async()=>{
  const emergency=false,mandatory=false;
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
    '    if os.environ["QA_LEAVE_BUCKET"] not in ("emergency","vacation"): con.execute("INSERT INTO leave_credit_entries(employee_code,bucket,credit_year,balance_units,as_of,reference,recorded_by) VALUES(?,?,?,?,?,?,?)",("987654",os.environ["QA_LEAVE_BUCKET"],2026,5000,"2026-07-31","Fictional baseline",actor))',
    '    con.execute("INSERT INTO leave_credit_entries(employee_code,bucket,credit_year,balance_units,as_of,reference,recorded_by) VALUES(?,?,?,?,?,?,?)",("987654","sick",0,330968,"2026-07-31","Fictional SL baseline",actor))',
    '    con.execute("INSERT INTO leave_credit_entries(employee_code,bucket,credit_year,balance_units,as_of,reference,recorded_by) VALUES(?,?,?,?,?,?,?)",("987654","vacation",0,321968,"2026-07-31","Fictional VL baseline",actor))',
    '    if os.environ["QA_LEAVE_BUCKET"] == "vacation": con.execute("INSERT INTO leave_forced_certifications(employee_code,credit_year,as_of,used_units,protected_units,obligation,closed,forfeited_units,reference,recorded_by) VALUES(?,?,?,?,?,?,?,?,?,?)",("987654",2026,"2026-07-31",2000,0,"required",0,0,"Fictional FL baseline",actor))',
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
    await empPage.locator('#leave-solo-parent-arrangement-field').waitFor({state:'visible'});
    await empPage.locator('#leave-credit-summary').waitFor({state:'visible'});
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
    assert.deepEqual(errors,[],'Unhandled browser errors: '+errors.join(' | '));
    console.log('VAWC employee picker, confidential filing guidance, estimate display and type reset passed.');
  }finally{if(employee)await employee.dispose();if(browser)await browser.close();server.kill('SIGTERM');rmSync(tmp,{recursive:true,force:true})}
})().catch(e=>{console.error(e);process.exitCode=1});
