const {test}=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const path=require('node:path');
const vm=require('node:vm');
const root=path.join(__dirname,'..');
const html=fs.readFileSync(path.join(root,'app/index.html'),'utf8');
const source=fs.readFileSync(path.join(root,'app/static/attendance-insights.js'),'utf8');
const styles=fs.readFileSync(path.join(root,'app/static/attendance-insights.css'),'utf8');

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
test('employee identity stays full-width; month, compact OJT metrics and rightmost export share controls row',()=>{
  const header=html.slice(html.indexOf('<div class="sheet-header">'),html.indexOf('<div class="sheet-controls">'));
  assert.ok(header.includes('<h2 id="detail-name">'));
  assert.ok(!header.includes('id="internship-progress"'));
  const controls=html.slice(html.indexOf('<div class="sheet-controls">'),html.indexOf('<div class="sheet-toolbar">'));
  assert.ok(controls.indexOf('id="detail-month-trigger"')<controls.indexOf('id="internship-progress"'));
  assert.ok(controls.indexOf('id="internship-progress"')<controls.indexOf('id="offset-assessment-open"'));
  assert.ok(controls.indexOf('id="offset-assessment-open"')<controls.indexOf('id="dtr-form-preview"'));
  assert.ok(styles.includes('grid-template-columns:auto minmax(0,1fr) auto'));
  assert.ok(styles.includes('background:#f1f6fc'));
  const card=styles.slice(styles.indexOf('.workspace .attendance-sheet .internship-progress{'),styles.indexOf('@media(max-width:1050px)'));
  assert.ok(!card.includes('linear-gradient'));
  assert.ok(styles.includes('.sheet-identity{'));
  assert.ok(styles.includes('flex-wrap:nowrap;min-width:max-content'));
  assert.ok(styles.includes('@media(max-width:1050px)'));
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
