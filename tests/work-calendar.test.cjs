const {test}=require('node:test');
const assert=require('node:assert/strict');
const fs=require('node:fs');
const path=require('node:path');
const vm=require('node:vm');
const source=fs.readFileSync(path.join(__dirname,'../app/static/work-calendar.js'),'utf8');

function harness(){
  const nodes=new Map();
  function element(){
    return {
      children:[],dataset:{},attributes:{},hidden:false,textContent:'',
      append(...children){this.children.push(...children);},
      replaceChildren(...children){this.children=children;},
      setAttribute(key,value){this.attributes[key]=value;},
      removeAttribute(key){delete this.attributes[key];},
      addEventListener(type,listener){this[type]=listener;},
      querySelector(){return this.span??=element();},
    };
  }
  const q=id=>{if(!nodes.has(id))nodes.set(id,element());return nodes.get(id);};
  const dates=[
    {day:'2026-12-24',name:'Christmas Eve',origin:'National calendar'},
    {day:'2026-12-25',name:'Christmas Day',origin:'National calendar'},
    {day:'2026-12-30',name:'Rizal Day',origin:'National calendar'},
    {day:'2026-12-31',name:'Last day of the year',origin:'National calendar'},
    {day:'2027-01-01',name:'New Year’s Day',origin:'National calendar'},
  ];
  const payload={now:'2026-12-24 09:00:00',monthly:{month:'2026-12',holidays:dates.slice(0,4),arrangements:[]},arrangements:[],anomalies:[],holidays:{enabled:true,status:{},review:[],upcoming:[],office_upcoming:dates}};
  const context=vm.createContext({document:{getElementById:q,createElement:element},window:{},session:{role:'admin'},currentPage:'work-calendar',api:async()=>payload,toast(message){throw Error(message);}});
  vm.runInContext(source,context);
  return {q,dates,payload,load:()=>context.window.NcscWorkCalendar.load()};
}
test('holiday list shows weekday only beside month and day, preserving accessible dates across years',async()=>{
  const h=harness();
  await h.load();
  const list=h.q('wc-office-holidays'),more=h.q('wc-holiday-more');
  const summaries=()=>list.children.map(row=>row.children[1].children.map(el=>el.textContent));
  assert.deepEqual(summaries()[0],['Christmas Eve','Thursday']);
  assert.equal(list.children.length,4);
  assert.equal(more.hidden,false);
  more.click();
  assert.equal(list.children.length,5);
  assert.deepEqual(summaries()[4],['New Year’s Day','Friday']);
  assert.equal(list.children[4].children[0].attributes['role'],'img');
  assert.equal(list.children[4].children[0].attributes['aria-label'],'Jan 1, 2027');
  assert.equal(more.textContent,'Show less');
  more.click();
  assert.equal(list.children.length,4);
  assert.equal(h.dates[0].origin,'National calendar');
});
test('selected holiday retains its name without an empty or redundant source subtitle',async()=>{
  const h=harness();
  await h.load();
  const holiday=h.q('wc-day-events').children[0];
  assert.equal(holiday.children[0].dataset.kind,'holiday');
  assert.deepEqual(holiday.children[1].children.map(el=>el.textContent),['Christmas Eve']);
});

test('official arrangement cards highlight current orders without displaying reference text',async()=>{
  const h=harness();
  h.payload.arrangements=[{id:1,kind:'wfh',start_at:'2026-12-23 00:00:00',end_at:'2026-12-30 00:00:00',employees:[],reference:'Memo 51',remarks:'Internal reference'}];
  await h.load();
  const card=h.q('wc-arrangement-cards').children[0];
  assert.equal(card.dataset.state,'Active');
  assert.equal(card.children.length,3);
  assert.equal(card.children[0].children[0].textContent,'Work from home');
  assert.equal(card.children[2].children[0].textContent,'All employees');
});
