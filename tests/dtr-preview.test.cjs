const {test}=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const vm=require('node:vm');
const path=require('node:path');
const root=path.join(__dirname,'..');
const source=fs.readFileSync(path.join(root,'app/static/dtr-preview.js'),'utf8');
const app=fs.readFileSync(path.join(root,'app/static/app.js'),'utf8');
const esc=v=>String(v).replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;');
const holiday='Feast of the Immaculate Conception of Mary';

test('named holidays remain in attendance, while every DTR category prints HOLIDAY',()=>{
  const context={esc,durationText:()=> '08:00:00',slotCell:(day,key)=>'<td>'+esc(day.display_slots[key]?.happened_at.slice(11,16)||'')+'</td>'};
  vm.runInNewContext(app.slice(app.indexOf('function attendanceTimeCells('),app.indexOf('function manilaClock(')),context);
  vm.runInNewContext(source.slice(0,source.indexOf('function civilDtrCopy(')),context);
  const day={date:'2026-12-08',day:'Tue',calendar:{holiday_name:holiday},display_remark:holiday,has_attendance_entries:false,
    display_slots:{},monitoring:{undertime_seconds:null},aja_periods:[],scans:[]};
  assert.match(context.attendanceTimeCells(day),new RegExp(holiday.toUpperCase()));
  for(const category of ['COS','Permanent','OJT','GIP']){
    const printed=context.dtrPrintRows({month:'2026-12',days:[day]},category);
    assert.match(printed,/<td colspan="4" class="special-day">HOLIDAY<\/td>/);
    assert.ok(!printed.toUpperCase().includes(holiday.toUpperCase()));
    const worked={...day,has_attendance_entries:true,display_slots:{am_in:{happened_at:'2026-12-08 08:00:00'},am_out:{happened_at:'2026-12-08 12:00:00'}}};
    const workedPrint=context.dtrPrintRows({month:'2026-12',days:[worked]},category);
    assert.match(workedPrint,/>0?8:00<\/span>/);
    assert.match(workedPrint,/>12:00<\/span>/);
    assert.doesNotMatch(workedPrint,/<td colspan="4" class="special-day">HOLIDAY<\/td>/);
    assert.ok(!workedPrint.toUpperCase().includes(holiday.toUpperCase()));
  }
});

test('DTR starts and reopens at 75%, with independent zoom and Fit Page',()=>{
  const stage={clientWidth:640,clientHeight:620,scrollTop:0,scrollLeft:0};
  const canvas={hidden:false,parentElement:stage,style:{}};
  const frame={hidden:false,style:{}};
  const nodes=new Map([['dtr-paper-canvas',canvas],['dtr-preview-frame',frame]]);
  const $=id=>{
    if(!nodes.has(id))nodes.set(id,{value:'',style:{},setAttribute(k,v){this[k]=v;}});
    return nodes.get(id);
  };
  $('dtr-preview-paper').value='folio';$('detail-month').value='2026-12';
  const dialog=$('dtr-preview-dialog');dialog.showModal=()=>{dialog.open=true;};
  const context={$,esc,session:{},selectedEmployee:'QA',activeDtr:{employee_code:'QA',month:'2026-12'},
    getComputedStyle:()=>({paddingTop:'14px',paddingBottom:'58px',paddingLeft:'14px',paddingRight:'14px'})};
  vm.runInNewContext(source.slice(0,source.indexOf('function freshDtrFrame('))+source.slice(source.indexOf('function fitDtrPaper('),source.indexOf('function assignedDtrCategory('))+source.slice(source.indexOf('function openDtrFormPreview('),source.indexOf('function closeDtrPreview(')),context);
  context.renderDtrPreview=()=>context.fitDtrPaper();
  context.openDtrFormPreview(false);
  assert.equal($('dtr-zoom-value').textContent,'75%');
  assert.equal($('dtr-zoom-fit')['aria-pressed'],'false');
  context.changeDtrZoom(1);
  assert.equal($('dtr-zoom-value').textContent,'90%');
  context.changeDtrZoom(0);
  assert.equal($('dtr-zoom-fit')['aria-pressed'],'true');
  assert.ok(parseFloat(canvas.style.width)<=stage.clientWidth-28);
  assert.ok(parseFloat(canvas.style.height)<=stage.clientHeight-72);
  dialog.open=false;
  context.openDtrFormPreview(false);
  assert.equal($('dtr-zoom-value').textContent,'75%');
});
