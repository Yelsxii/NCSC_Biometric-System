const {test}=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const path=require('node:path');
const vm=require('node:vm');
const read=file=>fs.readFileSync(path.join(__dirname,'../app',file),'utf8');

function element(){
  return {children:[],dataset:{},textContent:'',append(...nodes){this.children.push(...nodes);},querySelector(selector){return (this.nodes??={})[selector]??=element();}};
}
const confirmed={status:'cancelled',cancelled_at:'2026-12-21',cancellation_request:{decision:'confirmed',requested_at:'2026-12-04',decided_at:'2026-12-21',reason:'Activity did not proceed.'}};
const automatic={...confirmed,cancellation_request:{...confirmed.cancellation_request,decision:'auto_cancelled',decided_at:'2026-12-11'}};
const direct={status:'cancelled',cancelled_at:'2026-12-03'};
for(const [file,labels,fn,end] of [
  ['static/app.js','ajaStatusLabels','ajaStatusLabel','function adminAjaAllowed('],
  ['static/employee-portal.js','filingStatusLabels','filingStatusLabel','function setError('],
]){
  const code=read(file);
  const context=vm.createContext({document:{createElement:element}});
  vm.runInContext(code.slice(code.indexOf('const '+labels+'='),code.indexOf(end)),context);
  vm.runInContext(read('static/aja-status-filter.js'),context);
  const label=context[fn];
  test(file+' uses one Cancelled status for manual, HR-confirmed, and automatic cancellations',()=>{
    for(const filing of [confirmed,automatic,direct]){
      assert.equal(label(filing.status,filing),'Cancelled');
      assert.equal(context.matchesAjaStatusFilter(filing,'status:Cancelled',label),true);
    }
    assert.equal(label('cancellation_pending'),'Cancellation pending');
    assert.equal(context.matchesAjaStatusFilter({status:'cancellation_pending'},'status:Cancelled',label),false);
    const select={value:'all',options:[],replaceChildren(...options){this.options=options;}};
    context.syncAjaStatusFilter(select,[confirmed,automatic,direct],label);
    assert.equal(select.options.filter(o=>o.textContent==='Cancelled').length,1);
    assert.equal(select.options.some(o=>o.textContent==='Late cancellation'||o.textContent==='Filing cancelled'),false);
  });
  test(file+' records request and decision dates without blaming the employee for HR processing time',()=>{
    const card=context.renderAjaCancellation(confirmed,v=>v);
    assert.equal(card.querySelector('strong').textContent,'Cancelled');
    assert.equal(card.querySelector('small').textContent,'2026-12-21');
    assert.equal(card.querySelector('.aja-cancellation-copy').children[0].textContent,'Confirmed by HR');
    assert.equal(card.querySelector('.aja-cancellation-copy').children[1].textContent,'Requested 2026-12-04');
    assert.equal(card.children[0].children[1].textContent,'Activity did not proceed.');
    const auto=context.renderAjaCancellation(automatic,v=>v);
    assert.equal(auto.querySelector('strong').textContent,'Cancelled');
    assert.match(auto.querySelector('.aja-cancellation-copy').children[0].textContent,/Automatically cancelled.*without HR action/);
    assert.equal(auto.querySelector('small').textContent,'2026-12-11');
    const early=context.renderAjaCancellation(direct,v=>v);
    assert.equal(early.querySelector('strong').textContent,'Cancelled');
    assert.equal(early.querySelector('.aja-cancellation-copy').children[0].textContent,'Cancelled directly');
  });
}
test('initial HR and employee AJA filter options match the final status',()=>{
  for(const file of ['index.html','employee.html']){
    const markup=read(file);
    assert.equal(markup.includes('value="status:Cancelled"'),true);
    assert.equal(markup.includes('value="status:Late cancellation"'),false);
    assert.equal(markup.includes('value="status:Filing cancelled"'),false);
  }
});
