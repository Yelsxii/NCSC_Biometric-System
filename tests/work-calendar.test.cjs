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

test('fixed work arrangements have no end button and WFH moves to history after the daily window',async()=>{
  const h=harness();
  h.payload.now='2026-12-21 17:01:00';
  h.payload.arrangements=[
    {id:1,kind:'wfh',start_at:'2026-12-21 00:00:00',end_at:'2026-12-22 00:00:00',employees:[],selected_dates:['2026-12-21']},
    {id:2,kind:'suspension',start_at:'2026-12-21 00:00:00',end_at:'2026-12-22 00:00:00',employees:[]},
    {id:3,kind:'suspension',start_at:'2026-12-21 14:00:00',end_at:null,employees:[]}
  ];
  await h.load();
  const cards=h.q('wc-arrangement-cards').children;
  assert.equal(cards.length,2);
  assert.equal(cards[0].children[2].children.length,1);
  assert.equal(cards[1].children[2].children[1].textContent,'End arrangement');
  h.q('wc-arrangement-history').click();
  assert.equal(h.q('wc-arrangement-cards').children[0].dataset.state,'Ended');
});
test('mixed date modes use shared picker and carry explicit dates in every arrangement type',()=>{
  const html=fs.readFileSync(path.join(__dirname,'../app/index.html'),'utf8');
  const picker=fs.readFileSync(path.join(__dirname,'../app/static/leave-management.js'),'utf8');
  for(const mode of ['single','range','multiple'])assert(html.includes('name="date_mode" value="'+mode+'"'));
  assert(picker.includes('window.NcscWorkCalendar.setDates(dates)'));
  assert(source.includes('selected_dates:multiple?selectedDates:null'));
});
