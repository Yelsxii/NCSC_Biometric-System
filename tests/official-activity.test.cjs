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

test('official activity controls are inside existing attendance edit modal',()=>{
  const editor=html.slice(html.indexOf('<dialog id="day-review-dialog"'),html.indexOf('<dialog id="dtr-preview-dialog"'));
  for(const id of ['review-mode-regular','review-mode-official','review-official-name','review-official-document','review-official-reference','review-official-hours','review-official-minutes','save-day-review']){
    assert.ok(editor.includes('id="'+id+'"'));
  }
  assert.match(editor,/id="review-official-section" class="review-field-section hidden"/);
  assert.match(app,/payload\.official_activity=\{name,document,reference:/);
  assert.match(app,/loadDetail\(\{quiet:true,refreshInternship:true\}\)/);
});

test('switching activity mode hides and disables regular controls without discarding values',()=>{
  const fields=new Map();
  const node=id=>{
    if(!fields.has(id))fields.set(id,{value:'',disabled:false,required:false,attributes:{},classList:{hidden:false,toggle(k,v){this.hidden=v;}},setAttribute(k,v){this.attributes[k]=v;}});
    return fields.get(id);
  };
  const clock={disabled:false,value:'08:00'},protectedClock={disabled:true,value:'12:00'};
  const d={day:{travel_order:false},account:{role:'admin'},regularDisabled:[[clock,false],[protectedClock,true]]};
  const context={$:node,dayReviewContext:d,closeClockPicker:()=>{}};
  vm.runInNewContext(app.slice(app.indexOf('const OFFICIAL_ACTIVITY_FIELDS='),app.indexOf('function openDayReview(')),context);
  context.setDayReviewMode(true);
  assert.equal(node('review-time-section').classList.hidden,true);
  assert.equal(node('review-official-section').classList.hidden,false);
  assert.equal(node('review-official-name').required,true);
  assert.equal(node('review-official-reference').required,false);
  assert.equal(clock.disabled,true);
  context.setDayReviewMode(false);
  assert.equal(node('review-time-section').classList.hidden,false);
  assert.equal(node('review-official-name').disabled,true);
  assert.equal(node('review-official-name').required,false);
  assert.equal(clock.disabled,false);
  assert.equal(protectedClock.disabled,true);
  assert.equal(clock.value,'08:00');
});

test('attendance row and DTR export show activity and credit without invented clock entries',()=>{
  const day={date:'2026-12-17',official_activity:activity,calendar:{holiday_name:''},display_slots:{},monitoring:{total_seconds:28800,undertime_seconds:0}};
  const context={esc:escape,durationText:seconds=>[Math.floor(seconds/3600),0,0].map(n=>String(n).padStart(2,'0')).join(':')};
  vm.runInNewContext(app.slice(app.indexOf('function attendanceTimeCells('),app.indexOf('function manilaClock(')),context);
  const cells=context.attendanceTimeCells(day);
  assert.match(cells,/colspan="4".*OFFICIAL ACTIVITY/);
  assert.match(cells,/Attendance Sheet.*QA-01/);
  vm.runInNewContext(print.slice(0,print.indexOf('function civilDtrCopy(')),context);
  for(const category of ['COS','Permanent','OJT','GIP']){
    const rendered=context.dtrPrintRows({month:'2026-12',days:[day]},category);
    assert.match(rendered,/General Assembly &lt;QA&gt; \(8h 00m\)/);
    assert.doesNotMatch(rendered,/08:00.+12:00|13:00.+17:00/);
    if(category==='GIP')assert.match(rendered,/rowspan="1">08:00<\/td>/);
  }
});
