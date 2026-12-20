/* New workflows reuse the main workspace session, API, modal and feedback. */
(()=>{
  'use strict';
  const node=id=>document.getElementById(id);
  const mins=value=>value==null?'—':Math.floor(Math.abs(value)/60)+'h '+String(Math.abs(value)%60).padStart(2,'0')+'m';
  const asMinutes=id=>Math.round(Number(node(id).value)*60);
  const dateNow=()=>registerDate();
  const nextDate=value=>{const d=new Date(value+'T12:00:00Z');d.setUTCDate(d.getUTCDate()+1);return d.toISOString().slice(0,10);};
  const periodDefaults=(month=currentMonth())=>{
    const today=dateNow(),begin=month+'-01';
    const [year,m]=month.split('-').map(Number),last=new Date(Date.UTC(year,m,0)).toISOString().slice(0,10);
    return {start:begin<=today?begin:today,end:last<=today?last:today};
  };
  let generation=0,offsetCode=null,offsetName='',result=null,reportUrl=null,reportBlob=null,internJob=null,internCode=null,internStamp=0,assistantBusy=false,assistantSeq=0;
  const set=(id,value)=>setTextIfChanged(node(id),String(value??'—'));
  const setStatus=(id,value,tone='')=>{set(id,value);node(id).dataset.tone=tone;};
  function reset(){
    generation++;assistantSeq++;offsetCode=null;result=null;internJob=null;internCode=null;
    node('internship-progress').hidden=true;
    for(const id of ['offset-dialog','offset-report-dialog'])if(node(id).open)node(id).close();
    clearReport();
    node('records-assistant').hidden=true;node('records-assistant-toggle').hidden=true;
    node('records-assistant-toggle').setAttribute('aria-expanded','false');
    assistantBusy=false;node('assistant-send').disabled=false;
    node('assistant-form').reset();node('assistant-employee').innerHTML='<option value="">All employees / select employee</option>';
    node('assistant-messages').replaceChildren();
    appendMessage('reply','Ask me about attendance, internship hours, offset eligibility, recorded leave, or archived payroll.');
    node('assistant-remote-wrap').hidden=true;
  }
  function enable(){node('records-assistant-toggle').hidden=false;}
  function navigation(){
    if(currentPage!=='employees'){node('internship-progress').hidden=true;internCode=null;internStamp=0;}
    if(!node('records-assistant').hidden&&selectedEmployee&&currentPage==='employees')node('assistant-employee').value=selectedEmployee;
  }

  // Biometric management uses the already polled diagnostics response.
  function renderBiometric(data){
    const sync=data.attendance_sync||{};
    setStatus('bio-source',sync.source_mode==='bionet'?'ZKBio Time.Net':'Local connector',sync.connector_available?'good':'warn');
    setStatus('bio-attendance',sync.in_progress?'Importing…':sync.enabled?(sync.connector_available&&sync.latest_outcome!=='error'?'Active · every '+sync.interval_seconds+'s':'Check source'):'Paused',sync.enabled&&sync.connector_available&&sync.latest_outcome!=='error'?'good':'warn');
    setStatus('bio-roster',sync.roster_enabled?(sync.roster_error?'Retrying · '+sync.roster_interval_seconds+'s':'Enabled · every '+sync.roster_interval_seconds+'s'):'Off',sync.roster_enabled&&!sync.roster_error?'good':'warn');
    set('bio-last',sync.last_success_at||'—');set('bio-roster-last',sync.roster_last_success_at||'Not recorded');
    set('bio-status-note',sync.roster_error?'Device roster read failed. Retrying automatically.':sync.last_error?'Attendance source needs attention. See diagnostics.':'Status updates automatically. Device collection must remain running.');
    const pending=data.pending_registrations||[], host=node('biometric-pending');
    setHtmlIfChanged(host,pending.length?pending.map(p=>'<div class="biometric-person" role="listitem"><div class="register-identity"><span class="name-avatar" aria-hidden="true">'+esc(registerInitials(p.display_name||p.employee_code))+'</span><div><strong>'+esc(p.display_name||'Unverified name')+'</strong><small>Biometric ID: '+esc(p.employee_code)+'</small></div></div>'+ (session?.role==='admin'?'<button class="button outline" data-bio-profile="'+esc(p.employee_code)+'" type="button">Review</button>':'<span class="biometric-badge">Pending</span>')+'</div>').join(''):'<div class="biometric-empty">No new registrations.</div>');
    node('biometric-pending-count').hidden=!(data.pending_registration_count>pending.length);
    set('biometric-pending-count','Showing '+pending.length+' of '+(data.pending_registration_count||0)+' pending registrations.');
  }
  function deviceError(failed){if(failed)set('bio-status-note','Live status temporarily unavailable. Retrying automatically.');}
  node('bio-refresh').addEventListener('click',async()=>{
    const button=node('bio-refresh');button.disabled=true;
    try{await refreshDeviceStatus({fresh:true});}finally{button.disabled=false;}
  });
  node('biometric-pending').addEventListener('click',event=>{
    const button=event.target.closest('[data-bio-profile]');
    if(button&&session?.role==='admin')openProfile(button.dataset.bioProfile);
  });

  async function updateInternship(data){
    const host=node('internship-progress'),code=data.employee_code||selectedEmployee;
    if(!['OJT','GIP'].includes(data.employment_type)||!code){host.hidden=true;internCode=null;internStamp=0;return;}
    if(code===internCode&&Date.now()-internStamp<4000)return;
    if(internJob?.code===code)return;
    const owner=session,job={code};internJob=job;
    if(code!==internCode){host.dataset.state='loading';host.hidden=false;host.innerHTML='<span class="intern-status">Checking training hours…</span>';}
    internCode=code;internStamp=Date.now();
    const valid=()=>session===owner&&currentPage==='employees'&&selectedEmployee===code&&internJob===job;
    try{
      const d=await api('/api/attendance/internship/'+encodeURIComponent(code));
      if(!valid())return;
      if(!d.applicable){host.hidden=true;return;}
      if(!d.configured){
        host.dataset.state='unconfigured';
        setHtmlIfChanged(host,session.role==='admin'
          ?'<button type="button" class="button outline" data-intern-edit>Set training hours</button>'
          :'<span class="intern-status">Training hours not set</span>');
      }else{
        host.dataset.state='configured';
        const displayHours=value=>value%60===0?String(value/60)+'<small class="intern-unit">h</small>':mins(value);
        const estimate=d.estimated_completion
          ?'<div class="intern-estimate"><span>Est. completion</span><strong>'+esc(new Date(d.estimated_completion+'T12:00:00Z').toLocaleDateString('en-US',{month:'short',day:'numeric',year:'numeric',timeZone:'UTC'}))+'</strong></div>'
          :d.remaining_minutes?'<div class="intern-estimate"><span>Est. completion</span><strong>Unavailable</strong></div>':'<div class="intern-estimate"><span>Status</span><strong>Completed</strong></div>';
        const adjust=session.role==='admin'?'<div class="intern-header"><button type="button" class="leave-adjust-trigger intern-edit" data-intern-edit aria-label="Adjust training hours" aria-haspopup="dialog" aria-controls="profile-dialog"><svg viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" aria-hidden="true"><path d="M3 5h14M3 10h14M3 15h14"/><circle cx="7" cy="5" r="2" fill="currentColor" stroke="none"/><circle cx="13" cy="10" r="2" fill="currentColor" stroke="none"/><circle cx="8" cy="15" r="2" fill="currentColor" stroke="none"/></svg></button></div>':'';
        setHtmlIfChanged(host,'<div class="intern-values"><div><small>Required</small><strong>'+displayHours(d.required_minutes)+'</strong></div><div><small>Rendered</small><strong class="insight-positive">'+displayHours(d.rendered_minutes)+'</strong></div><div><small>Remaining</small><strong class="insight-blue">'+displayHours(d.remaining_minutes)+'</strong></div></div>'+estimate+adjust);
      }
      host.hidden=false;
    }catch(error){if(valid()){host.dataset.state='error';host.hidden=false;setHtmlIfChanged(host,'<span class="intern-status">Training hours temporarily unavailable.</span>');internStamp=0;}}
    finally{if(internJob===job)internJob=null;}
  }
  // Do not carry another employee's card into a new DTR, and refresh the
  // summary immediately after a profile modal closes (including a saved target).
  node('back-to-register').addEventListener('click',()=>{node('internship-progress').hidden=true;internCode=null;internStamp=0;internJob=null;});
  node('profile-dialog').addEventListener('close',()=>{internStamp=0;internJob=null;});
  node('internship-progress').addEventListener('click',async e=>{if(e.target.closest('[data-intern-edit]')&&selectedEmployee&&session?.role==='admin'){await openProfile(selectedEmployee);if(node('profile-dialog').open)node('intern-hours').focus();}});

  function showOffsetView(assessed){
    node('offset-form').hidden=assessed;node('offset-results').hidden=!assessed;
    node('offset-check').hidden=assessed;node('offset-edit').hidden=!assessed;node('offset-preview').hidden=!assessed;
    if(!assessed){node('offset-management').open=false;node('offset-management').hidden=true;}
  }
  function invalidateAssessment(){result=null;showOffsetView(false);node('offset-error').hidden=true;}
  function readPolicy(){return {employee_code:offsetCode,start_date:node('offset-start').value,end_date:node('offset-end').value,offset_date:node('offset-date').value,
    requested_minutes:asMinutes('offset-hours'),min_rendered_minutes:asMinutes('offset-min-rendered'),min_after_minutes:asMinutes('offset-min-after')};}
  function openAssessment(code,name,policy=null){
    if(!session||!code)return;
    generation++;offsetCode=code;offsetName=name||'Selected employee';set('offset-person',offsetName);
    const period=periodDefaults(currentPage==='employees'&&selectedEmployee?node('detail-month').value:currentMonth());
    node('offset-start').value=policy?.start_date||period.start;node('offset-end').value=policy?.end_date||period.end;
    node('offset-date').value=policy?.offset_date||nextDate(period.end);node('offset-hours').value=(policy?.requested_minutes||480)/60;
    node('offset-min-rendered').value=(policy?.min_rendered_minutes||600)/60;node('offset-min-after').value=(policy?.min_after_minutes||120)/60;
    node('offset-reference').value='';node('offset-prepared').value='';node('offset-reviewed').value='';
    node('offset-admin').hidden=session.role!=='admin';invalidateAssessment();
    window.NcscLeave?.refreshSharedPickers();
    if(!node('offset-dialog').open)node('offset-dialog').showModal();
    if(policy)runAssessment();
  }
  function showOffsetError(message){set('offset-error',message);node('offset-error').hidden=false;}
  function assessmentCurrent(serial,owner){return serial===generation&&owner===session&&node('offset-dialog').open;}
  function renderAssessment(data){
    result=data;showOffsetView(true);
    node('offset-management').hidden=session.role!=='admin'||(!data.records.length&&!data.history.length&&!data.approved_minutes);
    const diff=data.remaining_assessment_minutes;
    node('offset-summary').innerHTML='<div><small>Qualifying overtime</small><strong>'+mins(data.recorded_minutes)+'</strong></div>'+
      '<div><small>Requested offset</small><strong>'+mins(data.policy.requested_minutes)+'</strong></div>';
    const verdict=node('offset-verdict');
    verdict.dataset.tone=diff>=0?'positive':'negative';
    const days=data.records.length;
    const reason=days===0?'No verified workdays meet both minimums.':days===1?'1 verified workday meets both minimums.':days+' verified workdays meet both minimums.';
    verdict.innerHTML='<div class="offset-verdict-main"><strong>'+(diff>=0?'Sufficient overtime':'Insufficient overtime')+'</strong>'+
      '<span>'+mins(diff)+(diff>=0?' remaining':' short')+'</span></div><p>'+reason+'</p>';
    set('offset-credit-status', data.available_minutes>0
      ? 'Approved balance: '+mins(data.available_minutes)+(data.sufficient_approved?' · Covers request':' · Insufficient')
      : 'No available approved credits.'+(diff>=0?' HR approval required.':''));
    node('offset-ledger-totals').innerHTML='<span>Approved: <strong>'+mins(data.approved_minutes)+'</strong></span>'+
      '<span>Reserved: <strong>'+mins(data.reserved_minutes)+'</strong></span>'+
      '<span>Used: <strong>'+mins(data.used_minutes)+'</strong></span>'+
      '<span>Available: <strong>'+mins(data.available_minutes)+'</strong></span>';
    set('offset-held',data.held_dates.length+' date(s) with evidence held for review. '+(data.stale_minutes?mins(data.stale_minutes)+' approved credit held from new reservations due to changed evidence or criteria. ':'')+(data.sufficient_approved?'Approved available balance can cover the proposed offset.':'Approved available balance does not cover the proposed offset.'));
    setHtmlIfChanged(node('offset-history'),data.history.length?data.history.map(t=>'<tr><td>'+esc(t.offset_date)+'</td><td>'+mins(t.minutes)+'</td><td><span class="offset-state" data-state="'+esc(t.state)+'">'+esc(t.state)+'</span></td><td>'+esc(t.reference)+(t.decision_reference?'<small class="offset-logout">'+esc(t.decision_reference)+'</small>':'')+'</td><td>'+(session.role==='admin'&&t.state==='reserved'?'<button class="button outline" data-offset-decision="used" data-offset-id="'+t.id+'" type="button" '+(t.offset_date>dateNow()?'disabled':'')+'>Mark used</button> <button class="button outline" data-offset-decision="released" data-offset-id="'+t.id+'" type="button">Release</button>':'—')+'</td></tr>').join(''):'<tr><td colspan="5" class="table-empty">No recorded offsets.</td></tr>');
    syncActionButtons();
  }
  function syncActionButtons(){
    const ref=node('offset-reference').value.trim().length>=3;
    node('offset-approve').disabled=!result||!ref||!result.records.length;
    node('offset-reserve').disabled=!result||!ref||!result.sufficient_approved;
  }
  async function runAssessment(){
    if(!offsetCode||!node('offset-form').reportValidity())return;
    const serial=++generation,owner=session,policy=readPolicy(),button=node('offset-check');
    invalidateAssessment();button.disabled=true;
    const feedback=beginActionFeedback('offset-check','Assessing…','Assessed');
    try{
      const data=await api('/api/attendance/offset/assessment',{method:'POST',body:JSON.stringify(policy)});
      if(!assessmentCurrent(serial,owner))return;
      await feedback.success();
      if(!assessmentCurrent(serial,owner))return;
      feedback.reset();renderAssessment(data);node('offset-preview').focus({preventScroll:true});
    }catch(e){if(assessmentCurrent(serial,owner))showOffsetError(e.message);}
    finally{feedback.reset();button.disabled=false;}
  }
  async function recordOffset(kind){
    if(!result||session?.role!=='admin')return;
    const button=node('offset-'+kind),reference=node('offset-reference').value.trim(),owner=session,serial=++generation;
    if(reference.length<3)return;
    if(!window.confirm(kind==='approve'?'Record qualifying credits as approved using the written HR approval reference?':'Reserve the proposed offset against approved unused credits?'))return;
    node('offset-error').hidden=true;button.disabled=true;node('offset-dialog').setAttribute('aria-busy','true');
    const feedback=beginActionFeedback('offset-'+kind,'Recording…','Recorded');
    try{
      const data=await api('/api/attendance/offset/'+kind,{method:'POST',body:JSON.stringify({assessment:result.policy,assessment_token:result.assessment_token,reference})});
      if(!assessmentCurrent(serial,owner))return;renderAssessment(data);await feedback.success();toast(kind==='approve'?'Approved credits recorded.':'Offset reserved.');
    }catch(e){if(assessmentCurrent(serial,owner))showOffsetError(e.message);}
    finally{feedback.reset();node('offset-dialog').removeAttribute('aria-busy');syncActionButtons();}
  }
  async function decideOffset(button){
    const reference=node('offset-reference').value.trim();
    if(reference.length<3){showOffsetError('Enter the written decision/reference in HR record.');node('offset-reference').focus();return;}
    if(!window.confirm(button.dataset.offsetDecision==='used'?'Confirm that the offset was actually utilized?':'Release this reserved credit back to available balance?'))return;
    button.disabled=true;
    try{await api('/api/attendance/offset/transactions/'+button.dataset.offsetId,{method:'POST',body:JSON.stringify({decision:button.dataset.offsetDecision,reference})});await runAssessment();}
    catch(e){showOffsetError(e.message);button.disabled=false;}
  }
  function clearReport(){if(reportUrl)URL.revokeObjectURL(reportUrl);reportUrl=null;reportBlob=null;node('offset-preview-download').disabled=true;node('offset-report-frame').removeAttribute('src');}
  function download(blob,name){
    const url=URL.createObjectURL(blob),link=document.createElement('a');
    link.href=url;link.download=name;document.body.append(link);link.click();link.remove();setTimeout(()=>URL.revokeObjectURL(url),1000);
  }
  async function generate(format,preview=false,refresh=false){
    if(!result)return;const owner=session,serial=generation;
    const id=refresh?'offset-preview-refresh':preview?'offset-preview':'offset-'+format,button=node(id);button.disabled=true;
    node('offset-report-error').hidden=true;
    const signatories={prepared_by:node('offset-prepared').value,reviewed_by:node('offset-reviewed').value};
    const feedback=beginActionFeedback(id,'Preparing…','Ready');
    try{
      const response=await fetch('/api/attendance/offset/report/'+format,{
        method:'POST',credentials:'same-origin',headers:{'Content-Type':'application/json','X-CSRF-Token':session.csrf},
        body:JSON.stringify({assessment:result.policy,assessment_token:result.assessment_token,...signatories})});
      if(!response.ok){const error=await response.json().catch(()=>({}));throw new Error(typeof error.detail==='string'?error.detail:'Report generation failed.');}
      const blob=await response.blob();
      if(!assessmentCurrent(serial,owner)||(refresh&&!node('offset-report-dialog').open))return;
      if(preview){clearReport();reportBlob=blob;reportUrl=URL.createObjectURL(blob);node('offset-report-frame').src=reportUrl;node('offset-preview-download').disabled=node('offset-prepared').value!==signatories.prepared_by||node('offset-reviewed').value!==signatories.reviewed_by;if(!node('offset-report-dialog').open)node('offset-report-dialog').showModal();}
      else download(blob,'Overtime-and-Offset-Assessment.'+format);
      await feedback.success();
    }catch(e){if(assessmentCurrent(serial,owner)){if(node('offset-report-dialog').open){set('offset-report-error',e.message);node('offset-report-error').hidden=false;}else showOffsetError(e.message);}}
    finally{feedback.reset();button.disabled=false;}
  }
  node('offset-assessment-open').addEventListener('click',()=>openAssessment(selectedEmployee,selectedName));
  node('offset-form').addEventListener('submit',e=>{e.preventDefault();runAssessment();});
  node('offset-form').addEventListener('input',()=>{generation++;invalidateAssessment();});
  // Shared calendars commit using change, not a native input event.
  node('offset-form').addEventListener('change',e=>{if(e.target.type==='date'){generation++;invalidateAssessment();}});
  node('offset-reference').addEventListener('input',syncActionButtons);
  node('offset-approve').addEventListener('click',()=>recordOffset('approve'));
  node('offset-reserve').addEventListener('click',()=>recordOffset('reserve'));
  node('offset-history').addEventListener('click',e=>{const b=e.target.closest('[data-offset-decision]');if(b)decideOffset(b);});
  node('offset-preview').addEventListener('click',()=>generate('pdf',true));
  node('offset-edit').addEventListener('click',()=>{generation++;invalidateAssessment();node('offset-start').focus();});
  node('offset-preview-refresh').addEventListener('click',()=>generate('pdf',true,true));
  node('offset-docx').addEventListener('click',()=>generate('docx'));
  for(const id of ['offset-prepared','offset-reviewed'])node(id).addEventListener('input',()=>{node('offset-preview-download').disabled=true;});
  node('offset-preview-download').addEventListener('click',()=>{if(reportBlob&&!node('offset-preview-download').disabled)download(reportBlob,'Overtime-and-Offset-Assessment.pdf');});
  document.querySelectorAll('[data-insight-close]').forEach(b=>b.addEventListener('click',()=>{const dialog=node(b.dataset.insightClose);if(!dialog.hasAttribute('aria-busy'))dialog.close();}));
  node('offset-dialog').addEventListener('close',()=>{window.NcscLeave?.closeSharedPickers();generation++;invalidateAssessment();});
  node('offset-dialog').addEventListener('cancel',e=>{if(node('offset-dialog').hasAttribute('aria-busy'))e.preventDefault();});
  node('offset-report-dialog').addEventListener('close',clearReport);

  // Assistant: local selection and source citations; no changes to financial
  // or attendance data, and no model-produced HTML or arbitrary SQL.
  function appendMessage(type,text,sources=[],routing='',policy=null){
    const host=node('assistant-messages'),article=document.createElement('article');
    article.className='assistant-'+type;const p=document.createElement('p');p.textContent=text;article.append(p);
    if(sources.length){const s=document.createElement('small');s.textContent='Sources: '+sources.join(' · ');article.append(s);}
    if(routing){const s=document.createElement('small');s.textContent=routing;article.append(s);}
    if(policy){
      const b=document.createElement('button');b.type='button';b.className='button outline';b.textContent='Open assessment / report';
      b.addEventListener('click',()=>{const option=Array.from(node('assistant-employee').options).find(v=>v.value===policy.employee_code);closeAssistant();openAssessment(policy.employee_code,option?.textContent||'Selected employee',policy);});
      article.append(b);
    }
    host.append(article);while(host.children.length>40)host.firstElementChild.remove();host.scrollTop=host.scrollHeight;
  }
  function closeAssistant(){node('records-assistant').hidden=true;node('records-assistant-toggle').setAttribute('aria-expanded','false');}
  async function openAssistant(){
    if(!session)return;const owner=session;
    node('records-assistant').hidden=false;node('records-assistant-toggle').setAttribute('aria-expanded','true');
    const period=periodDefaults(currentPage==='employees'&&selectedEmployee?node('detail-month').value:currentMonth());
    if(!node('assistant-start').value){node('assistant-start').value=period.start;node('assistant-end').value=period.end;}
    try{
      const data=await api('/api/attendance/assessment/employees');
      if(session!==owner||node('records-assistant').hidden)return;
      const selected=selectedEmployee||node('assistant-employee').value;
      node('assistant-employee').innerHTML='<option value="">All employees / select employee</option>'+data.items.map(p=>'<option value="'+esc(p.employee_code)+'">'+esc(p.display_name)+'</option>').join('');
      node('assistant-employee').value=selected;
      node('assistant-remote-wrap').hidden=!data.openai_enabled;
      if(!data.openai_enabled)node('assistant-remote').checked=false;
      node('assistant-question').focus();
    }catch(e){if(session===owner)appendMessage('reply',e.message);}
  }
  async function ask(e){
    e.preventDefault();if(assistantBusy||!session)return;
    const question=node('assistant-question').value.trim();
    if(!question)return;
    const owner=session,serial=++assistantSeq;
    const payload={question,employee_code:node('assistant-employee').value||null,start_date:node('assistant-start').value,end_date:node('assistant-end').value,offset_date:node('assistant-offset-date').value||null,requested_minutes:asMinutes('assistant-offset-hours'),use_openai:!node('assistant-remote-wrap').hidden&&node('assistant-remote').checked};
    if(!payload.start_date||!payload.end_date){appendMessage('reply','Select a reporting period first.');return;}
    if(payload.use_openai&&!window.confirm('Send the typed question, after local name/number redaction, to OpenAI for intent classification? No employee database rows will be sent. Do not send confidential details.'))return;
    node('assistant-remote').checked=false;
    assistantBusy=true;node('assistant-send').disabled=true;node('assistant-question').value='';appendMessage('question',question);
    const status=document.createElement('p');status.className='assistant-loading';status.textContent='Checking records…';node('assistant-messages').append(status);
    try{
      const d=await api('/api/records-assistant',{method:'POST',body:JSON.stringify(payload)});
      if(owner===session&&serial===assistantSeq)appendMessage('reply',d.answer,d.sources||[],d.routing,d.report_assessment);
    }catch(err){if(owner===session&&serial===assistantSeq)appendMessage('reply',err.message);}
    finally{status.remove();if(serial===assistantSeq){assistantBusy=false;node('assistant-send').disabled=false;}}
  }
  node('records-assistant-toggle').addEventListener('click',()=>node('records-assistant').hidden?openAssistant():closeAssistant());
  node('assistant-close').addEventListener('click',closeAssistant);
  node('assistant-form').addEventListener('submit',ask);
  window.NcscInsights={reset,enable,navigation,renderBiometric,deviceError,updateInternship};
})();
