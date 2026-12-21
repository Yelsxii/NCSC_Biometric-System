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
  const emergency=process.env.QA_LEAVE_TYPE==='emergency',mandatory=process.env.QA_LEAVE_TYPE==='mandatory';
  const bucket=mandatory?'vacation':emergency?'emergency':'wellness', leaveType=mandatory?'Mandatory/Forced Leave':emergency?'Special Emergency (Calamity) Leave':'Wellness Leave';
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
    const file=async()=>{const r=await json(await employee.post('/api/employee-portal/leave/applications',{headers:eh,data:{leave_type:leaveType,start_date:'2026-12-01',end_date:'2026-12-03',session:'full',commutation:'not_requested',...(emergency?{calamity_date:'2026-11-30',details:'Fictional storm clean-up in Test Town'}:{})}}));return r.reference};
    const decision=async(ref,action,extra={})=>json(await page.request.post(base+'/api/leave/applications/'+ref+'/review',{headers:hr,data:{action,...extra}}));
    const nav=async()=>{await page.locator('[data-page="leave-management"]').click();await page.locator('#leave-list-panel:not([hidden])').waitFor()};
    const row=ref=>page.locator('#leave-rows tr[data-leave-reference="'+ref+'"]');
    const waitStatus=async(ref,label)=>{await row(ref).getByText(label,{exact:true}).waitFor();
      if(emergency){
        const own=await json(await employee.get('/api/employee-portal/leave/applications'));
        const hrList=await json(await page.request.get(base+'/api/leave/applications'));
        const a=own.applications.find(x=>x.reference===ref),b=hrList.applications.find(x=>x.reference===ref);
        assert.ok(a&&b,'Both portals must expose the same filing');
        for(const key of ['status','utilization_confirmed','utilization_voided','cancellation_requested','can_confirm_utilization','can_cancel','can_defer','retrospective_calamity','calamity_selected_dates'])
          assert.deepEqual(a[key],b[key],key+' lifecycle parity');
        const expected=a.void_requested?'Void requested':a.utilization_voided?'Voided':a.cancellation_requested?(a.cancellation_overdue?'Cancellation overdue':'Cancellation pending'):a.utilization_confirmed?'Utilization confirmed':a.can_confirm_utilization?'Awaiting utilization':({pending:'For approval',recommended:'For approval',approval_recorded:'Approved',deferred:'Deferred',cancelled:a.cancelled_after_approval?'Cancelled after approval':'Cancelled',disapproval_recorded:'Disapproved',returned:'Returned'})[a.status];
        assert.equal(expected,label);
        if(a.utilization_confirmed||a.utilization_voided||a.status==='deferred')assert.equal(a.can_cancel,false);
        if(a.utilization_confirmed)assert.equal(a.can_defer,false);
      }
    };
    const filter=async value=>page.locator('#leave-filter').evaluate((el,v)=>{el.value=v;el.dispatchEvent(new Event('change',{bubbles:true}))},value);
    const open=async ref=>{await row(ref).locator('button[data-action-kind]').click();await page.locator('#leave-review-dialog[open]').waitFor();await page.locator('#leave-form-preview-loading').waitFor({state:'hidden'})};
    const closed=async()=>page.locator('#leave-review-dialog').waitFor({state:'hidden'});
    const card=async(balance,reserved)=>{
      await page.locator('#leave-credit-open').click();
      await page.waitForFunction(code=>[...document.querySelector('#lc-employee').options].some(o=>o.value===code),employeeCode);
      await page.locator('#lc-employee').evaluate((el,v)=>{if(el.value!==v){el.value=v;el.dispatchEvent(new Event('change',{bubbles:true}))}},employeeCode);
      // If the register is still loading, its normal selection has priority.
      await page.waitForFunction(code=>document.querySelector('#lc-employee').value===code,employeeCode);
      const own=await json(await employee.get('/api/employee-portal/leave/credits'));
      const ownBucket=own.balances.find(b=>b.bucket===bucket);
      assert.ok(ownBucket,'Employee entitlement missing');
      const ownContext=ownBucket[emergency?'emergency_context':'wellness_context'];
      assert.equal(ownContext.balance,balance,'Employee annual balance');
      if(emergency){assert.equal(ownBucket.snapshot,null,'No fabricated certified snapshot');assert.equal(ownContext.record_based,true);}
      assert.equal(ownContext.reserved,reserved,'Employee reservation');
      assert.equal(ownContext.remaining,balance-reserved,'Employee available balance');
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
    if(mandatory){
      const ep='/api/employee-portal/leave/applications';
      const hp=ref=>base+'/api/leave/applications/'+ref+'/review';
      const expectStatus=async(response,status)=>{const body=await response.text();assert.equal(response.status(),status,body);};
      const payload={leave_type:leaveType,start_date:'2026-12-01',end_date:'2026-12-03',session:'full',commutation:'not_requested'};
      const submit=(extra={})=>employee.post(ep,{headers:eh,data:{...payload,...extra}});
      const cancel=async(ref,status)=>json(await employee.post(ep+'/'+ref+'/cancel',{headers:eh,data:{expected_status:status}}));
      const approve=ref=>decision(ref,'record_approved',{signed_decision_verified:true});
      const outcome=ref=>decision(ref,'confirm_utilization',{utilization_verified:true});
      const own=ref=>employee.get(ep+'/'+ref).then(json);
      const check=async(balance,used,scheduled)=>{
        const credits=await json(await employee.get('/api/employee-portal/leave/credits?year=2026'));
        assert.equal(credits.balances.find(b=>b.bucket==='vacation').snapshot.balance,balance,'Only the VL balance changes');
        assert.equal(credits.mandatory.used,used,'Certified annual compliance');
        assert.equal(credits.mandatory.remaining,5-used);
        assert.equal(credits.mandatory.scheduled,scheduled,'Pending and approved unutilized dates');
      };
      await check(321.968,2,0);
      await expectStatus(await submit({session:'am',end_date:'2026-12-01'}),422);
      await expectStatus(await submit({start_date:'2026-12-25',end_date:'2026-12-25'}),422);
      await expectStatus(await submit({start_date:'2026-12-29',end_date:'2027-01-04'}),422);
      const quote=await json(await employee.get('/api/employee-portal/leave/computation',{params:{leave_type:leaveType,start_date:'2026-12-01',end_date:'2026-12-03',session:'full'}}));
      assert.equal(quote.working_days,3);
      assert.equal(quote.credit_preview.requested,3);
      assert.equal(quote.credit_preview.projected,318.968);
      assert.equal(quote.mandatory_preview.projected,5);
      const pending=await file();
      await check(321.968,2,3);await dtr([]);
      await expectStatus(await submit(),409);
      assert.equal((await cancel(pending,'pending')).status,'cancelled');
      await check(321.968,2,0);await dtr([]);
      const ref=await file();
      await nav();await filter('all');await waitStatus(ref,'For approval');await open(ref);
      await page.locator('#leave-certification-verified').check();
      await page.locator('[data-leave-action="record_approved"]').click();
      // HR confirmation can be a two-click decision. Only the final signed action changes status.
      const approveButton=page.locator('[data-leave-action="record_approved"]');
      if(await approveButton.isVisible()&&/confirm/i.test(await approveButton.innerText()))await approveButton.click();
      await closed();await filter('awaiting_utilization');await waitStatus(ref,'Awaiting utilization');
      assert.equal((await own(ref)).status,'approval_recorded');
      await check(321.968,2,3);await dtr(['01','02','03']);
      await json(await employee.post(ep+'/'+ref+'/cancel',{headers:eh,data:{expected_status:'approval_recorded'}}));
      await expectStatus(await page.request.post(hp(ref),{headers:hr,data:{action:'confirm_utilization',utilization_verified:true}}),409);
      await decision(ref,'decline_cancellation',{utilization_verified:true});
      await filter('awaiting_utilization');await waitStatus(ref,'Awaiting utilization');await open(ref);
      await page.locator('#leave-outcome-verified').check();await page.locator('#leave-outcome-confirm').click();await closed();
      await filter('utilization_confirmed');await waitStatus(ref,'Utilization confirmed');
      assert.equal((await own(ref)).utilization_confirmed,true);
      await check(318.968,5,0);await dtr(['01','02','03']);
      await expectStatus(await page.request.post(hp(ref),{headers:hr,data:{action:'confirm_utilization',utilization_verified:true}}),409);
      await check(318.968,5,0);
      await json(await employee.post('/api/employee-portal/filings/leave/'+ref+'/request-void',{headers:eh,data:{reason:'Fictional authorized correction'}}));
      await filter('void_pending');await waitStatus(ref,'Void requested');await open(ref);
      await page.locator('.filing-void-review input[type=checkbox]').check();
      await page.locator('.filing-void-review').getByRole('button',{name:'Approve void'}).click();await closed();
      await filter('voided');await waitStatus(ref,'Voided');
      assert.equal((await own(ref)).utilization_voided,true);
      await check(321.968,2,0);await dtr([]);
      const deferred=await file();await approve(deferred);
      await filter('awaiting_utilization');await waitStatus(deferred,'Awaiting utilization');
      await check(321.968,2,3);await dtr(['01','02','03']);
      await open(deferred);await page.locator('#leave-defer-start').click();await page.locator('#leave-defer-confirm').click();await closed();
      await filter('deferred');await waitStatus(deferred,'Deferred');
      await check(321.968,2,0);await dtr([]);
      const cancelled=await file();await approve(cancelled);await cancel(cancelled,'approval_recorded');
      await decision(cancelled,'approve_cancellation',{utilization_verified:true});
      assert.equal((await own(cancelled)).status,'cancelled');
      await check(321.968,2,0);await dtr([]);
      // Five days is not a separate paid balance or a hard maximum on VL.
      const excess=await json(await submit({start_date:'2026-11-23',end_date:'2026-11-27'}));
      assert.equal(excess.calculation.working_days,5);
      await approve(excess.reference);await outcome(excess.reference);
      await check(316.968,5,0);
      // Qualifying ordinary VL must count, too, after a linked reversal.
      await json(await employee.post('/api/employee-portal/filings/leave/'+excess.reference+'/request-void',{headers:eh,data:{reason:'Fictional excess correction'}}));
      const state=await own(excess.reference);
      await json(await page.request.post(base+'/api/admin/filings/leave/'+excess.reference+'/review-void',{headers:hr,data:{request_id:state.void_request.id,decision:'approved',verified:true}}));
      await check(321.968,2,0);
      const vl=await json(await submit({leave_type:'Vacation Leave',detail_option:'Within the Philippines',details:'Fictional domestic leave',start_date:'2026-11-23',end_date:'2026-11-24'}));
      await approve(vl.reference);await outcome(vl.reference);await check(319.968,4,0);
      assert.deepEqual(errors,[],'Unhandled browser errors: '+errors.join(' | '));
      console.log('Mandatory Leave browser workflow passed: filing, approval, DTR, VL deduction, annual compliance, cancellation, defer, void, excess days and qualifying VL.');
      return;
    }
    const ref=await file();
    await nav();await filter('all');await open(ref);
    assert.equal(await page.locator('#leave-supporting-list').isVisible(),true);
    assert.match(await page.locator('#leave-certification-text').innerText(),/requirements above/);
    await page.locator('#leave-certification-verified').check();
    const disapprove=page.locator('[data-leave-action="record_disapproved"]');
    const back=page.locator('#leave-review-back');
    assert.equal(await back.isHidden(),true);
    await disapprove.click();
    await back.waitFor({state:'visible'});
    assert.equal(await disapprove.innerText(),'Confirm disapproval');
    assert.equal(await page.locator('#leave-return-button').isHidden(),true);
    await back.click();
    await page.locator('[data-leave-action="record_approved"]').waitFor({state:'visible'});
    assert.equal(await back.isHidden(),true);
    assert.equal(await page.locator('#leave-return-button').isVisible(),true);
    const unchanged=await json(await page.request.get(base+'/api/leave/applications/'+ref));
    assert.equal(unchanged.status,'pending','Cancel confirmation must not modify filing');
    await page.locator('#leave-review-dialog').evaluate(el=>el.close());
    await closed();
    await decision(ref,'record_approved',{signed_decision_verified:true,...(emergency?{supporting_documents_verified:true}:{})});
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
    if(emergency){
      const ep='/api/employee-portal/leave/applications';
      const payload={leave_type:leaveType,start_date:'2026-12-01',end_date:'2026-12-03',
        session:'full',commutation:'not_requested',calamity_date:'2026-11-30',details:'Fictional storm clean-up in Test Town'};
      const submit=(extra={})=>employee.post(ep,{headers:eh,data:{...payload,...extra}});
      const expectStatus=async(response,status,pattern)=>{
        const body=await response.text();
        assert.equal(response.status(),status,body);
        if(pattern)assert.match(body,pattern);
      };
      const cancel=async(ref)=>json(await employee.post(ep+'/'+ref+'/cancel',{headers:eh,data:{expected_status:'pending'}}));
      const review=(ref,extra)=>page.request.post(base+'/api/leave/applications/'+ref+'/review',{headers:hr,data:{action:'record_approved',signed_decision_verified:true,...extra}});
      // Exercise the real employee date picker (December 2026 fixture month).
      // API validations below remain independent of the browser's current month.
      const now=new Intl.DateTimeFormat('en-CA',{timeZone:'Asia/Manila',year:'numeric',month:'2-digit',day:'2-digit'}).format(new Date());
      if(now.startsWith('2026-12')&&now.slice(8)>='04'){
        const empPage=await browser.newPage({viewport:{width:1440,height:900}});
        empPage.on('pageerror',e=>errors.push(e.message));
        await empPage.goto(base+'/employee');
        await empPage.locator('#login-username').fill('qa-employee');
        await empPage.locator('#login-password').fill(password);
        await empPage.locator('#login-submit').click();
        await empPage.locator('[data-doc-toggle="leave"]').click();
        await empPage.locator('[data-page="leave"]').click();
        await empPage.locator('#leave-field-leave_type').evaluate((el,value)=>{el.value=value;el.dispatchEvent(new Event('change',{bubbles:true}))},leaveType);
        await empPage.locator('#leave-calamity-date-trigger').waitFor({state:'visible'});
        const layout=await empPage.evaluate(()=>{
          const date=document.querySelector('#leave-calamity-field').getBoundingClientRect();
          const arrangement=document.querySelector('#leave-calamity-arrangement-field').getBoundingClientRect();
          const segment=document.querySelector('#leave-calamity-arrangement-field .leave-choice-group').getBoundingClientRect();
          const heading=document.querySelector('#leave-period-heading').getBoundingClientRect();
          return {dateY:date.top,arrangementY:arrangement.top,dateWidth:date.width,arrangementWidth:arrangement.width,
            dateRight:date.right,arrangementLeft:arrangement.left,segmentWidth:segment.width,headingY:heading.top,arrangementBottom:arrangement.bottom};
        });
        assert.ok(Math.abs(layout.dateY-layout.arrangementY)<=2,'Calamity date and arrangement share a row');
        assert.ok(Math.abs(layout.dateWidth-layout.arrangementWidth)<=2,'Equal column widths');
        assert.ok(Math.abs(layout.segmentWidth-layout.arrangementWidth)<=2,'Full width segmented control');
        assert.ok(layout.dateRight<layout.arrangementLeft&&layout.arrangementBottom<=layout.headingY,'Arrangement belongs above Leave period');
        const choose=async(id,day)=>{
          await empPage.locator('#'+id+'-trigger').click();
          const b=empPage.locator('#leave-calendar-days button').filter({hasText:new RegExp('^'+day+'$')});
          await b.click();
        };
        await choose('leave-calamity-date',1);
        assert.equal(await empPage.locator('#leave-calamity-date').inputValue(),'2026-12-01');
        assert.equal(await empPage.locator('#leave-details-field textarea').evaluate(el=>el.required),true);
        assert.equal(await empPage.locator('#leave-field-session option[value="am"]').evaluate(el=>el.disabled),true);
        assert.equal(await empPage.locator('#leave-field-session option[value="pm"]').evaluate(el=>el.disabled),true);
        assert.equal(await empPage.locator('#leave-field-commutation option[value="requested"]').evaluate(el=>el.disabled),true);
        await empPage.locator('#leave-details-field textarea').fill(payload.details);
        await choose('leave-field-start_date',2);
        await empPage.locator('#leave-field-end_date-trigger').click();
        const weekend=empPage.locator('#leave-calendar-days button').filter({hasText:/^5$/});
        await empPage.waitForFunction(()=>document.querySelector('#leave-calendar-days button.is-paternity-nonworking'));
        assert.equal(await weekend.isDisabled(),true);
        await empPage.locator('#leave-calendar-days button').filter({hasText:/^4$/}).click();
        assert.equal(await empPage.locator('#leave-field-end_date').inputValue(),'2026-12-04');
        await empPage.locator('#leave-credit-summary').waitFor({state:'visible'});
        await empPage.locator('#leave-calamity-arrangement').evaluate(el=>{el.value='staggered';el.dispatchEvent(new Event('change',{bubbles:true}))});
        assert.equal(await empPage.locator('#leave-field-end_date').locator('..').isHidden(),true);
        await empPage.locator('#leave-field-start_date-trigger').click();
        await empPage.locator('#leave-calendar-days button').filter({hasText:/^1$/}).click();
        await empPage.locator('#leave-calendar-days button').filter({hasText:/^3$/}).click();
        assert.match(await empPage.locator('#leave-calendar-status').innerText(),/2 of 5 working dates selected/);
        await empPage.locator('#leave-date-apply').click();
        assert.equal(await empPage.locator('#leave-field-start_date').inputValue(),'2026-12-01');
        assert.equal(await empPage.locator('#leave-field-end_date').inputValue(),'2026-12-03');
        await empPage.waitForFunction(()=>document.querySelector('#leave-summary-days')?.textContent.trim()==='2');
        const assertCompactSummary=async()=>{
          const card=empPage.locator('#leave-pilot-panel .leave-application-summary');
          const textarea=empPage.locator('#leave-details-field textarea');
          const settle=()=>empPage.evaluate(()=>new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r))));
          await textarea.evaluate(el=>{el.style.minHeight='110px'});
          await settle();
          const before=(await card.boundingBox()).height;
          const edges=await empPage.evaluate(()=>{
            const main=document.querySelector('#leave-pilot-panel .aja-main fieldset').getBoundingClientRect();
            const side=document.querySelector('#leave-pilot-panel .aja-side').getBoundingClientRect();
            return {gap:side.bottom-main.bottom,sideBySide:side.left>=main.right};
          });
          if(edges.sideBySide)assert.ok(edges.gap<=3,'Purpose field fills the space below a taller summary');
          await textarea.evaluate(el=>{el.style.minHeight='430px'});
          await settle();
          const after=(await card.boundingBox()).height;
          assert.ok(Math.abs(after-before)<=3,'Summary height is independent of the notes height');
          const gaps=await empPage.evaluate(()=>{
            const period=document.querySelector('.leave-summary-period').getBoundingClientRect();
            const metrics=document.querySelector('.leave-summary-metrics').getBoundingClientRect();
            const credit=document.querySelector('#leave-credit-summary');
            return {metric:metrics.top-period.bottom,credit:credit.hidden?0:credit.getBoundingClientRect().top-metrics.bottom};
          });
          assert.ok(gaps.metric>=0&&gaps.metric<=20,'Metrics stay near the dates');
          assert.ok(gaps.credit>=0&&gaps.credit<=20,'Credits stay near the metrics');
          await textarea.evaluate(el=>{el.style.minHeight=''});
        };
        const guidance=empPage.locator('#leave-planning-note');
        assert.equal(await empPage.locator('#leave-study-requirements').count(),0,'No separate filing reminder');
        await assertCompactSummary();
        const leaveTypes=await empPage.locator('#leave-field-leave_type option').evaluateAll(options=>options.filter(o=>o.value&&!o.disabled&&o.value!=='Study Leave').map(o=>o.value));
        const creditSummaryTypes=new Set(['Vacation Leave','Mandatory/Forced Leave','Sick Leave','Wellness Leave','Special Privilege Leave','Solo Parent Leave','Paternity Leave','Special Emergency (Calamity) Leave','10-Day VAWC Leave','Special Leave Benefits for Women','Adoption Leave']);
        const assertSharedCreditUI=async(kind)=>{
          const credit=empPage.locator('#leave-credit-summary');
          const expected=creditSummaryTypes.has(kind);
          assert.equal(await credit.isVisible(),expected,kind+' credit summary applicability');
          assert.equal(await empPage.locator('#lc-employee-info,#lc-employee-note,#lc-forced-note').count(),0,kind+' no duplicate notes or upper info icon');
          if(!expected)return;
          assert.equal(await empPage.locator('#lc-forced-summary').isVisible(),['Mandatory/Forced Leave','Vacation Leave'].includes(kind),kind+' mandatory compliance applicability');
          const result=await credit.evaluate(el=>{
            const grid=el.querySelector('.lc-employee-estimates');
            return {width:el.clientWidth,columns:getComputedStyle(grid).gridTemplateColumns.split(' ').length,
              fonts:[...grid.querySelectorAll('dd:not(.lc-credit-text-value)')].filter(n=>n.getClientRects().length).map(n=>getComputedStyle(n).fontSize),
              projected:getComputedStyle(el.querySelector('#lc-employee-remainder')).whiteSpace};
          });
          assert.ok(result.fonts.every(size=>size==='12px'),kind+' compact shared numeric typography');
          if(result.width>360)assert.equal(result.columns,3,kind+' normal credit layout');
          else assert.ok(result.columns<=2,kind+' responsive narrow layout');
        };
        for(const kind of leaveTypes){
          const typeField=empPage.locator('#leave-field-leave_type');
          const previous=await typeField.inputValue();
          if(previous!==kind){
            await empPage.evaluate(()=>{
              document.querySelector('#leave-field-start_date').value='2026-12-21';
              document.querySelector('#leave-field-end_date').value='2026-12-23';
              document.querySelector('#leave-field-session').value='am';
              document.querySelector('#leave-field-commutation').value='requested';
              document.querySelector('#leave-details-field textarea').value='Previous draft';
            });
          }
          await typeField.evaluate((el,value)=>{el.value=value;el.dispatchEvent(new Event('input',{bubbles:true}));el.dispatchEvent(new Event('change',{bubbles:true}))},kind);
          if(previous!==kind){
            assert.equal(await empPage.locator('#leave-field-start_date').inputValue(),'');
            assert.equal(await empPage.locator('#leave-field-end_date').inputValue(),'');
            assert.equal(await empPage.locator('#leave-field-session').inputValue(),'full');
            assert.equal(await empPage.locator('#leave-field-commutation').inputValue(),'not_requested');
            assert.equal(await empPage.locator('#leave-details-field textarea').inputValue(),'');
            assert.equal(await empPage.locator('#leave-summary-days').innerText(),'—');
            assert.equal(await empPage.locator('#leave-submit').isDisabled(),true);
          }
          assert.equal(await guidance.isVisible(),true,kind+' has a filing reminder');
          const copy=await empPage.locator('#leave-planning-text').innerText();
          assert.ok(copy.trim()&&copy.trim()!=='—',kind+' includes actual filing guidance in the yellow notice');
          await assertSharedCreditUI(kind);
          await assertCompactSummary();
        }
        // Provisional future-year figures must not be misrepresented as verified.
        if(leaveTypes.includes('Special Privilege Leave')){
          await empPage.locator('#leave-field-leave_type').evaluate(el=>{el.value='Special Privilege Leave';el.dispatchEvent(new Event('change',{bubbles:true}))});
          await empPage.locator('#leave-field-start_date').evaluate(el=>{el.value='2027-01-04';el.dispatchEvent(new Event('change',{bubbles:true}))});
          await empPage.locator('#leave-field-end_date').evaluate(el=>{el.value='2027-01-06';el.dispatchEvent(new Event('change',{bubbles:true}))});
          await empPage.waitForFunction(()=>document.querySelector('#leave-summary-days')?.textContent.trim()==='3');
          assert.match(await guidance.innerText(),/one \(1\) week/i);
          assert.equal(await empPage.locator('#lc-employee-charge').innerText(),'3 days');
          assert.equal(await empPage.locator('#lc-employee-remainder').innerText(),'0 days');
          await assertSharedCreditUI('Special Privilege Leave');
          assert.equal(await empPage.locator('#lc-employee-year').innerText(),'Provisional');
          assert.equal(await empPage.locator('#lc-employee-info').count(),0);
        }
        if(leaveTypes.includes('Sick Leave')){
          await empPage.locator('#leave-field-leave_type').evaluate(el=>{el.value='Sick Leave';el.dispatchEvent(new Event('change',{bubbles:true}))});
          await empPage.locator('#leave-field-start_date').evaluate(el=>{el.value='2026-12-31';el.dispatchEvent(new Event('change',{bubbles:true}))});
          await empPage.locator('#leave-field-end_date').evaluate(el=>{el.value='2027-01-29';el.dispatchEvent(new Event('change',{bubbles:true}))});
          await empPage.waitForFunction(()=>document.querySelector('#leave-summary-days')?.textContent.trim()==='20');
          assert.equal(await empPage.locator('#lc-employee-balance').innerText(),'330.968 days');
          assert.equal(await empPage.locator('#lc-employee-charge').innerText(),'20 days');
          assert.equal(await empPage.locator('#lc-employee-remainder').innerText(),'310.968 days');
          await assertSharedCreditUI('Sick Leave');
          assert.equal(await empPage.locator('#lc-employee-year').innerText(),'Provisional');
          assert.equal(await empPage.locator('#lc-employee-info').count(),0);
          const chips=empPage.locator('#leave-summary-working-dates-value');
          assert.equal(await chips.locator('span.aja-ticket-date-chip').count(),3);
          assert.equal(await chips.getByRole('button',{name:'+1 more',exact:true}).count(),1);
          await chips.getByRole('button',{name:'+1 more',exact:true}).click();
          assert.equal(await chips.locator('span.aja-ticket-date-chip').count(),4);
          await chips.getByRole('button',{name:'Show less',exact:true}).click();
          assert.equal(await chips.locator('span.aja-ticket-date-chip').count(),3);
          const raw=await json(await employee.get('/api/employee-portal/leave/computation?leave_type=Sick+Leave&start_date=2026-12-31&end_date=2027-01-29&session=full&detail_option=In+Hospital'));
          assert.equal(raw.working_days_provisional,true);
          assert.equal(raw.credit_preview.requested,null,'Authoritative credit charge is still withheld');
          assert.equal(raw.credit_preview.projected,null,'Authoritative projection is still withheld');
        }
        for(const kind of ['Mandatory/Forced Leave','Special Privilege Leave','Solo Parent Leave','Wellness Leave']){
          if(!leaveTypes.includes(kind))continue;
          await empPage.locator('#leave-field-leave_type').evaluate((el,kind)=>{el.value=kind;el.dispatchEvent(new Event('change',{bubbles:true}))},kind);
          await empPage.locator('#leave-field-start_date').evaluate(el=>{el.value='2026-12-21';el.dispatchEvent(new Event('change',{bubbles:true}))});
          assert.equal(await empPage.locator('#leave-field-end_date').getAttribute('max'),'2026-12-31',kind+' year boundary');
          assert.equal(await empPage.locator('#leave-field-session option[value="am"]').evaluate(el=>el.disabled),kind!=='Solo Parent Leave');
          if(kind==='Wellness Leave')assert.equal(await empPage.locator('#leave-field-start_date').getAttribute('min'),'2026-01-01');
          await empPage.locator('#leave-field-end_date-trigger').click();
          await empPage.waitForFunction(()=>document.querySelector('#leave-calendar-days button.is-paternity-nonworking'));
          assert.equal(await empPage.locator('#leave-calendar-days button').filter({hasText:/^25$/}).isDisabled(),true,kind+' holiday');
          assert.equal(await empPage.locator('#leave-calendar-days button').filter({hasText:/^26$/}).isDisabled(),true,kind+' rest day');
          await empPage.locator('#leave-calendar-days button').filter({hasText:/^21$/}).click();
        }
        if(leaveTypes.includes('Mandatory/Forced Leave')){
          await empPage.locator('#leave-field-leave_type').evaluate(el=>{el.value='Mandatory/Forced Leave';el.dispatchEvent(new Event('change',{bubbles:true}))});
          await empPage.locator('#leave-field-start_date').evaluate(el=>{el.value='2026-12-21';el.dispatchEvent(new Event('change',{bubbles:true}))});
          await empPage.locator('#leave-field-end_date').evaluate(el=>{el.value='2026-12-28';el.dispatchEvent(new Event('change',{bubbles:true}))});
          await empPage.waitForFunction(()=>document.querySelector('#leave-summary-days')?.textContent.trim()==='4');
          assert.equal(await empPage.locator('#leave-summary-working-dates-value span.aja-ticket-date-chip').count(),2);
          await assertCompactSummary();
          const originalViewport=empPage.viewportSize();
          try{
            for(const width of [1440,620,480]){
              await empPage.setViewportSize({width,height:900});
              await empPage.evaluate(()=>new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve))));
              const layout=await empPage.evaluate(()=>{
                const panel=document.querySelector('#leave-credit-summary');
                const grid=panel.querySelector('.lc-employee-estimates');
                const remainder=document.querySelector('#lc-employee-remainder');
                const chip=document.querySelector('#leave-summary-working-dates-value .aja-ticket-date-chip');
                const range=document.createRange();range.selectNodeContents(remainder);
                return {width:panel.clientWidth,columns:getComputedStyle(grid).gridTemplateColumns.split(' ').length,
                  lines:range.getClientRects().length,overflow:remainder.scrollWidth>remainder.clientWidth+1,
                  foreground:getComputedStyle(remainder).color,background:getComputedStyle(remainder).backgroundColor,
                  chipRadius:parseFloat(getComputedStyle(chip).borderTopLeftRadius),
                  chipFont:getComputedStyle(chip).fontSize,
                  creditFonts:[...panel.querySelectorAll('dl>div:not([hidden])>dd:not(.lc-credit-text-value)')].filter(el=>el.getClientRects().length).map(el=>getComputedStyle(el).fontSize)};
              });
              assert.ok(layout.chipRadius>=20,'Date chip uses ellipse styling');
              assert.ok(layout.creditFonts.every(size=>size==='12px')&&layout.chipFont==='10.5px','Credit numerals stay moderately larger than date chips');
              assert.ok(layout.lines<=1&&!layout.overflow,'Remaining balance stays on one line at width '+width);
              assert.equal(layout.foreground,'rgb(255, 255, 255)');
              assert.equal(layout.background,'rgb(36, 84, 165)');
              if(layout.width<=360)assert.ok(layout.columns<=2,'Narrow summary reflows instead of compressing three columns');
              else assert.equal(layout.columns,3,'Restore the original three columns whenever the summary has sufficient room');
            }
            // Exercise both sides of the container breakpoint independently of viewport width.
            const responsivePanel=empPage.locator('#leave-credit-summary');
            try{
              for(const width of [390,320,390]){
                await responsivePanel.evaluate((el,width)=>{el.style.width=width+'px';el.style.maxWidth='none';},width);
                await empPage.evaluate(()=>new Promise(resolve=>requestAnimationFrame(()=>requestAnimationFrame(resolve))));
                const columns=await responsivePanel.evaluate(el=>[el.querySelector('.lc-employee-estimates'),el.querySelector('#lc-forced-summary dl')].map(grid=>getComputedStyle(grid).gridTemplateColumns.split(' ').length));
                const projectionVisible=await empPage.locator('#lc-forced-projection').isVisible();
                assert.deepEqual(columns,width>360?[3,projectionVisible?3:2]:[2,2],'Credit and compliance layout follows available width and applicable fields, including re-expansion');
              }
            }finally{await responsivePanel.evaluate(el=>{el.style.removeProperty('width');el.style.removeProperty('max-width');});}
          }finally{await empPage.setViewportSize(originalViewport);}
          await empPage.locator('#leave-field-end_date').evaluate(el=>{el.value='2026-12-23';el.dispatchEvent(new Event('change',{bubbles:true}))});
          await empPage.waitForFunction(()=>document.querySelector('#leave-summary-days')?.textContent.trim()==='3');
          assert.equal(await empPage.locator('#leave-summary-working-dates-value span.aja-ticket-date-chip').count(),1,'Contiguous working dates retain a capsule');

        }
        // Study Leave uses the same From/To picker, but the purpose establishes
        // a calendar-duration ceiling, not a working-day credit balance.
        await empPage.locator('#leave-field-leave_type').evaluate(el=>{el.value='Study Leave';el.dispatchEvent(new Event('change',{bubbles:true}))});
        const studyOption=empPage.locator('[name="detail_option"]');
        await studyOption.evaluate(el=>{el.value="Completion of Master's Degree";el.dispatchEvent(new Event('change',{bubbles:true}))});
        await empPage.locator('#leave-field-start_date').evaluate(el=>{el.value='2026-12-01';el.dispatchEvent(new Event('change',{bubbles:true}))});
        await empPage.locator('#leave-field-end_date').evaluate(el=>{el.value='2026-12-03';el.dispatchEvent(new Event('change',{bubbles:true}))});
        assert.equal(await empPage.locator('#leave-field-end_date').getAttribute('max'),'2027-03-30');
        assert.equal(await empPage.locator('#leave-field-session option[value="am"]').evaluate(el=>el.disabled),true);
        assert.equal(await empPage.locator('#leave-field-commutation option[value="requested"]').evaluate(el=>el.disabled),true);
        await empPage.waitForFunction(()=>document.querySelector('#leave-summary-days')?.textContent.trim()==='3');
        assert.equal(await empPage.locator('#leave-credit-summary').isHidden(),true);
        await assertSharedCreditUI('Study Leave');
        // A same-type change or refresh must not discard the current draft.
        await empPage.locator('#leave-field-leave_type').evaluate(el=>el.dispatchEvent(new Event('change',{bubbles:true})));
        assert.equal(await empPage.locator('#leave-field-start_date').inputValue(),'2026-12-01');
        assert.equal(await empPage.locator('#leave-field-end_date').inputValue(),'2026-12-03');
        const requirements=empPage.locator('#leave-planning-text');
        assert.equal(await requirements.isVisible(),true);
        assert.match(await requirements.innerText(),/study leave contract/i);
        assert.match(await requirements.innerText(),/CSC eligibility/i);
        assert.ok((await requirements.innerText()).split(/\s+/).length<=45,"Short Study Leave filing reminder");
        assert.doesNotMatch(await requirements.innerText(),/Accountability clearance/i);
        await studyOption.evaluate(el=>{el.value='BAR/Board Examination Review';el.dispatchEvent(new Event('change',{bubbles:true}))});
        assert.equal(await empPage.locator('#leave-field-end_date').getAttribute('max'),'2027-05-29');
        assert.equal(await empPage.locator('#leave-study-end-bound').count(),0);

        assert.equal(await empPage.locator('#leave-summary-days-label').innerText(),'Calendar duration');
        // Exercise the visible calendar rather than just the native input max.
        await empPage.locator('#leave-field-end_date-trigger').click();
        for(let i=0;i<5;i++)await empPage.locator('#leave-month-next').click();
        assert.equal(await empPage.locator('#leave-calendar-days button').filter({hasText:/^29$/}).isEnabled(),true);
        assert.equal(await empPage.locator('#leave-calendar-days button').filter({hasText:/^30$/}).isDisabled(),true);
        await empPage.locator('#leave-calendar-days button').filter({hasText:/^29$/}).click();
        assert.equal(await empPage.locator('#leave-field-end_date').inputValue(),'2027-05-29');
        await studyOption.evaluate(el=>{el.value="Completion of Master's Degree";el.dispatchEvent(new Event('change',{bubbles:true}))});
        assert.equal(await empPage.locator('#leave-field-end_date').inputValue(),'');
        assert.equal(await empPage.locator('#leave-summary-days-label').innerText(),'Calendar duration');
        await empPage.locator('#leave-field-end_date-trigger').click();
        for(let i=0;i<3;i++)await empPage.locator('#leave-month-next').click();
        assert.equal(await empPage.locator('#leave-calendar-days button').filter({hasText:/^30$/}).isEnabled(),true);
        assert.equal(await empPage.locator('#leave-calendar-days button').filter({hasText:/^31$/}).isDisabled(),true);
        await empPage.locator('#leave-calendar-days button').filter({hasText:/^30$/}).click();
        assert.equal(await empPage.locator('#leave-field-end_date').inputValue(),'2027-03-30');
        assert.match(await requirements.innerText(),/Accountability clearance/i);
        assert.match(await requirements.innerText(),/thirty \(30\) calendar days/);
        assert.ok((await requirements.innerText()).split(/\s+/).length<=60,"Clearance reminder stays concise");
        await empPage.locator("#leave-details-field textarea").evaluate(el=>{el.style.minHeight="230px"});
        await empPage.evaluate(()=>new Promise(r=>requestAnimationFrame(()=>requestAnimationFrame(r))));
        const studyEdges=await empPage.evaluate(()=>{
          const main=document.querySelector("#leave-pilot-panel .aja-main fieldset").getBoundingClientRect();
          const card=document.querySelector("#leave-pilot-panel .leave-application-summary").getBoundingClientRect();
          const period=document.querySelector("#leave-pilot-panel .leave-summary-period").getBoundingClientRect();
          const metrics=document.querySelector("#leave-pilot-panel .leave-summary-metrics").getBoundingClientRect();
          return {mainBottom:main.bottom,cardBottom:card.bottom,metricGap:metrics.top-period.bottom};
        });
        assert.ok(studyEdges.mainBottom-studyEdges.cardBottom>20,"Study summary does not stretch with notes");
        assert.ok(studyEdges.metricGap>=0&&studyEdges.metricGap<=16,"Calendar duration stays near the dates");
        await empPage.locator("#leave-details-field textarea").evaluate(el=>{el.style.minHeight=""});
        await empPage.close();
      }else console.log('Employee picker fixture check skipped: requires December 2026 after the third.');
      await expectStatus(await submit({calamity_date:null}),422);
      await expectStatus(await submit({details:''}),422);
      await expectStatus(await submit({session:'am',end_date:payload.start_date}),422);
      await expectStatus(await submit({commutation:'requested'}),422);
      await expectStatus(await submit({calamity_date:'2026-12-02'}),422);
      await expectStatus(await submit({calamity_date:'2026-10-01'}),422);
      await expectStatus(await submit({calamity_date:'2026-12-01',start_date:'2026-12-31',end_date:'2027-01-01'}),422);
      // Exact non-consecutive selection reserves and posts only the chosen dates.
      const staggered={start_date:'2026-12-01',end_date:'2026-12-03',calamity_dates:['2026-12-01','2026-12-03']};
      const query=new URLSearchParams({...payload,...staggered,calamity_dates:staggered.calamity_dates.join(',')});
      const quote=await json(await employee.get('/api/employee-portal/leave/computation?'+query));
      assert.equal(quote.working_days,2);
      assert.deepEqual(quote.chargeable_dates,staggered.calamity_dates);
      const exact=await json(await submit(staggered));
      const ownExact=(await json(await employee.get('/api/employee-portal/leave/applications'))).applications.find(x=>x.reference===exact.reference);
      assert.deepEqual(ownExact.calamity_selected_dates,staggered.calamity_dates);
      assert.equal(ownExact.retrospective_calamity,true);
      await filter('pending');await waitStatus(exact.reference,'For approval');
      assert.equal(await row(exact.reference).getByText('Staggered filing',{exact:true}).count(),1);
      assert.equal(await row(exact.reference).getByText('Retrospective',{exact:true}).count(),1);
      await card(5,2);
      const gap=await json(await submit({start_date:'2026-12-02',end_date:'2026-12-02'}));
      await card(5,3);await cancel(gap.reference);
      await expectStatus(await submit({start_date:'2026-12-03',end_date:'2026-12-03'}),409);
      const exactDone=await json(await review(exact.reference,{utilization_verified:true,supporting_documents_verified:true}));
      assert.equal(exactDone.utilization_confirmed,true);
      await card(3,0);await dtr(['01','03']);
      await json(await employee.post('/api/employee-portal/filings/leave/'+exact.reference+'/request-void',{headers:eh,data:{reason:'Fictional staggered correction'}}));
      await filter('void_pending');await waitStatus(exact.reference,'Void requested');await open(exact.reference);
      await page.locator('.filing-void-review input[type=checkbox]').check();
      await page.locator('.filing-void-review').getByRole('button',{name:'Approve void'}).click();await closed();
      await card(5,0);await dtr([]);
      // Five consecutive working days are valid; separate calamities share a cap.
      const five=await json(await submit({start_date:'2026-11-23',end_date:'2026-11-27',calamity_date:'2026-11-20'}));
      await card(5,5);
      await expectStatus(await submit(),422,/available/i);
      await cancel(five.reference);await card(5,0);
      const first=await json(await submit());
      const second=await json(await submit({start_date:'2026-12-07',end_date:'2026-12-07',calamity_date:'2026-12-06'}));
      const third=await json(await submit({start_date:'2026-12-09',end_date:'2026-12-09',calamity_date:'2026-12-06'}));
      await card(5,5);
      await expectStatus(await submit({start_date:'2026-12-04',end_date:'2026-12-04',calamity_date:'2026-12-01'}),422,/available/i);
      await cancel(second.reference);await cancel(third.reference);await card(5,3);
      // No evidence -> no decision or charge. Partial pending dates must be returned.
      await expectStatus(await review(first.reference,{utilization_verified:true}),422,/supporting documents/i);
      await expectStatus(await review(first.reference,{utilization_verified:true,supporting_documents_verified:true,actual_dates:['2026-12-01','2026-12-03']}),422,/return the application/i);
      await card(5,3);await dtr([]);
      const combined=await json(await review(first.reference,{utilization_verified:true,supporting_documents_verified:true}));
      assert.equal(combined.utilization_confirmed,true);
      await filter('utilization_confirmed');await waitStatus(first.reference,'Utilization confirmed');
      assert.equal(combined.retrospective_calamity,true);
      assert.equal(combined.can_confirm_utilization,false);
      assert.equal(combined.can_cancel,false);
      assert.equal(combined.can_defer,false);
      await card(2,0);await dtr(['01','02','03']);
      await expectStatus(await review(first.reference,{utilization_verified:true,supporting_documents_verified:true}),409);
      await expectStatus(await page.request.post(base+'/api/leave/applications/'+first.reference+'/review',{headers:hr,data:{action:'confirm_utilization',utilization_verified:true}}),409);
      await card(2,0);await dtr(['01','02','03']);
      console.log('Emergency annual cap, evidence, retrospective and duplicate-posting checks passed.');
    }
    assert.deepEqual(errors,[],'Unhandled browser errors: '+errors.join(' | '));
    console.log(leaveType+' browser workflow passed (real API and DTR; fixture Form 6 preview images).');
  }finally{if(employee)await employee.dispose();if(browser)await browser.close();server.kill('SIGTERM');rmSync(tmp,{recursive:true,force:true})}
})().catch(e=>{console.error(e);process.exitCode=1});
