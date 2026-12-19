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
  assert.match(card,/background:#f1f6fc/);
  assert.doesNotMatch(card,/linear-gradient/);
  assert.match(rule('.intern-values .intern-unit'),/display:inline/);
  assert.match(rule('.intern-values small'),/font-size:10\.5px/);
  assert.match(rule('.intern-values strong'),/font-size:14px/);
  const emphasis=rule('.intern-values');
  assert.match(card,/padding:0 10px 0 0/);
  assert.match(emphasis,/align-self:stretch/);
  assert.match(emphasis,/padding:6px 12px 6px 10px/);
  assert.match(emphasis,/background:#c8ddfc;box-shadow:none/);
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
  assert.match(html,/workspace\.css\?v=employees-275-shared-offset/);
  assert.match(html,/attendance-insights\.css\?v=9-edge-to-edge-hours/);
  assert.match(html,/attendance-insights\.js\?v=9-edge-to-edge-hours/);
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
