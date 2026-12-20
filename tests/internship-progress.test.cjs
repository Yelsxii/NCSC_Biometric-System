const {test}=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const path=require('node:path');
const vm=require('node:vm');
const root=path.join(__dirname,'..');
const html=fs.readFileSync(path.join(root,'app/index.html'),'utf8');
const source=fs.readFileSync(path.join(root,'app/static/attendance-insights.js'),'utf8');
const styles=fs.readFileSync(path.join(root,'app/static/attendance-insights.css'),'utf8');
const workspace=fs.readFileSync(path.join(root,'app/static/workspace.css'),'utf8');

function setup(role='admin'){
  const nodes=new Map();
  const node=id=>{
    if(!nodes.has(id))nodes.set(id,{hidden:true,dataset:{},innerHTML:'',listeners:{},addEventListener(e,f){this.listeners[e]=f;}});
    return nodes.get(id);
  };
  let data={applicable:true,configured:false};
  const context={document:{getElementById:node,querySelectorAll:()=>[]},window:{},session:{role},currentPage:'employees',
    selectedEmployee:'1',api:async()=>data,setHtmlIfChanged:(el,text)=>{el.innerHTML=text;},esc:String};
  vm.runInNewContext(source,context);
  return {node,context,update:(value,type='OJT')=>{data=value;return context.window.NcscInsights.updateInternship({employee_code:context.selectedEmployee,employment_type:type});}};
}
test('OJT strip is above the divider without changing identity typography; controls stay horizontal',()=>{
  const header=html.slice(html.indexOf('<div class="sheet-header">'),html.indexOf('<div class="sheet-controls">'));
  assert.ok(header.includes('<h2 id="detail-name">'));
  assert.ok(header.indexOf('class="sheet-identity"')<header.indexOf('id="internship-progress"'));
  assert.ok(header.includes('id="internship-progress"'));
  const controls=html.slice(html.indexOf('<div class="sheet-controls">'),html.indexOf('<div class="sheet-toolbar">'));
  assert.ok(!controls.includes('id="internship-progress"'));
  assert.ok(controls.indexOf('id="detail-month-trigger"')<controls.indexOf('id="offset-assessment-open"'));
  assert.ok(controls.indexOf('id="offset-assessment-open"')<controls.indexOf('id="dtr-form-preview"'));
  const rule=selector=>styles.slice(styles.indexOf(selector+'{')).split('}')[0];
  const headerStyle=rule('.workspace .attendance-sheet .sheet-header');
  const identityStyle=rule('.workspace .attendance-sheet .sheet-identity');
  const actionsStyle=rule('.workspace .attendance-sheet .sheet-personnel');
  const card=rule('.workspace .attendance-sheet .internship-progress');
  assert.match(headerStyle,/flex-wrap:wrap;align-items:flex-start/);
  assert.match(identityStyle,/width:max-content;min-width:0;max-width:100%/);
  assert.doesNotMatch(identityStyle,/font-size|font-weight|align-items:center/);
  assert.match(actionsStyle,/flex-direction:row;flex-wrap:nowrap/);
  assert.match(card,/margin:0 0 0 auto/);
  assert.match(card,/background:linear-gradient\(145deg,#ffffff76,#f9fcff35 54%,#ffffff26\)/);
  assert.match(card,/0 4px 12px #31578b20,0 1px 3px #31578b12/);
  assert.match(rule('.intern-values .intern-unit'),/display:inline/);
  assert.match(rule('.intern-values small'),/font-size:10\.5px/);
  assert.match(rule('.intern-values strong'),/font-size:14px/);
  const emphasis=rule('.intern-values');
  assert.match(card,/padding:0 10px 0 0/);
  assert.match(emphasis,/align-self:stretch/);
  assert.match(emphasis,/padding:6px 12px 6px 10px/);
  assert.match(emphasis,/background:#f4f7fa;box-shadow:none/);
  assert.doesNotMatch(rule('.intern-estimate'),/border-left/);
  assert.doesNotMatch(rule('.intern-values>div'),/background|box-shadow/);
  assert.doesNotMatch(rule('.intern-estimate'),/background|box-shadow/);
  const adjust=rule('.intern-header .intern-edit');
  assert.match(adjust,/width:25px;height:25px/);
  assert.match(adjust,/background:#dce8fa;color:#244b86/);
  assert.match(rule('.intern-estimate strong'),/font-size:12px/);
  assert.match(controls,/id="offset-assessment-open" class="profile-new-trigger"[^>]*>[\s\S]*?<span>Offset<\/span>/);
  assert.match(workspace,/#payroll-panel,#employee-detail\) \.profile-new-trigger\{/);
  assert.match(rule('.workspace #employee-detail .sheet-controls :is(#detail-month-trigger,#offset-assessment-open,#dtr-form-preview)'),/height:var\(--detail-control-height\);min-height:var\(--detail-control-height\)/);
  assert.match(html,/workspace\.css\?v=employees-277-offset-modal/);
  assert.match(html,/attendance-insights\.css\?v=46-aria-complete-records/);
  assert.match(html,/attendance-insights\.js\?v=46-aria-complete-records/);
});
test('unset targets show only Set training hours, not a blank card',async()=>{
  const a=setup();await a.update({applicable:true,configured:false});
  const host=a.node('internship-progress');
  assert.equal(host.dataset.state,'unconfigured');
  assert.match(host.innerHTML,/^<button[^>]*>Set training hours<\/button>$/);
  const reviewer=setup('reviewer');await reviewer.update({applicable:true,configured:false});
  assert.doesNotMatch(reviewer.node('internship-progress').innerHTML,/<button/);
});
test('configured target displays compact hours without progress animation and refreshes after edit',async()=>{
  const a=setup(), data={applicable:true,configured:true,required_minutes:30000,rendered_minutes:7500,credited_minutes:7200,remaining_minutes:22800,percentage:24,held_dates:[],estimated_completion:'2027-03-02'};
  await a.update(data);
  const host=a.node('internship-progress');
  assert.equal(host.dataset.state,'configured');assert.match(host.innerHTML,/Required/);assert.match(host.innerHTML,/Rendered/);assert.match(host.innerHTML,/Remaining/);
  assert.match(host.innerHTML,/380<small/);assert.match(host.innerHTML,/Mar 2, 2027/);assert.doesNotMatch(host.innerHTML,/Credited:|pending review|Internship hours/);assert.match(host.innerHTML,/Est. completion/);assert.match(host.innerHTML,/aria-label="Adjust training hours"/);assert.doesNotMatch(host.innerHTML,/>Adjust<\/button>/);assert.doesNotMatch(host.innerHTML,/progressbar|intern-track|aria-valuenow|intern-progress-line/);
  a.node('profile-dialog').listeners.close();await a.update({...data,required_minutes:24000,remaining_minutes:16800,percentage:30});
  assert.match(host.innerHTML,/280<small/);assert.doesNotMatch(host.innerHTML,/progressbar|intern-track|aria-valuenow|intern-progress-line/);
  a.node('back-to-register').listeners.click();assert.equal(host.hidden,true);
  await a.update(data,'Permanent');assert.equal(host.hidden,true);
});

test('internship fields reuse the shared calendar without displaying an overtime toggle or footer note',()=>{
  const form=html.slice(html.indexOf('<section id="profile-internship"'),html.indexOf('<p id="profile-error"'));
  assert.match(form,/<div class="leave-date-field"><label id="intern-start-label"/);
  assert.match(form,/<div class="leave-date-field"><label id="intern-target-label"/);
  assert.doesNotMatch(form,/type="checkbox"|intern-ot|table-note/);
  const leave=fs.readFileSync(path.join(root,'app/static/leave-management.js'),'utf8');
  assert.match(leave,/"wc-start-date","wc-end-date","intern-start","intern-target"/);
  assert.match(leave,/profileDate\|\|offsetDate\)\?input\.closest\("dialog"\)/);
  assert.match(leave,/Select internship start date/);
  const theme=fs.readFileSync(path.join(root,'app/static/picker-theme.css'),'utf8');
  assert.match(theme,/#leave-report-dialog,#profile-dialog,#offset-dialog\) #leave-date-picker/);
});
test('saving the simplified internship profile keeps the existing overtime-credit rule',()=>{
  const app=fs.readFileSync(path.join(root,'app/static/app.js'),'utf8');
  const start=app.indexOf('function internshipProfileFields()');
  const end=app.indexOf('function profileState()',start);
  const nodes={
    'profile-type':{value:'OJT'},'profile-internship':{hidden:true},
    'intern-hours':{value:'520'},'intern-start':{value:'2026-11-17'},
    'intern-target':{value:'2027-03-12'},'intern-daily':{value:'8'}
  };
  const context={$:id=>{assert.ok(nodes[id],'Unexpected field: '+id);return nodes[id];},profileInternshipOvertime:true};
  vm.runInNewContext(app.slice(start,end),context);
  assert.equal(context.internshipProfileFields().include_overtime,true);
  assert.equal(context.internshipProfileFields().required_minutes,31200);
  assert.equal(context.internshipProfileFields().daily_limit_minutes,480);
  assert.equal(context.validInternshipFields(),true);
  context.profileInternshipOvertime=false;
  assert.equal(context.internshipProfileFields().include_overtime,false);
  nodes['intern-target'].value='2026-11-16';
  assert.equal(context.validInternshipFields(),false);
  nodes['intern-target'].value='';nodes['intern-start'].value='';nodes['intern-hours'].value='';
  assert.equal(context.internshipProfileFields(),null);
  assert.match(app,/profileInternshipOvertime=Boolean\(internship\.include_overtime\)/);
  assert.match(app,/profileBaseline=null;profileOriginalMiddleName='';profileInternshipOvertime=false/);
  assert.doesNotMatch(app,/\$\('intern-ot'\)/);
});

test('all hour labels and values contrast with the shared neutral surface',()=>{
  const color=(selector,property)=>{
    const rule=styles.slice(styles.indexOf(selector+'{')).split('}')[0];
    const match=rule.match(new RegExp(property+':(#[0-9a-f]{6})'));
    assert.ok(match,selector+' '+property);return match[1];
  };
  const luminance=hex=>{
    const [r,g,b]=hex.slice(1).match(/../g).map(v=>parseInt(v,16)/255).map(v=>v<=0.04045?v/12.92:((v+0.055)/1.055)**2.4);
    return 0.2126*r+0.7152*g+0.0722*b;
  };
  const background=luminance(color('.intern-values','background'));
  for(const selector of ['.intern-values small','.intern-values strong','.intern-values .insight-positive','.intern-values .insight-blue']){
    const foreground=luminance(color(selector,'color'));
    assert.ok((Math.max(background,foreground)+0.05)/(Math.min(background,foreground)+0.05)>=4.5,selector+' needs readable contrast');
  }
});

test('shared picker fits below when possible and opens upward rather than clipping a calendar',()=>{
  const context={window:{}};
  vm.runInNewContext(fs.readFileSync(path.join(root,'app/static/picker-position.js'),'utf8'),context);
  const place=context.window.NCSCPickerPosition.choosePlacement;
  const down=place({top:120,bottom:153},300,600);
  assert.equal(down.direction,'down');assert.equal(down.height,300);assert.equal(down.top,158);
  // Regression: below is more than 160px but less than the full calendar.
  const up=place({top:350,bottom:383},300,600);
  assert.equal(up.direction,'up');assert.equal(up.height,300);assert.equal(up.top,45);
  const short=place({top:150,bottom:183},300,360);
  assert.equal(short.direction,'down');assert.equal(short.height,164);
  assert.ok(short.top+short.height<=352);
  const shorterAbove=place({top:230,bottom:263},300,360);
  assert.equal(shorterAbove.direction,'up');assert.equal(shorterAbove.height,217);
  assert.equal(shorterAbove.top,8);
});
test('Offset modals reuse shared close, action and calendar controls, and date changes invalidate assessments',()=>{
  const offset=html.slice(html.indexOf('<dialog id="offset-dialog"'),html.indexOf('<button id="records-assistant-toggle"'));
  assert.equal((offset.match(/class="preview-close"/g)||[]).length,2);
  assert.doesNotMatch(offset,/class="modal-x"/);
  for(const id of ['offset-start','offset-end','offset-date']){
    assert.ok(offset.includes('class="leave-date-field"><label id="'+id+'-label"'));
  }
  const leave=fs.readFileSync(path.join(root,'app/static/leave-management.js'),'utf8');
  assert.match(leave,/"intern-start","intern-target","offset-start","offset-end","offset-date"/);
  assert.match(leave,/offsetDate\)\?input\.closest\("dialog"\)/);
  assert.match(source,/window\.NcscLeave\?\.refreshSharedPickers\(\)/);
  assert.match(source,/addEventListener\('change',e=>\{if\(e.target.type==='date'\)\{generation\+\+;invalidateAssessment\(\)/);
  const dtr=fs.readFileSync(path.join(root,'app/static/dtr-preview.css'),'utf8');
  assert.match(dtr,/#payroll-salary-dialog,#offset-dialog,#offset-report-dialog/);
  assert.match(workspace,/#offset-dialog,#offset-report-dialog\) :is\(\.app-dialog-footer,\.insight-form,\.insight-actions,\.insight-table\) \.button\.primary/);
  assert.match(html,/picker-position\.js\?v=2-fit-above-below/);
  const employee=fs.readFileSync(path.join(root,'app/employee.html'),'utf8');
  assert.match(employee,/picker-position\.js\?v=2-fit-above-below/);
});

test('offset assessment stays compact with a single concise criteria note',()=>{
  const offset=html.slice(html.indexOf('<dialog id="offset-dialog"'),html.indexOf('<dialog id="offset-report-dialog"'));
  assert.match(styles,/\.insight-dialog\{width:min\(500px,/);
  assert.doesNotMatch(styles,/#offset-management\[open\]/);
  assert.match(styles,/#offset-dialog #offset-form\{display:grid/);
  assert.match(styles,/#offset-dialog #offset-form input\[type=number\]\{max-width:120px\}/);
  assert.match(offset,/id="offset-check" form="offset-form"/);
  const form=offset.slice(offset.indexOf('<form id="offset-form"'),offset.indexOf('</form>'));
  assert.match(offset,/aria-describedby="offset-person"/);
  assert.match(offset,/id="offset-person" class="sr-only"/);
  assert.doesNotMatch(form,/offset-intro|offset-next-step|After assessment:/);
  assert.match(form,/Verified scheduled workdays must meet both minimums\. HR approval required\./);
  assert.equal((form.match(/<p\b/g)||[]).length,1);
  assert.doesNotMatch(offset,/Manage approved credits|Record approved credits|Reserve offset|Offset history/);
});

test('offset results have totals, verdict, qualifying dates and one primary report action',()=>{
  const offset=html.slice(html.indexOf('<dialog id="offset-dialog"'),html.indexOf('<dialog id="offset-report-dialog"'));
  assert.doesNotMatch(offset,/Manage approved credits|id="offset-management"|id="offset-prepared"|Download Word|Download PDF/);
  assert.match(offset,/id="offset-qualifying"[\s\S]*?class="records-table"[\s\S]*?Date<\/th>[\s\S]*?Rendered hours<\/th>[\s\S]*?Qualifying OT<\/th>/);
  assert.match(offset,/id="offset-preview" hidden>Preview report/);
  assert.match(offset,/id="offset-edit" aria-label="Back to assessment" hidden>[\s\S]*?<\/svg><\/button><h2 id="offset-heading"/);
  assert.ok(offset.indexOf('id="offset-edit"')<offset.indexOf('id="offset-heading"'));
  assert.ok(offset.indexOf('id="offset-edit"')<offset.indexOf('class="app-dialog-body insight-scroll"'));
  assert.doesNotMatch(offset,/offset-header-actions/);
  assert.match(offset,/id="offset-verdict"[^>]*role="status"/);
  const render=source.slice(source.indexOf('function renderAssessment'),source.indexOf('async function runAssessment'));
  assert.equal((render.match(/<small>/g)||[]).length,2);
  assert.match(render,/Sufficient overtime.*Insufficient overtime/);
  assert.match(styles,/#offset-dialog:has\(#offset-results:not\(\[hidden\]\)\)\{width:min\(420px,/);
  assert.match(render,/showOffsetView\(true\)/);
  assert.match(source,/node\('offset-form'\)\.hidden=assessed/);
  assert.match(source,/node\('offset-preview'\)\.hidden=!assessed/);
  assert.match(source,/node\('offset-qualifying'\)\.hidden=!days/);
  assert.doesNotMatch(source,/recordOffset\(|decideOffset\(/);
  assert.match(html,/id="offset-download-format"/);
  assert.doesNotMatch(html,/id="offset-docx"/);
});

test('assessment click renders two totals and a clear verdict then permits editing the same criteria',async()=>{
  const nodes=new Map();
  const node=id=>{
    if(!nodes.has(id))nodes.set(id,{hidden:false,open:false,value:'',listeners:{},dataset:{},
      addEventListener(e,f){this.listeners[e]=f;},setAttribute(){},showModal(){this.open=true;},reportValidity(){return true;},focus(){}});
    return nodes.get(id);
  };
  node('detail-month').value='2026-12';
  const result={recorded_minutes:0,policy:{requested_minutes:480},remaining_assessment_minutes:-480,
    remaining_approved_minutes:-480,approved_minutes:0,reserved_minutes:0,used_minutes:0,available_minutes:0,
    records:[],held_dates:[],stale_minutes:0,sufficient_approved:false,history:[]};
  const context={document:{getElementById:node,querySelectorAll:()=>[]},window:{},session:{role:'admin'},
    currentPage:'employees',selectedEmployee:'025',selectedName:'QA',currentMonth:()=> '2026-12',registerDate:()=> '2026-12-20',
    api:async()=>result,setTextIfChanged:(el,v)=>{el.textContent=v;},setHtmlIfChanged:(el,v)=>{el.innerHTML=v;},
    beginActionFeedback:()=>({success:async()=>{},reset(){}}),esc:String};
  vm.runInNewContext(source,context);
  node('offset-assessment-open').listeners.click();
  assert.equal(node('offset-form').hidden,false);
  node('offset-form').listeners.submit({preventDefault(){}});
  await new Promise(resolve=>setImmediate(resolve));
  assert.equal(node('offset-results').hidden,false);
  assert.equal(node('offset-form').hidden,true);
  assert.equal(node('offset-preview').hidden,false);
  assert.equal(node('offset-qualifying').hidden,true);
  assert.match(node('offset-verdict').innerHTML,/Insufficient overtime<\/strong><span>8h 00m short/);
  assert.equal(node('offset-verdict').dataset.tone,'negative');
  assert.match(node('offset-verdict').innerHTML,/No verified workdays meet both minimums/);
  assert.doesNotMatch(node('offset-summary').innerHTML,/Approved credits|Reserved/);
  node('offset-edit').listeners.click();
  assert.equal(node('offset-results').hidden,true);
  assert.equal(node('offset-form').hidden,false);
  assert.equal(node('offset-preview').hidden,true);
  assert.equal(node('offset-hours').value,8);
  Object.assign(result,{recorded_minutes:528,remaining_assessment_minutes:48,sufficient_assessment:true,records:[{date:'2026-10-22',rendered_minutes:772,after_minutes:259},{date:'2026-10-23',rendered_minutes:723,after_minutes:269}]});
  node('offset-form').listeners.submit({preventDefault(){}});
  await new Promise(resolve=>setImmediate(resolve));
  assert.match(node('offset-verdict').innerHTML,/Sufficient overtime<\/strong><span>0h 48m remaining/);
  assert.equal(node('offset-verdict').dataset.tone,'positive');
  assert.match(node('offset-verdict').innerHTML,/2 verified workdays meet both minimums/);
  assert.doesNotMatch(source,/offset-credit-status|excluded pending verification/);
  assert.match(styles,/#offset-dialog \.offset-qualifying-table \.records-table td:not\(:first-child\)\{font-size:12px;font-weight:700\}/);
  assert.equal(node('offset-qualifying').hidden,false);
  assert.match(node('offset-records').innerHTML,/Oct 22, 2026[\s\S]*12h 52m[\s\S]*4h 19m/);
  assert.match(node('offset-records').innerHTML,/Oct 23, 2026[\s\S]*12h 03m[\s\S]*4h 29m/);
  assert.equal(node('offset-qualifying-scroll').scrollTop,0);
});

test('offset report and payroll share Leave Management dimensions and offset has custom page controls',()=>{
  const dialog=html.slice(html.indexOf('<dialog id="offset-report-dialog"'),html.indexOf('</dialog>',html.indexOf('<dialog id="offset-report-dialog"')));
  const css=fs.readFileSync(path.join(root,'app/static/dtr-preview.css'),'utf8');
  assert.match(dialog,/class="leave-document-dialog"/);
  assert.match(dialog,/class="export-preview-toolbar"/);
  assert.match(dialog,/class="dtr-workspace"/);
  assert.match(dialog,/class="preview-controls admin-aja-review-panel"/);
  assert.match(dialog,/id="offset-report-pages"/);
  assert.match(dialog,/id="offset-report-zoom-fit"/);
  assert.match(dialog,/id="offset-report-print"/);
  assert.match(dialog,/id="offset-preview-download"/);
  assert.doesNotMatch(dialog,/<iframe/);
  assert.match(css,/:is\(#admin-aja-preview-dialog,#leave-review-dialog,#leave-report-preview,#offset-report-dialog,#payroll-detail\)\{width:min\(940px,calc\(100vw - 48px\)\);height:min\(780px,calc\(100dvh - 56px\)\)/);
  assert.match(source,/offsetReportFetch\('preview',payload/);
  assert.match(source,/data:image\/png;base64,/);
  assert.match(source,/reportWidth=210\/25\.4\*96,reportHeight=297\/25\.4\*96/);
  assert.match(source,/fresh.version!==version/);
  assert.match(source,/@page\{size:210mm 297mm;margin:0\}/);
  assert.doesNotMatch(source,/offset-report-frame|reportUrl/);
});

test('offset report opens the shared viewer, loads all pages, and gates export after signatory edits',async()=>{
  const nodes=new Map();
  const node=id=>{
    if(!nodes.has(id))nodes.set(id,{hidden:false,open:false,value:'',children:[],style:{},dataset:{},listeners:{},
      classList:{add(){},remove(){}},addEventListener(e,f){this.listeners[e]=f;},setAttribute(){},showModal(){this.open=true;},
      replaceChildren(...items){this.children=items;},reportValidity(){return true;},focus(){}});
    return nodes.get(id);
  };
  node('detail-month').value='2026-12';
  const data={recorded_minutes:0,policy:{requested_minutes:480,start_date:'2026-12-01',end_date:'2026-12-20',offset_date:'2026-12-21'},
    remaining_assessment_minutes:-480,records:[],held_dates:[],assessment_token:'a'.repeat(64)};
  const requests=[],preview={pdf:'JVBERg==',previews:['first','second'],version:'v'.repeat(64)};
  const context={document:{getElementById:node,querySelectorAll:()=>[],createElement:tag=>({tag,style:{}}),createTextNode:v=>v},
    window:{},session:{role:'admin',csrf:'qa'},currentPage:'employees',selectedEmployee:'025',selectedName:'QA',
    currentMonth:()=> '2026-12',registerDate:()=> '2026-12-20',api:async()=>data,
    setTextIfChanged:(el,v)=>{el.textContent=v;},setHtmlIfChanged:(el,v)=>{el.innerHTML=v;},
    beginActionFeedback:()=>({success:async()=>{},reset(){}}),esc:String,
    AbortController,Blob,atob,requestAnimationFrame:cb=>cb(),
    fetch:async(url,options)=>{requests.push({url,payload:JSON.parse(options.body)});return {ok:true,json:async()=>preview};}};
  vm.runInNewContext(source,context);
  node('offset-assessment-open').listeners.click();
  node('offset-form').listeners.submit({preventDefault(){}});
  await new Promise(resolve=>setImmediate(resolve));
  await node('offset-preview').listeners.click();
  assert.equal(node('offset-report-dialog').open,true);
  assert.equal(requests[0].url,'/api/attendance/offset/report/preview');
  assert.equal(node('offset-report-pages').children.length,2);
  assert.equal(node('offset-report-pages').hidden,false);
  assert.equal(node('offset-report-loading').hidden,true);
  assert.equal(nodes.has('offset-report-page-count'),false);
  assert.equal(node('offset-report-zoom-value').textContent,'75%');
  assert.equal(node('offset-preview-download').disabled,false);
  assert.equal(node('offset-report-print').disabled,false);
  assert.equal(node('offset-download-format').value,'pdf');
  assert.equal(node('offset-download-label').textContent,'Download PDF');
  node('offset-download-format').value='docx';
  node('offset-download-format').listeners.change();
  assert.equal(node('offset-download-label').textContent,'Download Word');
  node('offset-prepared').value='QA preparer';
  node('offset-prepared').listeners.input();
  node('offset-prepared-position').value='Administrative Assistant';
  node('offset-reviewed-position').value='Administrative Officer';
  node('offset-reviewed-position').listeners.input();
  assert.equal(node('offset-preview-download').disabled,true);
  assert.equal(node('offset-report-print').disabled,true);
  assert.equal(node('offset-preview-refresh').disabled,false);
  await node('offset-preview-refresh').listeners.click();
  assert.equal(requests[1].payload.prepared_by,'QA preparer');
  assert.equal(requests[1].payload.prepared_position,'Administrative Assistant');
  assert.equal(requests[1].payload.reviewed_position,'Administrative Officer');
  assert.equal(node('offset-preview-download').disabled,false);
  node('offset-prepared-position').value='New designation';
  node('offset-prepared-position').listeners.input();
  assert.equal(node('offset-preview-download').disabled,true);
  const saved=context.window.NcscInsights.captureNavigation();
  assert.equal(saved.step,'report');
  assert.equal(saved.signatories.prepared_position,'New designation');
  assert.equal(saved.format,'docx');
  node('offset-report-dialog').open=false;
  node('offset-report-dialog').listeners.close();
  assert.equal(node('offset-report-pages').children.length,0);
  assert.equal(node('offset-preview-download').disabled,true);
  node('offset-dialog').open=false;
  node('offset-dialog').listeners.close();
  await context.window.NcscInsights.restoreNavigation(saved);
  assert.equal(node('offset-report-dialog').open,true);
  assert.equal(requests[2].payload.prepared_position,'New designation');
  assert.equal(requests[2].payload.reviewed_position,'Administrative Officer');
  assert.equal(node('offset-download-format').value,'docx');
  assert.equal(node('offset-preview-download').disabled,false);
});

test('offset signatories are visible and one shared download action supports PDF or Word',()=>{
  const dialog=html.slice(html.indexOf('<dialog id="offset-report-dialog"'),html.indexOf('</dialog>',html.indexOf('<dialog id="offset-report-dialog"')));
  assert.doesNotMatch(dialog,/<details[^>]*offset-report-options|id="offset-docx"/);
  assert.doesNotMatch(dialog,/offset-report-page-count|<span>Pages<\/span>/);
  assert.equal((dialog.match(/class="offset-signatory-group"/g)||[]).length,2);
  assert.match(styles,/\.offset-signatory-fields input\{[^}]*height:28px;min-height:28px/);
  assert.match(dialog,/class="offset-signatory-fields"[\s\S]*?id="offset-prepared"[\s\S]*?id="offset-reviewed"/);
  assert.match(dialog,/id="offset-prepared-position"[\s\S]*?id="offset-reviewed"[\s\S]*?id="offset-reviewed-position"/);
  assert.match(dialog,/id="offset-download-format"><option value="pdf">PDF<\/option><option value="docx">Word<\/option>/);
  assert.match(source,/node\('offset-download-format'\)\.value==='docx'\)void exportOffsetReport\('docx'\)/);
});

test('offset download picker prefers below and flips only if space is limited',()=>{
  assert.match(styles,/#offset-report-dialog #offset-download-format::picker\(select\)\{position-area:bottom;position-try-order:normal;position-try-fallbacks:flip-block\}/);
});

test('offset update preview uses the shared document secondary action style',()=>{
  const previewStyles=fs.readFileSync(path.join(root,'app/static/dtr-preview.css'),'utf8');
  assert.match(html,/id="offset-preview-refresh" class="button" type="button" disabled><svg/);
  assert.match(previewStyles,/#offset-report-print,#offset-preview-refresh\)\{background:#e2ebfa;color:#284e96;border:0\}/);
  assert.match(previewStyles,/#offset-report-print,#offset-preview-refresh\):not\(:disabled\):is\(:hover,:focus-visible\)/);
  assert.match(previewStyles,/#offset-report-print,#offset-preview-refresh\):disabled/);
});

test('biometric advanced settings and diagnostics are always visible and the code table has bounded internal scrolling',()=>{
  const start=html.indexOf('data-view="staff"');const staff=html.slice(start,html.indexOf('</main>',start));
  assert.match(staff,/<section class="panel biometric-advanced" id="biometric-advanced"/);
  assert.match(staff,/<section class="connection-details" id="connection-details"/);
  assert.doesNotMatch(staff,/<summary>Advanced settings|<summary>Connection diagnostics/);
  for(const id of ['code-rows','lan-ip','lan-port','lan-sync','lan-connector','lan-total-records','lan-probe-status','lan-last-sync','lan-new-records','lan-sync-result','probe-lan','sync-connector','open-user-import'])
    assert.equal((staff.match(new RegExp('id="'+id+'"','g'))||[]).length,1,id+' retained once');
  assert.match(styles,/\.biometric-advanced-grid\{display:grid;grid-template-columns:/);
  assert.match(styles,/#device-code-panel \.table-wrap\{max-height:clamp/);
});

test('assistant sends conversational turns with no employee or date form and keeps the conversation ID',async()=>{
  const nodes=new Map(),requests=[];
  let connection={available:false,authorized:true,state:'offline'},stale=false;
  function element(tag){
    return {tag,value:'',hidden:true,disabled:false,children:[],dataset:{},listeners:{},
      addEventListener(e,f){this.listeners[e]=f;},setAttribute(){},focus(){},append(...items){for(const item of items){item.parent=this;this.children.push(item);}},
      remove(){if(this.parent)this.parent.children=this.parent.children.filter(el=>el!==this);},replaceChildren(...items){this.children=[];this.append(...items);},
      querySelector(selector){return this.children.find(child=>'.'+child.className===selector)||null;}};
  }
  const node=id=>{if(!nodes.has(id))nodes.set(id,element());return nodes.get(id);};
  const context={document:{getElementById:node,querySelectorAll:()=>[],createElement:tag=>element(tag),createTextNode:text=>({textContent:text})},
    window:{},session:{role:'admin'},currentPage:'profiles',selectedEmployee:null,AbortController,
    setTextIfChanged:(el,text)=>{el.textContent=text;},
    api:async(url,options)=>{requests.push({url,payload:options?.body?JSON.parse(options.body):null});if(stale&&url.endsWith('/chat')&&JSON.parse(options.body).conversation_id){stale=false;throw Error('This conversation is unavailable. Start a new chat.');}return url.endsWith('/status')?connection:{answer:'## Summary\n\nA **noun** names something.\n\n- A book\n- A person\n\n1. First\n2. Second\n\n| Employee | Hours |\n| --- | --- |\n| Example \\| Name | **2h** |\n\n*Review the records.*\n\n<img src=x onerror=alert(1)>',conversation_id:'qa-chat'};},
    esc:String};
  vm.runInNewContext(source,context);
  context.window.NcscInsights.enable();
  assert.equal(node('records-assistant-toggle').hidden,false);
  node('records-assistant').hidden=true;
  await node('records-assistant-toggle').listeners.click();
  await new Promise(resolve=>setImmediate(resolve));
  assert.equal(node('assistant-status').textContent,'ARIA unavailable');
  assert.match(node('assistant-messages').querySelector('.assistant-welcome').children[0].textContent,/^Good (morning|afternoon|evening)!$/);
  assert.equal(node('assistant-send').disabled,true);
  assert.match(node('assistant-messages').querySelector('.assistant-connection').textContent,/Open Ollama/);
  node('assistant-close').listeners.click();
  connection={available:true,authorized:true,state:'ready',model:'qwen3:1.7b'};
  await node('records-assistant-toggle').listeners.click();
  await new Promise(resolve=>setImmediate(resolve));
  assert.equal(node('assistant-status').textContent,'');
  assert.equal(node('assistant-messages').querySelector('.assistant-connection'),null);
  node('assistant-question').value='What is a noun?';node('assistant-question').listeners.input();
  await node('assistant-form').listeners.submit({preventDefault(){}});
  assert.equal(requests[2].url,'/api/records-assistant/chat');
  assert.equal(requests[2].payload.message,'What is a noun?');
  assert.equal(requests[2].payload.conversation_id,null);
  assert.equal(requests[2].payload.context_employee_code,null);
  const reply=node('assistant-messages').querySelector('.assistant-reply');
  assert.equal(reply.children[0].children[0].className,'aria-avatar');
  const rendered=reply.children[1];
  assert.deepEqual(rendered.children.map(el=>el.tag),['h3','p','ul','ol','div','p','p']);
  assert.equal(rendered.children[1].children[1].tag,'strong');
  assert.equal(rendered.children[2].children.length,2);
  const comparison=rendered.children[4].children[0];
  assert.equal(comparison.tag,'table');
  assert.equal(comparison.children[1].children[0].children[0].children[0].textContent,'Example | Name');
  assert.equal(comparison.children[1].children[0].children[1].children[0].tag,'strong');
  assert.equal(rendered.children[5].children[0].tag,'em');
  assert.equal(rendered.children[6].children[0].textContent,'<img src=x onerror=alert(1)>');
  node('assistant-question').value='Give me an example.';node('assistant-question').listeners.input();
  await node('assistant-form').listeners.submit({preventDefault(){}});
  assert.equal(requests[3].payload.conversation_id,'qa-chat');
  const previousMessages=node('assistant-messages').children.slice();
  node('assistant-close').listeners.click();
  await node('records-assistant-toggle').listeners.click();
  assert.deepEqual(node('assistant-messages').children,previousMessages);
  assert.equal(node('assistant-reopen-greeting').hidden,false);
  assert.match(node('assistant-reopen-greeting').textContent,/Welcome back/);
  node('assistant-new').listeners.click();
  assert.equal(node('assistant-reopen-greeting').hidden,true);
  assert.ok(node('assistant-messages').querySelector('.assistant-welcome'));
  node('assistant-question').value='A new question';node('assistant-question').listeners.input();
  await node('assistant-form').listeners.submit({preventDefault(){}});
  assert.equal(requests[5].payload.conversation_id,null);
  stale=true;
  node('assistant-question').value='Retry my question';node('assistant-question').listeners.input();
  await node('assistant-form').listeners.submit({preventDefault(){}});
  assert.equal(requests[6].payload.conversation_id,'qa-chat');
  assert.equal(requests[7].payload.conversation_id,null);
  assert.equal(requests[7].payload.message,'Retry my question');
  assert.equal(node('assistant-messages').children.filter(el=>el.className==='assistant-question').length,2);

  const panel=html.slice(html.indexOf('<aside id="records-assistant"'),html.indexOf('</aside>',html.indexOf('<aside id="records-assistant"')));
  assert.doesNotMatch(panel,/<select|type="date"|assistant-remote|assistant-offset-hours|OpenAI|externally/);
  assert.match(panel,/<h2>ARIA<\/h2>/);
  assert.match(panel,/Message ARIA/);
  assert.match(panel,/aria-mark aria-avatar/);
  assert.doesNotMatch(panel,/M12 5v14M5 12h14/);
});

test('ARIA uses a single rounded-square launcher, a compact composer and no ready badge',()=>{
  assert.match(styles,/#records-assistant-toggle\{[^}]*padding:0;border:0;border-radius:18px;background:rgba\(250,253,255,\.92\)/);
  assert.match(styles,/#records-assistant-toggle \.aria-avatar\{width:100%;height:100%;border-radius:inherit;background:transparent var\(--aria-launcher-avatar-image\)/);
  const launcherImage=styles.match(/--aria-launcher-avatar-image:(url\("[^\n]+?"\))/)[1];
  assert.doesNotMatch(launcherImage,/rect width='64' height='64'/);
  assert.match(launcherImage,/rect x='15' y='20'/);
  assert.match(styles,/--aria-avatar-image:[^\n]+circle cx='27\.5'/);
  assert.doesNotMatch(styles,/#records-assistant-toggle \.aria-avatar\{[^}]*filter:/);
  assert.match(styles,/#records-assistant \.assistant-compose\{[^}]*min-height:44px/);
  assert.match(styles,/#assistant-status:empty,#assistant-status\[data-tone=ready\]\{display:none\}/);
  assert.doesNotMatch(source,/Local AI ready/);
});

test('ARIA is inset and gently floats without a quick field; reduced motion is respected',()=>{
  assert.doesNotMatch(html,/id="aria-quick-entry"|id="aria-quick-question"|id="aria-launcher"/);
  assert.doesNotMatch(source,/aria-quick-entry|assistantHintTimer/);
  assert.match(styles,/#records-assistant-toggle\{[^}]*right:42px;bottom:40px[^}]*width:56px;height:56px[^}]*animation:aria-float 3\.2s ease-in-out infinite/);
  assert.match(styles,/@keyframes aria-float\{0%,100%\{transform:translateY\(0\)\}50%\{transform:translateY\(-6px\)\}\}/);
  assert.match(styles,/prefers-reduced-motion:reduce[^\n]*#records-assistant-toggle\{animation:none;transition:none;transform:none\}/);
});

test('ARIA uses multicolor glowing stars, randomized positions and reduced-motion fallback',()=>{
  const launcher=html.slice(html.indexOf('<button id="records-assistant-toggle"'),html.indexOf('<aside id="records-assistant"'));
  assert.equal((launcher.match(/class="aria-sparkle"/g)||[]).length,6);
  assert.match(launcher,/class="aria-sparkles" aria-hidden="true"/);
  assert.match(styles,/#records-assistant-toggle \.aria-sparkles\{[^}]*pointer-events:none/);
  assert.match(styles,/#records-assistant-toggle \.aria-sparkle\{[^}]*filter:drop-shadow[^}]*animation:aria-star-twinkle/);
  assert.match(styles,/prefers-reduced-motion:reduce[^\n]*#records-assistant-toggle \.aria-sparkle\{animation:none/);
  const nodes=new Map(),stars=Array.from({length:6},()=>({
    values:{},listeners:{},style:{setProperty(key,value){this.owner.values[key]=value;}},addEventListener(name,fn){this.listeners[name]=fn;}
  }));
  stars.forEach(star=>{star.style.owner=star;});
  const node=id=>{if(!nodes.has(id))nodes.set(id,{hidden:true,dataset:{},listeners:{},addEventListener(e,fn){this.listeners[e]=fn;}});return nodes.get(id);};
  const context={document:{getElementById:node,querySelectorAll:selector=>selector==='#records-assistant-toggle .aria-sparkle'?stars:[]},window:{},session:{role:'admin'},currentPage:'profiles',esc:String};
  vm.runInNewContext(source,context);
  assert.equal(new Set(stars.map(star=>star.values['--spark-color'])).size,6);
  for(const star of stars){
    const first={...star.values};
    assert.ok(Math.max(Math.abs(parseFloat(first['--spark-x'])),Math.abs(parseFloat(first['--spark-y'])))>=31.9);
    assert.ok(parseFloat(first['--spark-size'])>=7);
    assert.ok(parseFloat(first['--spark-duration'])>=3.6);
    star.listeners.animationiteration();
    assert.notEqual(star.values['--spark-color'],first['--spark-color']);
    assert.notDeepEqual([star.values['--spark-x'],star.values['--spark-y']],[first['--spark-x'],first['--spark-y']]);
  }
});

