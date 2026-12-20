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
  let generation=0,offsetCode=null,offsetName='',result=null,reportBlob=null,internJob=null,internCode=null,internStamp=0,assistantBusy=false,assistantSeq=0;
  let assistantAvailable=false,assistantConversation=null,assistantAbort=null,assistantNeedsTranscript=false;
  const conversationKey=()=>session?.username?'ncsc.aria.conversation.'+session.username:null;
  function rememberConversation(){
    try{const key=conversationKey();if(key){if(assistantConversation)sessionStorage.setItem(key,assistantConversation);else sessionStorage.removeItem(key);}}catch(_){}
  }
  function restoreConversationToken(){
    try{const key=conversationKey(),token=key&&sessionStorage.getItem(key);if(token&&/^[a-f0-9]{32}$/.test(token)){assistantConversation=token;assistantNeedsTranscript=true;}}catch(_){}
  }
  const set=(id,value)=>setTextIfChanged(node(id),String(value??'—'));
  const setStatus=(id,value,tone='')=>{set(id,value);node(id).dataset.tone=tone;};
  function reset(){
    generation++;assistantSeq++;offsetCode=null;result=null;internJob=null;internCode=null;
    node('internship-progress').hidden=true;
    for(const id of ['offset-dialog','offset-report-dialog'])if(node(id).open)node(id).close();
    clearReport();
    node('records-assistant').hidden=true;node('records-assistant-toggle').hidden=true;
    node('records-assistant-toggle').setAttribute('aria-expanded','false');
    assistantAvailable=false;newAssistantChat(false);
    setAssistantStatus('Connecting…');
  }
  function enable(){node('records-assistant-toggle').hidden=false;restoreConversationToken();}
  function navigation(){
    if(currentPage!=='employees'){node('internship-progress').hidden=true;internCode=null;internStamp=0;}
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
    if(!assessed)node('offset-qualifying').hidden=true;
  }
  function invalidateAssessment(){result=null;showOffsetView(false);node('offset-error').hidden=true;}
  function readPolicy(){return {employee_code:offsetCode,start_date:node('offset-start').value,end_date:node('offset-end').value,offset_date:node('offset-date').value,
    requested_minutes:asMinutes('offset-hours'),min_rendered_minutes:asMinutes('offset-min-rendered'),min_after_minutes:asMinutes('offset-min-after')};}
  function openAssessment(code,name,policy=null,{assess=Boolean(policy)}={}){
    if(!session||!code)return;
    generation++;offsetCode=code;offsetName=name||'Selected employee';set('offset-person',offsetName);
    const period=periodDefaults(currentPage==='employees'&&selectedEmployee?node('detail-month').value:currentMonth());
    node('offset-start').value=policy?.start_date||period.start;node('offset-end').value=policy?.end_date||period.end;
    node('offset-date').value=policy?.offset_date||nextDate(period.end);node('offset-hours').value=(policy?.requested_minutes||480)/60;
    node('offset-min-rendered').value=(policy?.min_rendered_minutes||600)/60;node('offset-min-after').value=(policy?.min_after_minutes||120)/60;
    for(const id of signatoryFields)node(id).value='';node('offset-download-format').value='pdf';updateReportDownloadLabel();
    invalidateAssessment();
    window.NcscLeave?.refreshSharedPickers();
    if(!node('offset-dialog').open)node('offset-dialog').showModal();
    if(assess)return runAssessment();
  }
  function showOffsetError(message){set('offset-error',message);node('offset-error').hidden=false;}
  function assessmentCurrent(serial,owner){return serial===generation&&owner===session&&node('offset-dialog').open;}
  function renderAssessment(data){
    result=data;showOffsetView(true);
    const diff=data.remaining_assessment_minutes;
    node('offset-summary').innerHTML='<div><small>Qualifying overtime</small><strong>'+mins(data.recorded_minutes)+'</strong></div>'+
      '<div><small>Requested offset</small><strong>'+mins(data.policy.requested_minutes)+'</strong></div>';
    const verdict=node('offset-verdict');
    verdict.dataset.tone=diff>=0?'positive':'negative';
    const days=data.records.length;
    const reason=days===0?'No verified workdays meet both minimums.':days===1?'1 verified workday meets both minimums.':days+' verified workdays meet both minimums.';
    verdict.innerHTML='<div class="offset-verdict-main"><strong>'+(diff>=0?'Sufficient overtime':'Insufficient overtime')+'</strong>'+
      '<span>'+mins(diff)+(diff>=0?' remaining':' short')+'</span></div><p>'+reason+'</p>';
    // The table uses the identical qualifying records as the report and total.
    const dateFormat=new Intl.DateTimeFormat('en-US',{month:'short',day:'numeric',year:'numeric',timeZone:'UTC'});
    node('offset-qualifying').hidden=!days;
    setHtmlIfChanged(node('offset-records'),data.records.map(r=>'<tr><td class="date-cell">'+esc(dateFormat.format(new Date(r.date+'T00:00:00Z')))+'</td><td>'+mins(r.rendered_minutes)+'</td><td class="insight-positive">'+mins(r.after_minutes)+'</td></tr>').join(''));
    node('offset-qualifying-scroll').scrollTop=0;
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
  // The report uses the same PDF-page workspace as Leave Management. Retain
  // the exact PDF snapshot for download; print requests must match its version.
  const reportDialog=node('offset-report-dialog'),reportStage=node('offset-report-stage'),reportPages=node('offset-report-pages');
  const reportLoading=node('offset-report-loading'),reportZoom=node('offset-report-zoom');
  const reportWidth=210/25.4*96,reportHeight=297/25.4*96;
  let reportEpoch=0,reportData=null,reportRequest=null,reportAbort=null,reportFrame=null,reportBusy=false,reportScale=.75,reportFit=.75;
  const signatoryFields=['offset-prepared','offset-prepared-position','offset-reviewed','offset-reviewed-position'];
  function reportSignatories(){return {prepared_by:node('offset-prepared').value,prepared_position:node('offset-prepared-position').value,reviewed_by:node('offset-reviewed').value,reviewed_position:node('offset-reviewed-position').value};}
  function reportControls(){
    const signs=reportSignatories(),ready=!!reportBlob&&!!reportData&&reportDialog.open;
    const current=ready&&Object.keys(signs).every(key=>reportRequest[key]===signs[key]);
    for(const id of ['offset-report-print','offset-preview-download'])node(id).disabled=!current||reportBusy;
    for(const id of ['offset-report-zoom-in','offset-report-zoom-out','offset-report-zoom-fit'])node(id).disabled=!ready;
    for(const id of signatoryFields)node(id).disabled=reportBusy;
    node('offset-download-format').disabled=reportBusy||!ready;
    node('offset-preview-refresh').disabled=reportBusy||current;
  }
  function reportError(message){set('offset-report-error',message||'');node('offset-report-error').hidden=!message;}
  function clearReport(){
    reportEpoch++;reportAbort?.abort();reportAbort=null;reportFrame?.remove();reportFrame=null;
    reportBlob=null;reportData=null;reportRequest=null;reportBusy=false;
    reportPages.replaceChildren();reportPages.hidden=true;reportZoom.hidden=true;reportDialog.classList.remove('is-loading');
    node('offset-report-print').setAttribute('aria-busy','false');reportControls();
  }
  function download(blob,name){
    const url=URL.createObjectURL(blob),link=document.createElement('a');
    link.href=url;link.download=name;document.body.append(link);link.click();link.remove();setTimeout(()=>URL.revokeObjectURL(url),1000);
  }
  function offsetReportCurrent(epoch,serial,owner){return epoch===reportEpoch&&reportDialog.open&&assessmentCurrent(serial,owner);}
  function applyOffsetReportZoom(){
    if(!reportData||!reportDialog.open)return;
    if(reportScale===null){
      const style=getComputedStyle(reportStage),px=v=>parseFloat(v)||0;
      const w=reportStage.clientWidth-px(style.paddingLeft)-px(style.paddingRight),h=reportStage.clientHeight-px(style.paddingTop)-px(style.paddingBottom);
      if(w>0&&h>0)reportFit=Math.max(.12,Math.min(w/reportWidth,h/reportHeight,1));
    }
    const scale=reportScale??reportFit;
    for(const img of reportPages.children){img.style.width=Math.round(reportWidth*scale)+'px';img.style.height=Math.round(reportHeight*scale)+'px';}
    set('offset-report-zoom-value',Math.round(scale*100)+'%');
    node('offset-report-zoom-fit').setAttribute('aria-pressed',String(reportScale===null));
  }
  node('offset-report-zoom-out').addEventListener('click',()=>{reportScale=Math.max(.12,(reportScale??reportFit)-.15);applyOffsetReportZoom();});
  node('offset-report-zoom-in').addEventListener('click',()=>{reportScale=Math.min(2,(reportScale??reportFit)+.15);applyOffsetReportZoom();});
  node('offset-report-zoom-fit').addEventListener('click',()=>{reportScale=null;applyOffsetReportZoom();});
  if(typeof ResizeObserver!=='undefined')new ResizeObserver(()=>{if(reportScale===null)applyOffsetReportZoom();}).observe(reportStage);
  async function offsetReportFetch(format,payload,signal){
    const response=await fetch('/api/attendance/offset/report/'+format,{
      method:'POST',credentials:'same-origin',cache:'no-store',signal,
      headers:{'Content-Type':'application/json','X-CSRF-Token':session.csrf},body:JSON.stringify(payload)});
    if(!response.ok){const error=await response.json().catch(()=>({}));throw new Error(typeof error.detail==='string'?error.detail:'Report generation failed.');}
    return response;
  }
  async function loadOffsetReport(){
    if(!result||reportBusy)return;
    const payload={assessment:result.policy,assessment_token:result.assessment_token,...reportSignatories()};
    const serial=generation,owner=session;clearReport();const epoch=reportEpoch;
    reportRequest=payload;reportScale=.75;reportFit=.75;
    const formatter=new Intl.DateTimeFormat('en-US',{month:'short',day:'numeric',year:'numeric',timeZone:'UTC'});
    const date=value=>formatter.format(new Date(value+'T00:00:00Z'));
    set('offset-report-period',date(payload.assessment.start_date)+' – '+date(payload.assessment.end_date));
    reportError('');node('offset-report-retry').hidden=true;
    reportLoading.replaceChildren(document.createElement('span'),document.createTextNode('Preparing document…'));reportLoading.hidden=false;
    reportDialog.classList.add('is-loading');if(!reportDialog.open)reportDialog.showModal();
    reportBusy=true;reportAbort=new AbortController();reportControls();
    try{
      const response=await offsetReportFetch('preview',payload,reportAbort.signal),data=await response.json();
      if(!offsetReportCurrent(epoch,serial,owner))return;
      if(!Array.isArray(data.previews)||!data.previews.length||!data.pdf||!data.version)throw Error('The report could not be prepared.');
      const bytes=Uint8Array.from(atob(data.pdf),ch=>ch.charCodeAt(0));
      reportBlob=new Blob([bytes],{type:'application/pdf'});reportData=data;
      reportPages.replaceChildren(...data.previews.map((page,i)=>{const img=document.createElement('img');img.alt='Report page '+(i+1);img.src='data:image/png;base64,'+page;return img;}));
      reportPages.hidden=false;reportLoading.hidden=true;reportZoom.hidden=false;
      reportDialog.classList.remove('is-loading');
      reportStage.scrollTop=reportStage.scrollLeft=0;applyOffsetReportZoom();requestAnimationFrame(applyOffsetReportZoom);
    }catch(e){if(offsetReportCurrent(epoch,serial,owner)){
      reportDialog.classList.remove('is-loading');reportLoading.textContent='Document preview unavailable';reportError(e.message);node('offset-report-retry').hidden=false;
    }}finally{if(epoch===reportEpoch){reportBusy=false;reportAbort=null;reportControls();}}
  }
  async function exportOffsetReport(format){
    if(!reportData||reportBusy||node(format==='print'?'offset-report-print':'offset-preview-download').disabled)return;
    const epoch=reportEpoch,serial=generation,owner=session,version=reportData.version;
    reportBusy=true;reportAbort=new AbortController();reportControls();reportError('');
    if(format==='print')node('offset-report-print').setAttribute('aria-busy','true');
    try{
      const response=await offsetReportFetch(format,{...reportRequest,preview_version:version},reportAbort.signal);
      if(format==='docx'){
        const blob=await response.blob();if(offsetReportCurrent(epoch,serial,owner))download(blob,'Overtime-and-Offset-Assessment.docx');
      }else{
        const fresh=await response.json();if(!offsetReportCurrent(epoch,serial,owner))return;
        if(fresh.version!==version||fresh.previews?.length!==reportData.previews.length)throw Error('The report changed. Update the preview before printing.');
        const frame=document.createElement('iframe');reportFrame=frame;frame.className='aja-print-frame';frame.title='Printable offset report';frame.setAttribute('aria-hidden','true');frame.tabIndex=-1;document.body.append(frame);
        const doc=frame.contentDocument;doc.open();
        doc.write('<!doctype html><html><head><meta charset="utf-8"><title>Overtime and Offset Assessment Report</title><style>@page{size:210mm 297mm;margin:0}html,body{margin:0;padding:0;width:210mm;background:#fff}img{display:block;width:210mm;height:297mm;object-fit:contain;break-inside:avoid;break-after:page;page-break-after:always}img:last-child{break-after:auto;page-break-after:auto}</style></head><body></body></html>');doc.close();
        const images=fresh.previews.map(page=>{const img=doc.createElement('img');img.src='data:image/png;base64,'+page;doc.body.append(img);return img;});
        await Promise.all(images.map(img=>img.decode()));
        if(!offsetReportCurrent(epoch,serial,owner))return;
        frame.contentWindow.focus();frame.contentWindow.print();
      }
    }catch(e){if(offsetReportCurrent(epoch,serial,owner))reportError(e.message);}
    finally{if(epoch===reportEpoch){reportFrame?.remove();reportFrame=null;reportBusy=false;reportAbort=null;node('offset-report-print').setAttribute('aria-busy','false');reportControls();}}
  }
  node('offset-assessment-open').addEventListener('click',()=>openAssessment(selectedEmployee,selectedName));
  node('offset-form').addEventListener('submit',e=>{e.preventDefault();runAssessment();});
  node('offset-form').addEventListener('input',()=>{generation++;invalidateAssessment();});
  // Shared calendars commit using change, not a native input event.
  node('offset-form').addEventListener('change',e=>{if(e.target.type==='date'){generation++;invalidateAssessment();}});
  node('offset-preview').addEventListener('click',loadOffsetReport);
  node('offset-edit').addEventListener('click',()=>{generation++;invalidateAssessment();node('offset-start').focus();});
  node('offset-preview-refresh').addEventListener('click',loadOffsetReport);
  node('offset-report-retry').addEventListener('click',loadOffsetReport);
  node('offset-report-print').addEventListener('click',()=>exportOffsetReport('print'));
  for(const id of signatoryFields)node(id).addEventListener('input',reportControls);
  function updateReportDownloadLabel(){
    const label=node('offset-download-format').value==='docx'?'Word':'PDF',button=node('offset-preview-download');
    set('offset-download-label','Download '+label);button.setAttribute('aria-label','Download Overtime and Offset Assessment Report as '+label);button.title='Download '+label;
  }
  node('offset-download-format').addEventListener('change',updateReportDownloadLabel);
  node('offset-preview-download').addEventListener('click',()=>{
    if(!reportBlob||node('offset-preview-download').disabled)return;
    if(node('offset-download-format').value==='docx')void exportOffsetReport('docx');
    else download(reportBlob,'Overtime-and-Offset-Assessment.pdf');
  });
  document.querySelectorAll('[data-insight-close]').forEach(b=>b.addEventListener('click',()=>{const dialog=node(b.dataset.insightClose);if(!dialog.hasAttribute('aria-busy'))dialog.close();}));
  node('offset-dialog').addEventListener('close',()=>{window.NcscLeave?.closeSharedPickers();generation++;invalidateAssessment();});
  node('offset-dialog').addEventListener('cancel',e=>{if(node('offset-dialog').hasAttribute('aria-busy'))e.preventDefault();});
  reportDialog.addEventListener('close',()=>{if(!reportDialog.open)clearReport();});

  // General AI chat. Server owns the conversation and executes any records tools locally.
  function syncAssistantInput(){
    const input=node('assistant-question');
    if(input.style){input.style.height='auto';input.style.height=Math.min(132,Math.max(24,input.scrollHeight))+'px';}
    node('assistant-send').disabled=!assistantAvailable||assistantBusy||!input.value.trim();
  }
  function assistantGreeting(){
    const hour=Number(new Intl.DateTimeFormat('en-GB',{timeZone:'Asia/Manila',hour:'numeric',hourCycle:'h23'}).format(new Date()));
    return hour<12?'Good morning':hour<18?'Good afternoon':'Good evening';
  }
  function showAssistantGreeting(){
    const host=node('assistant-messages'),banner=node('assistant-reopen-greeting'),greeting=assistantGreeting();
    let welcome=host.querySelector('.assistant-welcome');
    if(welcome||!host.children.length){
      banner.hidden=true;
      if(!welcome){welcome=document.createElement('div');welcome.className='assistant-welcome';host.append(welcome);}
      const title=document.createElement('strong');title.textContent=greeting+'!';
      const p=document.createElement('p');p.textContent='I’m ARIA, your administrative assistant. What can I help you with today?';
      welcome.replaceChildren(title,p);
    }else{
      banner.textContent=greeting+'! Welcome back.';
      banner.hidden=false;
    }
  }
  function setAssistantStatus(text,tone=''){set('assistant-status',text);node('assistant-status').dataset.tone=tone;}
  function chatInline(host,text){
    // Only text nodes and an allowlist of presentation elements; no HTML execution.
    const pattern=/(`[^`\n]+`|\*\*[^*\n]+\*\*|__[^_\n]+__|\*[^*\n]+\*|(?<!\w)_[^_\n]+_(?!\w))/g;
    for(const part of String(text).split(pattern)){
      if(!part)continue;
      let tag=null,value=part;
      if((part.startsWith('**')&&part.endsWith('**')||part.startsWith('__')&&part.endsWith('__'))&&part.length>4){tag='strong';value=part.slice(2,-2);}
      else if(part.startsWith('`')&&part.endsWith('`')&&part.length>2){tag='code';value=part.slice(1,-1);}
      else if((part.startsWith('*')&&part.endsWith('*')||part.startsWith('_')&&part.endsWith('_'))&&part.length>2){tag='em';value=part.slice(1,-1);}
      if(tag){const el=document.createElement(tag);el.textContent=value;host.append(el);}
      else host.append(document.createTextNode(part));
    }
  }
  function splitChatTable(line){
    // Markdown cells can contain an escaped vertical bar.
    let value='',cells=[],escaped=false;
    for(const char of line.trim().replace(/^\|/,'').replace(/\|$/,'')){
      if(escaped){value+=char;escaped=false;}
      else if(char==='\\'){escaped=true;}
      else if(char==='|'){cells.push(value.trim());value='';}
      else value+=char;
    }
    cells.push((value+(escaped?'\\':'')).trim());
    return cells;
  }
  function renderChatText(text,formatted=true){
    const body=document.createElement('div');body.className='assistant-text';
    if(!formatted){const p=document.createElement('p');p.textContent=text;body.append(p);return body;}
    let paragraph=null,list=null,listKind=null,codeBlock=null;
    const lines=String(text).replace(/\r\n?/g,'\n').split('\n');
    for(let i=0;i<lines.length;i++){
      const line=lines[i];
      if(/^\s*`{3}/.test(line)){
        if(codeBlock){codeBlock=null;}
        else{const pre=document.createElement('pre');codeBlock=document.createElement('code');pre.append(codeBlock);body.append(pre);}
        paragraph=list=listKind=null;continue;
      }
      if(codeBlock){codeBlock.textContent+=(codeBlock.textContent?'\n':'')+line;continue;}
      if(!line.trim()){paragraph=list=listKind=null;continue;}
      if(line.includes('|')&&i+1<lines.length&&lines[i+1].includes('|')){
        const headers=splitChatTable(line),separator=splitChatTable(lines[i+1]);
        if(headers.length>=2&&headers.length<=12&&headers.length===separator.length&&separator.every(cell=>/^:?-{3,}:?$/.test(cell))){
          paragraph=list=listKind=null;
          const wrap=document.createElement('div');wrap.className='assistant-table-wrap';wrap.setAttribute('tabindex','0');wrap.setAttribute('role','region');wrap.setAttribute('aria-label','Record comparison');
          const table=document.createElement('table'),thead=document.createElement('thead'),tbody=document.createElement('tbody'),head=document.createElement('tr');
          for(const label of headers){const th=document.createElement('th');th.setAttribute('scope','col');chatInline(th,label);head.append(th);}
          thead.append(head);table.append(thead,tbody);wrap.append(table);body.append(wrap);i++;
          while(i+1<lines.length&&lines[i+1].includes('|')){
            const cells=splitChatTable(lines[i+1]);
            if(cells.length!==headers.length)break;
            const row=document.createElement('tr');
            for(const value of cells){const td=document.createElement('td');chatInline(td,value);row.append(td);}
            tbody.append(row);i++;
          }
          continue;
        }
      }
      const heading=line.match(/^\s*#{1,6}\s+(.+)$/);
      const item=line.match(/^\s*(?:(\d+)[.)]|[-*+])\s+(.+)$/);
      if(heading){paragraph=list=listKind=null;const h=document.createElement('h3');chatInline(h,heading[1]);body.append(h);continue;}
      if(/^\s*(?:-{3,}|\*{3,})\s*$/.test(line)){paragraph=list=listKind=null;body.append(document.createElement('hr'));continue;}
      if(item){
        paragraph=null;const kind=item[1]?'ol':'ul';
        if(!list||listKind!==kind){list=document.createElement(kind);listKind=kind;body.append(list);}
        const li=document.createElement('li');chatInline(li,item[2]);list.append(li);continue;
      }
      if(/^\s*>\s+/.test(line)){
        paragraph=list=listKind=null;const quote=document.createElement('blockquote');chatInline(quote,line.replace(/^\s*>\s+/,''));body.append(quote);continue;
      }
      list=listKind=null;
      if(!paragraph){paragraph=document.createElement('p');body.append(paragraph);}
      else paragraph.append(document.createTextNode('\n'));
      chatInline(paragraph,line);
    }
    return body;
  }
  function appendMessage(type,text,sources=[],policy=null,person=null){
    const host=node('assistant-messages'),article=document.createElement('article');
    host.querySelector('.assistant-welcome')?.remove();
    article.className='assistant-'+type;
    if(type==='reply'){
      const identity=document.createElement('div');identity.className='assistant-reply-identity';
      const avatar=document.createElement('span');avatar.className='aria-avatar';avatar.setAttribute('aria-hidden','true');
      const name=document.createElement('strong');name.textContent='ARIA';identity.append(avatar,name);article.append(identity);
    }
    article.append(renderChatText(text,type==='reply'));
    if(sources.length){const source=document.createElement('small');source.className='assistant-source';source.textContent=(sources.length===1?'Source: ':'Sources: ')+sources.map(s=>String(s).replace(/\s*[·•]\s*/g,' — ')).join('; ');article.append(source);}
    if(policy){
      const b=document.createElement('button');b.type='button';b.className='button outline';b.textContent='Open assessment / report';
      b.addEventListener('click',()=>{closeAssistant();openAssessment(policy.employee_code,person||(selectedEmployee===policy.employee_code?selectedName:'Selected employee'),policy);});
      article.append(b);
    }
    host.append(article);while(host.children.length>40)host.firstElementChild.remove();host.scrollTop=host.scrollHeight;
  }
  function newAssistantChat(focus=true){
    assistantSeq++;assistantAbort?.abort();assistantAbort=null;assistantBusy=false;assistantConversation=null;assistantNeedsTranscript=false;rememberConversation();
    node('assistant-question').value='';node('assistant-messages').replaceChildren();
    showAssistantGreeting();syncAssistantInput();
    if(focus)node('assistant-question').focus();
  }
  function closeAssistant(){node('records-assistant').hidden=true;node('records-assistant-toggle').setAttribute('aria-expanded','false');}
  async function openAssistant(){
    if(!session)return;const owner=session;
    node('records-assistant').hidden=false;node('records-assistant-toggle').setAttribute('aria-expanded','true');
    showAssistantGreeting();
    assistantAvailable=false;syncAssistantInput();setAssistantStatus('Connecting…');node('assistant-question').focus();
    try{
      if(assistantNeedsTranscript&&assistantConversation){
        const token=assistantConversation,serial=assistantSeq;
        try{
          const saved=await api('/api/records-assistant/conversation/'+encodeURIComponent(token));
          if(session===owner&&serial===assistantSeq&&assistantConversation===token){
            node('assistant-messages').replaceChildren();
            for(const message of saved.messages||[])appendMessage(message.role==='user'?'question':'reply',message.content,message.sources||[],message.report_assessment,message.report_employee_name);
            assistantNeedsTranscript=false;showAssistantGreeting();
          }
        }catch(err){
          if(session===owner&&serial===assistantSeq&&assistantConversation===token){
            if(/conversation unavailable/i.test(err.message)){assistantConversation=null;assistantNeedsTranscript=false;rememberConversation();}
            else throw err;
          }
        }
      }
      const data=await api('/api/records-assistant/status');
      if(session!==owner)return;
      assistantAvailable=Boolean(data.available);
      const states={
        disabled:['Setup required','Enable ARIA in the website’s .env configuration, then restart the website.'],
        invalid_model:['Model configuration required','Choose a supported local Qwen3 model in the website configuration.'],
        offline:['ARIA unavailable','Open Ollama on the website computer, then close and reopen ARIA to reconnect.'],
        model_missing:['Model not installed','Run ollama pull '+(data.model||'qwen3:1.7b')+' on the website computer, then reopen ARIA.'],
        unauthorized:['Administrator access required','ARIA is available to authorized administrators only.']
      };
      const state=states[data.state]||states[data.authorized?'disabled':'unauthorized'];
      setAssistantStatus(assistantAvailable?'':state[0],assistantAvailable?'ready':'warn');
      node('assistant-messages').querySelector('.assistant-connection')?.remove();
      if(!assistantAvailable){
        const help=document.createElement('p');help.className='assistant-connection';help.textContent=state[1];node('assistant-messages').append(help);
      }
    }catch(e){if(session===owner){assistantAvailable=false;setAssistantStatus('Connection unavailable','warn');appendMessage('error',e.message);}}
    finally{if(session===owner)syncAssistantInput();}
  }
  async function ask(e){
    e.preventDefault();if(assistantBusy||!session||!assistantAvailable)return;
    const question=node('assistant-question').value.trim();
    if(!question)return;
    const owner=session,serial=++assistantSeq;
    const payload={message:question,conversation_id:assistantConversation,
      context_employee_code:currentPage==='employees'&&selectedEmployee?selectedEmployee:null,
      context_month:currentPage==='employees'&&selectedEmployee?node('detail-month').value:null};
    node('assistant-reopen-greeting').hidden=true;
    assistantBusy=true;assistantAbort=new AbortController();node('assistant-question').value='';syncAssistantInput();appendMessage('question',question);
    const status=document.createElement('p');status.className='assistant-loading';status.textContent='ARIA is responding';node('assistant-messages').append(status);node('assistant-messages').scrollTop=node('assistant-messages').scrollHeight;
    try{
      const send=()=>api('/api/records-assistant/chat',{method:'POST',body:JSON.stringify(payload),signal:assistantAbort.signal});
      let d;
      try{d=await send();}
      catch(err){
        if(owner!==session||serial!==assistantSeq||!payload.conversation_id||!/This conversation (?:has expired|is unavailable)/i.test(err.message))throw err;
        assistantConversation=null;assistantNeedsTranscript=false;rememberConversation();payload.conversation_id=null;
        d=await send();
        if(owner===session&&serial===assistantSeq)appendMessage('reply','Previous context was unavailable after the update. I’ve started a new conversation with your latest question.');
      }
      if(owner===session&&serial===assistantSeq){status.remove();assistantConversation=d.conversation_id;rememberConversation();appendMessage('reply',d.answer,d.sources||[],d.report_assessment,d.report_employee_name);}
    }catch(err){
      if(owner===session&&serial===assistantSeq&&err.name!=='AbortError'){
        appendMessage('error',err.message);
        // Preserve the typed message for an intentional retry, never auto-resend.
        if(!node('assistant-question').value)node('assistant-question').value=question;
      }
    }finally{status.remove();if(owner===session&&serial===assistantSeq){assistantBusy=false;assistantAbort=null;syncAssistantInput();}}
  }
  // Decorative only; each CSS animation independently picks its next location
  // at the invisible endpoint. No timers, network calls or model requests.
  function installAssistantSparkles(){
    const stars=Array.from(document.querySelectorAll('#records-assistant-toggle .aria-sparkle'));
    const colors=['#4f99e9','#19b5a4','#9772db','#e4a73b','#e779ad','#32b5d9'];
    const phase=Math.random()*Math.PI*2,colorOffset=Math.floor(Math.random()*colors.length);
    stars.forEach((star,index)=>{
      let cycle=0;
      const relocate=()=>{
        const sector=(index+cycle*5)%stars.length;
        const angle=phase+(sector+Math.random())*Math.PI*2/stars.length;
        const x=Math.cos(angle),y=Math.sin(angle),radius=(32+Math.random()*6)/Math.max(Math.abs(x),Math.abs(y));
        const prop=(key,value)=>star.style.setProperty(key,value);
        prop('--spark-x',(x*radius).toFixed(1)+'px');
        prop('--spark-y',(y*radius).toFixed(1)+'px');
        prop('--spark-size',(7+Math.random()*7).toFixed(1)+'px');
        prop('--spark-dx',(x*(2+Math.random()*3)).toFixed(1)+'px');
        prop('--spark-dy',(y*(2+Math.random()*3)).toFixed(1)+'px');
        prop('--spark-color',colors[(index+cycle+colorOffset)%colors.length]);
        cycle++;
      };
      const duration=3.6+Math.random()*2.2;
      star.style.setProperty('--spark-duration',duration.toFixed(2)+'s');
      star.style.setProperty('--spark-delay',(-Math.random()*duration).toFixed(2)+'s');
      relocate();
      star.addEventListener('animationiteration',relocate);
    });
  }
  installAssistantSparkles();
  node('records-assistant-toggle').addEventListener('click',()=>node('records-assistant').hidden?openAssistant():closeAssistant());
  node('assistant-close').addEventListener('click',closeAssistant);
  node('assistant-new').addEventListener('click',()=>newAssistantChat());
  node('assistant-question').addEventListener('input',syncAssistantInput);
  node('assistant-question').addEventListener('keydown',e=>{
    if(e.key==='Enter'&&!e.shiftKey&&!e.isComposing){e.preventDefault();if(!node('assistant-send').disabled)node('assistant-form').requestSubmit();}
  });
  node('assistant-form').addEventListener('submit',ask);
  function captureNavigation(){
    if(!node('offset-dialog').open||offsetCode!==selectedEmployee)return null;
    return {policy:readPolicy(),step:reportDialog.open?'report':result?'result':'form',
      formValues:['offset-start','offset-end','offset-date','offset-hours','offset-min-rendered','offset-min-after'].map(id=>node(id).value),
      signatories:reportSignatories(),format:node('offset-download-format').value,scale:reportScale,scroll:reportStage.scrollTop};
  }
  async function restoreNavigation(saved){
    if(currentPage!=='employees'||!selectedEmployee||saved?.policy?.employee_code!==selectedEmployee)return;
    const policy=saved.policy;
    if(!['form','result','report'].includes(saved.step))return;
    // The current attendance and eligibility are always recalculated; no past token or PDF is stored.
    await openAssessment(selectedEmployee,selectedName,policy,{assess:saved.step!=='form'});
    if(currentPage!=='employees'||offsetCode!==selectedEmployee||!node('offset-dialog').open)return;
    if(saved.step==='form'&&Array.isArray(saved.formValues)){
      ['offset-start','offset-end','offset-date','offset-hours','offset-min-rendered','offset-min-after'].forEach((id,index)=>{
        if(typeof saved.formValues[index]==='string')node(id).value=saved.formValues[index].slice(0,40);
      });
      window.NcscLeave?.refreshSharedPickers();
    }
    const signs=saved.signatories||{};
    for(const [index,key] of ['prepared_by','prepared_position','reviewed_by','reviewed_position'].entries())
      node(signatoryFields[index]).value=typeof signs[key]==='string'?signs[key].slice(0,140):'';
    node('offset-download-format').value=saved.format==='docx'?'docx':'pdf';updateReportDownloadLabel();
    if(saved.step==='report'&&result){
      await loadOffsetReport();
      if(reportDialog.open&&reportData){
        if(saved.scale===null||Number.isFinite(saved.scale)){reportScale=saved.scale===null?null:Math.max(.12,Math.min(2,saved.scale));applyOffsetReportZoom();}
        reportStage.scrollTop=Number.isFinite(saved.scroll)?Math.max(0,saved.scroll):0;
      }
    }
  }
  window.NcscInsights={reset,enable,navigation,renderBiometric,deviceError,updateInternship,captureNavigation,restoreNavigation};
})();
