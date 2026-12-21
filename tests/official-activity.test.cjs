const {test}=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const vm=require('node:vm');
const path=require('node:path');
const root=path.join(__dirname,'..');
const app=fs.readFileSync(path.join(root,'app/static/app.js'),'utf8');
const print=fs.readFileSync(path.join(root,'app/static/dtr-preview.js'),'utf8');
const html=fs.readFileSync(path.join(root,'app/index.html'),'utf8');
const escape=s=>String(s).replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;').replace(/"/g,'&quot;');
const activity={name:'General Assembly <QA>',document:'Attendance Sheet',reference:'QA-01',credited_minutes:480};
const clocks={am_in:'08:00:00',am_out:'12:00:00',pm_in:'13:00:00',pm_out:'17:00:00'};

test('one optional activity field above the regular attendance clocks; no tabs or independent hours',()=>{
  const editor=html.slice(html.indexOf('<dialog id="day-review-dialog"'),html.indexOf('<dialog id="dtr-preview-dialog"'));
  assert.match(editor,/for="review-official-name">Activity name<\/label>/);
  assert.match(editor,/placeholder="Optional \(e.g. General Assembly\)"/);
  const css=fs.readFileSync(path.join(root,"app/static/attendance-detail.css"),"utf8");
  assert.match(css,/review-activity-field\{\s*display:grid;grid-template-columns:minmax\(0,1fr\);align-items:start/);
  assert.match(css,/review-activity-field input\{[\s\S]*?background:#f6f8fc;[\s\S]*?color:#243e68;font-size:12px;font-weight:700/);
  assert.ok(editor.indexOf('id="review-official-name"')<editor.indexOf('id="clock-am-in"'));
  for(const key of ['am-in','am-out','pm-in','pm-out','aja-out','aja-in'])assert.ok(editor.includes('id="clock-'+key+'"'));
  assert.doesNotMatch(editor,/review-attendance-mode|review-mode-official|review-official-reference|review-official-document|review-official-hours|review-official-minutes|Authorized working hours/);
  assert.doesNotMatch(app,/setDayReviewMode|context\.officialMode/);
  assert.match(app,/payload\.official_activity=name\?\{name,document:previous\?\.document\|\|'',reference:previous\?\.reference\|\|'',credited_minutes:null\}/);
  assert.match(app,/loadDetail\(\{quiet:true,refreshInternship:true\}\)/);
});

test('day editor keeps and saves approved clocks with optional activity metadata',async()=>{
  const fields=new Map();
  const node=id=>{
    if(!fields.has(id))fields.set(id,{value:'',disabled:false,classList:{add(){},remove(){}},close(){}});
    return fields.get(id);
  };
  const session={role:'admin'},requests=[];
  const context={session,selectedEmployee:'QA',dayReviewContext:null,$:node,REVIEW_CLOCKS:['am_in','am_out','pm_in','pm_out','aja_out','aja_in'],
    clockInput:key=>node('clock-'+key),normalizedClock:value=>value,
    clockAdjustments:()=>({...clocks}),dayReviewHasChanges:()=>true,syncDayReviewSave(){},reviewUndertimeValue:(h,m)=>h===''&&m===''?null:Number(h||0)*60+Number(m||0),beginActionFeedback:()=>({success:async()=>{},reset(){}}),api:async(url,options)=>requests.push(JSON.parse(options.body)),
    toast(){},loadDetail:async()=>{}};
  vm.runInNewContext(app.slice(app.indexOf('async function saveDayReview('),app.indexOf('function calendarDateChanged(')),context);
  const setDay=previous=>{
    context.dayReviewContext={code:'QA',month:'2026-12',account:session,initialUndertime:{hours:'',minutes:''},day:{date:'2026-12-17',slots:{},display_slots:{},calendar:{holiday_name:''},review:{version:0,approved_times:{},official_activity:previous,activity_type:'',activity_reference:'',remark:''}}};
  };
  node('detail-month').value='2026-12';
  node('review-official-name').value='General Assembly';
  for(const [key,time] of Object.entries(clocks))node('clock-'+key).value=time;
  setDay(null);
  await context.saveDayReview({preventDefault(){}});
  assert.equal(requests.length,1);
  assert.deepEqual(requests[0].approved_times,clocks);
  assert.deepEqual(requests[0].official_activity,{name:'General Assembly',document:'',reference:'',credited_minutes:null});
  setDay(activity);
  await context.saveDayReview({preventDefault(){}});
  assert.equal(requests[1].official_activity.credited_minutes,null);
  assert.deepEqual(requests[1].approved_times,clocks);
  // Do not replace an old 8h credit with incomplete clocks.
  setDay(activity);
  node('clock-pm_out').value='';
  await context.saveDayReview({preventDefault(){}});
  assert.equal(requests.length,2);
  assert.match(node('day-review-error').textContent,/all four AM\/PM/);
});

test('screen and DTR keep four actual clock cells; legacy credit never creates fictitious clocks',()=>{
  const slots=Object.fromEntries(Object.entries(clocks).map(([key,time])=>[key,{happened_at:'2026-12-17 '+time}]));
  const timed={date:'2026-12-17',official_activity_name:activity.name,activity_label:true,calendar:{holiday_name:''},display_slots:slots,monitoring:{total_seconds:28800,undertime_seconds:0}};
  const legacy={date:'2026-12-17',official_activity:activity,calendar:{holiday_name:''},display_slots:{},monitoring:{total_seconds:28800,undertime_seconds:0}};
  const context={esc:escape,slotCell:(day,key)=>'<td>'+escape(day.display_slots[key]?.happened_at.slice(11)||'—')+'</td>',
    durationText:seconds=>[Math.floor(seconds/3600),0,0].map(n=>String(n).padStart(2,'0')).join(':')};
  vm.runInNewContext(app.slice(app.indexOf('function attendanceTimeCells('),app.indexOf('function manilaClock(')),context);
  assert.equal(context.attendanceTimeCells(legacy),'<td>—</td>'.repeat(4));
  assert.equal(context.attendanceTimeCells(timed),Object.values(clocks).map(t=>'<td>'+t+'</td>').join(''));
  vm.runInNewContext(print.slice(0,print.indexOf('function civilDtrCopy(')),context);
  for(const category of ['COS','Permanent','OJT','GIP']){
    const rendered=context.dtrPrintRows({month:'2026-12',days:[timed]},category);
    assert.match(rendered,/General Assembly &lt;QA&gt;/);
    assert.match(rendered,/>0?8:00<\/span>/);
    assert.match(rendered,/>12:00<\/span>/);
    assert.match(rendered,/>13:00<\/span>/);
    assert.match(rendered,/>17:00<\/span>/);
    assert.doesNotMatch(rendered,/colspan="4" class="special-day">General Assembly/);
    const previous=context.dtrPrintRows({month:'2026-12',days:[legacy]},category);
    assert.match(previous,/General Assembly &lt;QA&gt; \(8h 00m\)/);
    assert.doesNotMatch(previous,/08:00.+12:00|13:00.+17:00/);
  }
});

test('unchanged editor stays disabled, real edits enable save, and reverting disables it',async()=>{
  const fields=new Map();
  const node=id=>{
    if(!fields.has(id))fields.set(id,{value:'',disabled:false});
    return fields.get(id);
  };
  const session={role:'admin'},context={session,$:node,dayReviewContext:null};
  vm.runInNewContext(app.slice(app.indexOf('const REVIEW_CLOCKS='),app.indexOf('function closeClockPicker(')),context);
  vm.runInNewContext(app.slice(app.indexOf('async function saveDayReview('),app.indexOf('function calendarDateChanged(')),context);
  const initialClocks={am_in:'08:00:00',am_out:'',pm_in:'',pm_out:'',aja_out:'',aja_in:''};
  for(const [key,val] of Object.entries(initialClocks))node('clock-'+key.replaceAll('_','-')).value=val;
  node('review-ut-hours').value='0';node('review-ut-minutes').value='00';
  context.dayReviewContext={account:session,initialClocks,initialUndertime:{hours:'0',minutes:'00'},
    initialTravelReference:'',day:{review:{official_activity:null}}};
  const update=()=>{context.syncDayReviewSave();return node('save-day-review').disabled;};
  assert.equal(update(),true);
  // Guard a direct submit too: there is deliberately no API function in this context.
  await context.saveDayReview({preventDefault(){}});
  node('clock-am-in').value='08:00';assert.equal(update(),true);
  node('clock-am-in').value='08:01';assert.equal(update(),false);
  node('clock-am-in').value='08:00:00';assert.equal(update(),true);
  node('review-ut-minutes').value='0';assert.equal(update(),true);
  node('review-ut-minutes').value='15';assert.equal(update(),false);
  node('review-ut-minutes').value='00';assert.equal(update(),true);
  node('review-official-name').value=' General Assembly ';assert.equal(update(),false);
  node('review-official-name').value='  ';assert.equal(update(),true);
  node('review-official-name').value='Training';
  context.dayReviewContext.saving=true;assert.equal(update(),true);
  context.dayReviewContext.saving=false;assert.equal(update(),false);
  context.dayReviewContext.day.travel_order=true;
  node('review-reference').value='TO-01';assert.equal(update(),false);
  node('review-reference').value='';assert.equal(update(),true);
});
