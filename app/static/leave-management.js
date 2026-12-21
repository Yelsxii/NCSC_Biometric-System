/* Shared employee/HR leave pilot. Sensitive application details are fetched
   only when the authenticated owner or administrator opens a record. */
(() => {
  "use strict";
  const $=id=>document.getElementById(id), form=$("leave-form"), admin=!form;
  const dialog=$("leave-review-dialog"), rowsNode=$("leave-rows");
  const labels={"pending":"For approval","recommended":"For approval","returned":"Returned","approval_recorded":"Approved","disapproval_recorded":"Disapproved","cancelled":"Cancelled","deferred":"Deferred"};
  const statusKey=r=>r.void_requested?"void_pending":r.utilization_voided?"voided":r.cancellation_requested?"cancellation_requested":r.status;
  const statusLabel=r=>r.void_requested?"Void requested":r.utilization_voided?"Voided":r.cancellation_requested?"Cancellation pending":r.status==="cancelled"?(r.cancelled_after_approval?"Cancelled after approval":"Cancelled"):r.utilization_confirmed?(r.leave_type==="Sick Leave"?"Completed":"Utilization confirmed"):r.can_confirm_utilization?"Awaiting utilization":(labels[r.status]||"For review");
  // Filtering follows the displayed lifecycle, independently of status-chip styling.
  const filterStatus=r=>r.void_requested||r.utilization_voided||r.cancellation_requested?statusKey(r):
    r.utilization_confirmed?"utilization_confirmed":r.can_confirm_utilization?"awaiting_utilization":r.status;
  const matchesLeaveFilter=(r,filter)=>filter==="all"||filterStatus(r)===filter||(filter==="pending"&&filterStatus(r)==="recommended");
  const studyServiceTerm=months=>months===6?"6 months":months===12?"1 year":months===24?"2 years":"Per signed contract";
  const studyServiceStatus=state=>({pending_fulfillment:"Pending fulfillment",for_verification:"For verification",contract_review:"Contract verification required",verified_on_subsequent_approval:"Verified at subsequent approval"})[state]||"For verification";
  // Display guidance only. Server-side documentary verification remains authoritative.
  function studyRequirementSentences(clearance,employee=false,combined=false){
    const sentences=[
      [employee?"Coordinate the signed ":"Verify the signed ","study leave contract",employee?" with HR and confirm":" (duration and service obligation),"],
      ["","CSC eligibility",","],
      ["","prior grant obligations"," and"],
      ["","agency requirements",employee?".":", including any earlier period under the same grant."]
    ];
    if(clearance)sentences.push(["","Accountability clearance"," is required for leave of thirty (30) calendar days or more."]);
    if(combined)sentences.push(["Verify ","actual absence"," against the work calendar."]);
    return sentences;
  }
  function renderStudyRequirementProse(node,sentences,heading){
    const signature=JSON.stringify(["prose",heading,sentences]);
    if(node.dataset.signature===signature)return;
    node.dataset.signature=signature;
    const title=document.createElement("strong"),body=document.createElement("div"),paragraph=document.createElement("span");
    title.className="leave-requirements-heading";title.textContent=heading;
    body.className="leave-requirements-row";
    for(const [i,[prefix,emphasis,suffix]] of sentences.entries()){
      if(i)paragraph.append(" ");
      const term=document.createElement("strong");term.textContent=emphasis;
      paragraph.append(prefix,term,suffix);
    }
    body.append(paragraph);node.replaceChildren(title,body);
  }
  function renderRequirementRows(node,rows,heading){
    const signature=JSON.stringify([heading,rows]);
    if(node.dataset.signature===signature)return;
    node.dataset.signature=signature;
    const title=document.createElement("strong"),list=document.createElement("div");
    title.className="leave-requirements-heading";title.textContent=heading;
    list.className="leave-requirements-rows";
    for(const [label,copy] of rows){
      const row=document.createElement("div");row.className="leave-requirements-row";
      if(label){const name=document.createElement("strong");name.textContent=label;row.append(name);}
      const description=document.createElement("span");description.textContent=copy;row.append(description);list.append(row);
    }
    node.replaceChildren(title,list);
  }
  const purposeTypes=new Set(["Maternity Leave","Allocated Maternity Leave","Wellness Leave"]); // legacy records retain their purpose
  const allocationLabel="Allocated Maternity Leave";
  const isAllocation=(type,details)=>type==="Others"&&String(details||"").trim().replace(/\s+/g," ").toLowerCase()===allocationLabel.toLowerCase();
  const mappedDetailTypes=new Set(["Vacation Leave","Special Privilege Leave","Sick Leave","Special Leave Benefits for Women","Others",...purposeTypes]);
  const maternityOptions={"105-day entitlement":"Childbirth (105 days)","120-day solo parent entitlement":"Qualified solo mother (120 days)","60-day entitlement":"60-day entitlement","30-day extension":"Extended maternity leave (up to 30 days)","Other HR-verified arrangement":"Other authorized arrangement"};
  const maternityBase={"105-day entitlement":105,"120-day solo parent entitlement":120,"60-day entitlement":60};
  const canAllocateMaternity=()=>form?.elements.leave_type.value==="Maternity Leave"&&["105-day entitlement","120-day solo parent entitlement"].includes($("leave-maternity-entitlement").value);
  const allocatedMaternityDays=()=>canAllocateMaternity()&&$("leave-allocating-toggle").checked?Number($("leave-allocation-days").value||0):0;
  const adoptionDefaults={"Primary adoptive parent":{claimant:"primary",unit:"calendar",limit:60},"Eligible spouse":{claimant:"spouse",unit:"working",limit:7}};
  const adoptionPlan=()=>form?.elements.leave_type.value==="Adoption Leave"&&!adoptionCase()?adoptionDefaults[form.elements.detail_option.value]:null;
  const adoptionSpouse=()=>!!adoptionCase()||adoptionPlan()?.claimant==="spouse";
  const adoptionUnit=()=>adoptionCase()?.unit||adoptionPlan()?.unit;
  const options={"Adoption Leave":Object.keys(adoptionDefaults),"Maternity Leave":Object.keys(maternityOptions),"Vacation Leave":["Within the Philippines","Abroad"],"Special Privilege Leave":["Within the Philippines","Abroad"],"Sick Leave":["In Hospital","Out Patient"],"Study Leave":["Completion of Master's Degree","BAR/Board Examination Review"]};
  const identity=()=>admin?session:account;
  const allowedTypes=()=>identity()?.allowed_leave_types||[];
  let leaveTypeSignature="";
  function syncEligibleTypes(){
    if(!form)return;
    const types=allowedTypes(),signature=JSON.stringify(types),select=form.elements.leave_type;
    if(signature===leaveTypeSignature)return;
    leaveTypeSignature=signature;
    const previous=select.value;
    select.replaceChildren(new Option("Select leave type",""),...types.map(t=>new Option(t,t)));
    select.value=types.includes(previous)?previous:types.length===1?types[0]:"";
    updateOptions();
  }
  const activePage=()=>document.querySelector("#workspace .nav-item[data-page].active")?.dataset.page;
  let rows=[], adoptionCases=[], adoptionLoading=false, selected=null, generation=0, busy=false, writing=false, showArchived=false, archiveBusy=false, leaveSelection=null;
  const listPath="leave/applications";
  const request=(path,body)=>admin?api("/api/"+path,{cache:"no-store",...(body===undefined?{}:{method:"POST",body:JSON.stringify(body)})}):call(path,body);
  const text=(id,value)=>{$(id).textContent=value||"—"};
  const error=(id,message)=>{const node=$(id);node.textContent=message||"";node.classList.toggle("hidden",!message)};
  const notify=message=>admin?toast(message):historyMessage(message);
  const isCurrent=(owner,token)=>owner===identity()&&token===generation;
  const leaveDateFormatter=new Intl.DateTimeFormat("en-PH",{month:"short",day:"numeric",year:"numeric",timeZone:"UTC"});
  const localDateFormatter=new Intl.DateTimeFormat("en-CA",{year:"numeric",month:"2-digit",day:"2-digit",timeZone:"Asia/Manila"});
  function dateText(value){if(!value)return "—";const d=new Date(value+"T00:00:00Z");return Number.isNaN(+d)?value:leaveDateFormatter.format(d)}
  function localReportDay(){const p=localDateFormatter.formatToParts(new Date());return ["year","month","day"].map(k=>p.find(x=>x.type===k).value).join("-");}
  function intermittentDates(row){
    return row?.adoption_selected_dates||row?.calculation?.adoption_selected_dates||row?.rehabilitation_selected_dates||row?.calculation?.rehabilitation_selected_dates||row?.vawc_selected_dates||row?.paternity_selected_dates||row?.solo_parent_selected_dates||row?.calamity_selected_dates||row?.calculation?.vawc_selected_dates||row?.calculation?.paternity_selected_dates||row?.calculation?.solo_parent_selected_dates||row?.calculation?.calamity_selected_dates;
  }
  function paternityDateList(row){
    const days=intermittentDates(row)||row?.form_working_dates;
    if(!Array.isArray(days)||!days.length)return "";
    return window.NcscFilingDisplay.selectedDatesLabel(days);
  }
  function workingDatesLabel(calc,start,end){
    if(calc?.mode!=="working"||!Array.isArray(calc.chargeable_dates)||!calc.chargeable_dates.length||!start||!end)return "";
    const span=(Date.parse(end)-Date.parse(start))/86400000+1;
    if(!Number.isFinite(span)||span<1||calc.requires_correction)return "";
    return paternityDateList({paternity_selected_dates:calc.chargeable_dates});
  }
  function period(row){const exact=paternityDateList(row);if(exact)return exact+(row.session==="am"?" (AM)":row.session==="pm"?" (PM)":"");return dateText(row.start_date)+(row.end_date!==row.start_date?" – "+dateText(row.end_date):"")+(row.session==="am"?" (AM)":row.session==="pm"?" (PM)":"")}

  function filingDates(row){
    if(!row?.start_date||!row?.end_date)return "—";
    const exact=paternityDateList(row);if(exact)return exact+(row.session==="am"?" (AM)":row.session==="pm"?" (PM)":"");
    const start=row.start_date,end=row.end_date;
    const range=conflictDateRange(start,end)+(start.slice(0,4)===end.slice(0,4)?", "+start.slice(0,4):"");
    return range+(row.session==="am"?" (AM)":row.session==="pm"?" (PM)":"");
  }

  // Keep the original select/date inputs as the only submitted values.
  // Use the same profile-select menu classes as AJA's filing status control.
  const pickerControls=[];
  let dateControl=null;
  const closePickers=()=>{pickerControls.forEach(c=>c.close());dateControl?.close();};
  const refreshPickers=()=>{pickerControls.forEach(c=>c.refresh());dateControl?.refresh();};
  function enhanceSelect(select){
    const field=select.closest(".profile-select-field"),label=field.querySelector("label");
    const trigger=document.createElement("button"),menu=document.createElement("div");
    if(typeof menu.showPopover!=="function")return;
    trigger.type="button";trigger.className="profile-select-trigger";trigger.id=select.id+"-trigger";
    trigger.innerHTML='<span></span><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="m6 9 6 6 6-6"/></svg>';
    const value=trigger.querySelector("span");value.id=select.id+"-value";
    label.id=label.id||select.id+"-label";
    trigger.setAttribute("aria-labelledby",label.id+" "+value.id);
    trigger.setAttribute("aria-haspopup","listbox");trigger.setAttribute("aria-expanded","false");
    menu.id=select.id+"-menu";menu.className="profile-select-menu";menu.setAttribute("popover","manual");
    menu.setAttribute("role","listbox");menu.setAttribute("aria-labelledby",label.id);trigger.setAttribute("aria-controls",menu.id);
    let signature="",buttons=[];
    const isOpen=()=>menu.matches(":popover-open");
    function close(restore=false){if(isOpen())menu.hidePopover();trigger.setAttribute("aria-expanded","false");if(restore&&!trigger.disabled)trigger.focus({preventScroll:true});}
    function refresh(){
      const source=[...select.options].filter(o=>select.name!=="leave_type"||o.value),next=JSON.stringify(source.map(o=>[o.value,o.textContent,o.disabled]));
      if(next!==signature){
        signature=next;
        buttons=source.map(o=>{
          const b=document.createElement("button");b.type="button";b.tabIndex=-1;b.dataset.value=o.value;
          b.setAttribute("role","option");b.textContent=o.textContent;b.disabled=o.disabled;
          b.addEventListener("click",()=>{if(select.disabled||b.disabled)return;select.value=o.value;close(true);select.dispatchEvent(new Event("change",{bubbles:true}));});
          return b;
        });menu.replaceChildren(...buttons);
      }
      value.textContent=select.selectedOptions[0]?.textContent||"Select";
      trigger.dataset.empty=String(!select.value);trigger.disabled=select.disabled;
      trigger.setAttribute("aria-required",String(select.required));
      buttons.forEach(b=>b.setAttribute("aria-selected",String(b.dataset.value===select.value)));
      if(select.disabled||field.hidden)close();
    }
    function place(){
      if(!isOpen())return;
      const r=trigger.getBoundingClientRect(),margin=8,gap=5;
      const width=Math.min(r.width,innerWidth-2*margin);
      menu.style.width=width+"px";menu.style.left=Math.max(margin,Math.min(r.left,innerWidth-width-margin))+"px";
      menu.style.maxHeight="none";
      NCSCPickerPosition.place(trigger,menu,{maxHeight:select.name==="leave_type"?320:300,minVisible:68,horizontal:false});
    }
    function open(){
      if(trigger.disabled||field.hidden)return;
      closePickers();refresh();menu.showPopover();place();trigger.setAttribute("aria-expanded","true");
      const selectedButton=buttons.find(b=>!b.disabled&&b.dataset.value===select.value)||buttons.find(b=>!b.disabled);
      selectedButton?.focus({preventScroll:true});selectedButton?.scrollIntoView({block:"nearest",inline:"nearest"});
    }
    trigger.addEventListener("click",()=>isOpen()?close(true):open());
    trigger.addEventListener("keydown",e=>{if(["ArrowDown","ArrowUp"].includes(e.key)){e.preventDefault();open();}});
    menu.addEventListener("keydown",e=>{
      const enabled=buttons.filter(b=>!b.disabled),i=enabled.indexOf(document.activeElement);
      if(["ArrowDown","ArrowUp","Home","End"].includes(e.key)){e.preventDefault();const next=e.key==="Home"?0:e.key==="End"?enabled.length-1:Math.max(0,Math.min(enabled.length-1,i+(e.key==="ArrowDown"?1:-1)));enabled[next]?.focus({preventScroll:true});enabled[next]?.scrollIntoView({block:"nearest",inline:"nearest"});}
      else if(e.key==="Escape"){e.preventDefault();e.stopPropagation();close(true);}
      else if(e.key==="Tab"){close(true);}
    });
    const outside=e=>{if(isOpen()&&!trigger.contains(e.target)&&!menu.contains(e.target))close();};
    document.addEventListener("pointerdown",outside,true);
    menu.addEventListener("toggle",()=>trigger.setAttribute("aria-expanded",String(isOpen())));
    select.addEventListener("change",refresh);
    select.addEventListener("invalid",e=>{e.preventDefault();trigger.focus({preventScroll:true});});
    field.append(trigger,menu);field.classList.add("enhanced");select.tabIndex=-1;label.htmlFor=trigger.id;
    const control={refresh,close,destroy(){close();document.removeEventListener("pointerdown",outside,true);const i=pickerControls.indexOf(control);if(i>=0)pickerControls.splice(i,1);}};
    pickerControls.push(control);refresh();return control;
  }
  // Short sets remain visible, with the native select as the single source
  // of submitted values. Use roving focus and arrow keys for radio groups.
  function enhanceChoice(select,modeFor){
    const field=select.closest(".profile-select-field"),label=field.querySelector("label");
    const group=document.createElement("div"),indicator=document.createElement("span");
    group.className="leave-choice-group";group.setAttribute("role","radiogroup");
    group.setAttribute("aria-labelledby",label.id);group.id=select.id+"-choices";
    indicator.className="leave-choice-indicator";indicator.setAttribute("aria-hidden","true");
    let signature="",buttons=[];
    function choose(button){
      if(!button||button.disabled||select.disabled)return;
      select.value=button.dataset.value;
      select.dispatchEvent(new Event("change",{bubbles:true}));
    }
    function refresh(){
      const mode=modeFor(),source=[...select.options].filter(o=>o.value!==""),
        next=JSON.stringify([mode,...source.map(o=>[o.value,o.textContent,o.disabled])]);
      if(next!==signature){
        signature=next;group.dataset.mode=mode;group.dataset.count=String(source.length);
        group.style.setProperty("--choice-count",String(Math.max(1,source.length)));
        buttons=source.map(o=>{
          const b=document.createElement("button");b.type="button";b.className="leave-choice";
          b.dataset.value=o.value;b.setAttribute("role","radio");b.textContent=select.name==="session"?({full:"Full day",am:"Half-day AM",pm:"Half-day PM"}[o.value]||o.textContent):o.textContent;
          if(select.name==="session")b.setAttribute("aria-label",o.textContent);
          b.addEventListener("click",()=>choose(b));return b;
        });
        group.replaceChildren(indicator,...buttons);
      }
      const index=buttons.findIndex(b=>b.dataset.value===select.value);
      group.dataset.selected=String(index>=0);group.style.setProperty("--choice-index",String(Math.max(0,index)));
      group.setAttribute("aria-required",String(select.required));group.setAttribute("aria-disabled",String(select.disabled));
      buttons.forEach(b=>{b.disabled=select.disabled||source.find(o=>o.value===b.dataset.value)?.disabled===true;});
      const focusable=buttons.find(b=>b.dataset.value===select.value&&!b.disabled)||buttons.find(b=>!b.disabled);
      buttons.forEach(b=>{b.setAttribute("aria-checked",String(b.dataset.value===select.value));b.tabIndex=b===focusable?0:-1;});
    }
    group.addEventListener("keydown",e=>{
      const enabled=buttons.filter(b=>!b.disabled);
      if(!enabled.length||!["ArrowLeft","ArrowRight","ArrowUp","ArrowDown","Home","End"].includes(e.key))return;
      e.preventDefault();
      const i=enabled.indexOf(document.activeElement),delta=["ArrowLeft","ArrowUp"].includes(e.key)?-1:1;
      const n=e.key==="Home"?0:e.key==="End"?enabled.length-1:(Math.max(0,i)+delta+enabled.length)%enabled.length;
      const target=enabled[n];choose(target);target.focus({preventScroll:true});
    });
    select.addEventListener("change",refresh);
    select.addEventListener("invalid",e=>{e.preventDefault();buttons.find(b=>b.tabIndex===0)?.focus({preventScroll:true});});
    field.append(group);field.classList.add("enhanced");select.tabIndex=-1;
    label.removeAttribute("for");
    pickerControls.push({refresh,close(){}});refresh();
  }
  // Same period navigation as the employee filing calendar; available to HR too.
function creditPeriodNavigator(prefix,getMonth,setMonth,redraw,reposition){
 const picker=$(prefix+'-date-picker'),monthButton=$(prefix+'-month-label'),yearButton=$(prefix+'-year-label'),grid=$(prefix+'-period-grid');
 const prev=$(prefix+'-month-prev'),next=$(prefix+'-month-next');
 let mode='days',yearPointer='mouse';
 const months=Array.from({length:12},(_,i)=>new Intl.DateTimeFormat('en-US',{month:'short',timeZone:'UTC'}).format(new Date(Date.UTC(2000,i,1))));
 function render(){
  const date=getMonth(),y=date.getUTCFullYear(),m=date.getUTCMonth();
  monthButton.textContent=new Intl.DateTimeFormat('en-US',{month:'long',timeZone:'UTC'}).format(date);
  yearButton.textContent=String(y);
  monthButton.setAttribute('aria-pressed',String(mode==='months'));yearButton.setAttribute('aria-pressed',String(mode==='years'));
  picker.dataset.periodMode=mode;grid.hidden=mode==='days';
  const step=mode==='years'?'12 years':mode==='months'?'year':'month';
  prev.setAttribute('aria-label','Previous '+step);next.setAttribute('aria-label','Next '+step);
  prev.disabled=mode==='days'?y===1900&&m===0:mode==='months'?y===1900:Math.floor(y/12)*12<=1900;
  next.disabled=mode==='days'?y===2100&&m===11:mode==='months'?y===2100:Math.floor(y/12)*12+11>=2100;
  grid.replaceChildren();
  if(mode==='days')return false;
  const first=Math.floor(y/12)*12;
  grid.setAttribute('aria-label',mode==='years'?'Choose year':'Choose month');
  for(let i=0;i<12;i++){
   const value=mode==='years'?first+i:i,b=document.createElement('button');b.type='button';b.textContent=mode==='years'?String(value):months[i];
   b.disabled=mode==='years'&&(value<1900||value>2100);
   b.setAttribute('aria-pressed',String(value===(mode==='years'?y:m)));
   b.addEventListener('click',()=>{
    if(mode==='years'){setMonth(new Date(Date.UTC(value,m,1)));mode='months';}
    else{setMonth(new Date(Date.UTC(y,value,1)));mode='days';}
    refresh();(mode==='days'?monthButton:grid.querySelector('[aria-pressed="true"]'))?.focus({preventScroll:true});
   });grid.append(b);
  }
  return true;
 }
 function refresh(){redraw();reposition();}
 function toggle(target){mode=mode===target?'days':target;refresh();}
 monthButton.addEventListener('click',()=>toggle('months'));
 yearButton.addEventListener('pointerdown',e=>{yearPointer=e.pointerType||'mouse';});
 yearButton.addEventListener('click',e=>{if(e.detail===0||(yearPointer==='touch'&&e.detail===1))toggle('years');});
 yearButton.addEventListener('dblclick',e=>{if(yearPointer!=='touch'){e.preventDefault();toggle('years');}});
 for(const [button,delta] of [[prev,-1],[next,1]])button.addEventListener('click',()=>{
  const d=getMonth(),y=d.getUTCFullYear(),m=d.getUTCMonth();
  const target=mode==='days'?new Date(Date.UTC(y,m+delta,1)):new Date(Date.UTC(Math.max(1900,Math.min(2100,y+delta*(mode==='years'?12:1))),m,1));
  if(target.getUTCFullYear()<1900||target.getUTCFullYear()>2100)return;
  setMonth(target);refresh();
 });
 return {render,reset(){mode='days';},back(){if(mode==='days')return false;mode='days';refresh();monthButton.focus({preventScroll:true});return true;}};
}
  let paternitySelectedDates=[],arrangementOwner="";
  function intermittentPaternity(){
    if(!form)return false;
    const type=form.elements.leave_type.value;
    return type==="Adoption Leave"?adoptionSpouse()&&$("leave-solo-parent-arrangement").value==="intermittent":type==="Paternity Leave"?$("leave-paternity-arrangement").value==="intermittent":["Solo Parent Leave","10-Day VAWC Leave","Rehabilitation Privilege"].includes(type)?$("leave-solo-parent-arrangement").value==="intermittent":type==="Special Emergency (Calamity) Leave"&&$("leave-calamity-arrangement").value==="staggered";
  }
  function enhanceDates(customInputs=null,scrollContainer=null){
    const menu=$("leave-date-picker");
    if(!menu||typeof menu.showPopover!=="function")return null;
    const inputs=customInputs||[form.elements.start_date,form.elements.end_date,$("leave-paternity-date"),$("leave-paternity-maternity-end"),$("leave-calamity-date")].filter(Boolean),triggers=new Map();
    const menuHome=menu.parentNode,menuNext=menu.nextSibling;
    const currentDay=localReportDay;
    let active=null,draft="",month=new Date(currentDay().slice(0,7)+"-01T00:00:00Z");
    let multiDraft=[],workingMonths=new Map(),calendarEpoch=0;
    const workMulti=input=>!!customInputs&&input?.id==="wc-start-date"&&window.NcscWorkCalendar?.dateMode()==="multiple";
    const multi=()=>workMulti(active)||!customInputs&&active===form.elements.start_date&&intermittentPaternity();
    const multiLimit=()=>workMulti(active)?31:form.elements.leave_type.value==="Adoption Leave"?(adoptionCase()?.remaining??adoptionPlan()?.limit??0):form.elements.leave_type.value==="Rehabilitation Privilege"?184:form.elements.leave_type.value==="10-Day VAWC Leave"?366:form.elements.leave_type.value==="Special Emergency (Calamity) Leave"?5:7;
    const workOnly=()=>!workMulti(active)&&((multi()&&!(form.elements.leave_type.value==="Adoption Leave"&&adoptionUnit()==="calendar"))||(!customInputs&&!!active&&[form.elements.start_date,form.elements.end_date].includes(active)&&(["Mandatory/Forced Leave","Paternity Leave","Solo Parent Leave","Special Privilege Leave","Wellness Leave","Special Emergency (Calamity) Leave","10-Day VAWC Leave"].includes(form.elements.leave_type.value)||adoptionUnit()==="working")));
    const isOpen=()=>menu.matches(":popover-open");
    function place(){
      if(!isOpen()||!active)return;
      NCSCPickerPosition.place(triggers.get(active),menu);
    }
    function close(restore=false){
      const trigger=triggers.get(active),externalHost=active?.id.startsWith("wc-")||active?.id.startsWith("intern-")||active?.id.startsWith("offset-");
      if(isOpen())menu.hidePopover();
      NCSCPickerPosition.release(menu);
      if(externalHost&&menu.parentNode!==menuHome)menuHome.insertBefore(menu,menuNext);
      for(const b of triggers.values())b.setAttribute("aria-expanded","false");
      active=null;if(restore&&trigger&&!trigger.disabled)trigger.focus({preventScroll:true});
    }
    function refresh(){
      for(const input of inputs){const trigger=triggers.get(input);trigger.querySelector("span").textContent=workMulti(input)?(window.NcscWorkCalendar.selectedDates().length?window.NcscWorkCalendar.selectedDates().length+" selected dates":"Select dates"):!customInputs&&input===form.elements.start_date&&intermittentPaternity()?(paternitySelectedDates.length?paternitySelectedDates.length+" selected dates":form.elements.leave_type.value==="Adoption Leave"&&adoptionUnit()==="calendar"?"Select calendar dates":"Select working dates"):input.value?dateText(input.value):"Select date";trigger.dataset.empty=String(!input.value);trigger.disabled=input.disabled;trigger.title=input.title||"";}
      if(active?.disabled)close();
      else if(active&&isOpen()&&!customInputs&&form.elements.leave_type.value==="Study Leave"){render();place();}
    }
    const nav=(typeof calendarPeriodNavigator==="function"?calendarPeriodNavigator:creditPeriodNavigator)("leave",()=>month,d=>{month=d;},render,place);
    function allowed(day){return day>=(active?.min||"2000-01-01")&&day<=(active?.max||"2100-12-31");}
    function monthSchedule(key=month.toISOString().slice(0,10)){
      if(!workingMonths.has(key)){
        const entry={pending:true};workingMonths.set(key,entry);
        const epoch=calendarEpoch,owner=identity();
        request("leave/paternity-calendar?"+new URLSearchParams({month:key,leave_type:form.elements.leave_type.value,...(form.elements.leave_type.value==="Rehabilitation Privilege"?{session:form.elements.session.value}:{})})).then(result=>{
          if(epoch!==calendarEpoch||owner!==identity())return;
          entry.days=new Set(result.working_dates);entry.provisional=!!result.provisional;
        }).catch(()=>{entry.error=true;}).finally(()=>{
          entry.pending=false;
          if(epoch===calendarEpoch&&owner===identity()&&workOnly()&&isOpen()&&(month.toISOString().slice(0,10)===key||adoptionWorkingEnd())){render();place();}
        });
      }
      return workingMonths.get(key);
    }
    const adoptionWorkingEnd=()=>!customInputs&&active===form.elements.end_date&&form.elements.leave_type.value==="Adoption Leave"&&adoptionUnit()==="working"&&!!form.elements.start_date.value;
    function adoptionRangeSchedule(){
      if(!adoptionWorkingEnd())return null;
      const start=form.elements.start_date.value,first=new Date(start.slice(0,7)+"-01T00:00:00Z"),entries=[];
      if(month<first||month.getTime()-first.getTime()>366*86400000)return {outside:true};
      for(let cursor=first;cursor<=month;cursor=new Date(Date.UTC(cursor.getUTCFullYear(),cursor.getUTCMonth()+1,1)))entries.push(monthSchedule(cursor.toISOString().slice(0,10)));
      return {pending:entries.some(x=>x.pending),error:entries.some(x=>x.error),provisional:entries.some(x=>x.provisional),days:entries.flatMap(x=>[...(x.days||[])])};
    }
    function render(){
      if(nav.render())return;
      const grid=$("leave-calendar-days"),y=month.getUTCFullYear(),m=month.getUTCMonth(),today=currentDay();
      const schedule=workOnly()?monthSchedule():null,rangeSchedule=adoptionRangeSchedule();
      grid.replaceChildren();
      for(let i=0;i<new Date(Date.UTC(y,m,1)).getUTCDay();i++)grid.append(document.createElement("span"));
      for(let n=1;n<=new Date(Date.UTC(y,m+1,0)).getUTCDate();n++){
        const day=new Date(Date.UTC(y,m,n)).toISOString().slice(0,10),b=document.createElement("button");b.type="button";b.textContent=n;
        const alreadySelected=multi()&&multiDraft.includes(day),nonworking=workOnly()&&schedule?.days&&!schedule.days.has(day);
        const otherYear=multi()&&!workMulti(active)&&["Solo Parent Leave","Special Emergency (Calamity) Leave"].includes(form.elements.leave_type.value)&&multiDraft.length&&day.slice(0,4)!==multiDraft[0].slice(0,4);
        b.disabled=multi()?(!alreadySelected&&(!allowed(day)||(workOnly()&&!schedule?.days)||nonworking||otherYear||multiDraft.length>=multiLimit())):!allowed(day)||(workOnly()&&(!schedule?.days||nonworking));
        if(rangeSchedule&&(rangeSchedule.outside||rangeSchedule.pending||rangeSchedule.error||rangeSchedule.days.filter(d=>d>=form.elements.start_date.value&&d<=day).length>multiLimit()))b.disabled=true;
        if(nonworking){b.classList.add("is-paternity-nonworking");}
        b.setAttribute("aria-label",dateText(day)+(nonworking?" (non-working day)":""));b.setAttribute("aria-pressed",String(multi()?multiDraft.includes(day):day===draft));
        if(day===today){b.classList.add("is-current");b.setAttribute("aria-current","date");}
        b.addEventListener("click",()=>{
          if(!active||b.disabled||(!allowed(day)&&!alreadySelected))return;
          if(multi()){multiDraft=multiDraft.includes(day)?multiDraft.filter(d=>d!==day):[...multiDraft,day].sort();render();grid.querySelectorAll("button")[n-1]?.focus({preventScroll:true});return;}
          draft=day;
          // Employee From/To are single dates. Commit immediately so the
          // native value, date summary and quote update on the same click.
          if(!customInputs||active.id.startsWith("leave-report-")||active.id.startsWith("wc-")){commitDate(day);return;}
          render();grid.querySelectorAll("button")[n-1]?.focus({preventScroll:true});
        });grid.append(b);
      }
      $("leave-calendar-status").textContent=workMulti(active)?multiDraft.length+" of 31 dates selected":multi()?(schedule?.pending?"Checking work calendar…":schedule?.error?"Work calendar unavailable. Reopen the picker to retry.":(form.elements.leave_type.value==="Rehabilitation Privilege"?multiDraft.length+" working dates selected":multiDraft.length+" of "+multiLimit()+(form.elements.leave_type.value==="Adoption Leave"&&adoptionUnit()==="calendar"?" calendar dates selected":" working dates selected"))+(schedule?.provisional?". Calendar subject to updates.":"")) :workOnly()?(schedule?.pending?"Checking work calendar…":schedule?.error?"Work calendar unavailable. Reopen the picker to retry.":schedule?.provisional?"Select a working date. Calendar subject to updates.":"Select a working date."):draft?dateText(draft):"Choose a date.";
      if(rangeSchedule)$("leave-calendar-status").textContent=rangeSchedule.pending?"Checking work calendar…":rangeSchedule.error?"Work calendar unavailable. Reopen the picker to retry.":"Select an end date within "+multiLimit()+" working days."+(rangeSchedule.provisional?" Calendar subject to updates.":"");
      const invalidDraft=multi()&&multiDraft.some(day=>{const known=workingMonths.get(day.slice(0,7)+"-01");return !allowed(day)||workOnly()&&known?.days&&!known.days.has(day);});
      $("leave-date-apply").disabled=multi()?(!multiDraft.length||multiDraft.length>multiLimit()||!!invalidDraft||!!schedule?.pending||!!schedule?.error):!draft||!allowed(draft)||(workOnly()&&(!schedule?.days||!schedule.days.has(draft)));
    }
    function open(input){
      if(input.disabled)return;
      if(active===input&&isOpen()){close(true);return;}
      closePickers();active=input;draft=input.value;multiDraft=workMulti(input)?window.NcscWorkCalendar.selectedDates():multi()?[...paternitySelectedDates]:[];
      if(workOnly()){calendarEpoch++;workingMonths=new Map();}
      month=new Date((draft||input.min&&input.name==="end_date"&&input.min!=="2000-01-01"&&input.min||currentDay()).slice(0,7)+"-01T00:00:00Z");
      const reportDate=input.id.startsWith("leave-report-"),workCalendarDate=input.id.startsWith("wc-"),profileDate=input.id.startsWith("intern-"),offsetDate=input.id.startsWith("offset-");
      // A popover inside a closed credit-settings dialog is not interactive.
      // Host the shared picker in the active filing panel while choosing work dates.
      const host=workCalendarDate?input.closest("#wc-filing-panel"):(reportDate||profileDate||offsetDate)?input.closest("dialog"):null;
      if(host){if(menu.parentNode!==host)host.append(menu);}
      else if(menu.parentNode!==menuHome)menuHome.insertBefore(menu,menuNext);
      nav.reset();$("leave-picker-title").textContent=offsetDate?({"offset-start":"Select period start","offset-end":"Select period end","offset-date":"Select offset date"}[input.id]):profileDate?(input.id==="intern-start"?"Select internship start date":"Select target completion date"):workMulti(input)?"Select effective dates":multi()?(form.elements.leave_type.value==="Adoption Leave"&&adoptionUnit()==="calendar"?"Select calendar dates":"Select working dates"):input.id==="leave-paternity-maternity-end"?"Select maternity leave end":input.id==="leave-paternity-date"?"Select delivery date":input.id==="leave-calamity-date"?(form?.elements.leave_type.value==="Special Leave Benefits for Women"?"Select surgery date":form?.elements.leave_type.value==="Rehabilitation Privilege"?"Select accident date":"Select calamity date"):workCalendarDate?(input.name==="start_date"?"Select effective from":"Select effective through"):customInputs&&!reportDate?"Select effective date":input.name==="start_date"?"Select start date":"Select end date";
      render();menu.showPopover();NCSCPickerPosition.place(triggers.get(input),menu,{reveal:true});triggers.get(input).setAttribute("aria-expanded","true");
      (menu.querySelector(".aja-calendar-days [aria-pressed=true]:not(:disabled)")||menu.querySelector(".aja-calendar-days button:not(:disabled)"))?.focus({preventScroll:true});
    }
    for(const input of inputs){
      const field=input.closest(".leave-date-field"),label=field.querySelector("label"),b=document.createElement("button");
      b.type="button";b.id=input.id+"-trigger";b.className="travel-date-control";b.innerHTML='<span></span><svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><rect x="3" y="5" width="18" height="16" rx="3"/><path d="M8 3v4m8-4v4M3 10h18"/></svg>';
      b.querySelector("span").id=b.id+"-value";b.setAttribute("aria-labelledby",label.id+" "+b.id+"-value");b.setAttribute("aria-haspopup","dialog");b.setAttribute("aria-controls",menu.id);b.setAttribute("aria-expanded","false");b.setAttribute("aria-required",input.id.startsWith("intern-")?String(input.required):"true");
      b.addEventListener("click",()=>open(input));input.addEventListener("invalid",e=>{e.preventDefault();b.focus({preventScroll:true});});
      input.tabIndex=-1;field.append(b);field.classList.add("enhanced");label.htmlFor=b.id;triggers.set(input,b);
    }
    function commitDate(value){
      if(!active||value&&!allowed(value))return;
      const input=active;input.value=value;close(true);
      // Do not retain an end date that becomes invalid after moving From.
      if(!customInputs&&input===form.elements.start_date&&value&&form.elements.end_date.value&&(form.elements.end_date.value<value||(["Mandatory/Forced Leave","Special Privilege Leave","Wellness Leave","Solo Parent Leave","Special Emergency (Calamity) Leave"].includes(form.elements.leave_type.value)&&form.elements.end_date.value.slice(0,4)!==value.slice(0,4)))){
        form.elements.end_date.value="";
      }
      refresh();
      input.dispatchEvent(new Event("change",{bubbles:true}));
    }
    function commitMultiple(){
      if(workMulti(active)){const dates=[...multiDraft];close(true);window.NcscWorkCalendar.setDates(dates);refresh();return;}
      paternitySelectedDates=[...multiDraft].sort();
      form.elements.start_date.value=paternitySelectedDates[0]||"";
      form.elements.end_date.value=paternitySelectedDates.at(-1)||"";
      close(true);refresh();form.elements.start_date.dispatchEvent(new Event("change",{bubbles:true}));
    }
    $("leave-date-clear").addEventListener("click",()=>{if(multi()){multiDraft=[];commitMultiple();return;}draft="";commitDate("");});
    $("leave-date-apply").addEventListener("click",()=>multi()?commitMultiple():commitDate(draft));
    document.addEventListener("pointerdown",e=>{if(isOpen()&&!menu.contains(e.target)&&![...triggers.values()].some(b=>b.contains(e.target)))close();},true);
    menu.addEventListener("keydown",e=>{if(e.key==="Escape"){e.preventDefault();e.stopPropagation();if(!nav.back())close(true);}else if(e.key==="Tab"){close(true);}});
    (scrollContainer||form.querySelector(".aja-form-body")).addEventListener("scroll",()=>{if(isOpen())place();},{passive:true});
    if(customInputs&&inputs.some(input=>input.id.startsWith("wc-"))){
      const workBody=$("work-calendar-form")?.querySelector(".wc-body");
      workBody?.addEventListener("scroll",()=>{if(active?.id.startsWith("wc-")&&isOpen())place();},{passive:true});
    }
    if(customInputs&&inputs.some(input=>input.id.startsWith("intern-"))){
      $("profile-dialog")?.querySelector(".app-dialog-body")?.addEventListener("scroll",()=>{if(active?.id.startsWith("intern-")&&isOpen())place();},{passive:true});
    }
    if(customInputs&&inputs.some(input=>input.id.startsWith("offset-"))){
      $("offset-dialog")?.querySelector(".app-dialog-body")?.addEventListener("scroll",()=>{if(active?.id.startsWith("offset-")&&isOpen())place();},{passive:true});
    }
    $("wfh-form")?.querySelector(".aja-form-body")?.addEventListener("scroll",()=>{if(active?.id.startsWith("wfh-")&&isOpen())place();},{passive:true});
    refresh();return {refresh,close};
  }
  function setBusy(value){busy=value;leaveSelection?.sync();dialog.querySelectorAll("button,input,textarea,select").forEach(b=>b.disabled=value);if(admin){updateReviewActions();syncOutcomeActions();if(!value){dialog.querySelector(".filing-void-review")?.syncVoidReview?.();if(!dialog.open)refreshCreditAfterLeave();}}syncLeavePreviewControls();if(form){form.querySelectorAll("input,select,textarea,#leave-clear").forEach(b=>b.disabled=value);refreshForm();}}
  let resetCreditPage=()=>{}, creditPageBusy=()=>false,resetReport=()=>{},refreshCreditAfterLeave=()=>{};
  let captureCreditLocation=()=>null,restoreCreditLocation=()=>{},captureReportLocation=()=>null,restoreReportLocation=()=>{};
  function reset(){
    resetReport();resetCreditPage();
    closeLeaveCancellation(true);closeLeaveDefer(true);closeLeavePreview();
    closePickers();closeActionMenu();generation++;rows=[];adoptionCases=[];adoptionLoading=false;selected=null;busy=false;writing=false;showArchived=false;archiveBusy=false;leaveSelection?.reset();if(dialog.open)dialog.close();
    rowsNode.replaceChildren();$("leave-search").value="";$("leave-filter").value="all";text("leave-count","0 applications");refreshPickers();
    if(form){creditOverview=null;creditOverviewOwner=null;clearTimeout(quoteTimer);quoteEpoch++;quoteKey="";quoteResult=null;quotePending=false;form.reset();form.querySelectorAll("input,select,textarea,#leave-clear").forEach(b=>b.disabled=false);error("leave-form-error","");updateOptions();refreshForm();}
  }
  const actionMenu=$("leave-action-menu");
  if(actionMenu){const b=FilingVoid.menuButton("leave-menu-void");b.dataset.action="void";b.setAttribute("role","menuitem");actionMenu.querySelector('[data-action="archive"]').before(b);}
  let menuContext=null,cancelContext=null;
  function closeActionMenu(restore=false){
    const context=menuContext;menuContext=null;
    if(actionMenu?.matches(":popover-open"))actionMenu.hidePopover();
    if(context){context.trigger.setAttribute("aria-expanded","false");if(restore&&context.trigger.isConnected)context.trigger.focus({preventScroll:true});}
  }
  function showActionMenu(trigger,row){
    if(!actionMenu||busy||archiveBusy||!identity())return;
    if(menuContext?.trigger===trigger){closeActionMenu(true);return;}
    closePickers();closeActionMenu();
    if(typeof actionMenu.showPopover!=="function"){void open(row.reference);return;}
    menuContext={trigger,row,owner:identity()};
    const cancelAction=actionMenu.querySelector('[data-action="cancel"]');
    cancelAction.hidden=!(row.can_cancel||row.can_withdraw_cancellation)||!!row.archived;
    cancelAction.querySelector("span").textContent=row.can_withdraw_cancellation?"Withdraw request":row.status==="pending"?"Cancel filing":"Request cancellation";
    $("leave-menu-void").hidden=!row.can_request_void||!!row.archived;
    const archive=actionMenu.querySelector('[data-action="archive"]');archive.hidden=!row.archived&&!row.can_archive;archive.querySelector("span").textContent=row.archived?"Restore":"Archive";
    actionMenu.showPopover();
    const r=trigger.getBoundingClientRect(),w=actionMenu.offsetWidth,h=actionMenu.offsetHeight;
    actionMenu.style.left=Math.max(8,Math.min(innerWidth-w-8,r.right-w))+"px";
    actionMenu.style.top=Math.max(8,r.bottom+h+14<=innerHeight?r.bottom+6:r.top-h-6)+"px";
    trigger.setAttribute("aria-expanded","true");actionMenu.querySelector('[data-action="view"]').focus({preventScroll:true});
  }
  actionMenu?.addEventListener("click",e=>{
    const action=e.target.closest("button[data-action]")?.dataset.action,context=menuContext;
    if(!action||!context||context.owner!==identity())return;
    closeActionMenu();if(action==="void"){FilingVoid.requestDialog("leave",context.row,call,()=>{if(context.owner===identity()){notify("Void requested.");void load();}});return;}if(action==="cancel"){openLeaveCancellation(context.row,context.trigger);return;}if(action==="archive"){void changeSelectedLeave([context.row.reference],!context.row.archived);return;}void open(context.row.reference);
  });
  actionMenu?.addEventListener("keydown",e=>{
    if(e.key==="Escape"){e.preventDefault();e.stopPropagation();closeActionMenu(true);}
    if(["ArrowDown","ArrowUp"].includes(e.key)){e.preventDefault();const buttons=[...actionMenu.querySelectorAll("button:not([hidden])")],i=buttons.indexOf(document.activeElement);buttons[(i+(e.key==="ArrowDown"?1:-1)+buttons.length)%buttons.length]?.focus();}
    if(e.key==="Tab")closeActionMenu(true);
  });
  document.addEventListener("pointerdown",e=>{if(menuContext&&!actionMenu.contains(e.target)&&!menuContext.trigger.contains(e.target))closeActionMenu();},true);
  function filedText(value){
    if(!value)return "—";
    const normalized=String(value).replace(" ","T");
    const date=new Date(/(?:Z|[+-]\d\d:\d\d)$/.test(normalized)?normalized:normalized+"Z");
    return Number.isNaN(+date)?dateText(String(value).slice(0,10)):new Intl.DateTimeFormat("en-PH",{month:"short",day:"numeric",year:"numeric",timeZone:"Asia/Manila"}).format(date);
  }
  function render(){
    closeActionMenu();
    const q=$("leave-search").value.trim().toLowerCase(),filter=$("leave-filter").value;
    const scoped=rows.filter(r=>!!r.archived===showArchived&&matchesLeaveFilter(r,filter)&&[r.reference,r.employee_name,r.department,r.leave_type,r.start_date,r.end_date,r.paternity_batch].some(v=>String(v||"").toLowerCase().includes(q)));
    // Keep sibling Form 6 rows adjacent without merging decisions or bulk actions.
    if(admin){const ordered=[],seen=new Set();for(const r of scoped){if(seen.has(r.reference))continue;const siblings=r.paternity_batch?scoped.filter(x=>x.employee_code===r.employee_code&&x.paternity_batch===r.paternity_batch):[r];for(const item of siblings){ordered.push(item);seen.add(item.reference);}}scoped.splice(0,scoped.length,...ordered);}
    rowsNode.replaceChildren();
    if(!scoped.length){const tr=rowsNode.insertRow(),td=tr.insertCell();td.colSpan=admin?8:7;td.className="table-empty";td.textContent=showArchived?"No matching archived applications.":rows.some(r=>!r.archived)?"No matching applications.":"No leave applications yet.";}
    for(const [i,r] of scoped.entries()){
      const tr=rowsNode.insertRow();tr.dataset.leaveReference=r.reference;
      if(admin&&r.unread)tr.classList.add("admin-aja-unread");
      const addCell=(value,cls)=>{const td=tr.insertCell();td.className=cls;td.textContent=value??"—";return td};
      addCell(i+1,"id-cell leave-number");
      if(admin){const td=tr.insertCell(),name=document.createElement("strong"),dep=document.createElement("small");td.className="admin-aja-employee-cell";name.textContent=r.employee_name;dep.textContent=r.department||"—";td.append(name,dep);}
      const referenceCell=addCell(r.reference,"id-cell leave-reference"+(admin?" admin-aja-reference-cell":""));
      if(r.paternity_batch||intermittentDates(r)?.length){const label=document.createElement("small");label.className="leave-paternity-batch-tag";label.textContent=r.leave_type==="Special Emergency (Calamity) Leave"?"Staggered filing":"Intermittent filing";referenceCell.append(label);}
      if(r.retrospective_study||r.retrospective_calamity||r.retrospective_vawc||admin&&(r.retrospective_paternity||r.retrospective_solo_parent||r.retrospective_spl)){const label=document.createElement("small");label.className="leave-paternity-batch-tag";label.textContent="Retrospective";referenceCell.append(label);}
      addCell(filedText(r.filed_at),"department-name leave-filed");
      addCell(period(r),"department-name leave-period-cell");
      addCell(r.leave_type,(admin?"department-name":"profile-position-cell")+" leave-type-cell");
      const status=tr.insertCell(),badge=document.createElement("span");badge.className=admin?"admin-aja-status-chip":"aja-filing-status";badge.dataset.status=statusKey(r);badge.textContent=statusLabel(r);status.append(badge);
      const cell=tr.insertCell();cell.className="directory-action-cell";
      const button=document.createElement("button");button.type="button";button.dataset.leaveReference=r.reference;
      if(admin){
        const review=["pending","recommended"].includes(r.status)||r.cancellation_requested||r.can_confirm_utilization||r.can_defer||r.void_requested;button.className="button "+(review?"primary":"outline")+" row-action admin-aja-review-action";button.dataset.actionKind=review?"review":"view";button.textContent=review?"Review":"View";
        button.setAttribute("aria-label",button.textContent+" "+r.reference);button.setAttribute("aria-haspopup","dialog");button.setAttribute("aria-controls","leave-review-dialog");
        button.addEventListener("click",()=>open(r.reference));
      }else{
        button.className="profile-more aja-filing-action";button.setAttribute("aria-label","Actions for "+r.reference);button.setAttribute("aria-haspopup","menu");button.setAttribute("aria-controls","leave-action-menu");button.setAttribute("aria-expanded","false");
        button.innerHTML='<svg viewBox="0 0 24 24" fill="currentColor" aria-hidden="true"><circle cx="5" cy="12" r="1.8"/><circle cx="12" cy="12" r="1.8"/><circle cx="19" cy="12" r="1.8"/></svg>';button.addEventListener("click",()=>showActionMenu(button,r));
      }
      cell.append(button);tr.addEventListener("dblclick",e=>{if(!e.target.closest("button")){closeActionMenu();void open(r.reference);}});
    }
    const unread=admin&&!showArchived?rows.filter(r=>r.unread&&!r.archived).length:0;
    text("leave-count",scoped.length+" of "+rows.filter(r=>!!r.archived===showArchived).length+" applications"+(unread?" · "+unread+" unread":""));
    text("leave-history-title",showArchived?"Archived Leave Applications":admin?"Leave Applications":"My Leave Applications");
    $("leave-archive-back").hidden=!showArchived;$("leave-archive-toggle").hidden=showArchived;
    if(!admin)$("leave-new").hidden=showArchived||!allowedTypes().length;
    leaveSelection?.sync();
  }
  async function changeSelectedLeave(references,archived){
    if(!identity()||busy||archiveBusy||showArchived===archived)return references;
    const owner=identity(),token=++generation;
    const targets=references.filter(ref=>rows.some(r=>r.reference===ref&&!!r.archived!==archived&&(!archived||r.can_archive)));
    const failed=references.filter(ref=>!targets.includes(ref));
    archiveBusy=true;writing=true;closeActionMenu();leaveSelection?.sync();
    if(admin)$("leave-modal-archive").disabled=true;
    let message="";
    try{
      for(const ref of targets){
        if(!isCurrent(owner,token))return references;
        try{
          const saved=await request(listPath+"/"+encodeURIComponent(ref)+"/archive",{archived});
          if(!isCurrent(owner,token))return references;
          if(saved.archived!==archived)throw Error("Archive change not confirmed.");
          rows=rows.map(r=>r.reference===ref?{...r,archived}:r);
        }catch(e){failed.push(ref);message=e.message;}
      }
      if(isCurrent(owner,token)){
        if(dialog.open&&selected&&targets.includes(selected.reference)&&!failed.includes(selected.reference))dialog.close();
        render();
        notify(failed.length?(message||"Some applications could not be changed."):(archived?"Leave applications archived.":"Leave applications restored."));
      }
      return failed;
    }finally{if(owner===identity()){archiveBusy=false;writing=false;if(admin)$("leave-modal-archive").disabled=false;leaveSelection?.sync();}}
  }
  function navigateLeaveArchive(archived){
    if(busy||archiveBusy||showArchived===archived)return;
    showArchived=archived;closeActionMenu();$("leave-search").value="";$("leave-filter").value="all";refreshPickers();render();
  }
  $("leave-archive-toggle").addEventListener("click",()=>navigateLeaveArchive(true));
  $("leave-archive-back").addEventListener("click",()=>navigateLeaveArchive(false));
  if(admin)$("leave-modal-archive").addEventListener("click",()=>{if(selected)void changeSelectedLeave([selected.reference],!showArchived);});
  let listRequests=0;
  // Compare only authoritative lifecycle fields common to list and detail.
  // Detail-only eligibility and computed credit information can differ.
  function filingLifecycleKey(row){
    if(!row)return "";
    return JSON.stringify([row.status,row.updated_at,!!row.utilization_confirmed,
      !!row.utilization_voided,!!row.cancellation_requested,!!row.cancellation_overdue,
      !!row.cancelled_after_approval,!!row.void_requested,!!row.can_cancel,!!row.can_request_void,!!row.can_withdraw_cancellation,row.cancellation_request_id,
      !!row.can_confirm_utilization,!!row.can_approve_and_complete,!!row.can_defer]);
  }
  function leavePreviewCanRefresh(){
    return dialog.open&&!!selected&&
      ![...document.querySelectorAll("dialog[open]")].some(node=>node!==dialog);
  }
  function reconcileLeavePreview(next){
    if(!leavePreviewCanRefresh())return "";
    const prior=rows.find(row=>row.reference===selected.reference);
    const fresh=next.find(row=>row.reference===selected.reference);
    const changed=!fresh||filingLifecycleKey(prior||selected)!==filingLifecycleKey(fresh)||
      (!!prior&&!!prior.archived!==!!fresh.archived)||
      (!!prior&&statusLabel(prior)!==statusLabel(fresh));
    if(!changed)return "";
    const message=fresh?"Leave application updated: "+statusLabel(fresh)+"."+(admin?" Reopen to review the current status.":""):"This leave application is no longer available.";
    // Only invalidate on a real lifecycle change. Unchanged polls preserve
    // the active Adjust selection, verification checkbox and modal scroll.
    closeLeavePreview();dialog.close();
    return message;
  }
  function canRefreshLeaveList(){
    const page=activePage();
    return !!identity()&&!document.hidden&&["leave-history","leave-management"].includes(page)
      &&!busy&&!writing&&!archiveBusy&&(!dialog.open||leavePreviewCanRefresh())&&!$("leave-cancel-dialog")?.open
      &&!menuContext&&!document.querySelector("#leave-list-panel [aria-expanded='true']")
      &&(!admin||$("leave-credit-register").hidden);
  }
  async function load(quiet=false){
    if(archiveBusy||(quiet&&(!canRefreshLeaveList()||listRequests)))return;
    const owner=identity();if(!owner)return;
    const token=quiet?generation:++generation;
    listRequests++;
    try{
      const result=await request(listPath);
      if(!isCurrent(owner,token)||(quiet&&!canRefreshLeaveList()))return;
      if(form)adoptionCases=result.adoption_cases||[];
      const next=result.applications||[];
      const changedMessage=quiet?reconcileLeavePreview(next):"";
      if(changedMessage||!quiet||JSON.stringify(rows)!==JSON.stringify(next)){rows=next;render();}
      if(changedMessage)notify(changedMessage);
    }catch(e){
      if(!quiet&&isCurrent(owner,token)){
        if(!rows.length)render();
        text("leave-count","Unable to refresh applications: "+e.message);
      }
    }finally{listRequests--;}
  }
  function refreshLeaveList(){if(canRefreshLeaveList())void load(true);refreshBlockedLeaveDraft();if(form&&activePage()==="leave"&&form.elements.leave_type.value==="Adoption Leave"&&!document.hidden&&!busy&&!writing)void loadAdoptionCases();}
  window.setInterval(refreshLeaveList,5000);
  document.addEventListener("visibilitychange",refreshLeaveList);
  window.addEventListener("focus",refreshLeaveList);
  async function loadAdoptionCases(){
    const owner=identity();if(!form||!owner||adoptionLoading||activePage()!=="leave")return;
    adoptionLoading=true;
    try{
      const r=await request(listPath);
      if(owner!==identity()||activePage()!=="leave")return;
      const next=r.adoption_cases||[];
      if(JSON.stringify(next)!==JSON.stringify(adoptionCases)){adoptionCases=next;quoteKey="";refreshForm();}
    }catch(e){if(owner===identity()&&activePage()==="leave"){adoptionCases=[];quoteKey="";refreshForm();}}
    finally{if(owner===identity())adoptionLoading=false;}
  }
  function adoptionCase(){return form&&form.elements.leave_type.value==="Adoption Leave"?adoptionCases.find(c=>c.reference===$("leave-adoption-case").value):null;}
  function syncAdoptionCases(){
    if(!form)return;
    const node=$("leave-adoption-case"),show=form.elements.leave_type.value==="Adoption Leave"&&adoptionCases.length>0,prior=node.value;
    const entries=show?adoptionCases:[];
    const signature=JSON.stringify(entries);
    if(node.dataset.cases!==signature){
      node.dataset.cases=signature;
      node.replaceChildren(new Option("New adoption case",""),...entries.map(c=>new Option(dateText(c.window_start)+" – "+dateText(c.window_end)+" · "+c.remaining+" "+c.unit+" days",c.reference)));
      node.value=entries.some(c=>c.reference===prior)?prior:"";
      if(prior&&!node.value){paternitySelectedDates=[];form.elements.start_date.value="";form.elements.end_date.value="";}
    }
    $("leave-adoption-case-field").hidden=!show;node.disabled=!show||busy;
  }
  function updateOptions(){
    if(!form)return;
    const field=form.elements.detail_option,type=form.elements.leave_type.value,values=options[type]||[],prior=field.value;
    const previousType=$("leave-details-field").dataset.type;
    if(previousType!==undefined&&previousType!==type){
      // A new leave type starts a fresh draft, never a carried-over period or quote.
      closePickers();
      form.elements.start_date.value="";
      form.elements.end_date.value="";
      form.elements.session.value="full";
      form.elements.commutation.value="not_requested";
      paternitySelectedDates=[];$("leave-adoption-case").value="";
      clearTimeout(quoteTimer);quoteEpoch++;quoteKey="";quoteResult=null;quotePending=false;
      error("leave-form-error","");
    }
    field.replaceChildren(...(values.length?[new Option("Select details",""),...values.map(v=>new Option(v,v))]:[new Option("","")]));
    if(previousType===type&&values.includes(prior))field.value=prior;
    $("leave-option-field").hidden=!values.length||type==="Maternity Leave";field.required=!!values.length&&type!=="Maternity Leave";
    const entitlement=$("leave-maternity-entitlement");
    $("leave-maternity-entitlement-field").hidden=type!=="Maternity Leave";
    entitlement.required=type==="Maternity Leave";
    if(type!=="Maternity Leave"||previousType!==type){
      entitlement.value="";$("leave-allocating-toggle").checked=false;$("leave-allocation-days").value="";
    }
    if(type==="Maternity Leave")field.value=entitlement.value;
    const details=$("leave-details-field"),grid=details.parentElement;
    grid.dataset.leaveType=type;
    grid.dataset.hasOptions=String(!!values.length);
    details.dataset.compact="true";
    $("leave-option-caption").textContent=type==="Adoption Leave"?"Claimant":type==="Sick Leave"?"Classification":type==="Study Leave"?"Purpose of study leave":"Location";
    if(details.dataset.type!==type){form.elements.details.value="";delete details.dataset.option;}
    details.dataset.type=type;details.hidden=!type;
    refreshDetailRequirements();
  }
  function retrospectiveLeave(){
    if(!form||!["Paternity Leave","Solo Parent Leave"].includes(form.elements.leave_type.value))return false;
    const dates=quoteResult?.chargeable_dates;
    return Array.isArray(dates)?dates.some(day=>day<localReportDay()):intermittentPaternity()?paternitySelectedDates.some(day=>day<localReportDay()):!!form.elements.start_date.value&&form.elements.start_date.value<localReportDay();
  }
  function refreshDetailRequirements(){
    const fields=form.elements,type=fields.leave_type.value,option=fields.detail_option.value;
    const wrapper=$("leave-details-field"),label=$("leave-details-label");
    const confidential=["10-Day VAWC Leave","Adoption Leave"].includes(type);
    if(confidential){
      fields.details.value="";
      fields.details.required=false;
      fields.details.setCustomValidity("");
    }
    wrapper.hidden=!type||confidential;
    const location=type==="Vacation Leave"||type==="Special Privilege Leave";
    const medical=type==="Sick Leave"||type==="Special Leave Benefits for Women";
    const late=retrospectiveLeave();
    const calamity=type==="Special Emergency (Calamity) Leave";
    const required=!confidential&&(location||medical||type==="Others"||late||calamity);
    const abroad=option==="Abroad";
    // Clear a previous location/illness when the applicable checkbox changes.
    if((location||type==="Sick Leave")&&wrapper.dataset.option&&wrapper.dataset.option!==option)fields.details.value="";
    wrapper.dataset.option=option;
    const caption=type==="Study Leave"?"Notes (optional)":calamity?"Purpose of leave":late?"Reason for retrospective filing":location?(abroad?"Country / destination":"Location within the Philippines"):medical?"Specify illness (confidential)":type==="Others"?"Specify other leave type":"Purpose of leave (optional)";
    const signature=caption+(required?" *":"");
    if(label.textContent!==signature){
      label.textContent=caption;
      if(required){const mark=document.createElement("span");mark.className="required-mark";mark.textContent=" *";label.append(mark);}
    }
    fields.details.required=required;
    fields.details.placeholder=type==="Study Leave"?"Enter relevant study leave details, if applicable":calamity?"Describe the calamity, affected area and purpose":late?"Brief reason for filing after the leave date":location?(abroad?"Enter country or destination":"Enter city, municipality or province"):medical?"Enter a brief illness description":type==="Others"?"Enter leave type (not monetization or terminal leave)":type==="Wellness Leave"?"Enter purpose of leave (no medical details needed)":"Enter purpose of leave, if applicable";
    const value=fields.details.value.trim();
    const otherPurpose=type==="Others"&&["monetization","monetization of leave credits","terminal leave"].includes(value.replace(/\s+/g," ").toLowerCase());
    fields.details.setCustomValidity(otherPurpose?"Monetization and terminal leave require separate HR processing.":required&&!value?(calamity?"Provide the purpose and affected area.":late?"Provide a brief reason for retrospective filing.":location?(abroad?"Specify the foreign country or destination.":"Specify the location within the Philippines."):medical?"Specify the illness for Section 6.B.":"Specify the other leave type."):"");
  }
  function refreshLeaveProgress(){
    // Count only user-entered required fields, not default duration/commutation.
    // Keep completed values visible while the form is temporarily disabled.
    const fields=form.elements;
    const filled=field=>Boolean(field.value.trim())&&field.validity.valid;
    const start=fields.start_date.value,end=fields.end_date.value;
    const span=start&&end?(Date.parse(end)-Date.parse(start))/86400000:NaN;
    const periodValid=Number.isFinite(span)&&span>=0&&span<=365&&(fields.session.value==="full"||span===0||fields.leave_type.value==="Rehabilitation Privilege");
    const checks=[filled(fields.leave_type),filled(fields.start_date)];
    if(!intermittentPaternity())checks.push(filled(fields.end_date)&&(!start||periodValid));
    for(const field of [fields.detail_option,fields.details,$("leave-maternity-entitlement"),$("leave-allocation-days"),$("leave-paternity-delivery"),$("leave-paternity-date"),$("leave-paternity-maternity-end"),$("leave-calamity-date")])if(field.required)checks.push(filled(field));
    const count=checks.filter(Boolean).length,progress=$("leave-progress");
    progress.max=checks.length;progress.value=count;
    $("leave-progress-label").textContent=count+" of "+checks.length;
  }
  function remainingWorkingDaysText(value){
    if(value==null||!Number.isFinite(Number(value)))return "—";
    const n=Number(value);
    return n+" working "+(n===1?"day":"days");
  }
  const leaveNoteSmallNumbers=["zero","one","two","three","four","five","six","seven","eight","nine","ten","eleven","twelve","thirteen","fourteen","fifteen","sixteen","seventeen","eighteen","nineteen"];
  const leaveNoteTens=["","","twenty","thirty","forty","fifty","sixty","seventy","eighty","ninety"];
  function leaveNoteNumberWords(n){
    if(n<20)return leaveNoteSmallNumbers[n];
    if(n<100)return leaveNoteTens[Math.floor(n/10)]+(n%10?"-"+leaveNoteSmallNumbers[n%10]:"");
    return leaveNoteSmallNumbers[Math.floor(n/100)]+" hundred"+(n%100?" "+leaveNoteNumberWords(n%100):"");
  }
  function formalLeaveNote(message){
    const prose=String(message||"").replace(/;\s*([a-z])/gi,(_,letter)=>". "+letter.toUpperCase()).replace(/;\s*/g,". ");
    // Format quantities in explanatory copy only; never dates, form IDs, decimal balances or existing word (number) pairs.
    const units="(?=\\s+(?:(?:working|calendar|consecutive|successive|full|qualifying|paid|VL|SL|leave)\\s+)*(?:days?|weeks?|months?|years?|deliveries|credits)\\b)";
    const numeric=new RegExp("(?<![\\w.(+\\-/,])\\b(\\d{1,3})"+units,"gi");
    const ones=leaveNoteSmallNumbers.slice(1,10).join("|"),small=leaveNoteSmallNumbers.join("|"),tens=leaveNoteTens.slice(2).join("|");
    const belowHundred="(?:(?:"+tens+")(?:-(?:"+ones+"))?|"+small+")";
    const spelled=new RegExp("(?<![\\w-])\\b((?:(?:"+ones+") hundred(?: "+belowHundred+")?|"+belowHundred+"))"+units,"gi");
    return prose.replace(numeric,(match,digits,offset,source)=>{
      const n=Number(digits);
      if(String(n)!==digits)return match;
      const word=leaveNoteNumberWords(n),sentenceStart=!source.slice(0,offset).trim()||/[.!?]\s*$/.test(source.slice(0,offset));
      return (sentenceStart?word[0].toUpperCase()+word.slice(1):word)+" ("+digits+")";
    }).replace(spelled,(match,word)=>{
      const lower=word.toLowerCase();
      const parts=lower.split(" hundred"),hundreds=parts.length===2?leaveNoteSmallNumbers.indexOf(parts[0])*100:0;
      const remainder=parts.length===2?parts[1].trim():parts[0];
      const [base,unit]=remainder.split("-");
      const baseSmall=leaveNoteSmallNumbers.indexOf(base);
      const n=hundreds+(remainder?(baseSmall>=0?baseSmall:leaveNoteTens.indexOf(base)*10+(unit?leaveNoteSmallNumbers.indexOf(unit):0)):0);
      return match+" ("+n+")";
    }).trim().replace(/^[a-z]/,letter=>letter.toUpperCase());
  }
  function conciseLeaveNote(message){
    const missingCalendar=message.match(/^Working-day count unavailable: office holiday calendar not verified for (.+?)\. HR must complete Section 6\.C\.?$/i);
    if(missingCalendar)return "Working days cannot be calculated because the "+missingCalendar[1]+" holiday calendar is not yet verified.";
    const copy={
      "Historical filing: original weekday count retained; HR must verify the applicable leave rules.":"The original working-day count requires HR verification.",
      "The requested period is not a standard full maternity period; HR must verify allocation, extension or other applicable circumstances.":"The requested maternity leave period requires HR verification.",
      "Check the applicable clearance requirements on the original form.":"Applicable clearance requires HR verification.",
      "Maternity duration includes weekends and holidays; Section 6.C retains the scheduled working-day count, not the statutory calendar-day benefit. HR must confirm the applicable period and form convention.":"Maternity leave includes weekends and holidays. Working days are counted separately.",
      "The selected date span is not an entitlement calculation. HR must verify the applicable leave period and chargeable days.":"Leave entitlement and chargeable days require HR verification.",
      "Continuous calendar period; HR verifies the applicable 105/60-day benefit, allocation or extension.":"Maternity leave entitlement requires HR verification."
    };
    return formalLeaveNote(copy[message]||message);
  }
  let creditOverview=null,creditOverviewOwner=null;
  const creditBuckets={"Vacation Leave":"vacation","Mandatory/Forced Leave":"vacation","Sick Leave":"sick","Wellness Leave":"wellness","Special Privilege Leave":"special_privilege","Solo Parent Leave":"solo_parent","Special Emergency (Calamity) Leave":"emergency"};
  const creditFormat=n=>n==null?"—":Number(n).toLocaleString("en-PH",{maximumFractionDigits:3,minimumFractionDigits:2});
  async function loadEmployeeCredits(){
    const owner=identity();creditOverview=null;creditOverviewOwner=owner;
    if(!owner)return;
    try{const result=await request("leave/credits");if(owner===identity()&&creditOverviewOwner===owner){creditOverview=result;if(activePage()==="leave")refreshForm();}}
    catch(e){if(owner===identity()&&activePage()==="leave")renderCreditSummary(form.elements.leave_type.value);}
  }
  const limitedEntitlements={"10-Day VAWC Leave":"vawc_context","Wellness Leave":"wellness_context","Special Privilege Leave":"spl_context","Solo Parent Leave":"solo_parent_context","Paternity Leave":"paternity_context","Special Emergency (Calamity) Leave":"emergency_context"};
  // These estimates are display-only. Never use them for approval or utilization.
  function provisionalWorkingCharge(calc){
    if(!calc?.working_days_provisional||calc.mode!=="working"||calc.error||calc.requires_correction||
      calc.compressed_workweek||calc.fl_schedule_uncertain||
      (calc.warnings||[]).some(w=>w.includes("Work calendar changes"))||
      !Number.isFinite(calc.working_days)||calc.working_days<=0||
      !Array.isArray(calc.chargeable_dates)||!calc.chargeable_dates.length)return null;
    return calc.working_days;
  }
  function provisionalCreditPreview(type,quote,calc,start){
    const charge=provisionalWorkingCharge(calc);
    if(!["Vacation Leave","Mandatory/Forced Leave","Sick Leave"].includes(type)||
      charge==null||!quote||quote.needs_reconciliation||!Number.isFinite(quote.balance)||
      !quote.as_of||!start||start<=quote.as_of||charge>quote.balance||
      quote.requested!=null||quote.projected!=null)return null;
    return {charge,remaining:Math.round((quote.balance-charge)*1000)/1000};
  }
  function entitlementEstimate(type,ctx,calc,includesFiling=false,actualAmount=null,showProvisional=false){
    if(!limitedEntitlements[type]||!ctx)return null;
    const paternity=type==="Paternity Leave",verified=!!ctx.verified;
    const balance=paternity&&[ctx.used,ctx.prior_days].every(Number.isFinite)?7-ctx.used-ctx.prior_days:ctx.balance;
    const requested=calc?.working_days,charge=actualAmount??requested;
    const provisional=!!(showProvisional&&actualAmount==null&&provisionalWorkingCharge(calc)!=null);
    const otherReserved=Number.isFinite(ctx.reserved)?ctx.reserved-(includesFiling&&Number.isFinite(requested)?requested:0):null;
    const valid=!ctx.needs_reconciliation&&!ctx.cutoff_overlap&&!(ctx.legacy_review&&!verified)&&!ctx.error&&
      Number.isFinite(balance)&&balance>=0&&Number.isFinite(otherReserved)&&otherReserved>=0&&
      Number.isFinite(charge)&&charge>=0&&charge<=balance-otherReserved&&
      calc?.mode==="working"&&(!calc.working_days_provisional||provisional)&&!calc.requires_correction&&
      !calc.compressed_workweek&&!(calc.warnings||[]).some(w=>w.includes("Work calendar changes"))&&
      (!ctx.certified_cutoff||calc.chargeable_dates?.[0]>ctx.certified_cutoff);
    const certified=verified&&!!ctx.certified_cutoff;
    const displayedBalance=ctx.record_based&&Number.isFinite(balance)&&Number.isFinite(otherReserved)?Math.max(0,balance-otherReserved):balance;
    return {label:ctx.record_based?"Available days":paternity?"Entitlement balance":certified?"Certified balance":verified?"Entitlement balance":"Estimated balance",
      balance:Number.isFinite(displayedBalance)&&!ctx.needs_reconciliation?displayedBalance:null,
      charge:valid?charge:null,remaining:valid?Math.round((displayedBalance-charge)*1000)/1000:null,
      otherReserved:Number.isFinite(otherReserved)&&otherReserved>0?otherReserved:0,reliable:valid&&!provisional,provisional:valid&&provisional,verified};
  }
  function creditEstimateGuidance(calc,ctx,model,hasDates,pending){
    if(pending)return "";
    if(!hasDates)return "Select dates to estimate the deduction and remaining balance.";
    if(calc?.error||ctx?.error)return "HR verification is required before the estimate is available.";
    if(calc?.requires_correction||ctx?.needs_reconciliation||ctx?.cutoff_overlap)return "HR reconciliation is required before the estimate is available.";
    if(ctx?.legacy_review&&!ctx.verified)return "Prior leave records require HR verification.";
    if(model?.provisional)return "Provisional estimates. Subject to work calendar and HR verification.";
    if(calc?.working_days_provisional)return "Estimates are pending confirmation of the work calendar.";
    if(model&&!model.reliable)return "HR must verify the applicable balance and chargeable dates.";
    if(!model&&ctx==null)return "HR verification is required before the estimate is available.";
    return model&&!model.verified?"Subject to HR verification.":"";
  }
  // Summary explanations never occupy a footer row. The info buttons
  // expose the same context on hover, keyboard focus or tap.
  function setSummaryInfo(id,message){
    const icon=$(id);
    if(!icon)return;
    const copy=String(message||"").trim();
    icon.hidden=!copy;
    if(icon.dataset.tooltip!==copy){
      icon.dataset.tooltip=copy;
      icon.setAttribute("aria-expanded","false");
    }
    if(copy)icon.setAttribute("aria-label",copy);
    else icon.removeAttribute("aria-label");
    if(icon.dataset.bound)return;
    icon.dataset.bound="true";
    icon.addEventListener("click",()=>{
      const open=icon.getAttribute("aria-expanded")==="true";
      document.querySelectorAll(".lc-summary-info[aria-expanded=true]").forEach(other=>other.setAttribute("aria-expanded","false"));
      icon.setAttribute("aria-expanded",String(!open));
    });
    icon.addEventListener("keydown",e=>{
      if(e.key==="Escape"){icon.setAttribute("aria-expanded","false");icon.blur();e.stopPropagation();}
    });
    document.addEventListener("pointerdown",e=>{
      if(!icon.contains(e.target))icon.setAttribute("aria-expanded","false");
    });
  }
  function renderCreditSummary(type){
    const panel=$("leave-credit-summary"),bucket=creditBuckets[type];
    if(!panel)return;
    const limited=!!limitedEntitlements[type],calamity=type==="Special Emergency (Calamity) Leave";
    const women=type==="Special Leave Benefits for Women",adoption=type==="Adoption Leave";
    panel.hidden=!bucket&&!limited&&!women&&!adoption;if(panel.hidden)return;
    if(adoption){
      const linked=adoptionCase(),ctx=quoteResult?.adoption_context,plan=adoptionPlan(),estimate=quoteResult?.adoption_planning;
      text("lc-employee-heading","Case-based entitlement");
      text("lc-employee-year","");
      text("lc-employee-charge-label","Requested days");
      text("lc-employee-balance-label",linked?"Available before filing":"Standard entitlement");
      text("lc-employee-balance",linked?adjustmentDays(ctx?.remaining??linked.remaining):plan?adjustmentDays(plan.limit):"HR review");
      const requested=linked?ctx?.requested:estimate?.requested;
      text("lc-employee-charge",Number.isFinite(requested)?adjustmentDays(requested):"—");
      text("lc-employee-remainder",ctx?adjustmentDays(ctx.estimated_remaining):estimate?adjustmentDays(estimate.estimated_remaining):"—");
      $("lc-employee-reserved").hidden=!linked||!(ctx?.reserved??linked.reserved);
      text("lc-employee-reserved-value",linked?adjustmentDays(ctx?.reserved??linked.reserved):"—");
      $("lc-forced-summary").hidden=true;
      panel.setAttribute("aria-label","Case-based entitlement. Applicable duration and prior use require HR verification.");
      for(const id of ["lc-employee-balance","lc-employee-charge","lc-employee-remainder"]){const node=$(id);node.removeAttribute("aria-label");node.classList.remove("lc-negative");node.classList.toggle("lc-credit-text-value",/^(?:HR review|—|…)$/.test(node.textContent));}
      return;
    }
    if(women){
      const contexts=quoteResult?.women_annual_context||[];
      const fmt=key=>contexts.length?contexts.map(c=>(contexts.length>1?c.year+": ":"")+adjustmentDays(c[key])).join(" · "):"—";
      text("lc-employee-heading","Calendar-day entitlement");
      text("lc-employee-balance-label","Estimated available days");
      text("lc-employee-charge-label","Requested days");
      text("lc-employee-balance",fmt("remaining"));
      text("lc-employee-charge",fmt("requested"));
      text("lc-employee-remainder",fmt("estimated_remaining"));
      text("lc-employee-year",contexts.map(c=>c.year).join(" / "));
      $("lc-employee-reserved").hidden=!contexts.some(c=>c.reserved);
      text("lc-employee-reserved-value",fmt("reserved"));
      $("lc-forced-summary").hidden=true;
      panel.setAttribute("aria-label","Estimated annual calendar-day entitlement, subject to HR verification of eligibility and prior grants.");
      for(const id of ["lc-employee-balance","lc-employee-charge","lc-employee-remainder"]){const node=$(id);node.removeAttribute("aria-label");node.classList.remove("lc-negative");node.classList.toggle("lc-credit-text-value",contexts.length!==1);}
      return;
    }
    text("lc-employee-charge-label",calamity?"Requested days":"Estimated deduction");
    panel.setAttribute("aria-label",calamity?"Leave entitlement":"Leave credit balance");
    $("lc-employee-year").textContent=quoteResult?.working_days_provisional?"Provisional":"";
    const ctx=quoteResult?.[limitedEntitlements[type]];
    const model=limited?entitlementEstimate(type,ctx,quoteResult,false,null,true):null;
    const blockedCalamity=type==="Special Emergency (Calamity) Leave"&&!!ctx?.error;
    const validDayCount=blockedCalamity&&Number.isFinite(quoteResult?.working_days)&&!quoteResult.working_days_provisional&&!quoteResult.requires_correction;
    text("lc-employee-heading",limited?(type==="Paternity Leave"||type==="Special Emergency (Calamity) Leave"?"Leave entitlement":type+" credits"):bucket==="vacation"?"Vacation Leave credits":bucket==="sick"?"Sick Leave credits":"Leave credits");
    text("lc-employee-balance-label",calamity&&(!ctx||ctx.record_based)?"Available days":blockedCalamity?"Certified balance":limited?(model?.label||"Balance before filing"):"Certified balance");
    const reserved=$("lc-employee-reserved");reserved.hidden=true;
    if(type==="10-Day VAWC Leave"){
      const ctx=quoteResult?.vawc_context;
      const requested=quoteResult?.working_days_estimate;
      const available=ctx?.remaining;
      const pending=quotePending?"…":"—";
      const fmt=n=>Number.isFinite(n)?adjustmentDays(n):pending;
      text("lc-employee-heading","Leave entitlement");
      text("lc-employee-balance-label","Estimated available days");
      text("lc-employee-charge-label","Requested days");
      text("lc-employee-balance",fmt(available));
      text("lc-employee-charge",fmt(requested));
      text("lc-employee-remainder",fmt(Number.isFinite(available)&&Number.isFinite(ctx?.estimated_basic_days)?Math.max(0,available-ctx.estimated_basic_days):null));
      $("lc-employee-year").textContent=quoteResult?.working_days_provisional?"Provisional":ctx?.year?String(ctx.year):ctx?.years?.length>1?"Separate years":"";
      panel.setAttribute("aria-label","Conditional calendar-year entitlement estimate. Eligibility and prior availments require confidential verification.");
      if(ctx?.reserved>0){reserved.hidden=false;text("lc-employee-reserved-value",fmt(ctx.reserved));}
      for(const id of ["lc-employee-balance","lc-employee-charge","lc-employee-remainder"]){
        const node=$(id);node.removeAttribute("aria-label");node.classList.remove("lc-negative");node.classList.toggle("lc-credit-text-value",/^[—…]$/.test(node.textContent));
      }
      $("lc-forced-summary").hidden=true;
      return;
    }
    if(limited){
      const hasDates=!!form.elements.start_date.value&&!!form.elements.end_date.value;
      const pending=quotePending?"…":"—";
      const fmt=n=>n==null?pending:adjustmentDays(n);
      text("lc-employee-balance",blockedCalamity&&!ctx.verified?"Not certified":fmt(model?.balance));
      text("lc-employee-charge",validDayCount?adjustmentDays(quoteResult.working_days):fmt(model?.charge));
      text("lc-employee-remainder",blockedCalamity?"—":fmt(model?.remaining));
      const guidance=creditEstimateGuidance(quoteResult,ctx,model,hasDates,quotePending);
      panel.setAttribute("aria-label",["Leave entitlement",guidance||"Estimates are subject to HR verification."].join(". "));
      if(model?.otherReserved>0){reserved.hidden=false;text("lc-employee-reserved-value",fmt(model.otherReserved));}
      for(const id of ["lc-employee-balance","lc-employee-charge","lc-employee-remainder"]){
        const node=$(id);node.removeAttribute("aria-label");node.classList.remove("lc-negative");node.classList.toggle("lc-credit-text-value",/needed|Calculating|Select dates|Not certified|^[—…]$/.test(node.textContent));
      }
      $("lc-forced-summary").hidden=true;
      return;
    }
    const row=creditOverviewOwner===identity()?creditOverview?.balances?.find(r=>r.bucket===bucket):null;
    const quoted=quoteResult?.credit_preview;
    const current=quoted?.bucket===bucket?quoted:null;
    const snap=current?{balance:current.balance,as_of:current.as_of,needs_reconciliation:current.needs_reconciliation}:row?.snapshot;
    const provisional=provisionalCreditPreview(type,current,quoteResult,form.elements.start_date.value);
    const estimatedCharge=current?.requested??provisional?.charge;
    const estimatedRemaining=current?.projected??provisional?.remaining;
    text("lc-employee-balance",snap?.balance==null?"—":adjustmentDays(snap.balance));
    $("lc-employee-balance").classList.toggle("lc-credit-text-value",snap?.balance==null);
    text("lc-employee-charge",estimatedCharge==null?quotePending?"…":"—":adjustmentDays(estimatedCharge));
    $("lc-employee-charge").classList.toggle("lc-credit-text-value",estimatedCharge==null);
    const hasDates=!!form.elements.start_date.value&&!!form.elements.end_date.value;
    text("lc-employee-remainder",estimatedRemaining!=null?adjustmentDays(estimatedRemaining):quotePending?"…":"—");
    const balanceDetail=snap?.balance==null?"No certified balance available.":"Last certified balance"+(snap.as_of?" as of "+dateText(snap.as_of):"")+(snap.needs_reconciliation?". An earlier approved filing requires reconciliation.":".");
    $("lc-employee-balance").setAttribute("aria-label",creditFormat(snap?.balance)+". "+balanceDetail);
    $("lc-employee-remainder").setAttribute("aria-label",$("lc-employee-remainder").textContent+". Estimated balance after utilization. No actual deduction has been made; excludes other pending requests.");
    const guidance=quotePending?"":snap?.balance==null?"No certified balance available.":snap.needs_reconciliation?"HR reconciliation required.":current?.vacation_fallback>0?"Estimated VL fallback: "+creditFormat(current.vacation_fallback)+" days":current?.projected<0?"Exceeds certified balance.":!hasDates?"Select dates to estimate the deduction and remaining balance.":provisional?"Provisional estimates. Subject to work calendar and HR verification.":quoteResult?.working_days_provisional?"Estimates are pending confirmation of the work calendar.":current?.requested==null||current?.projected==null?"HR verification is required before the estimate is available.":"";
    panel.setAttribute("aria-label",["Leave credit balance",guidance,balanceDetail,"No actual deduction until utilization is confirmed."].filter(Boolean).join(". "));
    
    $("lc-employee-remainder").classList.toggle("lc-negative",current?.projected<0);
    $("lc-employee-remainder").classList.toggle("lc-credit-text-value",estimatedRemaining==null);
    const mandatory=$("lc-forced-summary"),show=type==="Mandatory/Forced Leave"||type==="Vacation Leave";
    mandatory.hidden=!show;
    if(show){
      const from=form.elements.start_date.value,to=form.elements.end_date.value;
      const requestedYear=from?Number(from.slice(0,4)):null;
      const overviewMandatory=creditOverviewOwner===identity()?creditOverview?.mandatory:null;
      const m=quoteResult?.mandatory_preview||((!requestedYear||requestedYear===overviewMandatory?.year)&&(!from||!to||from.slice(0,4)===to.slice(0,4))?overviewMandatory:null);
      const report=m?.used==null?m?.reported:null;
      const count=m?.used??report?.used;
      const remaining=m?.used!=null?m.remaining:report?.remaining;
      const formatCount=n=>Number(n).toLocaleString("en-PH",{maximumFractionDigits:3});

      const estimate=m&&quoteResult?.mandatory_preview&&from&&to&&!quotePending?filingComplianceEstimate({start_date:from,session:form.elements.session.value,calculation:quoteResult},m):null;
      text("lc-forced-used-label",report?"Reported use":"Recorded use");
      text("lc-forced-remaining-label","Remaining days");
      text("lc-forced-used",count==null?"—":formatCount(count)+"/5");
      text("lc-forced-remaining",remaining==null?"—":adjustmentDays(remaining));
      $("lc-forced-projection").hidden=!estimate;
      text("lc-forced-projected",estimate?formatCount(estimate.used)+"/5":"—");
      const status=m?.obligation==="required"||m?.obligation==="monetization"?"Required":m?.obligation==="optional"?"Optional":m?.obligation==="separated"?"Separation exception":"Applicability not certified";
      const notes=["Included in the VL deduction. No separate credit charge."];
      if(report)notes.push("Historical report as of "+dateText(report.as_of)+". HR certification pending.");
      else if(m?.used==null)notes.push("Annual compliance not certified.");
      else if(m.closed)notes.push("Year closed.");
      else if(m?.needs_reconciliation||m?.uncertain)notes.push("Prior filings require reconciliation.");
      else if(m.obligation!=="required")notes.push(status+".");
      if(estimate){
        notes.push("After this filing only, if fully utilized and verified.");
        if(type==="Mandatory/Forced Leave"&&estimate.excess>0)notes.push(adjustmentDays(estimate.additional)+" toward compliance. HR must verify ordinary VL classification for the remaining "+adjustmentDays(estimate.excess)+".");
        if(m.scheduled>0)notes.push("Excludes "+adjustmentDays(m.scheduled)+" in other scheduled filings.");
      }
      mandatory.setAttribute("aria-label","Annual mandatory leave compliance. "+notes.join(" "));
      $("lc-forced-used").setAttribute("aria-description",report?"Historical reported usage; not certified.":"HR-certified usage when available.");
      $("lc-forced-remaining").setAttribute("aria-description","Outstanding mandatory compliance days before this request, not a separate credit balance.");
      setSummaryInfo("lc-forced-year",notes.join(" "));
    }
  }
  if(admin){
    const creditRegister=$("leave-credit-register"),creditsDialog=$("leave-credit-dialog"),employee=$("lc-employee"),category=$("lc-category"),year=$("lc-year"),creditForm=$("lc-form");
    const forcedForm=$("lc-forced-form"),settingsDialog=$("lc-settings-dialog");
    let creditToken=0,creditBusy=false,creditRows=[],sourceEvidence=null,creditEmployees=[],hasMandatory=false;
    const overview=$("lc-overview"),bucketSelect=$("lc-bucket");
    [employee,category,year,creditForm.elements.bucket,forcedForm.elements.obligation].forEach(enhanceSelect);
    const calendarSelects=["wc-kind","wc-full-day","wc-scope","wc-department"].map($).filter(Boolean);
    calendarSelects.forEach(enhanceSelect);
    dateControl=enhanceDates([forcedForm.elements.as_of,$("leave-report-start"),$("leave-report-end"),...["wc-start-date","wc-end-date","intern-start","intern-target","offset-start","offset-end","offset-date"].map($).filter(Boolean)],settingsDialog.querySelector(".lc-settings-body"));
    for(const input of [creditForm.elements.as_of,forcedForm.elements.as_of]){input.min="2000-01-01";input.max=new Intl.DateTimeFormat("sv-SE",{timeZone:"Asia/Manila",year:"numeric",month:"2-digit",day:"2-digit"}).format(new Date());}
    const lcFormat=n=>n==null?"—":Number(n).toLocaleString("en-PH",{minimumFractionDigits:3,maximumFractionDigits:3});
    const localDay=()=>new Intl.DateTimeFormat("sv-SE",{timeZone:"Asia/Manila",year:"numeric",month:"2-digit",day:"2-digit"}).format(new Date());
    function creditValue(row,evidence,day){
      const b=evidence?.baseline;
      const cos=row.bucket==="wellness"?evidence?.cos_wellness:null;
      const defaultDate=row.year? (day.slice(0,4)>String(row.year)?String(row.year)+"-12-31":day):day;
      if(row.bucket==="emergency"&&row.emergency_context?.record_based&&!row.emergency_context.needs_reconciliation){const amount=row.emergency_context.balance;return {kind:"recorded_usage",amount,display:String(amount),asOf:defaultDate};}
      if(row.snapshot)return {kind:"recorded",amount:row.snapshot.balance,display:["wellness","special_privilege","emergency"].includes(row.bucket)?Number(row.snapshot.balance).toLocaleString("en-PH",{maximumFractionDigits:3}):lcFormat(row.snapshot.balance),asOf:row.snapshot.as_of};
      if(cos)return {kind:"cos",amount:cos.remaining,display:Number(cos.remaining).toLocaleString("en-PH",{maximumFractionDigits:3}),asOf:defaultDate};
      const amount=row.bucket==="vacation"?b?.vacation:row.bucket==="sick"?b?.sick:null;
      if(amount!=null&&b?.as_of)return {kind:"july",amount,display:lcFormat(amount),asOf:b.as_of};
      const annual=evidence?.july_annual?.[row.bucket];
      if(row.year===2026&&annual&&b?.as_of)return {kind:"july",amount:annual.remaining,display:String(annual.remaining),asOf:b.as_of};
      const reported=row.bucket==="wellness"?b?.wellness_reported:row.bucket==="special_privilege"?b?.spl_reported:null;
      if(reported!=null&&String(reported).trim()!=="")return {kind:"reported",amount:null,display:String(reported),asOf:defaultDate};
      return {kind:"unknown",amount:null,display:"—",asOf:defaultDate};
    }
    function annualCreditProgress(row,source){
      const cap=["wellness","special_privilege","emergency"].includes(row.bucket)?row.annual_limit:null;
      if(!cap||source.amount==null||!Number.isFinite(Number(source.amount)))return null;
      const remaining=Number(source.amount);
      if(remaining<0||remaining>cap)return null;
      return {used:cap-remaining,remaining,cap};
    }
    function creditSegments(used,cap,label,reserved=0){
      const bar=document.createElement("span");
      bar.className="lc-credit-segments";bar.setAttribute("role","img");bar.setAttribute("aria-label",label);
      for(let i=0;i<cap;i++){const segment=document.createElement("span"),fill=document.createElement("span");
        segment.className="lc-credit-segment";fill.className="lc-credit-used";
        const usedPart=Math.max(0,Math.min(1,used-i));
        const reservedPart=Math.max(0,Math.min(1-usedPart,used+reserved-i-usedPart));
        fill.style.width=(usedPart*100)+"%";segment.append(fill);
        if(reservedPart>0){const planned=document.createElement("span");planned.className="lc-credit-reserved";planned.style.width=(reservedPart*100)+"%";segment.append(planned);}
        bar.append(segment);
      }
      return bar;
    }
    function conditionalCardStatus(row,evidence,filings){
      if(row.bucket==="solo_parent"&&row.solo_parent){const ctx=row.solo_parent;return ctx.needs_reconciliation?{value:"Review needed",note:"Annual balance reconciliation required"}:ctx.verified?{value:String(ctx.remaining),note:ctx.used+"/7 used"+(ctx.reserved?" · "+ctx.reserved+" reserved":"")}:{value:"As applicable",note:"Subject to eligibility"};}
      if(row.bucket==="emergency"&&row.emergency_context?.record_based)return row.emergency_context.needs_reconciliation?{value:"Review needed",note:"Annual usage reconciliation required"}:null;
      if(row.snapshot||!["solo_parent","emergency"].includes(row.bucket))return null;
      const count=Number(filings?.[row.bucket]||0);
      if(count>0)return {value:"Filing recorded",note:"Balance not verified"};
      const matches=(evidence?.tracker||[]).some(r=>{
        const type=String(r.type||"").toLowerCase().replace(/[^a-z]+/g," ").trim();
        return r.status!=="cancelled"&&(row.bucket==="solo_parent"?/^(solo parent|solo parental) leave$/.test(type):/^(special emergency calamity leave|special emergency leave|calamity leave|special emergency leave calamity)$/.test(type));
      });
      if(matches)return {value:"Tracker entry",note:"For HR verification"};
      return {value:"As applicable",note:row.bucket==="solo_parent"?"Subject to eligibility":"Subject to qualifying event"};
    }
    function missingCreditLabel(row,evidence,category,year){
      if(["solo_parent","emergency"].includes(row.bucket))return "Eligibility not verified";
      if(category==="COS"&&row.bucket==="wellness"&&Number(year)===2026){
        return evidence?.cos_status==="unavailable"?"Tracker unavailable":evidence?.cos_status==="invalid_or_duplicate"?"Tracker needs review":"No matched tracker record";
      }
      if(category==="Permanent"&&Number(year)===2026){
        return evidence?.baseline_status==="unavailable"?"July report unavailable":evidence?.baseline_status==="unmatched"?"No matched July record":"Not recorded in July report";
      }
      return "Not recorded";
    }
    function sameHistoricalBalance(row,f){
      const source=creditValue(row,sourceEvidence,localDay());
      return ["cos","july"].includes(source.kind)&&f.balance.value!==""&&Number(f.balance.value)===Number(source.amount)&&f.as_of.value===source.asOf;
    }
    function updateBalanceAction(){const f=creditForm.elements,row=creditRows.find(r=>r.bucket===f.bucket.value);const baseline=!!row&&sameHistoricalBalance(row,f);f.reference.required=false;$("lc-save").textContent=baseline?"Verify balance":"Save adjustment";
      const source=row?creditValue(row,sourceEvidence,localDay()):null,note=$("lc-adjust-note");
      note.hidden=!(source&&["cos","reported"].includes(source.kind));
      note.textContent=source?.kind==="cos"?"Tracker includes planned leave. Confirm the actual remaining balance before saving.":source?.kind==="reported"?"Reported "+source.display+" · verify whether this means used or remaining days.":"";
    }
    function resetCreditSettingsHeading(){$("lc-history-back").hidden=true;$("lc-settings-title").textContent="Leave credit settings";}
    function hideCreditSettings(){resetCreditSettingsHeading();closePickers();if(settingsDialog.open)settingsDialog.close();$("lc-balances").querySelectorAll(".live-kpi").forEach(card=>card.setAttribute("aria-pressed","false"));$("lc-settings").hidden=true;$("lc-settings-toggle").setAttribute("aria-expanded","false");creditForm.hidden=true;forcedForm.hidden=true;$("lc-history").hidden=true;$("lc-history-toggle").setAttribute("aria-expanded","false");}
    function resetCreditOverview(){sourceEvidence=null;hideCreditSettings();overview.hidden=true;$("lc-settings-toggle").disabled=true;}
    
    function adjustmentEffectiveDate(source,amount,day,creditYear){
      const unchanged=source.amount!=null&&amount!==""&&Number(amount)===Number(source.amount);
      if(unchanged)return source.asOf;
      // A changed amount describes today's balance. Do not invent a historical
      // effective date for a different annual entitlement.
      if(creditYear&&Number(creditYear)!==Number(day.slice(0,4)))return "";
      return day;
    }
    function fillBalanceEditor(){
      const f=creditForm.elements,row=creditRows.find(r=>r.bucket===f.bucket.value);
      if(!row)return;
      const source=creditValue(row,sourceEvidence,localDay());
      f.balance.max=String(row.annual_limit??10000);
      f.balance.value=source.amount??"";
      f.balance.placeholder=source.amount==null?"Enter verified balance":"";
      f.balance.title=row.annual_limit!=null?"Maximum: "+row.annual_limit+" days for this credit type":"";
      f.as_of.value=adjustmentEffectiveDate(source,f.balance.value,localDay(),row.year);
      f.reference.value="";updateBalanceAction();refreshPickers();
    }
    function syncAutomaticBalanceDate(row){
      const fields=creditForm.elements,day=localDay(),source=creditValue(row,sourceEvidence,day);
      fields.as_of.value=adjustmentEffectiveDate(source,fields.balance.value,day,row.year);
      return fields.as_of.value;
    }
    function handleBalanceEdit(e){
      const fields=creditForm.elements;
      if(e.target===fields.balance){
        const row=creditRows.find(r=>r.bucket===fields.bucket.value);
        if(row)syncAutomaticBalanceDate(row);
      }
      updateBalanceAction();
    }
    creditForm.addEventListener("input",handleBalanceEdit);creditForm.addEventListener("change",handleBalanceEdit);
    bucketSelect.addEventListener("change",()=>showCreditEditor(bucketSelect.value));
    function placeCreditHistory(mandatory){
      const button=$("lc-history-toggle");
      const footer=(mandatory?forcedForm:creditForm).querySelector(".lc-actions");
      if(button.parentElement!==footer)footer.prepend(button);
    }
    function showCreditEditor(bucket){
      const mandatory=bucket==="mandatory"&&hasMandatory;
      if(!mandatory&&!creditRows.some(r=>r.bucket===bucket))bucket=creditRows[0]?.bucket||"";
      bucketSelect.value=mandatory?"mandatory":bucket;
      closePickers();
      const grid=(mandatory?forcedForm:creditForm).querySelector(".lc-grid");
      if($("lc-type-field").parentElement!==grid)grid.prepend($("lc-type-field"));
      placeCreditHistory(mandatory);
      creditForm.hidden=mandatory;forcedForm.hidden=!mandatory;
      if(!mandatory)fillBalanceEditor();
      $("lc-balances").querySelectorAll(".live-kpi").forEach(card=>card.setAttribute("aria-pressed",String(card.dataset.bucket===(mandatory?"mandatory":creditForm.elements.bucket.value))));
      refreshPickers();
    }
    function openCreditSettings(bucket){if(creditBusy||overview.hidden||creditsDialog.hidden)return;resetCreditSettingsHeading();closePickers();$("lc-error").hidden=true;$("lc-settings").hidden=false;$("lc-history").hidden=true;$("lc-history-toggle").setAttribute("aria-expanded","false");$("lc-settings-toggle").setAttribute("aria-expanded","true");showCreditEditor(bucket);if(!settingsDialog.open)settingsDialog.showModal();}
    $("lc-settings-toggle").addEventListener("click",()=>openCreditSettings(creditRows[0]?.bucket));
    $("lc-settings-close").addEventListener("click",()=>{if(!creditBusy)hideCreditSettings();});
    settingsDialog.addEventListener("cancel",e=>{e.preventDefault();if(!creditBusy)hideCreditSettings();});
    settingsDialog.addEventListener("click",e=>{if(e.target!==settingsDialog||creditBusy)return;const r=settingsDialog.getBoundingClientRect();if(e.clientX<r.left||e.clientX>r.right||e.clientY<r.top||e.clientY>r.bottom)hideCreditSettings();});
    function setCreditHistoryVisible(show){
      if(creditBusy)return;
      closePickers();
      $("lc-history").hidden=!show;
      $("lc-history-toggle").setAttribute("aria-expanded",String(show));
      $("lc-settings").hidden=show;
      $("lc-history-back").hidden=!show;
      $("lc-settings-title").textContent=show?"Adjustment history":"Leave credit settings";
      const mandatory=bucketSelect.value==="mandatory"&&hasMandatory;
      creditForm.hidden=show||mandatory;forcedForm.hidden=show||!mandatory;
      placeCreditHistory(mandatory);
      refreshPickers();
      $(show?"lc-history-back":"lc-history-toggle").focus({preventScroll:true});
    }
    $("lc-history-toggle").addEventListener("click",()=>setCreditHistoryVisible(true));
    $("lc-history-back").addEventListener("click",()=>setCreditHistoryVisible(false));
    const creditError=message=>{const node=$(settingsDialog.open?"lc-error":"lc-register-error");node.textContent=message||"";node.hidden=!message;if(!message){$("lc-error").hidden=true;$("lc-register-error").hidden=true;}};
    function setCreditBusy(value){
      creditBusy=value;for(const el of [employee,category,year,$("lc-close"),$("lc-settings-toggle"),$("lc-settings-close"),$("lc-history-toggle"),$("lc-history-back"),...creditForm.elements,...forcedForm.elements])el.disabled=value;$("lc-settings-toggle").disabled=value||overview.hidden;refreshPickers();
    }
    const casePanel=$("lc-case-benefits"),caseList=$("lc-case-list");
    const caseLabels={as_applicable:"As applicable",pending:"For approval",recommended:"For approval",scheduled:"Scheduled",ongoing:"Ongoing",period_ended:"Awaiting utilization",utilization_confirmed:"Utilization confirmed",cancellation_requested:"Cancellation pending",void_pending:"Void requested",returned:"Returned",disapproved:"Disapproved",cancelled:"Cancelled",deferred:"Deferred",voided:"Voided",needs_review:"Review needed"};

    function caseState(status){
      const state=document.createElement("span");
      state.className="lc-case-state";
      state.dataset.state=status;
      state.textContent=caseLabels[status]||"Review needed";
      return state;
    }

    // Fixed, equal-width columns with independent vertical stacks. Keep the
    // original benefit order; an active filing must never change its width
    // or push an adjacent column's next card down.
    let caseCards=[],caseColumnCount=0;
    function layoutCaseCards(force=false){
      if(casePanel.hidden||!caseCards.length||!caseList.clientWidth)return;
      const width=caseList.clientWidth;
      const count=width>=900?3:width>=600?2:1;
      if(!force&&count===caseColumnCount)return;
      caseColumnCount=count;
      caseList.style.setProperty("--lc-case-columns",String(count));
      const columns=Array.from({length:count},()=>{
        const column=document.createElement("div");
        column.className="lc-case-column";
        return column;
      });
      caseCards.forEach((card,i)=>columns[i%count].append(card));
      caseList.replaceChildren(...columns);
    }
    if(typeof ResizeObserver==="function"){
      const observer=new ResizeObserver(()=>layoutCaseCards());
      observer.observe(caseList);
    }else window.addEventListener("resize",()=>layoutCaseCards());

    // Keep history out of the dashboard layout and use the existing dialog shell.
    const benefitHistory=document.createElement("dialog");
    benefitHistory.id="lc-benefit-history-dialog";
    benefitHistory.className="app-dialog lc-benefit-history-dialog";
    benefitHistory.setAttribute("aria-labelledby","lc-benefit-history-title");
    // Standalone dialog: use the established header and a single Close control.
    const benefitHeader=settingsDialog.querySelector(".lc-settings-head").cloneNode(true);
    for(const el of benefitHeader.querySelectorAll("[id]"))el.removeAttribute("id");
    const benefitTitle=benefitHeader.querySelector("h2");benefitTitle.id="lc-benefit-history-title";
    benefitHeader.querySelector(".hr-archive-back")?.remove();
    const benefitClose=benefitHeader.querySelector(".preview-close");
    benefitClose.title="Close";benefitClose.setAttribute("aria-label","Close leave benefit details");
    const benefitHistoryBody=document.createElement("div");
    benefitHistoryBody.className="app-dialog-body lc-settings-body lc-benefit-history-body";
    benefitHistory.append(benefitHeader,benefitHistoryBody);creditRegister.append(benefitHistory);
    benefitClose.addEventListener("click",()=>benefitHistory.close());
    benefitHistory.addEventListener("click",e=>{
      if(e.target!==benefitHistory)return;
      const r=benefitHistory.getBoundingClientRect();
      if(e.clientX<r.left||e.clientX>r.right||e.clientY<r.top||e.clientY>r.bottom)benefitHistory.close();
    });
    function showBenefitHistory(group,...records){
      if(creditBusy||settingsDialog.open||dialog.open||benefitHistory.open)return;
      benefitTitle.textContent=group.label;
      benefitHistoryBody.replaceChildren(...records);
      benefitHistory.showModal();benefitHistoryBody.scrollTop=0;
    }
    function renderCaseBenefits(groups){
      casePanel.hidden=!groups.length;
      caseCards=[];caseColumnCount=0;
      for(const group of groups){
        const allFilings=group.filings||[];
        const filings=allFilings.filter(f=>!f.historical&&f.status!=="utilization_confirmed");
        const historical=allFilings.filter(f=>!filings.includes(f));
        const current=filings[0];
        const obligation=group.key==="study"?group.service_obligation:null;
        const displayState=current?.status||(group.key==="study"?group.status:"as_applicable")||"as_applicable";
        const card=document.createElement("button"),head=document.createElement("span"),name=document.createElement("strong");
        card.className="lc-case-card";
        card.classList.toggle("lc-case-has-filings",!!current||!!obligation);
        if(group.key==="study")card.classList.add("lc-study-case-card");
        const annualVawc=group.key==="vawc"?group.annual_context:null;
        const vawcActivity=annualVawc&&(annualVawc.used>0||annualVawc.reserved>0||annualVawc.needs_reconciliation);
        card.dataset.state=displayState;
        head.className="lc-case-card-head";
        name.className="lc-case-name";name.textContent=group.label;head.append(name);
        const actions=document.createElement("span");actions.className="lc-case-head-actions";
        actions.append(caseState(displayState));
        {
          card.type="button";card.classList.add("lc-case-clickable");
          card.setAttribute("aria-haspopup","dialog");
          card.setAttribute("aria-label",group.label+", "+(caseLabels[displayState]||"Review needed")+", view filings");
          const arrow=document.createElement("span");arrow.className="lc-case-chevron";arrow.setAttribute("aria-hidden","true");
          arrow.innerHTML='<svg viewBox="0 0 24 24" width="16" height="16" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" stroke-linejoin="round"><path d="m9 18 6-6-6-6"/></svg>';
          actions.append(arrow);
          card.addEventListener("click",()=>{
            const sections=[];
            for(const [label,items] of [["Current filings",filings],["Filing history",historical]]){
              if(!items.length)continue;
              const section=document.createElement("section"),title=document.createElement("h3");
              section.className="lc-benefit-detail-group";title.textContent=label;
              section.append(title,buildRecords(items));sections.push(section);
            }
            if(!sections.length){
              const empty=document.createElement("p");
              empty.className="lc-benefit-empty";
              empty.textContent=group.lifetime?"No leave applications have been recorded for this leave type.":"No leave applications have been recorded for the selected year.";
              sections.push(empty);
            }
            showBenefitHistory(group,...sections);
          });
        }
        head.append(actions);card.append(head);
        if(current){
          const summary=document.createElement("span"),ref=document.createElement("span"),dates=document.createElement("small");
          summary.className="lc-case-record lc-case-current";
          ref.className="lc-case-ref";ref.textContent=current.reference;
          dates.textContent=current.start_date===current.end_date?dateText(current.start_date):dateText(current.start_date)+" – "+dateText(current.end_date);
          summary.append(ref,dates);
          if(["maternity","study"].includes(group.key)&&current.status==="ongoing"&&current.calendar_days>0&&current.elapsed_calendar_days!=null){
            const duration=document.createElement("small"),progress=document.createElement("progress");
            duration.className="lc-case-duration";duration.textContent="Day "+current.elapsed_calendar_days+" of "+current.calendar_days;
            progress.max=current.calendar_days;progress.value=current.elapsed_calendar_days;
            progress.setAttribute("aria-label","Elapsed calendar days in the approved period, not confirmed utilization");
            summary.append(duration,progress);
          }
          card.append(summary);
        }
        if(vawcActivity){
          const summary=document.createElement("span"),value=document.createElement("strong"),note=document.createElement("small");
          summary.className="lc-case-record lc-case-current";value.className="lc-case-ref";
          const ctx=annualVawc;
          value.textContent=ctx.needs_reconciliation?"Records need reconciliation":adjustmentDays(ctx.used)+" used · "+adjustmentDays(ctx.reserved)+" reserved";
          note.textContent=ctx.needs_reconciliation?"Verify prior annual availments privately.":group.year_ended?"No carryover to the following year.":adjustmentDays(ctx.remaining)+" estimated unreserved (subject to eligibility)";
          summary.append(value,note);card.append(summary);card.classList.add("lc-case-has-filings");
        }
        if(group.key==="women"&&group.annual_context&&(group.annual_context.approved||group.annual_context.reserved||group.annual_context.needs_review)){
          const ctx=group.annual_context,summary=document.createElement("span"),value=document.createElement("strong"),note=document.createElement("small");
          summary.className="lc-case-record lc-case-current";value.className="lc-case-ref";
          value.textContent=adjustmentDays(ctx.approved)+" approved · "+adjustmentDays(ctx.reserved)+" reserved";
          note.textContent=ctx.needs_review?"Prior grants require HR verification.":group.year_ended?"No carryover.":adjustmentDays(ctx.remaining)+" estimated unreserved calendar days. Subject to eligibility.";
          summary.append(value,note);card.append(summary);card.classList.add("lc-case-has-filings");
        }
        if(group.key==="adoption"){
          const summary=document.createElement("span"),value=document.createElement("strong"),note=document.createElement("small");
          summary.className="lc-case-record lc-case-current";value.className="lc-case-ref";
          value.textContent="Case-based entitlement";
          note.textContent="No ordinary VL or SL deduction for authorized paid leave. View filing history across years.";
          summary.append(value,note);card.append(summary);
        }
        if(group.key==="rehabilitation"&&(current||group.nonaccrual_periods?.length)){
          const summary=document.createElement("span"),value=document.createElement("strong"),note=document.createElement("small");
          summary.className="lc-case-record lc-case-current";value.className="lc-case-ref";
          value.textContent="No accumulated VL or SL deduction";
          const total=(group.nonaccrual_periods||[]).reduce((sum,p)=>sum+(p.dates?.length||0)*(p.session==="full"?1:.5),0);
          note.textContent=total?adjustmentDays(total)+" verified absence days recorded for non-accrual reconciliation.":"No new VL or SL accrual during the applicable period.";
          summary.append(value,note);card.append(summary);card.classList.add("lc-case-has-filings");
        }
        if(obligation){
          const summary=document.createElement("span");
          summary.className="lc-case-record lc-case-current lc-study-obligation";
          const label=document.createElement("small"),value=document.createElement("strong"),status=document.createElement("small");
          label.textContent="Service obligation";
          value.className="lc-case-ref";
          value.textContent=studyServiceTerm(obligation.service_months);
          status.className="lc-study-obligation-status";
          status.textContent=studyServiceStatus(obligation.state);
          summary.append(label,value,status);
          if(obligation.expected_end&&obligation.state!=="verified_on_subsequent_approval"){
            const dateLabel=document.createElement("small"),date=document.createElement("strong");
            dateLabel.className="lc-study-expected-label";
            dateLabel.textContent="Expected fulfillment";
            date.className="lc-case-ref";
            date.textContent=dateText(obligation.expected_end);
            summary.append(dateLabel,date);
          }
          card.append(summary);
        }
        function buildRecords(items){
          const wrap=document.createElement("div"),table=document.createElement("table"),thead=table.createTHead(),header=thead.insertRow(),tbody=table.createTBody();
          wrap.className="lc-benefit-table-wrap";table.className="lc-benefit-table";
          for(const title of ["Reference No.","Inclusive dates","Status"]){
            const th=document.createElement("th");th.scope="col";th.textContent=title;header.append(th);
          }
          const ordered=[...items].sort((a,b)=>String(b.start_date).localeCompare(String(a.start_date))||String(b.reference).localeCompare(String(a.reference)));
          for(const filing of ordered){
            const row=tbody.insertRow(),refCell=row.insertCell(),dateCell=row.insertCell(),statusCell=row.insertCell(),ref=document.createElement("button");
            ref.type="button";ref.className="lc-case-ref";ref.textContent=filing.reference;
            
            ref.addEventListener("click",()=>{if(!creditBusy&&!settingsDialog.open&&!busy){if(benefitHistory.open)benefitHistory.close();void open(filing.reference);}});
            refCell.append(ref);
            dateCell.textContent=filingDates(filing);
            row.classList.add("lc-benefit-linked-row");
            row.addEventListener("click",e=>{if(!e.target.closest("button"))ref.click();});
            statusCell.append(caseState(filing.status));
            if(group.key==="adoption"&&Number.isFinite(filing.calendar_days)&&filing.status!=="needs_review"){
              const note=document.createElement("small");note.className="lc-study-history-obligation";note.textContent=adjustmentDays(filing.calendar_days)+" authorized calendar days"+(filing.status==="utilization_confirmed"&&Number.isFinite(filing.working_days)?" · "+adjustmentDays(filing.working_days)+" utilized working days":"");statusCell.append(note);
            }
            if(group.key==="rehabilitation"&&filing.nonaccrual_dates?.length){
              const note=document.createElement("small");note.className="lc-study-history-obligation";note.textContent=adjustmentDays(filing.working_days)+" verified absence (non-accrual reconciliation)";statusCell.append(note);
            }
            if(group.key==="study"&&filing.service_obligation){
              const note=document.createElement("small"),term=document.createElement("span"),state=document.createElement("span");
              note.className="lc-study-history-obligation";
              term.textContent=studyServiceTerm(filing.service_obligation.service_months);
              state.textContent=studyServiceStatus(filing.service_obligation.state);
              note.append(term,state);
              statusCell.append(note);
            }

          }
          wrap.append(table);return wrap;
        }
        caseCards.push(card);
      }
      if(caseCards.length){layoutCaseCards(true);}else{caseList.replaceChildren();caseColumnCount=0;}
    }

    function clearCaseBenefits(){
      if(benefitHistory.open)benefitHistory.close();benefitHistoryBody.replaceChildren();
      casePanel.hidden=true;
      caseCards=[];caseColumnCount=0;
      caseList.replaceChildren();
    }
    let lastCreditSignature="";
    async function loadCreditDetail(quiet=false){
      const owner=identity(),token=quiet?creditToken:++creditToken,code=employee.value,selectedYear=year.value;
      if(!quiet){lastCreditSignature="";resetCreditOverview();clearCaseBenefits();creditRows=[];$("lc-history").hidden=true;$("lc-balances").replaceChildren();creditError("");}
      const person=creditEmployees.find(e=>String(e.employee_code)===code);
      if(!quiet)creditsDialog.hidden=true;
      if(!person){$("lc-register-status").textContent="";return;}
      if(!year.reportValidity())return;
      if(!quiet){$("lc-register-status").textContent="Loading leave credits…";
      $("leave-credit-title").textContent=person.display_name;$("lc-avatar").textContent=registerInitials(person.display_name);
      $("lc-settings-toggle").disabled=true;}
      try{
        const result=await request("leave/credits?"+new URLSearchParams({employee_code:code,year:selectedYear}));
        if(token!==creditToken||owner!==identity()||creditRegister.hidden||code!==employee.value||selectedYear!==year.value||(quiet&&(settingsDialog.open||dialog.open||benefitHistory.open||creditBusy)))return;
        const signature=JSON.stringify(result);
        if(quiet&&signature===lastCreditSignature){creditError("");return;}
        lastCreditSignature=signature;creditError("");
        creditRows=result.balances;
        sourceEvidence=result.source_evidence||null;
        renderCaseBenefits(result.case_benefits||[]);
        const ev=sourceEvidence;
        const verification=$("lc-verification");
        const missing=!!(result.reconciliation&&(result.reconciliation.elapsed.length||result.reconciliation.issues.length))||creditRows.some(r=>r.emergency_context?.record_based?r.emergency_context.needs_reconciliation:!r.snapshot||r.snapshot.needs_reconciliation)||!!(result.mandatory&&(result.mandatory.used==null||result.mandatory.needs_reconciliation||result.mandatory.uncertain));
        verification.hidden=false;verification.textContent=missing?"For verification":"Recorded balances";verification.dataset.state=missing?"review":"recorded";
        verification.setAttribute("aria-description",missing?"Some credits are unverified or need reconciliation. Historical values exclude subsequent accruals and deductions.":"Last HR-certified balances; automatic accrual is not included.");
        const iconPaths={vacation:'<rect x="3" y="5" width="18" height="16" rx="3"/><path d="M7 3v4m10-4v4M3 10h18m5 5 2 2 4-4"/>',sick:'<path d="M20.8 5.9a5.3 5.3 0 0 0-7.5 0L12 7.2l-1.3-1.3a5.3 5.3 0 0 0-7.5 7.5L12 22l8.8-8.6a5.3 5.3 0 0 0 0-7.5Z"/><path d="M4 12h4l2-3 3 6 2-3h5"/>',mandatory:'<rect x="5" y="4" width="14" height="17" rx="2"/><path d="M9 3h6v4H9zm0 11 2 2 4-4"/>',wellness:'<path d="M20 4c-8-1-15 3-15 10a5 5 0 0 0 5 5c7 0 11-7 10-15ZM4 21l10-10"/>',special_privilege:'<path d="m12 3 2.8 5.7 6.2.9-4.5 4.4 1.1 6.2-5.6-3-5.6 3 1.1-6.2L3 9.6l6.2-.9z"/>',solo_parent:'<circle cx="9" cy="7" r="3"/><path d="M3 20v-2a6 6 0 0 1 12 0v2"/><circle cx="18" cy="12" r="2"/><path d="M16 20v-1a3 3 0 0 1 6 0v1"/>',emergency:'<path d="m12 3 10 18H2L12 3Zm0 6v5m0 3h.01"/>'};
        function creditIcon(bucket){const wrap=document.createElement("span");wrap.className="kpi-icon";wrap.setAttribute("aria-hidden","true");wrap.innerHTML='<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.65" stroke-linecap="round" stroke-linejoin="round">'+(iconPaths[bucket]||iconPaths.emergency)+'</svg>';return wrap;}
        $("lc-balances").replaceChildren(...creditRows.map(row=>{
          const item=document.createElement("button"),label=document.createElement("small"),note=document.createElement("small");
          item.type="button";item.setAttribute("aria-pressed","false");label.className="lc-credit-label";note.className="lc-credit-status";
          item.dataset.bucket=row.bucket;
          label.textContent=row.label;
          const source=creditValue(row,ev,localDay());
          const conditional=conditionalCardStatus(row,ev,result.conditional_filings);
          const value=document.createElement(conditional?"span":"strong");
          value.textContent=conditional?.value??source.display;
          if(conditional)value.classList.add("lc-conditional-value");
          item.className="live-kpi lc-credit-card";
          item.dataset.state=row.snapshot?(row.snapshot.needs_reconciliation?"review":"recorded"):(source.kind==="unknown"?"empty":"provisional");
          note.textContent=row.snapshot?(row.snapshot.needs_reconciliation?"Review needed":dateText(row.snapshot.as_of)):source.kind==="unknown"?missingCreditLabel(row,ev,person.employment_type,year.value):source.kind==="cos"?"Tracker remaining · provisional":"Provisional";
          if(conditional)note.textContent=conditional.note;
          const wellnessCtx=row.wellness_context;
          // A smaller authorized COS allowance must not look like used days.
          const annualVerified=row.bucket==="emergency"?row.emergency_context:wellnessCtx;
          const progress=["wellness","emergency"].includes(row.bucket)&&(!annualVerified?.verified||Math.abs(Number(annualVerified.used)+Number(source.amount)-5)>0.00001)?null:annualCreditProgress(row,source);
          if(progress){const fmt=n=>Number(n).toLocaleString("en-PH",{maximumFractionDigits:3});
            const utilization=fmt(progress.used)+"/"+progress.cap+" used";
            const status=source.kind==="cos"?"tracker":source.kind==="july"?"Provisional as of Jul 31":row.snapshot?.needs_reconciliation?"review needed":"recorded";
            note.textContent=(source.kind==="cos"?fmt(progress.used)+"/"+progress.cap+" reported":utilization)+" ("+status+")";
          }
          let noteDetail;
          if(source.kind==="cos")noteDetail="2026 COS Wellness Leave tracker: "+ev.cos_wellness.reported+" reported against "+ev.cos_wellness.entitlement+" days. Includes planned dates; not a certified current balance.";
          else if(source.kind==="july")noteDetail="July 31, 2026 historical balance; succeeding changes not included.";
          else if(source.kind==="reported")noteDetail="Historical fraction; meaning of used versus remaining days not verified.";
          else noteDetail=conditional?"No verified numerical balance. "+conditional.note:note.textContent;
          // Keep dates and certification provenance accessible without repeating them in the card.
          const detail=[note.textContent,noteDetail].filter(Boolean);
          if(row.snapshot)detail.push("Recorded as of "+dateText(row.snapshot.as_of));
          if(row.emergency_context?.record_based)detail.push("Recorded annual utilization only. Eligibility and unrecorded prior availment require HR verification.");
          if(source.kind==="july")detail.push("Provisional historical balance; not HR-certified.");
          let cardDetail=[...new Set(detail)].join(" · ");
          if(progress){
            const fmt=n=>Number(n).toLocaleString("en-PH",{maximumFractionDigits:3});
            note.textContent=fmt(progress.used)+"/"+progress.cap+(source.kind==="cos"?" reported":" used")+(row.snapshot?.needs_reconciliation?" (review needed)":"");
          }else if((source.amount!=null&&!row.snapshot?.needs_reconciliation)||conditional?.value==="As applicable"){
            note.hidden=true;
          }
          let reserved=0,reservationBadge=null;
          if(row.bucket==="wellness"&&!wellnessCtx?.verified&&source.amount!=null){
            note.hidden=false;note.textContent="For verification";
          }
          const annualCtx=row.bucket==="wellness"?row.wellness_context:row.bucket==="special_privilege"?row.spl_context:row.bucket==="emergency"?row.emergency_context:null;
          if(annualCtx?.reserved>0){
            const ctx=annualCtx;
            if(ctx.verified&&!ctx.needs_reconciliation&&!ctx.cutoff_overlap&&!row.snapshot?.needs_reconciliation&&Number.isFinite(Number(ctx.reserved))&&Number(ctx.reserved)<=Number(source.amount)&&(!progress||Math.abs(Number(ctx.used)-progress.used)<0.00001)){
              reserved=Number(ctx.reserved);
              note.hidden=false;note.textContent=progress?ctx.used+"/"+progress.cap+" used":"Certified balance";
              reservationBadge=document.createElement("span");
              reservationBadge.className="lc-credit-reservation";
              reservationBadge.textContent=reserved+" reserved";
              const reservationDetail=remainingWorkingDaysText(reserved)+" reserved under existing leave applications. Credits will be deducted only upon confirmed utilization.";
              cardDetail+=". "+reservationDetail+" "+remainingWorkingDaysText(ctx.remaining)+" available after reservations.";
            }
          }
          item.setAttribute("aria-label",[row.label,value.textContent,cardDetail].filter(Boolean).join(". "));
          const content=document.createElement("span"),flow=document.createElement("span");content.className="kpi-text";flow.className="kpi-glass-flow";flow.setAttribute("aria-hidden","true");content.append(label,value);if(reservationBadge){const statusRow=document.createElement("span");statusRow.className="lc-credit-status-row";statusRow.append(note,reservationBadge);content.append(statusRow);}else content.append(note);if(progress){const label=(source.kind==="cos"?"Reported usage including planned dates: ":"Utilized: ")+progress.used+" of "+progress.cap+"; remaining "+progress.remaining+(reserved>0?"; reserved "+reserved+"; available "+(progress.remaining-reserved):"");content.append(creditSegments(progress.used,progress.cap,label,reserved));}item.append(flow,content,creditIcon(row.bucket));item.addEventListener("click",()=>openCreditSettings(row.bucket));return item;
        }));
        hasMandatory=!!result.mandatory;
        const select=bucketSelect;select.replaceChildren(...creditRows.map(r=>new Option(r.label,r.bucket)));if(hasMandatory)select.append(new Option("Mandatory / Forced Leave","mandatory"));
        creditForm.reset();creditForm.elements.as_of.value=new Intl.DateTimeFormat("sv-SE",{timeZone:"Asia/Manila",year:"numeric",month:"2-digit",day:"2-digit"}).format(new Date());
        overview.hidden=false;
        if(result.mandatory){
          const card=$("lc-mandatory-template").content.firstElementChild.cloneNode(true);
          card.classList.add("lc-credit-card");card.dataset.bucket="mandatory";card.append(creditIcon("mandatory"));card.addEventListener("click",()=>openCreditSettings("mandatory"));
          const grid=$("lc-balances"),sickCard=grid.querySelector('[data-bucket="sick"]');
          if(sickCard)sickCard.after(card);else grid.append(card);
        }
        const rec=result.reconciliation,recPanel=$("lc-reconcile-overview");
        recPanel.hidden=!rec||!(rec.elapsed.length||rec.scheduled.length||rec.issues.length);
        $("lc-reconcile-rows").replaceChildren();
        if(!recPanel.hidden){
          const parts=[];
          if(rec.elapsed.length)parts.push(creditFormat(rec.charge)+" VL credits in elapsed approved filings; verify actual availment.");
          if(rec.scheduled.length)parts.push(rec.scheduled.length+" future or ongoing approved filing(s) — not deducted.");
          if(rec.issues.length)parts.push(rec.issues.length+" ambiguous record(s) require review.");
          if(rec.projected!=null)parts.push("Proposed VL after verified deductions: "+creditFormat(rec.projected)+". Accruals and other adjustments not included.");
          $("lc-reconcile-note").textContent=parts.join(" ");
          $("lc-reconcile-rows").replaceChildren(...rec.elapsed.map(r=>{const p=document.createElement("p");p.className="lc-hint";p.textContent=r.reference+" · "+dateText(r.start_date)+" – "+dateText(r.end_date)+" · "+creditFormat(r.charge)+" VL";return p;}),...rec.issues.map(ref=>{const p=document.createElement("p");p.className="lc-hint";p.textContent=ref+" · Verify cutoff or calculation";return p;}));
        }
        if(result.mandatory){
          const m=result.mandatory,f=forcedForm.elements;
          forcedForm.reset();
          const julyForced=ev?.july_annual?.mandatory,shownUsed=m.used??julyForced?.used;
          $("lc-mandatory-value").textContent=shownUsed==null?(ev?.baseline?.forced_reported||"—"):Number(shownUsed).toLocaleString("en-PH",{maximumFractionDigits:3})+"/5";
          const oldProgress=$("lc-mandatory-progress");oldProgress.hidden=true;
          if(shownUsed!=null)oldProgress.after(creditSegments(Number(shownUsed),5,shownUsed+" of 5 mandatory days utilized"+(m.used==null?" (July report)":"")));
          $("lc-mandatory-note").textContent=(m.used==null?(ev?.baseline?.forced_reported?"July 31 report (utilization for verification)":"Annual utilization not verified"):creditFormat(m.remaining)+" outstanding · "+m.obligation)+(m.scheduled?" · "+m.scheduled+" days in other filings (not certified as used)":"")+(m.needs_reconciliation||m.uncertain?" (review needed)":"")+(m.closed?" (year closed)":"");
          const mandatoryNote=$("lc-mandatory-note"),mandatoryCard=$("lc-mandatory-overview");
          const mandatoryDetail=mandatoryNote.textContent;
          mandatoryCard.dataset.state=m.used==null?(ev?.baseline?.forced_reported?"provisional":"empty"):(m.needs_reconciliation||m.uncertain?"review":"recorded");
          const mandatoryCardDetail=mandatoryDetail+(julyForced&&m.used==null?" · July 31, 2026 provisional utilization; not HR-certified.":m.as_of?" · Recorded as of "+dateText(m.as_of):"");
          mandatoryNote.textContent=m.needs_reconciliation||m.uncertain&&m.used!=null?"Used (review needed)":m.closed?"Used (year closed)":shownUsed!=null?"Used":ev?.baseline?.forced_reported?"Review needed":missingCreditLabel({bucket:"mandatory"},ev,person.employment_type,year.value);
          mandatoryCard.setAttribute("aria-label","Mandatory / Forced Leave. "+$("lc-mandatory-value").textContent+". "+mandatoryCardDetail);
          f.used.value=m.used??julyForced?.used??"";f.protected.value=m.protected??0;updateForcedLimits();
          f.obligation.value=m.obligation;f.as_of.value=m.as_of||(julyForced?ev.baseline.as_of:(Number(year.value)===Number(localDay().slice(0,4))?localDay():""));
          f.reference.value="";f.closed.checked=!!m.closed;
          f.forfeited_credits.value=m.forfeited_credits??0;
          $("lc-forfeiture-field").hidden=!f.closed.checked;
          $("lc-forced-status").textContent=(m.used==null?(julyForced?"July report: "+julyForced.used+"/5 used (verify applicability before saving).":"No certified annual record."):creditFormat(m.used)+"/5 utilized, "+creditFormat(m.remaining)+" outstanding.")+(m.needs_reconciliation||m.uncertain?" Reconcile prior filings.":"")+(m.suggested_obligation?" Current VL suggests "+m.suggested_obligation+"; verify exceptions.":"");
        }
        $("lc-history").hidden=true;
        $("lc-history-toggle").hidden=false;$("lc-history-empty").hidden=!!result.history.length;
        $("lc-history-rows").replaceChildren(...result.history.map(r=>{
          const tr=document.createElement("tr");for(const v of [creditRows.find(b=>b.bucket===r.bucket)?.label||r.bucket,creditFormat(r.balance),dateText(r.as_of),r.reference]){const td=document.createElement("td");td.textContent=v;tr.append(td);}
          const action=document.createElement("td");tr.append(action);
          if(r.reversed_at){action.textContent="Undone";tr.classList.add("lc-reversed");action.title=r.reversal_reason||"";}
          else if(r.can_undo){const undo=document.createElement("button");undo.type="button";undo.className="lc-undo-action";undo.textContent="Undo";undo.addEventListener("click",async()=>{if(creditBusy)return;if(!undo.dataset.confirm){undo.dataset.confirm="true";undo.textContent="Confirm undo";return;}const owner=identity();setCreditBusy(true);creditError("");try{await request("leave/credits/undo",{employee_code:employee.value,year:Number(year.value),entry_id:r.id});if(owner===identity()&&!creditRegister.hidden){notify("Adjustment undone. Previous record restored.");await loadCreditDetail();}}catch(e){if(owner===identity())creditError(e.message);}finally{setCreditBusy(false);}});action.append(undo);}
          else action.textContent="—";return tr;
        }));
        // Keep usage-bar cards adjacent and first, preserving DOM and keyboard order.
        const creditGrid=$("lc-balances"),creditOrder=["mandatory","wellness","special_privilege","vacation","sick","solo_parent","emergency"];
        const rank=card=>{const i=creditOrder.indexOf(card.dataset.bucket);return i<0?creditOrder.length:i;};
        const cards=[...creditGrid.children].sort((a,b)=>Number(!!b.querySelector(".lc-credit-segments"))-Number(!!a.querySelector(".lc-credit-segments"))||rank(a)-rank(b));
        creditGrid.append(...cards);
        creditGrid.classList.toggle("lc-has-primary",!!result.mandatory);
        creditsDialog.hidden=false;$("lc-register-status").textContent="";
        $("lc-settings-toggle").disabled=creditBusy;
        refreshPickers();
      }catch(e){if(token===creditToken&&owner===identity()&&code===employee.value&&selectedYear===year.value){$("lc-register-status").textContent="";creditError(quiet?"Unable to refresh leave credits. Last loaded balances are shown.":e.message);}}
    }
    function creditCategory(e){return String(e.employment_type||"").trim();}
    function populateCreditCategories(){
      const categories=[...new Set(creditEmployees.map(creditCategory).filter(Boolean))].sort((a,b)=>a.localeCompare(b,"en-PH",{sensitivity:"base"}));
      category.replaceChildren(new Option("All categories",""),...categories.map(c=>new Option(c,c)));
      category.value="";
    }
    async function applyCreditEmployeeFilter(previous=employee.value){
      const selected=category.value;
      const matches=creditEmployees.filter(e=>!selected||creditCategory(e)===selected);
      employee.replaceChildren(new Option("Select employee",""),...matches.map(e=>new Option(e.display_name,e.employee_code)));
      employee.value=matches.some(e=>String(e.employee_code)===previous)?previous:matches.length?String(matches[0].employee_code):"";
      refreshPickers();
      await loadCreditDetail();
      if(!matches.length&&!creditRegister.hidden)$("lc-register-status").textContent="No employees found.";
    }
    resetCreditPage=()=>{
      creditToken++;resetCreditOverview();creditRows=[];creditEmployees=[];category.replaceChildren(new Option("All categories",""));employee.replaceChildren(new Option("Select employee",""));
      clearCaseBenefits();$("lc-balances").replaceChildren();$("lc-history-rows").replaceChildren();$("lc-register-status").textContent="";creditError("");
      creditsDialog.hidden=true;creditRegister.hidden=true;$("lc-close").classList.add("hidden");$("leave-list-panel").hidden=false;setCreditBusy(false);
    };
    creditPageBusy=()=>creditBusy;
    async function openCreditRegister(restored=null){
      if(!identity()||creditBusy)return;
      resetCreditPage();const owner=identity(),requestToken=++creditToken;
      $("leave-list-panel").hidden=true;creditRegister.hidden=false;$("lc-close").classList.remove("hidden");setCreditBusy(true);
      $("lc-register-status").textContent="Loading employees…";
      try{
        const result=await request("leave/credits");
        if(requestToken!==creditToken||owner!==identity()||creditRegister.hidden)return;
        creditEmployees=(result.employees||[]).slice().sort((a,b)=>String(a.display_name).localeCompare(String(b.display_name),"en-PH",{sensitivity:"base"}));
        year.replaceChildren(...Array.from({length:Math.max(1,result.year-1999)},(_,i)=>result.year-i).map(y=>new Option(String(y),String(y))));year.value=String(result.year);
        populateCreditCategories();
        if(restored){if([...category.options].some(option=>option.value===restored.category))category.value=restored.category;if([...year.options].some(option=>option.value===restored.year))year.value=restored.year;}
        await applyCreditEmployeeFilter(restored?.employee||employee.value);
      }catch(e){if(owner===identity()&&requestToken===creditToken){$("lc-register-status").textContent="";creditError(e.message);}}
      finally{if(owner===identity()&&!creditRegister.hidden)setCreditBusy(false);}
    }
    $("leave-credit-open").addEventListener("click",()=>openCreditRegister());
    captureCreditLocation=()=>creditRegister.hidden?null:{employee:employee.value,category:category.value,year:year.value};
    restoreCreditLocation=openCreditRegister;
    category.addEventListener("change",()=>{if(!creditBusy&&!creditRegister.hidden)void applyCreditEmployeeFilter();});
    employee.addEventListener("change",()=>{if(!creditBusy&&!creditRegister.hidden)void loadCreditDetail();});
    year.addEventListener("change",()=>{if(!creditBusy&&!creditRegister.hidden)void loadCreditDetail();});
    // Refresh one coherent read-only overview; never interrupt an active editor.
    let caseRefreshBusy=false;
    async function refreshCaseBenefits(){
      if(caseRefreshBusy||creditBusy||busy||writing||archiveBusy||creditRegister.hidden||creditsDialog.hidden||settingsDialog.open||dialog.open||benefitHistory.open||document.hidden||!identity()||!employee.value)return;
      caseRefreshBusy=true;
      try{await loadCreditDetail(true);}finally{caseRefreshBusy=false;}
    }
    refreshCreditAfterLeave=()=>{void refreshCaseBenefits();};
    setInterval(refreshCaseBenefits,60000);
    document.addEventListener("visibilitychange",()=>{if(!document.hidden)void refreshCaseBenefits();});
    window.addEventListener("focus",refreshCaseBenefits);
    dialog.addEventListener("close",()=>{void refreshCaseBenefits();});
    function updateForcedLimits(){
      const f=forcedForm.elements;
      const used=Number(f.used.value||0),protectedDays=Number(f.protected.value||0);
      f.protected.setCustomValidity(Number.isFinite(used)&&Number.isFinite(protectedDays)&&used+protectedDays>5?"Utilized and protected days cannot total more than 5.":"");
    }
    forcedForm.elements.used.addEventListener("input",updateForcedLimits);
    forcedForm.elements.protected.addEventListener("input",updateForcedLimits);
    forcedForm.elements.closed.addEventListener("change",()=>{$("lc-forfeiture-field").hidden=!forcedForm.elements.closed.checked;if(!forcedForm.elements.closed.checked)forcedForm.elements.forfeited_credits.value="0";});
    forcedForm.addEventListener("submit",async e=>{
      e.preventDefault();updateForcedLimits();if(creditBusy||!forcedForm.reportValidity()||!year.reportValidity())return;
      const owner=identity(),f=forcedForm.elements;if(!owner||!employee.value)return;
      const payload={employee_code:employee.value,year:Number(year.value),as_of:f.as_of.value,used:f.used.value,protected:f.protected.value,obligation:f.obligation.value,closed:f.closed.checked,forfeited_credits:f.closed.checked?f.forfeited_credits.value:"0",reference:f.reference.value.trim()};
      creditError("");
      const feedback=beginActionFeedback(forcedForm.querySelector('button[type=submit]'),"Saving…","Saved",false,true);
      setCreditBusy(true);settingsDialog.setAttribute("aria-busy","true");
      try{await request("leave/forced-certifications",payload);if(owner===identity()&&!creditRegister.hidden){await feedback.success();if(owner===identity()&&!creditRegister.hidden){feedback.reset();notify("Mandatory leave compliance saved.");await loadCreditDetail();}}}
      catch(e){if(owner===identity())creditError(e.message);}
      finally{feedback.reset();settingsDialog.removeAttribute("aria-busy");setCreditBusy(false);}
    });
    $("lc-close").addEventListener("click",()=>{if(creditBusy)return;resetCreditPage();$("leave-credit-open").focus({preventScroll:true});});
    creditForm.addEventListener("submit",async e=>{
      e.preventDefault();updateBalanceAction();if(creditBusy||!creditForm.reportValidity())return;
      const owner=identity(),f=creditForm.elements,row=creditRows.find(r=>r.bucket===f.bucket.value);
      if(!owner||!row)return;
      if(!syncAutomaticBalanceDate(row)){creditError("Prior-year annual balances cannot be changed without a verified historical effective date.");return;}
      updateBalanceAction();
      const payload={employee_code:employee.value,bucket:row.bucket,year:row.year,balance:f.balance.value,as_of:f.as_of.value,reference:f.reference.value.trim()||(sameHistoricalBalance(row,f)?(creditValue(row,sourceEvidence,localDay()).kind==="cos"?"2026 COS Wellness Leave tracker — remaining balance confirmed by HR":"July 31, 2026 historical leave report — HR verified"):"")};
      creditError("");
      const verifying=sameHistoricalBalance(row,f);
      const feedback=beginActionFeedback($("lc-save"),verifying?"Verifying…":"Saving…",verifying?"Verified":"Saved",false,true);
      setCreditBusy(true);settingsDialog.setAttribute("aria-busy","true");
      try{await request("leave/credits",payload);if(owner===identity()&&!creditRegister.hidden){await feedback.success();if(owner===identity()&&!creditRegister.hidden){feedback.reset();notify("Certified balance saved.");await loadCreditDetail();}}}
      catch(e){if(owner===identity())creditError(e.message);}
      finally{feedback.reset();settingsDialog.removeAttribute("aria-busy");setCreditBusy(false);}
    });
  }
  let quoteKey="",quoteResult=null,quotePending=false,quoteTimer=null,quoteEpoch=0;
  function isLeaveOverlap(message){
    return /^An existing (?:leave application|maternity filing) overlaps these dates\./i.test(String(message||""));
  }
  function refreshBlockedLeaveDraft(){
    if(!form||activePage()!=="leave"||document.hidden||!identity()||busy||writing||quotePending||!quoteKey)return;
    if(isLeaveOverlap($("leave-form-error").textContent)||isLeaveOverlap(quoteResult?.error)){
      quoteKey="";refreshForm();
    }
  }
  function refreshQuote(d,valid){
    const allocation=isAllocation(d.leave_type,d.details);
    const key=valid&&d.leave_type&&identity()?[d.leave_type,d.start_date,d.end_date,d.session,d.detail_option,d.allocated_days,d.paternity_delivery||"",d.paternity_date||"",d.paternity_maternity_end||"",d.paternity_dates?.join(",")||"",d.solo_parent_dates?.join(",")||"",d.calamity_dates?.join(",")||"",d.vawc_dates?.join(",")||"",d.calamity_date||"",d.rehabilitation_accident_date||"",d.rehabilitation_dates?.join(",")||"",d.women_surgery_date||"",d.adoption_case_ref||"",d.adoption_dates?.join(",")||"",allocation].join("|"):"";
    if(key!==quoteKey){
      quoteKey=key;quoteResult=null;quotePending=!!key;
      clearTimeout(quoteTimer);const epoch=++quoteEpoch,owner=identity();
      if(key)quoteTimer=setTimeout(async()=>{
        try{
          const params=new URLSearchParams({leave_type:d.leave_type,start_date:d.start_date,end_date:d.end_date,session:d.session,detail_option:d.detail_option||"",allocated_days:String(d.allocated_days||0),details:allocation?allocationLabel:""});
          if(d.paternity_delivery){params.set("paternity_delivery",d.paternity_delivery);params.set("paternity_date",d.paternity_date);if(d.paternity_maternity_end)params.set("paternity_maternity_end",d.paternity_maternity_end);}
          if(d.paternity_dates)params.set("paternity_dates",d.paternity_dates.join(","));
          if(d.solo_parent_dates)params.set("solo_parent_dates",d.solo_parent_dates.join(","));
           if(d.calamity_dates)params.set("calamity_dates",d.calamity_dates.join(","));
          if(d.vawc_dates)params.set("vawc_dates",d.vawc_dates.join(","));
          if(d.calamity_date){params.set("calamity_date",d.calamity_date);params.set("preview","true");}
          if(d.rehabilitation_accident_date)params.set("rehabilitation_accident_date",d.rehabilitation_accident_date);
          if(d.women_surgery_date)params.set("women_surgery_date",d.women_surgery_date);
          if(d.adoption_case_ref)params.set("adoption_case_ref",d.adoption_case_ref);
          if(d.adoption_dates)params.set("adoption_dates",d.adoption_dates.join(","));
          if(d.rehabilitation_dates)params.set("rehabilitation_dates",d.rehabilitation_dates.join(","));
          const result=await request("leave/computation?"+params);
          if(epoch!==quoteEpoch||owner!==identity())return;
          quoteResult=result;
          if(isLeaveOverlap($("leave-form-error").textContent))error("leave-form-error","");
        }catch(e){if(epoch!==quoteEpoch||owner!==identity())return;quoteResult={error:e.message};
          if(isLeaveOverlap(e.message))error("leave-form-error",formalLeaveNote(e.message));
          else if((e.status===409||e.status===422)&&isLeaveOverlap($("leave-form-error").textContent))error("leave-form-error","");
        }
        finally{if(epoch===quoteEpoch&&owner===identity()){quotePending=false;refreshForm();}}
      },160);
    }
    text("leave-summary-days-label",quoteResult?.summary_label||(["Study Leave","Special Leave Benefits for Women"].includes(d.leave_type)?"Calendar duration":"Working days"));
    text("leave-summary-days",quotePending?"…":quoteResult?.summary_days==null?"—":String(quoteResult.summary_days));
    renderQuoteNotes(d);
    return !!key&&!quotePending&&!!quoteResult&&!quoteResult.error;
  }
  function renderQuoteNotes(d){
    const note=$("leave-computation-note");
    let items=quoteResult?.error?(isLeaveOverlap(quoteResult.error)?[]:[{kind:"error",message:quoteResult.error}]):[
      {kind:"guidance",message:quoteResult?.instruction},
      ...(quoteResult?.warnings||[]).map(message=>({kind:"warning",message}))
    ].filter(item=>item.message).map(item=>({...item,message:item.kind==="error"?formalLeaveNote(item.message):conciseLeaveNote(item.message)}));
    if(["Mandatory/Forced Leave","Vacation Leave"].includes(d.leave_type)&&quoteResult?.mandatory_preview){
      items=items.filter(item=>item.kind==="error"||!/^Five annual forced-leave days|^HR must certify annual mandatory leave applicability|^Annual mandatory leave utilization has not yet been certified/i.test(item.message));
      // The compliance tooltip explains the excess when a defensible projection exists.
      const estimate=d.leave_type==="Mandatory/Forced Leave"?filingComplianceEstimate({start_date:d.start_date,session:d.session,calculation:quoteResult},quoteResult.mandatory_preview):null;
      if(estimate?.excess>0)items=items.filter(item=>item.kind==="error"||!/^Five(?: \(5\))? working days is the annual mandatory requirement\b/i.test(item.message));
    }
    // Routine maternity guidance is already shown in the planning card.
    // Keep actionable warnings and all backend validation unchanged.
    if(d.leave_type==="Maternity Leave"){
      const covered=new Set(["Maternity leave entitlement requires HR verification.","Maternity leave includes weekends and holidays. Working days are counted separately.","Applicable clearance requires HR verification."]);
      items=items.filter(item=>item.kind==="error"||!covered.has(item.message)).map(item=>{
        const replacements={
          "Working-day estimate uses announced holidays. Later proclamations may change it.":"Working-day estimates may change when additional holidays are declared.",
          "Nonstandard maternity duration requires HR verification.":"HR must verify the requested maternity leave duration.",
          "A short maternity period requires verification of an authorized extension or exceptional case.":"HR must verify an authorized extension or exceptional case.",
          "If the reduced period is due to allocation, submit Form 6a for HR verification.":$("leave-allocating-toggle").checked?"":"If the period is reduced due to allocation, select the allocation option."
        };
        return {...item,message:item.kind==="error"?item.message:(replacements[item.message]??item.message)};
      }).filter(item=>item.message);
    }
    // Period errors for these types already appear below the date controls.
    if(["Solo Parent Leave","Special Privilege Leave","Wellness Leave","Special Emergency (Calamity) Leave","Study Leave"].includes(d.leave_type))items=items.filter(item=>item.kind==="warning");
    if(d.leave_type==="Special Leave Benefits for Women")items=items.filter(item=>item.kind==="error"||item.kind==="warning"&&!/^Applicable clearance requires HR verification|^Working-day estimate uses announced holidays/i.test(item.message));
    if(d.leave_type==="Adoption Leave")items=items.filter(item=>item.kind==="error"||item.kind==="warning"&&!/^The selected date span is not an entitlement calculation|^Leave entitlement and chargeable days require HR verification/i.test(item.message));
    if(d.leave_type==="Study Leave")items=items.filter(item=>item.message!=="Applicable clearance requires HR verification.");
    if(d.leave_type==="Rehabilitation Privilege")items=items.filter(item=>item.kind==="warning"&&item.message!=="Leave entitlement and chargeable days require HR verification."&&!/^Application is beyond one \(1\) week from the accident/i.test(item.message)&&!/^Application is beyond one week from the accident/i.test(item.message));
    if(d.leave_type==="Paternity Leave")items=items.filter(item=>item.kind==="warning").map(item=>({...item,message:item.message.replace("Working-day estimate uses announced holidays. Later proclamations may change it.","Working-day count may change if additional holidays are declared.")}));
    items=items.filter((item,i,all)=>all.findIndex(x=>x.message===item.message)===i);
    const signature=JSON.stringify(items);
    if(note.dataset.signature!==signature){
      note.dataset.signature=signature;
      note.replaceChildren(...items.map(({kind,message})=>{
        const line=document.createElement("p");line.className="leave-computation-line";line.dataset.kind=kind;
        line.textContent=message;return line;
      }));
    }
    note.hidden=!items.length;
  }
  // Concise planning guidance, not a balance, eligibility decision or new form field.
  const leavePlanningNotes={
    "Wellness Leave":["Up to five (5) days annually under the standard CSC policy, subject to authorized allowance; maximum three (3) consecutive days per availment.","Filing","File five (5) days ahead except emergencies. Full working days in this pilot. Non-cumulative and non-commutable."],
    "Vacation Leave":["Eligible full-time employees earn fifteen (15) days of Vacation Leave credits annually. Unused credits accumulate, subject to mandatory leave rules.","Filing","File five (5) days ahead whenever possible. Indicate domestic or overseas leave for travel authority and applicable clearance."],
    "Mandatory/Forced Leave":["Minimum five (5) working days annually for employees with at least ten (10) Vacation Leave credits. Charged only to Vacation Leave credits.","Conditions","Qualifying Vacation Leave counts toward compliance. Unused mandatory days are forfeited unless an applicable exception applies, including agency-head cancellation for service exigency. Below ten (10) credits, availment is generally optional."],
    "Sick Leave":["Eligible full-time employees earn fifteen (15) days of Sick Leave credits annually. Unused credits accumulate without limit.","Requirement","File immediately upon return. Advance filing or leave exceeding five (5) days requires a medical certificate, or an affidavit if no medical consultation was obtained."],
    "Maternity Leave":["One hundred five (105) calendar days for childbirth, one hundred twenty (120) for eligible solo mothers, or sixty (60) for miscarriage or emergency termination.","Requirement","Give notice at least thirty (30) days in advance whenever possible. Submit proof of pregnancy or applicable medical evidence. Complete Form 6a if allocating credits."],
    "Paternity Leave":["Seven (7) working days with full pay per eligible delivery.","Conditions","First four (4) qualifying deliveries only. File preferably one (1) week before delivery, except emergencies or unexpected deliveries. HR verifies the applicable period."],
    "Special Privilege Leave":["Up to three (3) working days per calendar year.","Filing","Seek approval one (1) week in advance, except in emergencies. Indicate domestic or overseas leave for travel authority and applicable clearance. Non-cumulative and non-commutable."],
    "Solo Parent Leave":["Up to seven (7) working days with pay per calendar year.","Requirement","At least six (6) months of service and a valid Solo Parent ID. File five (5) days in advance whenever possible."],
    "Study Leave":["Up to six (6) months for Bar/Board review or four (4) months for Master's completion.","Conditions","Additional time beyond the applicable limit requires authorized Vacation Leave."],
    "10-Day VAWC Leave":["Up to ten (10) paid leave days, continuous or intermittent. Non-cumulative and non-commutable.","Requirement","File before the leave whenever practicable or upon return. Submit supporting documents privately to authorized HR. A distinct or renewed entitlement requires confidential review. Extensions require verification of the protection order and applicable pay treatment."],
    "Rehabilitation Privilege":["Up to six (6) months cumulatively.","Conditions","For duty-related injuries, the duration and schedule must follow medical recommendations. Submit a written request, medical certificate and relevant reports within one (1) week of the accident, unless a longer period is justified. The privilege is granted with pay. No deduction from accumulated VL or SL and no new VL or SL accrual during rehabilitation. A private physician’s recommendation requires written concurrence from a government physician. For half-time rehabilitation, select the medically recommended AM or PM absence. Coordinate exceptional work schedules with HR."],
    "Special Leave Benefits for Women":["Up to sixty (60) calendar days per year.","Conditions","For qualified female government employees with six (6) months of aggregate government service within the twelve (12) months before surgery. Select the medically recommended recovery period. File at least five (5) days before scheduled surgery or upon return after emergency surgery, with agency notification during confinement. Submit supporting medical documents privately to HR. Additional recovery beyond the benefit uses applicable earned leave."],
    "Special Emergency (Calamity) Leave":["Up to five (5) working days annually. Continuous or staggered availment.","Filing","Within thirty (30) days of the calamity. Non-cumulative and non-commutable. Extensions require agency-head approval under internal policy."],
    "Adoption Leave":["Standard pilot computation: sixty (60) continuous calendar days for the qualified primary claimant or seven (7) working days for the eligible spouse. Subject to HR verification. No ordinary VL or SL charge.","Requirement","Submit authenticated Pre-Adoptive Placement Authority (PAPA) for the applicable placement route. An emergency photocopy must be followed by authentication. For newer adoption orders, HR verifies applicable documents, eligibility and authorized dates privately. Full-day filing. Eligible spouses may select continuous or intermittent dates."],
    "Others":["Based on the applicable leave policy.","Requirement","Confirm supporting requirements with HR."]
  };
  const allocationMotion=new Map();
  function stopAllocationMotion(){
    for(const motion of allocationMotion.values())motion.cancel();
    allocationMotion.clear();
    $("leave-allocation-reveal")?.classList.remove("is-exiting");
  }
  function animateAllocationNode(node,keyframes,options,onFinish){
    const motion=node.animate(keyframes,options);
    allocationMotion.set(node,motion);
    motion.onfinish=()=>{
      if(allocationMotion.get(node)!==motion)return;
      allocationMotion.delete(node);
      if(onFinish)onFinish();
      motion.cancel();
    };
  }
  function toggleAllocationMotion(leaveType,allocation){
    const reveal=$("leave-allocation-reveal"),guidance=$("leave-allocation-guidance");
    const next=allocation||(canAllocateMaternity()&&$("leave-allocating-toggle").checked);
    const update=()=>{refreshAllocation(leaveType,allocation);renderQuoteNotes({leave_type:leaveType});};
    if(!reveal||!guidance||typeof reveal.animate!=="function"||window.matchMedia("(prefers-reduced-motion: reduce)").matches){
      stopAllocationMotion();update();return;
    }
    if(reveal.classList.contains("is-open")===next){update();return;}
    // Read the current visual positions, including any interrupted animation.
    const siblings=[];
    for(let node=guidance.nextElementSibling;node;node=node.nextElementSibling){
      if(!node.hidden)siblings.push([node,node.getBoundingClientRect().top]);
    }
    const inner=reveal.firstElementChild,visible=reveal.classList.contains("is-open")||reveal.classList.contains("is-exiting");
    const current=visible?getComputedStyle(inner):null;
    const fromOpacity=current?current.opacity:"0";
    const fromTransform=current?current.transform:"translateY(-6px)";
    const fromClip=current?current.clipPath:"inset(0 0 100% 0)";
    stopAllocationMotion();
    // Commit the final geometry once, then animate only the painted layers.
    update();
    if(!next)reveal.classList.add("is-exiting");
    const moves=siblings.filter(([node])=>!node.hidden).map(([node,top])=>[node,top-node.getBoundingClientRect().top]);
    const options={duration:next?220:190,easing:"cubic-bezier(.2,.75,.25,1)",fill:"both"};
    for(const [node,dy] of moves){
      if(Math.abs(dy)>.5)animateAllocationNode(node,[{transform:"translate3d(0,"+dy+"px,0)"},{transform:"translate3d(0,0,0)"}],options);
    }
    animateAllocationNode(inner,[
      {opacity:fromOpacity,transform:fromTransform,clipPath:fromClip==="none"?"inset(0 0 0% 0)":fromClip},
      {opacity:next?1:0,transform:next?"translateY(0)":"translateY(-6px)",clipPath:next?"inset(0 0 0% 0)":"inset(0 0 100% 0)"}
    ],options,()=>reveal.classList.remove("is-exiting"));
  }
  function refreshAllocation(leaveType,allocation){
    const allocateToggle=$("leave-allocating-toggle"),mother=canAllocateMaternity();
    const days=$("leave-allocation-days");
    if(!mother)allocateToggle.checked=false;
    if(!allocateToggle.checked)days.value="";
    const allocating=mother&&allocateToggle.checked;
    days.required=allocating;
    const controls=$("leave-allocation-controls"),slot=controls.querySelector(".leave-allocation-days-slot");
    controls.hidden=!mother;
    controls.classList.toggle("is-allocating",allocating);
    slot.inert=!allocating;
    slot.setAttribute("aria-hidden",String(!allocating));
    $("leave-allocation-days-field").hidden=!allocating;
    $("leave-allocating-field").hidden=!mother;
    $("leave-allocating-field").classList.toggle("is-selected",mother&&allocateToggle.checked);
    const showAllocation=allocation||(mother&&allocateToggle.checked);
    $("leave-allocation-guidance").hidden=!(mother||leaveType==="Others");
    $("leave-use-allocation").hidden=leaveType!=="Others"||allocation;
    const allocationReveal=$("leave-allocation-reveal");
    if(allocationReveal){
      if(allocationReveal.classList.contains("is-open")!==showAllocation){
        stopAllocationMotion();
        allocationReveal.inert=!showAllocation;
        allocationReveal.setAttribute("aria-hidden",String(!showAllocation));
        allocationReveal.classList.toggle("is-open",showAllocation);
      }
    }else{
      $("leave-allocation-guidance").querySelector(".leave-allocation-document").hidden=!showAllocation;
    }
    const hint=$("leave-allocation-hint"),message=mother?"Submit a signed Form 6a and applicable supporting documents to HR.":allocation?"Present the approved Form 6a and requested dates to HR.":"";
    if(hint.textContent!==message)hint.textContent=message;
  }
  function renderDateChips(container,days,emptyLabel="",compactYear=""){
    const ranges=[];
    for(const day of [...new Set(days||[])].sort()){
      const last=ranges.at(-1);
      if(last&&Date.parse(day)-Date.parse(last.end)===86400000)last.end=day;
      else ranges.push({start:day,end:day});
    }
    const signature=JSON.stringify([ranges,emptyLabel,compactYear]);
    if(container.dataset.dateSignature===signature&&container.children.length)return;
    container.dataset.dateSignature=signature;
    let expanded=false;
    const render=()=>{
      container.replaceChildren();
      if(!ranges.length){
        if(emptyLabel){const empty=document.createElement("span");empty.className="aja-ticket-date-empty";empty.textContent=emptyLabel;container.append(empty);}
        return;
      }
      for(const range of expanded?ranges:ranges.slice(0,3)){
        const chip=document.createElement("span");chip.className="aja-ticket-date-chip";
        const fullLabel=filingDates({start_date:range.start,end_date:range.end,session:"full"});
        const sameYear=compactYear&&range.start.slice(0,4)===compactYear&&range.end.slice(0,4)===compactYear;
        chip.textContent=sameYear?fullLabel.replace(new RegExp(", "+compactYear+"$"),""):fullLabel;
        if(sameYear){chip.setAttribute("aria-label",fullLabel);chip.title=fullLabel;}
        container.append(chip);
      }
      if(ranges.length>3){
        const more=document.createElement("button");more.type="button";more.className="aja-ticket-date-chip leave-date-more";
        more.textContent=expanded?"Show less":"+"+(ranges.length-3)+" more";
        more.setAttribute("aria-expanded",String(expanded));
        more.addEventListener("click",()=>{expanded=!expanded;render();container.querySelector(".leave-date-more")?.focus({preventScroll:true});});
        container.append(more);
      }
    };
    render();
  }
  function renderLeaveSummaryPeriod(intermittent,calculated,type){
    const shortWorkingLeave=["Wellness Leave","Special Privilege Leave","Paternity Leave","Solo Parent Leave","Special Emergency (Calamity) Leave","10-Day VAWC Leave"].includes(type);
    const useChips=intermittent||shortWorkingLeave;
    const planned=intermittent?paternitySelectedDates:(calculated||type==="Special Emergency (Calamity) Leave"&&!!quoteResult?.emergency_context?.error)&&quoteResult?.mode==="working"&&!quoteResult.requires_correction&&Array.isArray(quoteResult.chargeable_dates)?quoteResult.chargeable_dates:[];
    const estimated=!intermittent&&calculated&&quoteResult?.working_days_provisional;
    $("leave-summary-continuous").hidden=useChips;
    $("leave-summary-intermittent").hidden=!useChips;
    text("leave-summary-period-caption",useChips?(type==="Adoption Leave"&&adoptionUnit()==="calendar"?"Selected calendar dates":estimated?"Estimated working dates":"Selected working dates"):"Inclusive dates");
    renderDateChips($("leave-paternity-selected-summary"),useChips?planned:[],useChips&&!intermittent&&quotePending?"Checking working dates…":"—");
    return useChips;
  }
  function syncHalfDayPeriod(fields,locked){
    const halfDay=fields.session.value==="am"||fields.session.value==="pm";
    const single=halfDay&&fields.leave_type.value!=="Rehabilitation Privilege";
    if(single)fields.end_date.value=fields.start_date.value;
    fields.end_date.disabled=locked||single;
    fields.end_date.removeAttribute("title");
  }
  function refreshForm(){
    if(!form)return;
    syncEligibleTypes();
    const fields=form.elements;
    if($("leave-details-field").dataset.type!==fields.leave_type.value)updateOptions();
    syncAdoptionCases();
    if(fields.leave_type.value==="Maternity Leave")fields.detail_option.value=$("leave-maternity-entitlement").value;
    const paternity=fields.leave_type.value==="Paternity Leave",soloParent=fields.leave_type.value==="Solo Parent Leave";
    const vawc=fields.leave_type.value==="10-Day VAWC Leave",rehab=fields.leave_type.value==="Rehabilitation Privilege",women=fields.leave_type.value==="Special Leave Benefits for Women";
    const linkedAdoption=adoptionCase(),declaredAdoption=adoptionPlan(),adoptionIntermittent=adoptionSpouse();
    if(linkedAdoption)fields.detail_option.value=linkedAdoption.claimant==="spouse"?"Eligible spouse":"Primary adoptive parent";
    fields.detail_option.disabled=busy||!!linkedAdoption;
    $("leave-solo-parent-arrangement-field").hidden=!soloParent&&!vawc&&!rehab&&!adoptionIntermittent;
    const pDelivery=$("leave-paternity-delivery"),pDate=$("leave-paternity-date"),pEnd=$("leave-paternity-maternity-end");
    $("leave-paternity-fields").hidden=!paternity;
    const spouse=$("leave-paternity-spouse");
    pDelivery.required=pDate.required=paternity;
    const hasMaternityEnd=paternity&&spouse.value==="yes";
    pEnd.required=hasMaternityEnd;
    $("leave-paternity-maternity-end-field").hidden=!hasMaternityEnd;
    if(!hasMaternityEnd)pEnd.value="";
    const arrangement=$("leave-paternity-arrangement"),soloArrangement=$("leave-solo-parent-arrangement");
    if(arrangementOwner!==fields.leave_type.value){
      if(["Rehabilitation Privilege","Special Emergency (Calamity) Leave","Special Leave Benefits for Women"].includes(arrangementOwner)||["Rehabilitation Privilege","Special Emergency (Calamity) Leave","Special Leave Benefits for Women"].includes(fields.leave_type.value))$("leave-calamity-date").value="";
      paternitySelectedDates=[];if(vawc||rehab||["10-Day VAWC Leave","Rehabilitation Privilege"].includes(arrangementOwner))soloArrangement.value="continuous";arrangementOwner=fields.leave_type.value;
    }
    if(!paternity){pDelivery.value="";pDate.value="";pEnd.value="";spouse.value="unknown";arrangement.value="continuous";}
    if(!soloParent&&!vawc&&!rehab&&!adoptionIntermittent)soloArrangement.value="continuous";
    soloArrangement.disabled=busy;
    const emergencyArrangement=$("leave-calamity-arrangement"),isEmergency=fields.leave_type.value==="Special Emergency (Calamity) Leave";
    $("leave-calamity-fields").hidden=!isEmergency&&!rehab&&!women;
    $("leave-calamity-arrangement-field").hidden=!isEmergency;
    emergencyArrangement.disabled=busy||!isEmergency;
    if(!isEmergency)emergencyArrangement.value="continuous";
    const intermittent=intermittentPaternity(),ineligible=paternity&&pDelivery.value==="5";
    $("leave-paternity-ineligible").hidden=!ineligible;
    pDate.disabled=spouse.disabled=arrangement.disabled=fields.start_date.disabled=fields.end_date.disabled=busy||ineligible;
    pEnd.disabled=busy||ineligible||!hasMaternityEnd;
    pEnd.min=pDate.value||"2000-01-01";
    fields.start_date.max=fields.end_date.max=paternity&&pEnd.value?pEnd.value:"2100-12-31";
    pDelivery.setCustomValidity(ineligible?formalLeaveNote("Paternity Leave is limited to the first four qualifying deliveries."):"");
    $("leave-start-date-caption").textContent=intermittent?(linkedAdoption?.unit==="calendar"?"Selected calendar dates":"Selected working dates"):"From";
    fields.end_date.closest(".leave-date-field").hidden=intermittent;
    fields.end_date.required=!intermittent;
    fields.start_date.closest(".leave-date-field").classList.toggle("paternity-multi-date",intermittent);
    const wellness=fields.leave_type.value==="Wellness Leave",spl=fields.leave_type.value==="Special Privilege Leave",calamity=fields.leave_type.value==="Special Emergency (Calamity) Leave",study=fields.leave_type.value==="Study Leave";
    const forced=fields.leave_type.value==="Mandatory/Forced Leave",annual=forced||wellness||spl||soloParent||calamity;
    const studyLimit=study?({"Completion of Master's Degree":120,"BAR/Board Examination Review":180}[fields.detail_option.value]||0):0;
    const calamityDate=$("leave-calamity-date");$("leave-calamity-field").hidden=!calamity&&!rehab&&!women;calamityDate.required=calamity||rehab||women;calamityDate.disabled=busy||(!calamity&&!rehab&&!women);calamityDate.max=women?"2100-12-31":localReportDay();if(!calamity&&!rehab&&!women)calamityDate.value="";
    $("leave-calamity-date-label").firstChild.textContent=women?"Expected or actual surgery date ":rehab?"Actual accident date ":"Actual calamity date ";
    const occurrence=calamity&&calamityDate.value?calamityDate.value:"";
    const calamityEnd=occurrence?new Date(Date.parse(occurrence)+30*86400000).toISOString().slice(0,10):"";
    if(calamity&&intermittent&&(!occurrence||paternitySelectedDates.some(day=>day<occurrence||day>calamityEnd))){paternitySelectedDates=[];fields.start_date.value="";fields.end_date.value="";}
    fields.start_date.min=occurrence||((rehab||women)&&calamityDate.value?calamityDate.value:wellness?"2026-01-01":"2000-01-01");
    if((rehab||women)&&!calamityDate.value)fields.start_date.disabled=fields.end_date.disabled=true;
    if(women&&fields.start_date.value){fields.end_date.max=new Date(Date.parse(fields.start_date.value)+59*86400000).toISOString().slice(0,10);if(fields.end_date.value>fields.end_date.max||fields.end_date.value&&fields.end_date.value<fields.start_date.value)fields.end_date.value="";}
    // Match the existing backend outer bound, not a certified six-month entitlement.
    // Continuous recovery dates may include non-working days. The signed medical
    // recommendation and cumulative entitlement still govern approval.
    if(rehab&&!intermittent&&fields.start_date.value){
      const outerEnd=new Date(Date.parse(fields.start_date.value)+183*86400000).toISOString().slice(0,10);
      fields.end_date.max=outerEnd<"2100-12-31"?outerEnd:"2100-12-31";
    }
    if(rehab&&intermittent&&paternitySelectedDates.some(day=>day<calamityDate.value)){paternitySelectedDates=[];fields.start_date.value="";fields.end_date.value="";}
    if(calamityEnd){
      fields.start_date.max=calamityEnd;
      const selectedStart=fields.start_date.value;
      const yearEnd=selectedStart?selectedStart.slice(0,4)+"-12-31":"";
      fields.end_date.max=yearEnd&&yearEnd<calamityEnd?yearEnd:calamityEnd;
    }
    if(annual&&fields.start_date.value){
      const yearEnd=fields.start_date.value.slice(0,4)+"-12-31";
      if(fields.end_date.max>yearEnd)fields.end_date.max=yearEnd;
    }
    if(study){
      const start=fields.start_date.value;
      if(start&&studyLimit){
        const limit=new Date(Date.parse(start)+(studyLimit-1)*86400000).toISOString().slice(0,10);
        fields.end_date.max=limit<"2100-12-31"?limit:"2100-12-31";
      }
      fields.start_date.disabled=busy||!studyLimit;
      // A changed purpose or starting date invalidates a previously selected
      // end date. Do not leave a stale, out-of-range date in the form.
      if(fields.end_date.value&&start&&studyLimit&&(fields.end_date.value>fields.end_date.max||fields.end_date.value<start)){
        fields.end_date.value="";
      }
      fields.end_date.title=start&&studyLimit?"Select an end date through "+dateText(fields.end_date.max):"Select the purpose and start date first.";
    }else{
      fields.end_date.removeAttribute("title");
    }
    const maternity=fields.leave_type.value==="Maternity Leave"||isAllocation(fields.leave_type.value,fields.details.value),adoption=fields.leave_type.value==="Adoption Leave";
    const adoptionLink=adoptionCase();
    if(adoption&&!adoptionLink){
      fields.start_date.disabled=busy||!declaredAdoption;
      if(declaredAdoption?.claimant==="primary"){
        fields.start_date.max="2100-11-02";
        fields.end_date.value=fields.start_date.value?new Date(Date.parse(fields.start_date.value)+59*86400000).toISOString().slice(0,10):"";
      }
    }
    if(adoptionLink){
      fields.start_date.min=adoptionLink.window_start;fields.start_date.max=fields.end_date.max=adoptionLink.window_end;
      if(fields.start_date.value&&(fields.start_date.value<adoptionLink.window_start||fields.start_date.value>adoptionLink.window_end))fields.start_date.value="";
      if(adoptionLink.unit==="calendar"&&!intermittent&&fields.start_date.value&&adoptionLink.remaining>0){
        const end=new Date(Date.parse(fields.start_date.value)+(adoptionLink.remaining-1)*86400000).toISOString().slice(0,10);
        fields.end_date.max=[fields.end_date.max,end].sort()[0];
      }
      if(fields.end_date.value&&(fields.end_date.value<adoptionLink.window_start||fields.end_date.value>fields.end_date.max))fields.end_date.value="";
      if(intermittent&&(paternitySelectedDates.length>adoptionLink.remaining||paternitySelectedDates.some(day=>day<adoptionLink.window_start||day>adoptionLink.window_end))){paternitySelectedDates=[];fields.start_date.value="";fields.end_date.value="";}
      if(!adoptionLink.remaining){fields.start_date.value="";fields.end_date.value="";fields.start_date.disabled=true;}
    }
    for(const option of fields.commutation.options)option.disabled=(wellness||maternity||paternity||soloParent||spl||calamity||study||vawc||rehab||women||adoption)&&option.value==="requested";
    if(wellness||maternity||paternity||soloParent||spl||calamity||study||vawc||rehab||women||adoption)fields.commutation.value="not_requested";
    refreshDetailRequirements();
    const planning=leavePlanningNotes[fields.leave_type.value];
    const planningNode=$("leave-planning-note");
    planningNode.hidden=!planning;
    if(planning){
      text("leave-planning-entitlement",study&&studyLimit?"Up to "+(studyLimit===120?"four (4)":"six (6)")+" months ("+studyLimit+" calendar days).":formalLeaveNote(planning[0]));
      // Guidance is rendered once below, after the selected period is available.
    }
    const fullOnly=maternity||paternity||spl||wellness||calamity||study||forced||vawc||women||adoption||(soloParent&&intermittent);
    for(const option of fields.session.options)option.disabled=fullOnly&&option.value!=="full";
    if(fullOnly)fields.session.value="full";
    fields.session.closest(".leave-duration-field").hidden=women||adoption;
    syncHalfDayPeriod(fields,busy||ineligible||study&&(!studyLimit||!fields.start_date.value)||(rehab||women)&&(!calamityDate.value||!intermittent&&!fields.start_date.value)||!!adoptionLink&&!adoptionLink.remaining);
    if(adoption&&!adoptionLink&&declaredAdoption?.claimant==="primary"){fields.end_date.disabled=true;fields.end_date.title="Automatically calculated: sixty (60) continuous calendar days.";}
    if(adoption&&!adoptionLink&&!declaredAdoption)fields.end_date.disabled=true;
    if(study&&studyLimit&&fields.start_date.value)fields.end_date.title="Select an end date through "+dateText(fields.end_date.max);
    $("leave-half-day-hint").hidden=fields.session.value==="full";
    $("leave-half-day-hint").textContent=rehab?"The selected half-day applies to every scheduled working date in the filing.":"Half-day applications cover one working date only.";
    const allocation=isAllocation(fields.leave_type.value,fields.details.value);
    refreshAllocation(fields.leave_type.value,allocation);
    const d=Object.fromEntries([...form.querySelectorAll("input,select,textarea")].filter(el=>el.name).map(el=>[el.name,el.value])),s=d.start_date,e=d.end_date;
    d.allocated_days=allocatedMaternityDays();
    if(calamity)d.calamity_date=calamityDate.value;
    if(women)d.women_surgery_date=calamityDate.value;
    if(adoptionLink)d.adoption_case_ref=adoptionLink.reference;
    if(adoption&&intermittent)d.adoption_dates=paternitySelectedDates;
    if(rehab){d.rehabilitation_accident_date=calamityDate.value;if(intermittent)d.rehabilitation_dates=paternitySelectedDates;}
    if(paternity){d.paternity_delivery=pDelivery.value;d.paternity_date=pDate.value;d.paternity_maternity_end=pEnd.value;if(intermittent)d.paternity_dates=paternitySelectedDates;}
    if(soloParent&&intermittent)d.solo_parent_dates=paternitySelectedDates;
    if(calamity&&intermittent)d.calamity_dates=paternitySelectedDates;
    if(vawc&&intermittent)d.vawc_dates=paternitySelectedDates;
    form.elements.end_date.min=[s||fields.start_date.min,fields.start_date.min].sort().at(-1);
    const span=s&&e?(Date.parse(e)-Date.parse(s))/86400000:NaN;
    if(planning){
      const additional={
        "Paternity Leave":" Submit the marriage contract and proof of delivery, such as a birth or medical certificate.",
        "Special Emergency (Calamity) Leave":" Prepare evidence of direct impact and the applicable declaration or authorized exception."
      };
      const studyGuidance=study?" Coordinate the signed study leave contract with HR and confirm CSC eligibility, prior grant obligations and agency requirements."+
        (!Number.isFinite(span)||span+1>=30?" Accountability clearance is required for leave of thirty (30) calendar days or more.":""):"";
      const planningText=$("leave-planning-text"),copy=formalLeaveNote(planning[2])+(additional[d.leave_type]||"")+studyGuidance;
      const signature=JSON.stringify([d.leave_type,copy]);
      if(planningText.dataset.copy!==signature){
        planningText.dataset.copy=signature;
        if(rehab){
          const terms=/(medical recommendations|one \(1\) week|No deduction from accumulated VL or SL|no new VL or SL accrual|written concurrence)/gi;
          planningText.replaceChildren(...copy.split(terms).map((part,i)=>{if(i%2===0)return document.createTextNode(part);const strong=document.createElement("strong");strong.textContent=part;return strong;}));
        }else planningText.textContent=copy;
      }
    }else{
      $("leave-planning-text").textContent="";delete $("leave-planning-text").dataset.copy;
    }
    const valid=Number.isFinite(span)&&span>=0&&span<=365&&(d.session==="full"||span===0||rehab)&&(!calamity||!!d.calamity_date&&calamityDate.validity.valid)&&(!rehab||!!d.rehabilitation_accident_date&&calamityDate.validity.valid&&s>=d.rehabilitation_accident_date&&(intermittent?paternitySelectedDates.length>0:span+1<=184))&&(!women||!!d.women_surgery_date&&calamityDate.validity.valid&&s>=d.women_surgery_date&&span+1<=60);
    const isMother=d.leave_type==="Maternity Leave",declared=d.detail_option,base=maternityBase[declared];
    const target=base?base-d.allocated_days:null;
    const entitlementReady=(!isMother||!!declared&&(!$("leave-allocating-toggle").checked||d.allocated_days>0))&&(!adoption||!!adoptionLink||!!declaredAdoption);
    $("leave-summary-entitlement-field").hidden=!isMother&&!study;
    $("leave-summary-entitlement-field").querySelector("dt").textContent=study?"Maximum duration":"Declared entitlement";
    text("leave-summary-entitlement",study?(studyLimit?studyLimit/30+" months ("+studyLimit+" calendar days)":"Select purpose"):isMother&&declared?(target?maternityOptions[declared]+(d.allocated_days?" · "+target+" days retained":""):maternityOptions[declared]):"—");
    text("leave-summary-type",allocation?"Others · "+allocationLabel:d.leave_type);
    text("leave-summary-start",dateText(s));text("leave-summary-end",dateText(e));
    // Reuse the AJA route animation. Do not replay it on unrelated edits.
    $("leave-route-connector").classList.toggle("is-ready",!busy&&valid);
    const sessionLabel=d.session==="am"?"Half-day AM":d.session==="pm"?"Half-day PM":"Full day";
    $("leave-summary-session").textContent=sessionLabel;
    const periodError=$("leave-paternity-period-error");
    const localError=women&&s&&calamityDate.value&&s<calamityDate.value?"Recovery dates cannot precede the surgery date.":women&&s&&e&&span+1>60?"Select up to sixty (60) calendar days. Additional recovery uses applicable earned leave.":rehab&&!intermittent&&s&&e&&span+1>184?"The selected continuous period exceeds six (6) months. Verify the medically authorized duration with HR.":rehab&&s&&calamityDate.value&&s<calamityDate.value?"Rehabilitation dates cannot precede the accident.":annual&&s&&e&&s.slice(0,4)!==e.slice(0,4)?"File "+d.leave_type+" separately for each calendar year.":wellness&&s&&s<"2026-01-01"?"Wellness Leave policy is effective January 1, 2026.":study&&s&&e&&studyLimit&&span+1>studyLimit?"Selected dates exceed the "+studyLimit/30+"-month Study Leave limit for this purpose.":calamity&&occurrence&&s&&e&&(s<occurrence||e>calamityEnd)?"Select leave dates within thirty (30) days of actual calamity occurrence.":calamity&&s&&e&&s.slice(0,4)!==e.slice(0,4)?"File Special Emergency Leave separately for each calendar year.":paternity&&pEnd.value&&pDate.value&&pEnd.value<pDate.value?"Maternity leave end cannot precede the delivery date.":paternity&&pEnd.value&&e&&e>pEnd.value?"Selected dates exceed the declared maternity leave end.":"";
    const calculated=refreshQuote(d,valid&&!localError&&entitlementReady&&(!study||!!studyLimit&&!localError)&&(!vawc||!intermittent||paternitySelectedDates.length>0)&&(!adoption||!intermittent||paternitySelectedDates.length>0)&&(!paternity||!!pDelivery.value&&!!pDate.value&&(!hasMaternityEnd||!!pEnd.value)&&!localError&&!ineligible&&(!intermittent||paternitySelectedDates.length>0)));
    const problem=(paternity&&!ineligible||soloParent||spl||wellness||calamity||study||forced||vawc||rehab||women||adoption)?(localError||(!isLeaveOverlap(quoteResult?.error)?quoteResult?.error:"")||""):"";
    const balanceWarning=/^Only \d+(?:\.\d+)? working days? (?:is|are) available\b/i.test(problem);
    const periodMessage=formalLeaveNote(problem.replace(/^Only 0(?:\.0+)? working days? (?:is|are) available\b/i,"No remaining leave days are available"));
    const wellnessLimit=wellness&&(/^Wellness Leave period limit:/i.test(problem)||/^Wellness Leave may not exceed three consecutive days/i.test(problem));
    const periodSignature=JSON.stringify([balanceWarning,wellnessLimit,periodMessage]);
    if(periodError.dataset.signature!==periodSignature){
      periodError.dataset.signature=periodSignature;
      periodError.dataset.balanceWarning=String(balanceWarning||wellnessLimit);
      if(wellnessLimit){
        const heading=document.createElement("strong"),copy=document.createElement("span");
        heading.textContent="Wellness Leave limit exceeded";
        const count=problem.match(/^Wellness Leave period limit:\s*(\d+(?:\.\d+)?) working days? selected/i)?.[1];
        copy.textContent=count!=null
          ?formalLeaveNote("The selected period covers "+count+" working days. Please limit this application to three working days.")+" Under CSC MC No. 01, s. 2026, Section 3(a), consecutive availment is limited to three (3) days."
          :"Under CSC MC No. 01, s. 2026, Section 3(a), consecutive availment is limited to three (3) days. Please revise the selected dates.";
        periodError.replaceChildren(heading,copy);
      }else if(balanceWarning){
        const heading=document.createElement("strong"),copy=document.createElement("span");
        heading.textContent="Insufficient available leave days";
        copy.textContent=periodMessage;
        periodError.replaceChildren(heading,copy);
      }else periodError.textContent=periodMessage;
    }
    periodError.hidden=!problem;
    refreshDetailRequirements();
    const lateNote=$("leave-paternity-late-note");
    if(women){
      const shortNotice=calamityDate.value&&(Date.parse(calamityDate.value)-Date.parse(localReportDay()))/86400000<5;
      lateNote.hidden=!shortNotice;
      lateNote.textContent="Advance applications should be filed at least five (5) days before surgery. Emergency surgery requires agency notification and filing upon return.";
    }else if(rehab){
      const delayed=calamityDate.value&&(Date.parse(localReportDay())-Date.parse(calamityDate.value))/86400000>7;
      const pastDates=!!s&&s<localReportDay();
      lateNote.hidden=!delayed&&!pastDates;
      lateNote.textContent=delayed?"Filing is beyond one (1) week from the accident. HR must verify the justified delay.":pastDates?"Past rehabilitation dates are subject to verification of actual utilization.":"";
    }else{
      lateNote.hidden=calamity||!(adoption?!!s&&s<localReportDay():retrospectiveLeave());
      lateNote.textContent=vawc?"Retrospective filing is allowed. Submit supporting documents privately to authorized HR.":adoption?"Retrospective filing requires verification of actual absence. Submit supporting documents privately to authorized HR.":"Leave dates precede the filing date. Provide a brief explanation for HR review.";
    }
    $("leave-paternity-summary").hidden=!paternity;
    text("leave-paternity-summary-value",paternity&&pDelivery.value?pDelivery.selectedOptions[0].textContent:"—");
    const summaryUsesChips=renderLeaveSummaryPeriod(intermittent,calculated,d.leave_type);
    const workingLabel=!study&&!women&&!summaryUsesChips&&calculated?workingDatesLabel(quoteResult,s,e):"";
    const workingField=$("leave-summary-working-dates");
    workingField.hidden=!workingLabel;
    text("leave-summary-working-dates-label",quoteResult?.working_days_provisional?"Estimated working dates":rehab||adoption?"Scheduled working dates":"Chargeable working dates");
    const workingNode=$("leave-summary-working-dates-value");
    workingNode.classList.add("leave-working-date-chips");
    renderDateChips(workingNode,workingLabel?quoteResult.chargeable_dates:[]);
    const ctx=quoteResult?.paternity_context;
    $("leave-paternity-availability").hidden=true;
    text("leave-paternity-summary-remaining",paternity&&ctx?remainingWorkingDaysText(ctx.remaining):"");
    const advisory=$("leave-paternity-summary-advisory");advisory.textContent=paternity&&ctx?[(ctx.legacy_review?"Earlier records require HR review.":""),(ctx.delivery_date_review?"Changed delivery date requires HR verification.":"")].filter(Boolean).join(" "):"";advisory.hidden=!advisory.textContent;
    const soloCtx=wellness?quoteResult?.wellness_context:spl?quoteResult?.spl_context:quoteResult?.solo_parent_context;
    $("leave-solo-parent-summary").hidden=true;
    text("leave-solo-parent-summary-label",soloCtx?.verified?"Remaining leave days":"Estimated remaining days");
    text("leave-solo-parent-remaining",(soloParent||spl||wellness)&&soloCtx?remainingWorkingDaysText(soloCtx.remaining):"—");
    renderCreditSummary(d.leave_type);
    const adoptionCalendar=adoption&&adoptionUnit()==="calendar";
    const adoptionWorking=adoptionCalendar&&!quoteResult?.error?(quoteResult?.working_days??quoteResult?.working_days_estimate):null;
    text("leave-summary-secondary-label",women?"Annual maximum":rehab?"Maximum privilege":adoptionCalendar?(quoteResult?.working_days_provisional?"Estimated working days":"Working days applied for"):adoption?"Entitlement basis":"Commutation");
    text("leave-summary-commutation",women?"60 calendar days":rehab?"Up to 6 months":adoptionCalendar?(quotePending?"…":Number.isFinite(adoptionWorking)?String(adoptionWorking):"—"):adoption?"Per adoption case":d.commutation==="requested"?"Requested":"Not requested");
    $("leave-submit").disabled=busy||!identity()||!allowedTypes().includes(d.leave_type)||!valid||!calculated||![...form.elements].every(el=>!el.willValidate||el.validity.valid);refreshLeaveProgress();refreshPickers();
  }
  if(form){
    const allocationToggle=$("leave-allocating-toggle");
    allocationToggle.addEventListener("change",()=>{
      const leaveType=form.elements.leave_type.value;
      toggleAllocationMotion(leaveType,isAllocation(leaveType,form.elements.details.value));
      refreshForm();
    });
    $("leave-download-allocation").addEventListener("click",async()=>{
      const button=$("leave-download-allocation"),label=button.querySelector("span"),note=$("leave-allocation-download-error"),owner=identity();
      if(button.disabled||!owner)return;
      button.disabled=true;label.textContent="Downloading…";note.hidden=true;
      try{
        const response=await fetch("/api/employee-portal/leave/forms/6a",{credentials:"same-origin"});
        if(!response.ok)throw new Error("The PDF is temporarily unavailable. Use View official form or request a copy from HR.");
        if(!response.headers.get("content-type")?.includes("application/pdf"))throw new Error("The official PDF could not be loaded.");
        const blob=await response.blob();
        if(owner!==identity())return;
        const url=URL.createObjectURL(blob),a=document.createElement("a");a.href=url;a.download="CS-Form-6a-2020.pdf";document.body.append(a);a.click();a.remove();setTimeout(()=>URL.revokeObjectURL(url),30000);
      }catch(e){if(owner===identity()){note.textContent=e.message;note.hidden=false;}}
      finally{button.disabled=false;label.textContent="Download PDF";}
    });
    $("leave-use-allocation").addEventListener("click",()=>{if(form.elements.leave_type.value==="Others"){form.elements.details.value=allocationLabel;refreshForm();}});
    form.elements.leave_type.addEventListener("change",()=>{updateOptions();refreshForm();if(form.elements.leave_type.value==="Adoption Leave")void loadAdoptionCases();});
    $("leave-adoption-case").addEventListener("change",()=>{closePickers();paternitySelectedDates=[];$("leave-solo-parent-arrangement").value="continuous";form.elements.start_date.value="";form.elements.end_date.value="";form.elements.detail_option.value="";refreshForm();});
    form.elements.detail_option.addEventListener("change",()=>{if(form.elements.leave_type.value==="Adoption Leave"){closePickers();paternitySelectedDates=[];$("leave-solo-parent-arrangement").value="continuous";form.elements.start_date.value="";form.elements.end_date.value="";refreshForm();}});
    for(const id of ["leave-paternity-arrangement","leave-solo-parent-arrangement","leave-calamity-arrangement"])$(id).addEventListener("change",()=>{paternitySelectedDates=[];form.elements.start_date.value="";form.elements.end_date.value="";refreshForm();});
    const refreshFromField=e=>{
      if(e.target===allocationToggle)return;
      if(["leave_type","start_date","end_date","session","paternity_dates","solo_parent_dates"].includes(e.target.name)&&isLeaveOverlap($("leave-form-error").textContent))error("leave-form-error","");
      if(e.target.name==="session"&&form.elements.leave_type.value==="Rehabilitation Privilege")closePickers();
      refreshForm();
    };
    form.addEventListener("input",refreshFromField);form.addEventListener("change",refreshFromField);
    form.addEventListener("reset",()=>{paternitySelectedDates=[];closePickers();queueMicrotask(()=>{error("leave-form-error","");updateOptions();refreshForm();});});
    form.addEventListener("submit",async e=>{
      e.preventDefault();if(busy||$("leave-submit").disabled)return;
      const owner=identity(),payload=Object.fromEntries(new FormData(form)),token=generation;
      // The synchronized To input is disabled for half-day filing, so FormData omits it.
      if(payload.session==="am"||payload.session==="pm")payload.end_date=form.elements.end_date.value;
      if(payload.leave_type==="Maternity Leave")payload.allocated_days=allocatedMaternityDays();
      if(payload.leave_type==="Special Leave Benefits for Women")payload.women_surgery_date=$("leave-calamity-date").value;
      if(payload.leave_type==="Adoption Leave"){payload.end_date=form.elements.end_date.value;if(adoptionCase()){payload.adoption_case_ref=adoptionCase().reference;payload.detail_option=form.elements.detail_option.value;}if(intermittentPaternity())payload.adoption_dates=[...paternitySelectedDates];}
      if(payload.leave_type==="Rehabilitation Privilege"){payload.rehabilitation_accident_date=$("leave-calamity-date").value;if(intermittentPaternity())payload.rehabilitation_dates=[...paternitySelectedDates];}
      if(payload.leave_type==="Special Emergency (Calamity) Leave"){payload.calamity_date=$("leave-calamity-date").value;if(intermittentPaternity())payload.calamity_dates=[...paternitySelectedDates];}
      if(payload.leave_type==="Paternity Leave"){payload.paternity_delivery=Number($("leave-paternity-delivery").value);payload.paternity_date=$("leave-paternity-date").value;if($("leave-paternity-maternity-end").value)payload.paternity_maternity_end=$("leave-paternity-maternity-end").value;if(intermittentPaternity())payload.paternity_dates=[...paternitySelectedDates];}
      if(payload.leave_type==="Solo Parent Leave"&&intermittentPaternity())payload.solo_parent_dates=[...paternitySelectedDates];
      if(payload.leave_type==="10-Day VAWC Leave"&&intermittentPaternity())payload.vawc_dates=[...paternitySelectedDates];
      closePickers();error("leave-form-error","");writing=true;setBusy(true);
      const feedback=beginActionFeedback("leave-submit","Submitting…","Submitted");
      try{
        await request(listPath,payload);
        if(!isCurrent(owner,token))return;
        await feedback.success();
        if(!isCurrent(owner,token))return;
        feedback.reset();
        form.reset();updateOptions();writing=false;setBusy(false);
        selectPage("leave-history");notify("Leave application submitted.");
      }catch(e){if(isCurrent(owner,token)){
        error("leave-form-error",formalLeaveNote(e.message));
        if(isLeaveOverlap(e.message))quoteKey="";
      }}
      finally{feedback.reset();if(owner===identity()){writing=false;setBusy(false);}}
    });
    $("leave-new").addEventListener("click",()=>selectPage("leave"));
  }
  let reasonAction=null,deferContext=null;
  const reasonActions=new Set(["record_disapproved"]);
  const reviewActionLabels={return:"Return",record_approved:"Approve",record_disapproved:"Disapprove"};
  function availableReviewAction(action,row=selected){
    if(!row||row.cancellation_requested)return false;
    if(action==="return")return ["pending","recommended"].includes(row.status);
    return ["pending","recommended"].includes(row.status)&&["record_approved","record_disapproved"].includes(action);
  }
  function syncReviewChoice(){
    if(!admin)return;
    const active=reasonAction;
    const cancel=$("leave-review-back"),actions=$("leave-review-actions");
    actions.prepend(cancel);
    cancel.hidden=!active;
    dialog.toggleAttribute("data-review-confirming",!!active);
    for(const b of dialog.querySelectorAll("[data-leave-action]")){
      const a=b.dataset.leaveAction;
      const available=availableReviewAction(a);
      b.hidden=!available||!!active&&active!==a;
      b.textContent=active===a&&a==="record_disapproved"?"Confirm disapproval":reviewActionLabels[a];
      b.toggleAttribute("data-review-confirm",active===a);
    }
    $("leave-stage-title").textContent="Decision";
    $("leave-recommendation-check").hidden=!availableReviewAction("record_approved");
    const requirements=[...(selected?.document_requirements||[])];
    const maternity=maternityDraft&&selected?.maternity_case?maternityPayload():null;
    if(maternity){
      if(maternity.kind==="solo")requirements.push("Solo parent eligibility evidence");
      if(["live","solo"].includes(maternity.kind)&&maternity.allocated_days>0)requirements.push("Signed Form 6a and applicable recipient evidence");
      if(maternity.kind==="extension")requirements.push("Written extension notice or documented medical emergency exception");
      if(maternity.kind==="exception")requirements.push("Authorized exceptional determination");
    }
    const requiresDocuments=!!requirements.length;
    const combined=!!selected?.can_approve_and_complete;
    syncSickException();
    const certificationText=$("leave-certification-text"),supporting=$("leave-supporting-list");
    const type=selected?.leave_type,study=type==="Study Leave";
    const approvalGuidance={
      "Vacation Leave":"Verify available credits and applicable advance filing.",
      "Mandatory/Forced Leave":"Verify annual applicability, qualifying availments and Vacation Leave credits.",
      "Sick Leave":"Verify the applicable filing circumstances and available credits.",
      "Paternity Leave":"Verify eligibility, prior availments, leave dates and applicable marriage and delivery evidence.",
      "Solo Parent Leave":"Verify the valid Solo Parent ID, service requirement and annual availability.",
      "Special Privilege Leave":"Verify annual availability and advance notice or the applicable emergency exception.",
      "Wellness Leave":"Verify the authorized entitlement and applicable notice or emergency exception.",
      "Special Emergency (Calamity) Leave":"Verify direct impact, occurrence date, affected area, applicable declaration or authorized exception, and prior availments."
    };
    const guidance=approvalGuidance[type]||(!requiresDocuments?leavePlanningNotes[type]?.[2]:"");
    const showRequirements=availableReviewAction("record_approved")&&(requiresDocuments||!!guidance);
    supporting.hidden=!showRequirements;
    if(showRequirements){
      if(study){
        renderStudyRequirementProse(supporting,studyRequirementSentences(requirements.some(item=>/clearance/i.test(item)),false,combined),"Requirements for approval");
      }else if(type==="Special Leave Benefits for Women"){
        const sentences=[["Verify ","eligibility and aggregate government service",". Confirm the medical recommendation and prior annual availments privately."],["Verify the ","medical certificate and surgical documentation",". Include the clinical summary, histopathological report, operative technique, surgery and confinement duration, and recovery estimate. For emergency surgery, verify agency notification and filing on return."]];
        if(requirements.some(item=>/clearance/i.test(item)))sentences.push(["Verify ","accountability clearance","."]);
        if(combined)sentences.push(["Verify ","actual recovery period and medical fitness to return to work","."]);
        renderStudyRequirementProse(supporting,sentences,"Requirements for approval");
      }else if(type==="Rehabilitation Privilege"){
        const sentences=[["Verify ","qualifying appointment and duty connection",". Commuting accidents require the agency head’s determination."],["Verify the ","written application, relevant reports and medical recommendation",". Obtain government physician concurrence for a private physician’s recommendation."],["Verify ","prior availments and cumulative six-month duration",". Confirm any justified delay beyond one (1) week and coordinate monthly medical monitoring and VL/SL non-accrual."]];
        if(requirements.some(item=>/clearance/i.test(item)))sentences.push(["Verify ","accountability clearance","."]);
        if(combined)sentences.push(["Verify ","actual absence dates","."]);
        renderStudyRequirementProse(supporting,sentences,"Requirements for approval");
      }else if(type==="10-Day VAWC Leave"){
        const sentences=[
          ["Verify ","eligibility, dates and prior availments for each year",". Reconcile exceptional claims or missing records privately."],
          ["Verify the ","protection order or application certification",". Alternatively, a police report and medical certificate may be accepted at the immediate supervisor's discretion."]
        ];
        if(selected?.vawc_review?.extension_dates?.length)sentences.push(["For extensions, verify the protection order, ","authorized pay treatment"," and applicable earned-leave or unpaid basis."]);
        if(requirements.some(item=>/clearance/i.test(item)))sentences.push(["Verify ","clearance from money, property and work-related accountabilities","."]);
        if(combined)sentences.push(["Verify ","actual absence dates","."]);
        renderStudyRequirementProse(supporting,sentences,"Requirements for approval");
      }else{
        const covered=["Paternity Leave","Solo Parent Leave","Special Emergency (Calamity) Leave"].includes(type);
        const copies=[guidance,...(covered?[]:requirements.map(item=>formalLeaveNote(item).replace(/\\.?$/,".")))].filter(Boolean);
        if(combined)copies.push("Verify actual absence dates.");
        renderRequirementRows(supporting,[["",[...new Set(copies)].join(" ")]],"Requirements for approval");
      }
    }
    const signed=type==="Wellness Leave"?"signed recommendation and decision":"signed decision";
    const confirmation=showRequirements
      ?"I verified the "+signed+" and, if approving, the requirements above."
      :combined?"I verified the "+signed+" and, if approving, all filed absence dates.":"I verified the final decision on the signed application.";
    if(certificationText.textContent!==confirmation){
      $("leave-certification-verified").checked=false;
      certificationText.textContent=confirmation;
    }

  }
  let sickAdjustment=null,maternityDraft=null,maternityOutcome=null,paternityDraft=null,paternityActual=null,vawcDraft=null,adoptionDraft=null;
  function splAdjustmentEstimate(row,dates){
    const ctx=row.spl_review_context,ordered=[...dates].sort(),used=ordered.length*(row.session==="full"?1:.5);
    const message=!ctx?"Reopen the filing to refresh the credit assessment.":ctx.error||
      (!used?"No leave utilization recorded. Defer the filing if the leave was not utilized.":
      !Number.isFinite(ctx.balance)||(!ctx.cutoff&&!ctx.record_based)?"Annual availability must be established before completion.":
      ctx.cutoff&&ordered[0]<=ctx.cutoff?"Selected dates overlap the certified balance cutoff.":
      ctx.blocker_start&&ordered.at(-1)>=ctx.blocker_start?"Resolve earlier or overlapping approved leave first.":
      used>ctx.available||used>ctx.balance?"Insufficient available leave days.":"");
    return {used,ready:!message,sick:message?null:used,remaining:message?null:Math.round((ctx.balance-used)*1000)/1000,vacation:0,unpaid:0,message};
  }
  function sickAdjustmentEstimate(row,dates){
    if(["Special Privilege Leave","Wellness Leave","Special Emergency (Calamity) Leave"].includes(row.leave_type))return splAdjustmentEstimate(row,dates);
    const ctx=row.utilization_credit_context||{},used=dates.length*(row.session==="full"?1:.5);
    const ordered=[...dates].sort(),first=ordered[0],last=ordered[ordered.length-1];
    const valid=s=>!!(s&&Number.isFinite(s.balance)&&first>s.as_of&&(!s.blocker_start||last<s.blocker_start));
    if(!dates.length)return {used,ready:false,sick:0,remaining:Number.isFinite(ctx.sick?.balance)?ctx.sick.balance:null,unpaid:0};
    if(!ctx.schedule_verified||!valid(ctx.sick))return {used,ready:false,unpaid:null};
    const units=Math.round(used*1000),sl=Math.round(ctx.sick.balance*1000),sick=Math.min(units,sl),shortfall=units-sick;
    const result={used,ready:true,sick:sick/1000,remaining:(sl-sick)/1000,vacation:0,unpaid:0};
    if(shortfall){
      if(!valid(ctx.vacation))return {...result,ready:false,vacation:null,unpaid:null};
      const vl=Math.min(shortfall,Math.round(ctx.vacation.balance*1000));
      result.vacation=vl/1000;result.unpaid=(shortfall-vl)/1000;
    }
    return result;
  }
  function adjustmentDays(n){return Number(n).toLocaleString("en-PH",{maximumFractionDigits:3})+(n===1?" day":" days");}
  function syncSickException(){
    if(!admin||!sickAdjustment)return;
    const a=sickAdjustment;
    const active=selected?.reference===a.row.reference&&(selected?.can_approve_and_complete||selected?.can_confirm_utilization);
    a.trigger.hidden=!active||!a.adjustable;
    a.panel.hidden=!active||(a.adjustable?!a.expanded:!a.showReadOnlyPanel);
    a.trigger.setAttribute("aria-expanded",String(!a.panel.hidden));
    a.triggerText.textContent=a.expanded?"Close":"Adjust";
    a.trigger.dataset.expanded=String(a.expanded);
  }
  function selectedSickConflicts(row,dates){
    const conflicts=row.utilization_attendance_conflicts||{};
    return [...dates].filter(day=>Array.isArray(conflicts[day])&&conflicts[day].length>0);
  }
  function groupSickConflicts(row,dates){
    const groups=[];
    for(const day of [...new Set(dates)].sort()){
      if(!row.utilization_attendance_conflicts?.[day]?.length)continue;
      const prior=groups[groups.length-1];
      if(prior&&Date.parse(day)-Date.parse(prior.end)===86400000)prior.end=day;
      else groups.push({start:day,end:day});
    }
    return groups;
  }
  function conflictDateRange(start,end){
    const d=new Date(start+"T00:00:00Z"),e=new Date(end+"T00:00:00Z");
    const short=new Intl.DateTimeFormat("en-US",{month:"short",day:"numeric",timeZone:"UTC"});
    if(start===end)return short.format(d);
    if(start.slice(0,7)===end.slice(0,7))return short.format(d)+"–"+e.getUTCDate();
    const year=new Intl.DateTimeFormat("en-US",{month:"short",day:"numeric",year:"numeric",timeZone:"UTC"});
    return start.slice(0,4)===end.slice(0,4)?short.format(d)+"–"+short.format(e):year.format(d)+"–"+year.format(e);
  }
  function formatConflictDates(row,dates){
    const ranges=groupSickConflicts(row,dates);
    const groups=[];
    const multipleYears=new Set(ranges.flatMap(r=>[r.start.slice(0,4),r.end.slice(0,4)])).size>1;
    const month=new Intl.DateTimeFormat("en-US",{month:"short",timeZone:"UTC"});
    for(const range of ranges){
      const key=range.start.slice(0,7);
      if(key===range.end.slice(0,7)){
        const prior=groups[groups.length-1];
        const first=Number(range.start.slice(8)),last=Number(range.end.slice(8));
        const label=first===last?String(first):first+"–"+last;
        if(prior?.key===key)prior.days.push(label);
        else groups.push({key,days:[label],prefix:month.format(new Date(range.start+"T00:00:00Z")),year:range.start.slice(0,4)});
      }else{
        groups.push({label:multipleYears?new Intl.DateTimeFormat("en-US",{month:"short",day:"numeric",year:"numeric",timeZone:"UTC"}).format(new Date(range.start+"T00:00:00Z"))+" – "+new Intl.DateTimeFormat("en-US",{month:"short",day:"numeric",year:"numeric",timeZone:"UTC"}).format(new Date(range.end+"T00:00:00Z")):conflictDateRange(range.start,range.end)});
      }
    }
    const join=items=>new Intl.ListFormat("en-US",{style:"long",type:"conjunction"}).format(items);
    return join(groups.map(g=>g.label||g.prefix+" "+join(g.days)+(multipleYears?", "+g.year:"")));
  }
  function sickConflictDisplay(row,selected,all,adjustable){
    const selectedSet=new Set(selected),excluded=all.filter(day=>!selectedSet.has(day));
    const activeDates=formatConflictDates(row,selected),excludedDates=formatConflictDates(row,excluded);
    const description=selected.length
      ?"Recorded work activity on "+activeDates+". "+(adjustable?"Confirm only verified absence dates.":"Verify attendance before approval.")
      :"";
    const excludedCopy=excludedDates?"Conflicting dates excluded: "+excludedDates+".":"";
    return {
      title:selected.length?"Attendance conflict":"Conflicting dates excluded",
      description:description||("Recorded work activity on "+excludedDates+"."),
      excludedCopy:selected.length?excludedCopy:""
    };
  }
  function createAttendanceConflictNote(){
    const make=(tag,cls,text)=>{const el=document.createElement(tag);if(cls)el.className=cls;if(text!=null)el.textContent=text;return el;};
    const conflictNote=make("div","leave-adjust-conflict-note"),conflictText=make("span","leave-conflict-title");
    const conflictCaption=make("span","leave-conflict-caption"),conflictExcluded=make("span","leave-conflict-caption");
    const conflictCopy=make("div","leave-conflict-copy"),conflictHeader=make("div","leave-conflict-heading"),alert=make("span","leave-adjust-alert","!");
    alert.setAttribute("aria-hidden","true");conflictNote.setAttribute("role","status");
    conflictHeader.append(alert,conflictText);
    conflictCopy.append(conflictCaption,conflictExcluded);
    conflictNote.append(conflictHeader,conflictCopy);
    return {conflictNote,conflictText,conflictCaption,conflictExcluded};
  }
  function renderAttendanceConflictNote(a,row,conflicting,allConflicts,adjustable){
    a.conflictNote.hidden=!allConflicts.length;
    a.conflictNote.dataset.resolved=String(!conflicting.length);
    const display=sickConflictDisplay(row,conflicting,allConflicts,adjustable);
    a.conflictText.textContent=display.title;
    a.conflictCaption.textContent=allConflicts.length?display.description:"";
    a.conflictExcluded.textContent=display.excludedCopy;
    a.conflictExcluded.hidden=!display.excludedCopy;
  }
  function sickAdjustmentValid(){
    if(!sickAdjustment||reasonAction||selected?.reference!==sickAdjustment.row.reference)return true;
    const a=sickAdjustment,est=sickAdjustmentEstimate(a.row,[...a.dates]);
    if(!a.dates.size||selectedSickConflicts(a.row,a.dates).length)return false;
    if(["Special Privilege Leave","Wellness Leave","Special Emergency (Calamity) Leave"].includes(a.row.leave_type))return est.ready;
    return est.unpaid==null||est.unpaid===0||(a.unpaid.value!==""&&Number(a.unpaid.value)===est.unpaid);
  }
  function refreshSickAdjustment(resetUnpaid=false){
    const a=sickAdjustment;if(!a)return;
    const est=sickAdjustmentEstimate(a.row,[...a.dates]),adjusted=a.dates.size!==a.options.length;
    if(resetUnpaid)a.unpaid.value="";
    const conflicting=selectedSickConflicts(a.row,a.dates);
    const allConflicts=selectedSickConflicts(a.row,a.options);
    const count=conflicting.length;
    const message=count+(a.adjustable?" selected ":" filed ")+(count===1?"date has an attendance conflict.":"dates have attendance conflicts.");
    a.tiles.forEach((button,day)=>{
      const active=a.dates.has(day),sources=a.row.utilization_attendance_conflicts?.[day]||[];
      button.setAttribute("aria-pressed",String(active));button.disabled=busy;
      button.dataset.conflict=String(sources.length>0);
      const detail=sources.length?" — Attendance conflict":"";
      button.title=dateText(day)+detail;
      button.setAttribute("aria-label",dateText(day)+detail);
      button.querySelector(".leave-adjust-tick").textContent=sources.length?"!":"✓";
    });
    a.trigger.dataset.conflict=String(count>0);
    a.trigger.title=count?message:"Adjust actual utilized dates";
    renderAttendanceConflictNote(a,a.row,conflicting,allConflicts,a.adjustable);
    a.used.textContent=est.used+" of "+adjustmentDays(a.options.length*(a.row.session==="full"?1:.5));
    a.unused.textContent=adjustmentDays((a.options.length-a.dates.size)*(a.row.session==="full"?1:.5));
    a.deduction.label.textContent=adjusted?"Adjusted deduction":"Estimated deduction";
    a.deduction.value.textContent=est.sick==null?"—":adjustmentDays(est.sick);
    a.remaining.value.textContent=est.remaining==null?"—":["Special Privilege Leave","Wellness Leave","Special Emergency (Calamity) Leave"].includes(a.row.leave_type)?adjustmentDays(est.remaining):creditFormat(est.remaining);
    a.vacation.line.hidden=!(est.vacation>0);
    a.vacation.value.textContent=adjustmentDays(est.vacation||0);
    a.unpaidRow.hidden=!(est.unpaid>0);
    a.unpaidHint.textContent=est.unpaid>0?"Required: "+adjustmentDays(est.unpaid)+", subject to the signed decision.":"";
    if(a.unpaidRow.hidden)a.unpaid.value="";
    a.note.hidden=est.ready&&a.dates.size>0;
    a.note.textContent=est.message||(!a.dates.size?"No leave utilization recorded. Defer the filing if the leave was not utilized.":"Leave credits or chargeable dates require verification.");
    const unpaidMissing=est.unpaid>0&&(a.unpaid.value===""||Number(a.unpaid.value)!==est.unpaid);
    markReviewSelection({wrap:a.unpaidRow,input:a.unpaid},est.unpaid>0,unpaidMissing);
    a.showReadOnlyPanel=!!count||!est.ready||est.unpaid>0;
    const splBlocked=["Special Privilege Leave","Wellness Leave","Special Emergency (Calamity) Leave"].includes(a.row.leave_type)&&!est.ready;
    a.summary.hidden=!a.adjustable||a.expanded||(!count&&!adjusted&&!unpaidMissing&&!splBlocked&&a.dates.size>0);
    a.summary.dataset.warning=String(unpaidMissing||!a.dates.size||splBlocked);
    a.summary.dataset.conflict=String(count>0);
    a.summary.textContent=count?"Attendance verification required":!a.dates.size?"Select utilized dates":splBlocked?est.message:unpaidMissing?"Confirm "+adjustmentDays(est.unpaid)+" without pay":"Adjusted to "+adjustmentDays(est.used);
    syncSickException();
  }
  function invalidateSickAdjustment(){
    $("leave-certification-verified").checked=false;
    $("leave-outcome-verified").checked=false;
    updateReviewActions();syncOutcomeActions();
  }
  function createSickAdjustment(row,section,heading,credit){
    if(!admin||!["Sick Leave","Special Privilege Leave","Wellness Leave","Special Emergency (Calamity) Leave"].includes(row.leave_type)||!(row.can_approve_and_complete||row.can_confirm_utilization))return false;
    const spl=["Special Privilege Leave","Wellness Leave","Special Emergency (Calamity) Leave"].includes(row.leave_type);
    if(spl)row={...row,utilization_date_options:row.spl_date_options||row.calculation?.chargeable_dates||[],utilization_attendance_conflicts:row.spl_attendance_conflicts||row.approval_attendance_conflicts||{}};
    const options=row.utilization_date_options||[],ctx=row.utilization_credit_context||{},adjustable=!!row.can_confirm_utilization;
    const make=(tag,cls,text)=>{const el=document.createElement(tag);if(cls)el.className=cls;if(text!=null)el.textContent=text;return el;};
    const trigger=make("button","leave-adjust-trigger");trigger.type="button";trigger.setAttribute("aria-controls","leave-sick-exception");
    trigger.innerHTML='<svg viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round"><path d="M3 5h14M3 10h14M3 15h14"/><circle cx="7" cy="5" r="2" fill="currentColor" stroke="none"/><circle cx="13" cy="10" r="2" fill="currentColor" stroke="none"/><circle cx="8" cy="15" r="2" fill="currentColor" stroke="none"/></svg>';
    const triggerText=make("span","","Adjust");trigger.append(triggerText);
    const classification=section.parentElement.querySelector(".leave-adjust-classification");
    if(adjustable){
      if(classification){
        classification.classList.add("has-leave-adjust");
        classification.append(trigger);
      }else{
        const header=make("div","leave-preview-group-heading");heading.replaceWith(header);header.append(heading,trigger);
      }
    }
    const balance=spl?row.spl_review_context?.balance:ctx.sick?.balance;
    credit(spl?(row.leave_type==="Wellness Leave"?"Certified Wellness balance":row.leave_type==="Special Emergency (Calamity) Leave"?(row.spl_review_context?.record_based?"Recorded annual availability":"Certified balance"):"Certified SPL balance"):"Certified SL balance",balance==null?"Not available":spl?adjustmentDays(balance):creditFormat(balance),row.spl_review_context?.record_based?"Based on verified system utilization. HR checks prior unrecorded availment.":"Latest certified balance at review; subject to final posting checks.");
    const deduction=credit("Estimated deduction","—","No deduction until verified completion.");
    const vacation=credit("Estimated VL fallback","—","Section 56 fallback; subject to verification.");
    vacation.line.hidden=true;
    const remaining=credit("Estimated remaining","—",spl?"Certified balance after this verified utilization, before other reservations.":"Estimated remaining Sick Leave balance.",true);
    const summary=make("div","leave-adjust-summary");summary.hidden=true;section.append(summary);
    const panel=make("div","leave-adjust-panel");panel.id="leave-sick-exception";panel.hidden=true;
    const top=make("div","leave-adjust-top"),used=make("strong","","");top.append(make("span","","Actual utilization"),used);
    const grid=make("div","leave-adjust-dates"),tiles=new Map();
    grid.setAttribute("aria-label","Actual utilized working dates");
    for(const day of adjustable?options:[]){
      const button=make("button","leave-adjust-date");button.type="button";button.setAttribute("aria-label",dateText(day));
      const d=new Date(day+"T00:00:00Z"),weekday=new Intl.DateTimeFormat("en-PH",{weekday:"short",timeZone:"UTC"}).format(d),shortDate=new Intl.DateTimeFormat("en-PH",{month:"short",day:"numeric",timeZone:"UTC"}).format(d);
      const dateTop=make("span","leave-adjust-date-top");dateTop.append(make("span","",weekday),make("span","leave-adjust-tick","✓"));
      button.append(dateTop,make("strong","",shortDate));grid.append(button);tiles.set(day,button);
      button.addEventListener("click",()=>{const a=sickAdjustment;if(busy||!a||!a.adjustable||a.row.reference!==row.reference)return;a.dates.has(day)?a.dates.delete(day):a.dates.add(day);refreshSickAdjustment(true);invalidateSickAdjustment();});
    }
    const unusedLine=make("div","leave-adjust-unused"),unused=make("strong");unusedLine.append(make("span","","Unused leave"),unused);
    const unpaidRow=make("div","leave-adjust-unpaid"),unpaidLabel=make("label","","Authorized days without pay"),unpaid=make("input"),unpaidHint=make("small");
    unpaid.type="number";unpaid.min="0";unpaid.max="366";unpaid.step="0.001";unpaid.id="leave-unpaid-days";unpaidLabel.htmlFor=unpaid.id;unpaidRow.append(unpaidLabel,unpaid,unpaidHint);
    const note=make("small","leave-adjust-note");
    const {conflictNote,conflictText,conflictCaption,conflictExcluded}=createAttendanceConflictNote();
    if(adjustable)panel.append(top,make("small","leave-adjust-hint","Select the actual leave dates."),grid);
    panel.append(conflictNote);
    if(adjustable)panel.append(unusedLine);
    panel.append(unpaidRow,note);section.append(panel);
    sickAdjustment={row,options,adjustable,dates:new Set(options),tiles,trigger,triggerText,panel,expanded:selectedSickConflicts(row,options).length>0||spl&&!splAdjustmentEstimate(row,options).ready,used,unused,unpaid,unpaidRow,unpaidHint,summary,note,conflictNote,conflictText,conflictCaption,conflictExcluded,deduction,vacation,remaining};
    trigger.addEventListener("click",()=>{if(busy)return;sickAdjustment.expanded=!sickAdjustment.expanded;refreshSickAdjustment();});
    unpaid.addEventListener("input",()=>{refreshSickAdjustment();invalidateSickAdjustment();});
    refreshSickAdjustment();return true;
  }
  function sickExceptionPayload(){
    const a=sickAdjustment;
    if(!admin||!a||reasonAction||selected?.reference!==a.row.reference)return {};
    return {...(a.adjustable?{actual_dates:[...a.dates].sort()}:{}),authorized_unpaid_days:a.unpaidRow.hidden?0:Number(a.unpaid.value||0)};
  }
  function resetLeaveReason(){
    if(!admin)return;
    reasonAction=null;$("leave-reason-field").hidden=true;$("leave-review-note").value="";
    syncReviewChoice();
  }
  const maternityKinds={live:"Childbirth (105 days)",solo:"Solo mother (120 days)",loss:"60-day entitlement",extension:"Extended maternity",allocation:"Allocated maternity",exception:"Exceptional case"};
  const maternitySelects=[];
  function clearMaternitySelects(){for(const c of maternitySelects.splice(0))c.destroy();}
  const maternityPay={full:"Full pay",without_pay:"Without pay",credits:"SL, then available VL",manual:"Manual reconciliation"};
  // Shared review presentation only. Each workflow retains its own validation.
  function markReviewSelection(field,required,missing){
    const active=!!required&&!field.wrap.hidden;
    field.wrap.classList.toggle("leave-review-required-field",active);
    field.wrap.dataset.required=String(active&&!!missing);
    field.input.setAttribute("aria-required",String(active));
    field.wrap.querySelector(".profile-select-trigger")?.setAttribute("aria-required",String(active));
  }
  function reviewSelectionNote(parent,message){
    const note=document.createElement("small");
    note.className="leave-review-required-note";note.textContent=message;note.hidden=true;
    parent.append(note);return note;
  }
  function maternityField(parent,label,type,options=[]){
    const wrap=document.createElement("div"),name=document.createElement("label");
    const input=document.createElement(type==="select"?"select":type==="textarea"?"textarea":"input");
    input.id="maternity-review-"+label.toLowerCase().replace(/[^a-z0-9]+/g,"-").replace(/-$/,"");
    name.htmlFor=input.id;wrap.className="maternity-review-field"+(type==="select"?" profile-select-field":"");name.textContent=label;
    if(type==="select"){for(const [value,caption] of options){const opt=document.createElement("option");opt.value=value;opt.textContent=caption;input.append(opt);}}
    else if(type==="textarea"){input.rows=2;input.maxLength=500;}
    else{input.type=type;if(type==="text")input.maxLength=140;}
    wrap.append(name,input);parent.append(wrap);
    const control=type==="select"?enhanceSelect(input):null;
    if(control)maternitySelects.push(control);
    return {wrap,input,control};
  }
  function adoptionPayload(){
    if(!adoptionDraft||adoptionDraft.reference!==selected?.reference)return null;
    const d=adoptionDraft;
    if(d.linked)return d.linked;
    return {case_code:d.code.input.value.trim(),claimant:d.claimant.input.value,unit:d.unit.input.value,arrangement:d.arrangement.input.value,authorized_days:Number(d.days.input.value),prior_days:Number(d.prior.input.value),window_start:d.start.input.value,window_end:d.end.input.value};
  }
  function adoptionReady(){
    if(selected?.leave_type!=="Adoption Leave")return true;
    const d=adoptionPayload();
    if(!d||!d.claimant||!d.unit||!d.arrangement||!(/^[A-Za-z0-9][A-Za-z0-9-]{2,39}$/).test(d.case_code)||!Number.isInteger(d.authorized_days)||d.authorized_days<1||d.authorized_days>366||!Number.isInteger(d.prior_days)||d.prior_days<0||d.prior_days>d.authorized_days||!d.window_start||!d.window_end||d.window_start>selected.start_date||d.window_end<selected.end_date)return false;
    if(d.claimant==="primary"&&d.arrangement!=="continuous")return false;
    const plan=selected.calculation?.adoption_planning;
    if(plan&&!adoptionDraft?.linked&&(d.claimant!==plan.claimant||d.unit!==plan.unit||d.authorized_days!==plan.limit))return false;
    const requested=d.unit==="calendar"?selected.calculation?.calendar_days:selected.calculation?.working_days;
    if(d.unit==="working"&&(selected.calculation?.working_days_provisional||!selected.calculation?.chargeable_dates?.includes(selected.start_date)||!selected.calculation?.chargeable_dates?.includes(selected.end_date)||selected.calculation?.adoption_selected_dates?.some(day=>!selected.calculation.chargeable_dates.includes(day))))return false;
    if(selected.adoption_context?.needs_reconciliation)return false;
    if(!Number.isFinite(requested)||requested<1||requested>d.authorized_days-d.prior_days)return false;
    return d.arrangement!=="continuous"||(!d.prior_days&&requested===d.authorized_days);
  }
  function createAdoptionReview(row,history){
    const section=document.createElement("div");section.className="maternity-review";history.append(section);
    const code=maternityField(section,"Internal case code","text");code.input.maxLength=40;code.input.placeholder="Non-identifying HR case code";
    const claimant=maternityField(section,"Claimant","select",[["","Select claimant"],["primary","Primary adoptive parent"],["spouse","Eligible spouse"]]);
    const unit=maternityField(section,"Authorized counting basis","select",[["","Select basis"],["calendar","Calendar days"],["working","Working days"]]);
    const arrangement=maternityField(section,"Authorized arrangement","select",[["","Select arrangement"],["continuous","Continuous"],["intermittent","Intermittent"]]);
    const days=maternityField(section,"Authorized days","number");days.input.min="1";days.input.max="366";days.input.step="1";
    const prior=maternityField(section,"Prior days outside system","number");prior.input.min="0";prior.input.max="366";prior.input.step="1";prior.input.value="0";
    const start=maternityField(section,"Authorized from","date"),end=maternityField(section,"Authorized until","date");
    adoptionDraft={reference:row.reference,code,claimant,unit,arrangement,days,prior,start,end};
    const note=document.createElement("p");note.className="maternity-review-note";note.textContent="Record the verified signed authorization. Use the same internal code for the same adoption. Do not enter names or adoption document numbers.";section.append(note);
    const applyStandard=()=>{
      const plan=Object.values(adoptionDefaults).find(x=>x.claimant===claimant.input.value);
      if(!plan)return;
      unit.input.value=plan.unit;days.input.value=String(plan.limit);prior.input.max=String(plan.limit);
      arrangement.input.value=plan.claimant==="primary"?"continuous":"intermittent";
      arrangement.input.querySelector('option[value="intermittent"]').disabled=plan.claimant==="primary";
    };
    const declared=row.calculation?.adoption_planning;
    if(declared){claimant.input.value=declared.claimant;applyStandard();claimant.input.disabled=unit.input.disabled=days.input.readOnly=true;}
    claimant.input.addEventListener("change",applyStandard);
    const sync=()=>{$("leave-certification-verified").checked=false;updateReviewActions();};
    section.addEventListener("input",sync);section.addEventListener("change",sync);
  }
  function maternityPayload(){
    const d=maternityDraft;if(!d||d.reference!==selected?.reference)return null;
    const kind=d.declared?.kind||d.kind.input.value,v=x=>x.input.value.trim(),n=x=>Number(x.input.value||0);
    const base=["live","solo","loss"].includes(kind);
    return {kind,linked_filing:["extension","allocation"].includes(kind)?v(d.linked):"",verified:true,
      allocated_days:base&&kind!=="loss"?(d.declared?.allocated_days??n(d.allocated)):0,
      allocation_limit:kind==="allocation"?n(d.limit):0,
      window_start:kind==="allocation"?v(d.start)||null:null,
      window_end:kind==="allocation"?v(d.end)||null:null,
      counting:kind==="allocation"?v(d.counting):"calendar",
      pay:kind==="extension"||kind==="allocation"?v(d.pay):kind==="exception"?"manual":"full",
      exception_reason:kind==="exception"?v(d.exception):"",
      extension_notice:kind==="extension"?v(d.notice)||null:null,
      emergency_notice_reason:kind==="extension"?v(d.emergency):""};
  }
  function maternityReady(){
    if(!selected?.maternity_case||selected.maternity_verified)return true;
    const d=maternityDraft,v=maternityPayload();if(!d||!v||!v.kind)return false;
    if(["extension","allocation"].includes(v.kind)&&!v.linked_filing)return false;
    if(v.kind==="allocation")return Number.isInteger(v.allocation_limit)&&v.allocation_limit>=1&&v.allocation_limit<=7&&!!v.window_start&&!!v.window_end&&v.window_start<=v.window_end&&["full","without_pay"].includes(v.pay);
    if(v.kind==="extension")return ["without_pay","credits"].includes(v.pay)&&(!!v.extension_notice||v.emergency_notice_reason.length>=12);
    if(v.kind==="exception")return v.exception_reason.length>=12;
    return Number.isInteger(v.allocated_days)&&v.allocated_days>=0&&v.allocated_days<=7;
  }
  function maternityOutcomeReady(action){
    if(!selected?.maternity_case)return true;
    if(action==="approve_cancellation")return !!maternityOutcome&&maternityOutcome.reason?.input.value.trim().length>=3;
    if(action!=="confirm_utilization")return true;
    if(!selected.maternity_verified||selected.maternity_review_required)return false;
    const o=maternityOutcome;
    if(selected.calculation?.maternity_verified?.kind==="extension"&&selected.calculation.maternity_verified.pay==="credits")
      return !!o&&Number.isFinite(selected.maternity_extension_charge)&&o.charge.input.value!==""&&Number(o.charge.input.value)===selected.maternity_extension_charge&&o.unpaid.input.value!==""&&Number(o.unpaid.input.value)>=0&&Number(o.unpaid.input.value)<=Number(o.charge.input.value);
    return true;
  }
  function createMaternityReview(row,history){
    const section=document.createElement("section"),heading=document.createElement("h4");
    section.className="leave-preview-credit-group maternity-review";heading.textContent="Verify maternity case";section.append(heading);history.append(section);
    const d={reference:row.reference,declared:row.calculation?.maternity_declared||null};maternityDraft=d;
    const recipient=row.leave_type!=="Maternity Leave";
    const kinds=recipient?["allocation","exception"]:["live","solo","loss","extension","exception"];
    d.kind=maternityField(section,"Entitlement","select",[["","Select entitlement"],...kinds.map(k=>[k,maternityKinds[k]])]);
    d.linked=maternityField(section,"Original maternity filing","select",[["","Select filing"],...(row.maternity_link_options||[]).map(o=>[o.reference,(recipient?o.employee+" · ":"")+filingDates({start_date:o.start,end_date:o.end})])]);
    d.allocated=maternityField(section,"Days allocated to recipient","number");d.allocated.input.min=0;d.allocated.input.max=7;d.allocated.input.step=1;d.allocated.input.value="0";
    d.limit=maternityField(section,"Total authorized days (Form 6a)","number");d.limit.input.min=1;d.limit.input.max=7;d.limit.input.step=1;
    d.start=maternityField(section,"Authorized period starts","date");
    d.end=maternityField(section,"Authorized period ends","date");
    d.counting=maternityField(section,"Authorized counting basis","select",[["calendar","Calendar days"],["working","Working days"]]);
    d.pay=maternityField(section,"Authorized pay treatment","select",[["","Select treatment"],...Object.entries(maternityPay).filter(([k])=>k!=="manual").map(([k,v])=>[k,v])]);
    d.notice=maternityField(section,"Written extension notice date","date");
    d.emergency=maternityField(section,"Medical emergency exception, if applicable","textarea");d.emergency.input.maxLength=300;
    d.exception=maternityField(section,"Authorized exception and legal basis","textarea");
    const selectionNote=reviewSelectionNote(section,"Complete the highlighted required fields before verification.");
    const hint=document.createElement("p");hint.className="maternity-review-note";section.append(hint);
    if(d.declared){
      d.kind.input.value=d.declared.kind;
      d.allocated.input.value=String(d.declared.allocated_days);
      d.kind.wrap.hidden=true;
    }
    let priorKind="";
    function sync(){
      const k=d.declared?.kind||d.kind.input.value;
      if(k!==priorKind){d.pay.input.value="";priorKind=k;}
      d.allocated.wrap.hidden=!!d.declared||!["live","solo"].includes(k);
      d.linked.wrap.hidden=!["extension","allocation"].includes(k);
      for(const f of [d.limit,d.start,d.end,d.counting])f.wrap.hidden=k!=="allocation";
      if(k==="allocation"){
        const linked=(row.maternity_link_options||[]).find(o=>o.reference===d.linked.input.value);
        if(linked){d.limit.input.value=linked.allocated_days;d.start.input.value=linked.start;d.end.input.value=linked.end;}
        else{d.limit.input.value="";d.start.input.value="";d.end.input.value="";}
        for(const field of [d.limit,d.start,d.end])field.input.readOnly=true;
      }
      d.pay.wrap.hidden=!["extension","allocation"].includes(k);
      for(const o of d.pay.input.options)o.disabled=!!o.value&&(k==="extension"?o.value==="full":o.value==="credits");
      d.notice.wrap.hidden=d.emergency.wrap.hidden=k!=="extension";
      d.exception.wrap.hidden=k!=="exception";
      const hasAllocation=["live","solo"].includes(k)&&Number(d.allocated.input.value)>0;
      hint.textContent=k==="allocation"?((row.maternity_link_options||[]).length?"Verify Form 6a and the authorized recipient.":"No verified local maternity filing is available. Use exceptional case for authorized external claims requiring manual reconciliation."):k==="extension"?"Select the original approved filing. Verify the 45-day notice or medical emergency exception.":k==="exception"?"Records an authorized exception for manual review; automatic utilization and credit posting are disabled.":hasAllocation?(k==="solo"?"Verify solo parent eligibility, medical evidence and signed Form 6a.":"Verify medical evidence and signed Form 6a.") :k==="solo"?"Verify medical evidence and solo parent eligibility.":k==="live"||k==="loss"?"Verify the applicable medical certificate and authorized leave period.":"";
      if(k==="allocation")hint.textContent+=" If the mother has already received full pay, verify the applicable leave without pay treatment.";
      if(k==="exception")hint.textContent="Record the signed exceptional determination. External claims and remaining benefits require manual reconciliation. No automatic utilization or credit posting.";
      if(row.maternity_adjacent_case&&["live","solo","loss"].includes(k))hint.textContent+=" Verify that this is a distinct contingency and that the authorized periods are consecutive. Multiple children from one delivery do not create additional entitlements.";
      hint.hidden=!hint.textContent;
      markReviewSelection(d.kind,!d.declared,!d.kind.input.value);
      markReviewSelection(d.linked,["extension","allocation"].includes(k),!d.linked.input.value);
      markReviewSelection(d.pay,["extension","allocation"].includes(k),!d.pay.input.value||d.pay.input.selectedOptions[0]?.disabled);
      markReviewSelection(d.exception,k==="exception",d.exception.input.value.trim().length<12);
      // The notice and medical emergency explanation are alternatives.
      // Do not mark both as independently mandatory.
      selectionNote.hidden=!section.querySelector('.leave-review-required-field[data-required="true"]');
      for(const c of maternitySelects)c.refresh();
      updateReviewActions();syncOutcomeActions();if(d.save)d.save.disabled=busy||!maternityReady()||!d.verify.checked;
    }
    section.addEventListener("input",sync);section.addEventListener("change",sync);
    if(row.can_verify_maternity){
      const check=document.createElement("label");check.className="maternity-review-check";d.verify=document.createElement("input");d.verify.type="checkbox";check.append(d.verify,document.createTextNode("I verified the signed determination and supporting documents."));section.append(check);
      d.save=document.createElement("button");d.save.type="button";d.save.className="button primary";d.save.textContent="Verify historical case";section.append(d.save);
      const err=document.createElement("p");err.className="maternity-review-note";err.setAttribute("role","alert");section.append(err);
      d.save.addEventListener("click",async()=>{
        if(busy||!maternityReady()||!d.verify.checked)return;
        const owner=identity(),token=generation,ref=row.reference,payload=maternityPayload();
        const feedback=beginActionFeedback(d.save,"Verifying…","Verified",false,true);writing=true;setBusy(true);err.textContent="";
        try{await request(listPath+"/"+encodeURIComponent(ref)+"/review",{action:"verify_maternity",signed_decision_verified:true,supporting_documents_verified:true,maternity:payload});
          if(!isCurrent(owner,token))return;await feedback.success();if(!isCurrent(owner,token))return;feedback.reset();dialog.close();notify("Maternity case verified. No retroactive credits posted.");void load();
        }catch(e){if(isCurrent(owner,token))err.textContent=e.message;}
        finally{feedback.reset();if(owner===identity()){writing=false;setBusy(false);sync();}}
      });
    }
    sync();
  }
  function createMaternityOutcome(row,history){
    if(!row.maternity_case||!admin)return;
    const credit=row.can_confirm_utilization&&row.calculation?.maternity_verified?.kind==="extension"&&row.calculation.maternity_verified.pay==="credits";
    if(!row.cancellation_requested&&!credit)return;
    const section=document.createElement("section"),heading=document.createElement("h4");
    section.className="leave-preview-credit-group maternity-review";heading.textContent=row.cancellation_requested?"Authorized correction":"Extension credit review";section.append(heading);history.append(section);
    maternityOutcome={};
    if(row.cancellation_requested){
      maternityOutcome.reason=maternityField(section,"Reason for authorized cancellation","textarea");
      maternityOutcome.reason.input.placeholder="Record the signed correction and reason";
    }else{
      const note=document.createElement("p");note.className="maternity-review-note";note.textContent=Number.isFinite(row.maternity_extension_charge)?"Calculated working days: "+row.maternity_extension_charge+". SL credits are applied first, then available VL; any unpaid portion must match the signed decision.":"Chargeable days require calendar reconciliation before completion.";section.append(note);
      maternityOutcome.charge=maternityField(section,"Authorized chargeable working days","number");maternityOutcome.charge.input.min=0;maternityOutcome.charge.input.max=30;maternityOutcome.charge.input.step=".001";
      maternityOutcome.unpaid=maternityField(section,"Authorized unpaid working days","number");maternityOutcome.unpaid.input.min=0;maternityOutcome.unpaid.input.max=30;maternityOutcome.unpaid.input.step=".001";maternityOutcome.unpaid.input.value="0";
    }
    const syncRequired=()=>{
      const o=maternityOutcome;
      if(o.reason)markReviewSelection(o.reason,true,o.reason.input.value.trim().length<3);
      else{
        markReviewSelection(o.charge,true,o.charge.input.value===""||Number(o.charge.input.value)!==row.maternity_extension_charge);
        markReviewSelection(o.unpaid,true,o.unpaid.input.value===""||Number(o.unpaid.input.value)<0||Number(o.unpaid.input.value)>Number(o.charge.input.value));
      }
      syncOutcomeActions();
    };
    section.addEventListener("input",syncRequired);section.addEventListener("change",syncRequired);syncRequired();
  }
  function vawcReady(){
    if(selected?.leave_type!=="10-Day VAWC Leave"||!["pending","recommended"].includes(selected.status))return true;
    const plan=selected.vawc_review;
    if(!plan||plan.error)return false;
    if(!plan.extension_dates?.length)return true;
    if(vawcDraft?.reference!==selected.reference)return false;
    const pay=vawcDraft.pay.input.value;
    if(["sick","vacation","unpaid"].includes(pay))return true;
    const values=Object.values(vawcDraft.allocation||{}).map(f=>f.input.value);
    return pay==="mixed"&&values.length===plan.extension_dates.length&&values.every(v=>["sick","vacation","unpaid"].includes(v))&&new Set(values).size>1;
  }
  function paternityReady(){
    if(selected?.leave_type!=="Paternity Leave")return true;
    return paternityDraft?.reference===selected.reference&&paternityDraft.ready===true;
  }
  function vawcOutcomeAllocation(row,actual){
    const calc=row.calculation||{},contexts=row.vawc_outcome_context?.years||[];
    const originalBasic=new Set(calc.vawc_basic_dates||calc.chargeable_dates||[]),originalExtension=new Set(calc.vawc_extension_dates||[]);
    const basic=actual.filter(d=>originalBasic.has(d)),extension=actual.filter(d=>originalExtension.has(d)),shifted=[];
    if(basic.length+extension.length!==actual.length)return {error:"Reconcile the approved date allocation.",shifted:[]};
    for(const year of [...new Set(actual.map(d=>d.slice(0,4)))].sort()){
      const ctx=contexts.find(c=>String(c.year)===year),b=basic.filter(d=>d.startsWith(year+"-")),e=extension.filter(d=>d.startsWith(year+"-")).sort();
      if(!ctx||ctx.needs_reconciliation||!Number.isFinite(ctx.remaining)||b.length>ctx.remaining)return {error:"Reconcile the annual basic entitlement before utilization.",shifted:[]};
      const moved=e.slice(0,Math.max(0,ctx.remaining-b.length));
      shifted.push(...moved);
      if(e.length>moved.length&&ctx.used+b.length+moved.length!==10)return {error:"Confirm earlier actual VAWC use before charging extension days.",shifted:[]};
    }
    const remaining=extension.filter(d=>!shifted.includes(d));
    const split={sick:0,vacation:0,unpaid:0};
    for(const day of remaining){
      const pay=calc.vawc_extension_pay==="mixed"?calc.vawc_extension_treatments?.[day]:calc.vawc_extension_pay;
      if(!Object.hasOwn(split,pay))return {error:"Reconcile the authorized extension treatment.",shifted:[]};
      split[pay]++;
    }
    return {basic:basic.length+shifted.length,extension:remaining.length,shifted,split};
  }
  function paternityOutcomeReady(){
    if(!["Paternity Leave","Solo Parent Leave","10-Day VAWC Leave","Rehabilitation Privilege","Special Leave Benefits for Women"].includes(selected?.leave_type))return true;
    if(!paternityActual||paternityActual.reference!==selected.reference||!paternityActual.boxes.some(b=>b.checked))return false;
    if(selected.leave_type==="Special Leave Benefits for Women"){const chosen=paternityActual.boxes.filter(b=>b.checked).map(b=>b.value);return selected.women_outcome_ready===true&&chosen.every((d,i)=>d===selected.women_date_options?.[i]&&!selected.women_attendance_conflicts?.[d]);}
    if(selected.leave_type==="Rehabilitation Privilege")return selected.rehabilitation_outcome_ready===true&&!paternityActual.boxes.some(b=>b.checked&&selected.rehabilitation_attendance_conflicts?.[b.value]);
    return selected.leave_type!=="10-Day VAWC Leave"||(!paternityActual.boxes.some(b=>b.checked&&selected.vawc_attendance_conflicts?.[b.value])&&!vawcOutcomeAllocation(selected,paternityActual.boxes.filter(b=>b.checked).map(b=>b.value)).error);
  }
  function createPaternityReview(row,history){
    const declared=row.calculation?.paternity_declared,ctx=row.paternity_context;
    const dates=row.calculation?.chargeable_dates||[];
    const reconciliation=!declared||!ctx||ctx.needs_reconciliation||(ctx.legacy_review&&!ctx.verified);
    const ready=!reconciliation&&dates.length>0&&dates.length+(ctx.used||0)+(ctx.reserved||0)+(ctx.prior_days||0)<=7;
    paternityDraft={reference:row.reference,ready};
    // The regular HR decision checkbox is the only verification control.
    // Historical conflicts remain blocked without adding an encoding workflow.
    if(!ready){
      const note=document.createElement("p");note.className="maternity-review-note";
      note.textContent=reconciliation?"Existing delivery records require reconciliation before approval.":"The requested dates exceed the remaining leave days. Return for correction.";
      history.append(note);
    }
  }
  function createPaternityUtilization(row,history){
    const dates=row.paternity_date_options||row.solo_parent_date_options||row.spl_date_options||row.vawc_date_options||row.rehabilitation_date_options||row.women_date_options||[];
    if(!dates.length)return;
    const section=document.createElement("section"),heading=document.createElement("h4");
    section.className="leave-preview-credit-group maternity-review";heading.textContent="Actual utilized working days";section.append(heading);history.append(section);
    const boxes=dates.map(day=>{
      const label=document.createElement("label"),box=document.createElement("input");
      label.className="maternity-review-check";box.type="checkbox";box.value=day;box.checked=true;
      const treatment=row.leave_type==="10-Day VAWC Leave"&&row.calculation?.vawc_paid_basis==="extension"?(row.calculation.vawc_extension_dates?.includes(day)?" · Extension":" · Basic paid entitlement"):"";
      label.append(box,document.createTextNode(dateText(day)+treatment+((row.paternity_attendance_conflicts||row.solo_parent_attendance_conflicts||row.spl_attendance_conflicts||row.vawc_attendance_conflicts||row.rehabilitation_attendance_conflicts||row.women_attendance_conflicts)?.[day]?" (attendance conflict)":"")));section.append(label);return box;
    });
    paternityActual={reference:row.reference,boxes};
    const splConflicts=row.spl_attendance_conflicts||{};
    const conflictDates=Object.keys(splConflicts).sort();
    const note=row.leave_type==="Special Privilege Leave"&&conflictDates.length?createAttendanceConflictNote():null;
    const refreshConflict=()=>{
      if(note)renderAttendanceConflictNote(note,{utilization_attendance_conflicts:splConflicts},boxes.filter(b=>b.checked&&splConflicts[b.value]).map(b=>b.value),conflictDates,true);
    };
    if(note){section.append(note.conflictNote);refreshConflict();}
    let refreshVawc=()=>{};
    if(row.leave_type==="10-Day VAWC Leave"&&row.calculation?.vawc_paid_basis==="extension"){
      const details=document.createElement("div");details.className="vawc-outcome-breakdown";section.append(details);
      refreshVawc=()=>{
        const actual=boxes.filter(b=>b.checked).map(b=>b.value),plan=vawcOutcomeAllocation(row,actual);
        details.replaceChildren();
        const line=(label,value)=>{const item=document.createElement("div"),name=document.createElement("span"),amount=document.createElement("strong");item.className="leave-preview-credit-row";name.textContent=label;amount.textContent=value;item.append(name,amount);details.append(item);};
        const message=copy=>{const hint=document.createElement("small");hint.className="leave-review-required-note";hint.textContent=copy;details.append(hint);};
        if(plan.error){message(plan.error);return;}
        if(!actual.length){message("Select actual utilized dates, or use deferment if none were used.");return;}
        line("Basic paid days",adjustmentDays(plan.basic));
        line("Extension days",adjustmentDays(plan.extension));
        for(const [bucket,count] of Object.entries(plan.split))if(count)line(({sick:"Sick Leave credits",vacation:"Vacation Leave credits",unpaid:"Without pay"})[bucket],adjustmentDays(count));
        if(plan.shifted.length)message("Verify revised basic paid dates: "+plan.shifted.map(dateText).join(", ")+". These dates will not charge earned credits.");
      };
      refreshVawc();
    }
    section.addEventListener("change",()=>{$("leave-outcome-verified").checked=false;refreshConflict();refreshVawc();syncOutcomeActions();});
  }
  function splReviewReady(row=selected){
    if(!["Special Privilege Leave","Wellness Leave","Special Emergency (Calamity) Leave"].includes(row?.leave_type))return true;
    const ctx=row.spl_review_context;
    if(!ctx||ctx.error)return false;
    if(ctx.completion)return sickAdjustment?.row.reference===row.reference&&splAdjustmentEstimate(row,[...sickAdjustment.dates]).ready;
    return true;
  }
  function approvalAttendanceClear(row=selected){
    return !row?.can_approve_and_complete||!Object.keys(row.approval_attendance_conflicts||{}).length;
  }
  function updateReviewActions(){
    if(!admin)return;
    const checked=$("leave-certification-verified").checked;
    dialog.querySelectorAll("[data-leave-action]").forEach(b=>{
      const a=b.dataset.leaveAction;
      b.disabled=busy||!!deferContext||!availableReviewAction(a)||(a.startsWith("record_")&&!checked)||(a==="record_approved"&&(!sickAdjustmentValid()||!maternityReady()||!paternityReady()||!vawcReady()||!approvalAttendanceClear()||!splReviewReady()||!adoptionReady()||(selected?.leave_type==="Rehabilitation Privilege"&&selected.rehabilitation_review?.ready!==true)||(selected?.leave_type==="Special Leave Benefits for Women"&&selected.women_review?.ready!==true)));
    });
    $("leave-review-back").disabled=busy;
    if(maternityDraft?.save)maternityDraft.save.disabled=busy||!maternityReady()||!maternityDraft.verify.checked;
  }
  if(admin){
    $("leave-certification-verified").addEventListener("change",updateReviewActions);
    $("leave-review-note").addEventListener("input",updateReviewActions);
    const dismissDisapproval=(restore=false)=>{
      if(!reasonAction||busy)return;
      const prior=reasonAction;
      animateFilingChange($("leave-review-actions"),()=>{resetLeaveReason();error("leave-review-error","");updateReviewActions();});
      if(restore)dialog.querySelector('[data-leave-action="'+prior+'"]')?.focus({preventScroll:true});
    };
    $("leave-review-back").addEventListener("click",()=>dismissDisapproval(true));
    dialog.addEventListener("pointerdown",e=>{
      if(reasonAction&&!$("leave-review-actions").contains(e.target))dismissDisapproval();
    });
    dialog.addEventListener("keydown",e=>{
      if(e.key==="Escape"&&reasonAction&&!busy){e.preventDefault();e.stopPropagation();dismissDisapproval(true);}
    });
    $("leave-certification-verified").addEventListener("change",()=>{
      if(!$("leave-certification-verified").checked)dismissDisapproval();
    });
  }
  function closeReviewCreditTooltip(){
    const tip=dialog.querySelector(".leave-preview-tooltip-bubble");
    if(tip?.matches(":popover-open"))tip.hidePopover();
  }
  dialog.addEventListener("scroll",closeReviewCreditTooltip,true);
  window.addEventListener("resize",closeReviewCreditTooltip);
  function filingComplianceEstimate(row,m){
    const report=m.used==null?m.reported:null;
    const used=m.used??report?.used,remaining=m.used!=null?m.remaining:report?.remaining;
    const cutoff=m.used!=null?m.as_of:report?.as_of;
    if(m.closed||m.needs_reconciliation||m.uncertain||row.calculation?.requires_correction||
       row.calculation?.working_days_provisional||row.calculation?.fl_schedule_uncertain!==false||
       row.session!=="full"||!Number.isFinite(m.requested)||m.requested<1||
       !Number.isFinite(used)||!Number.isFinite(remaining)||used<0||remaining<0||
       used+remaining>5||!cutoff||!row.start_date||row.start_date<=cutoff||
       (!report&&m.obligation==="unverified"))return null;
    const additional=Math.min(remaining,m.requested);
    return {used:used+additional,remaining:remaining-additional,additional,excess:m.requested-additional,reported:!!report};
  }
  function showReviewHistory(r){
    closeReviewCreditTooltip();
    const history=$("leave-review-history");clearMaternitySelects();sickAdjustment=null;maternityDraft=null;maternityOutcome=null;paternityDraft=null;paternityActual=null;vawcDraft=null;adoptionDraft=null;history.replaceChildren();
    function field(label,value,help=""){if(!String(value??"").trim())return;const div=document.createElement("div"),name=document.createElement("span"),data=document.createElement("strong");div.className="admin-aja-review-field";name.textContent=label;data.textContent=value;if(help){data.setAttribute("aria-label",value+". "+help);}div.append(name,data);history.append(div);return div;}
    if(r.leave_type==="Paternity Leave"){
      const declared=r.calculation?.paternity_declared,verified=r.calculation?.paternity_verified,ctx=r.paternity_context;
      field("Delivery",declared?["","First","Second","Third","Fourth"][declared.delivery]:"HR review required");
      if(declared)field("Expected or actual delivery date",dateText(declared.delivery_date));
      if(declared?.maternity_end)field("Declared maternity leave end",dateText(declared.maternity_end));
      if(r.calculation?.paternity_batch){const group=r.calculation.paternity_batch;field("Intermittent filing group",group);const related=rows.filter(x=>x.reference!==r.reference&&x.paternity_batch===group&&x.employee_code===r.employee_code);if(related.length){const section=document.createElement("div");section.className="leave-paternity-related";const title=document.createElement("span");title.textContent="Related forms";section.append(title);for(const item of related){const button=document.createElement("button");button.type="button";button.className="button outline";button.textContent=period(item)+" · "+statusLabel(item);button.addEventListener("click",()=>open(item.reference));section.append(button);}history.append(section);}}
      if(r.retrospective_paternity)field("Filing timing","Retrospective filing");
      if(r.utilization_confirmed&&ctx&&!ctx.needs_reconciliation)field("Remaining entitlement",remainingWorkingDaysText(ctx.remaining));
      if(verified?.window_end)field("Authorized period",verified.window_start?dateText(verified.window_start)+" – "+dateText(verified.window_end):"Until "+dateText(verified.window_end));
      else if(verified?.window_start)field("Authorized from",dateText(verified.window_start));
      if(admin&&!verified&&["pending","recommended"].includes(r.status))createPaternityReview(r,history);
      if(admin&&r.can_confirm_utilization)createPaternityUtilization(r,history);
      if(r.utilization_confirmed)field("Actual utilized days",r.calculation?.verified_utilization_days??"—");
    }
    if(r.leave_type==="Solo Parent Leave"){
      const ctx=r.solo_parent_context;
      if(r.retrospective_solo_parent)field("Filing timing","Retrospective filing");
      if(r.utilization_confirmed&&ctx&&!ctx.needs_reconciliation)field("Remaining entitlement",remainingWorkingDaysText(ctx.remaining));
      if(ctx?.needs_reconciliation)field("Review status","Annual balance reconciliation required");
      if(admin&&r.can_confirm_utilization)createPaternityUtilization(r,history);
      if(r.utilization_confirmed)field("Actual utilized days",r.calculation?.verified_utilization_days??"—");
    }
    if(["Special Privilege Leave","Wellness Leave","Special Emergency (Calamity) Leave"].includes(r.leave_type)){
      const ctx=r.leave_type==="Wellness Leave"?r.wellness_context:r.leave_type==="Special Emergency (Calamity) Leave"?r.emergency_context:r.spl_context;
      if(r.leave_type==="Special Emergency (Calamity) Leave"){field("Actual calamity date",r.calculation?.calamity_date?dateText(r.calculation.calamity_date):"Review needed");}
      if(r.retrospective_spl||r.retrospective_calamity)field("Filing timing","Retrospective filing");
      if(!(admin&&(r.can_approve_and_complete||r.can_confirm_utilization))){
        if(ctx&&!ctx.needs_reconciliation&&(r.utilization_confirmed||!["pending","recommended","approval_recorded"].includes(r.status)))field(r.leave_type==="Special Emergency (Calamity) Leave"?"Available annual days":ctx.verified?"Remaining leave days":"Estimated remaining days",remainingWorkingDaysText(ctx.remaining));
        if(ctx?.needs_reconciliation)field("Review status","Annual balance reconciliation required");
        if(admin&&r.spl_review_context?.error)field("Review status",formalLeaveNote(r.spl_review_context.error));
      }
      if(r.utilization_confirmed)field("Actual utilized days",remainingWorkingDaysText(r.calculation?.verified_utilization_days));
    }
    if(r.maternity_case){
      const info=r.calculation?.maternity_verified;
      const declared=r.calculation?.maternity_declared;
      if(info||declared||!admin||!(["pending","recommended"].includes(r.status)||r.can_verify_maternity)||r.cancellation_requested)field("Maternity entitlement",info?maternityKinds[info.kind]||"Review needed":declared?maternityKinds[declared.kind]||"Awaiting verification":"Awaiting verification");
      if(!info&&declared&&["live","solo"].includes(declared.kind))field("Declared allocation",declared.allocated_days?String(declared.allocated_days)+" days":"None");
      field("Calendar duration",String(r.calculation?.calendar_days??info?.calendar_days??"—")+" days");
      if(info){
        field("Pay treatment",maternityPay[info.pay]);
        if(info.allocated_days)field("Allocated days",String(info.allocated_days));
        if(info.kind==="allocation")field("Authorized allocation",info.claim_days+" of "+info.allocation_limit+" days in this filing");
        if(info.manual_reconciliation)field("Review status","Central Office reconciliation required");

        const split=r.calculation?.verified_credit_split;
        if(split&&info.kind==="extension")field("Recorded credit charge",split.sick+" SL / "+split.vacation+" VL / "+split.unpaid+" unpaid");
      }
      if(admin&&!info&&(["pending","recommended"].includes(r.status)||r.can_verify_maternity)&&!r.cancellation_requested)createMaternityReview(r,history);
      createMaternityOutcome(r,history);
    }
    if(r.leave_type==="Vacation Leave"||r.leave_type==="Special Privilege Leave"){
      field("Leave location",r.detail_option);
      field(r.detail_option==="Abroad"?"Country / destination":"Location",r.details);
    }else if(r.leave_type==="Sick Leave"){
      const classification=field("Classification",r.detail_option);
      classification?.classList.add("leave-adjust-classification");
    }else if(r.leave_type==="Study Leave"){
      field("Purpose of study leave",r.detail_option);
      const calendar=r.calculation?.calendar_days;
      if(Number.isFinite(calendar))field("Calendar duration",calendar+" days");
      if(r.retrospective_study)field("Filing timing","Retrospective filing");
      if(r.utilization_confirmed&&Number.isFinite(r.calculation?.verified_study_calendar_days))field("Verified duration",r.calculation.verified_study_calendar_days+" calendar days");
      if(r.calculation?.study_contract_verified)field("Study leave contract","Verified");
      if(admin&&r.study_prior_grants?.length&&["pending","recommended"].includes(r.status)){
        for(const grant of r.study_prior_grants){
          field("Previous Study Leave ended",dateText(grant.end_date));
          field("Service obligation",studyServiceTerm(grant.service_months));
          if(grant.expected_end)field("Expected fulfillment",dateText(grant.expected_end));
        }
      }
      if(r.utilization_confirmed)field("Ordinary leave credits","No deduction");
    }
    const m=r.calculation?.mandatory_preview, q=r.calculation?.credit_preview;
    const count=n=>n==null?"—":Number(n).toLocaleString("en-PH",{maximumFractionDigits:3});
    const group=title=>{
      const section=document.createElement("section"),heading=document.createElement("h4");
      section.className="leave-preview-credit-group";heading.textContent=title;
      section.append(heading);history.append(section);
      const append=(label,value,help="",emphasis=false)=>{
        const line=document.createElement("div"),name=document.createElement("span"),data=document.createElement("strong");
        line.className="leave-preview-credit-row";name.textContent=label;data.textContent=value;
        if(help){data.setAttribute("aria-label",value+". "+help);}
        if(emphasis){data.className="leave-preview-credit-value";if(typeof value==="string"&&value.startsWith("-"))data.classList.add("is-negative");}
        line.append(name,data);section.append(line);
        return {line,label:name,value:data};
      };
      append.note=message=>{if(!message)return;const note=document.createElement("div");note.className="leave-adjust-note";note.textContent=message;section.append(note);};
      append.section=section;append.heading=heading;return append;
    };
    const live=["pending","recommended"].includes(r.status)&&!!m;
    const openPeriod=["pending","recommended","approval_recorded"].includes(r.status)&&!r.utilization_confirmed&&!r.cancellation_requested;
    const annualCtx=r[limitedEntitlements[r.leave_type]];
    const usesSharedAdjustment=admin&&["Wellness Leave","Special Privilege Leave","Special Emergency (Calamity) Leave"].includes(r.leave_type)&&(r.can_approve_and_complete||r.can_confirm_utilization);
    const vawcEstimate=r.leave_type==="10-Day VAWC Leave"&&openPeriod;
    const vawcPlan=admin&&r.leave_type==="10-Day VAWC Leave"&&["pending","recommended"].includes(r.status)?r.vawc_review:null;
    const vawcExtensionReview=!!vawcPlan?.extension_dates?.length&&!vawcPlan.error;
    let vawcCreditSection=null;
    const annualEstimate=!!limitedEntitlements[r.leave_type]&&openPeriod&&!usesSharedAdjustment&&!vawcEstimate;
    if(vawcEstimate){
      const credit=group("Leave entitlement"),calc=r.calculation||{};
      const dates=calc.chargeable_dates||[],ctx=r.vawc_context;
      const requested=Number.isFinite(calc.working_days_estimate)?calc.working_days_estimate:calc.working_days;
      const valid=!!ctx&&!ctx.needs_reconciliation&&Number.isFinite(ctx.remaining)&&
        calc.mode==="working"&&!calc.requires_correction&&r.session==="full"&&Number.isFinite(requested)&&dates.length===requested;
      const fmt=n=>Number.isFinite(n)?adjustmentDays(n):"—";
      let available=null,basic=null,extension=null,remaining=null;
      if(valid){
        available=ctx.remaining;
        basic=ctx.estimated_basic_days;
        if(r.status==="approval_recorded"&&calc.vawc_entitlement_verified){
          basic=(calc.vawc_basic_dates||dates).length;
          if(basic>ctx.remaining)basic=null;
        }
        if(basic!=null){extension=requested-basic;remaining=available-basic;}
      }
      vawcCreditSection=credit.section;
      if(vawcExtensionReview){
        const basicDays=vawcPlan.basic_dates.length,extensionDays=vawcPlan.extension_dates.length;
        credit("Requested days",fmt(basicDays+extensionDays));
        // When the available estimate and basic allocation are equal, show
        // that number once. Keep distinct balances visible when they differ.
        if(available!==basicDays)credit("Estimated available days",fmt(available));
        credit("Basic paid days",fmt(basicDays));
        credit("Extension days",fmt(extensionDays),"Requires authorized extension pay treatment.",true).line.classList.add("vawc-extension-days");
        const projected=available!=null&&available>=basicDays?available-basicDays:null;
        credit("Estimated remaining",fmt(projected),"Basic paid entitlement only. No deduction until actual utilization is verified.",projected!=null);
        if(available!=null&&available<basicDays)credit.note("Other pending reservations affect the estimate. Verify the allocation before approval.");
      }else{
        credit("Estimated available days",fmt(available));
        credit("Requested days",fmt(requested));
        credit("Estimated remaining",fmt(remaining),"Basic paid entitlement only. No deduction until actual utilization is verified.",remaining!=null);
        if(extension>0&&calc.vawc_paid_basis!=="extension")credit("Potential extension",fmt(extension));
      }
      if(!valid||basic==null)credit.note(ctx?.needs_reconciliation?"Reconcile prior leave records before estimating entitlement.":"Entitlement estimate unavailable. Verify the recorded balance and working dates.");
      else if(calc.working_days_provisional)credit.note("Provisional estimate. Work calendar confirmation is pending.");
      else if(ctx.years?.length>1)credit.note("Availability is assessed separately for each calendar year. Unused days do not carry over.");
    }
    if(annualEstimate){
      const credit=group(r.leave_type+(["Paternity Leave","Special Emergency (Calamity) Leave"].includes(r.leave_type)?" entitlement":" credits"));
      const model=entitlementEstimate(r.leave_type,annualCtx,r.calculation,r.status==="approval_recorded",null,!admin||!paternityActual);
      const fmt=n=>n==null?"—":adjustmentDays(n);
      credit(model?.label||"Balance before filing",fmt(model?.balance));
      const deduction=credit(r.leave_type==="Special Emergency (Calamity) Leave"?"Requested days":"Estimated deduction",fmt(model?.charge));
      const remaining=credit("Estimated remaining",fmt(model?.remaining),"Projected balance after this filing only. No actual deduction until utilization is confirmed.",!!model?.reliable);
      if(model?.otherReserved>0)credit("Other reserved days",adjustmentDays(model.otherReserved));
      const guidance=creditEstimateGuidance(r.calculation,annualCtx,model,true,false);
      if(guidance&&(model?.provisional||!model?.reliable))credit.note(guidance);
      if(admin&&paternityActual?.reference===r.reference){
        const update=()=>{
          const amount=paternityActual.boxes.filter(b=>b.checked).length*(r.session==="full"?1:.5);
          const actual=entitlementEstimate(r.leave_type,annualCtx,r.calculation,true,amount);
          deduction.value.textContent=fmt(actual?.charge);remaining.value.textContent=fmt(actual?.remaining);
        };
        paternityActual.boxes.forEach(b=>b.addEventListener("change",update));
      }
    }
    if(!annualEstimate&&(q||m||(admin&&["Sick Leave","Special Privilege Leave","Wellness Leave","Special Emergency (Calamity) Leave"].includes(r.leave_type)&&(r.can_approve_and_complete||r.can_confirm_utilization)))&&r.status!=="deferred"){
      const vl=q?.bucket==="vacation"||!!m;
      const credit=group(vl?"Vacation Leave credits":(q?.label||(["Sick Leave","Special Privilege Leave","Wellness Leave","Special Emergency (Calamity) Leave"].includes(r.leave_type)?r.leave_type:"Leave"))+" credits");
      if(!createSickAdjustment(r,credit.section,credit.heading,credit)){
      const balanceHelp=q?.balance==null?"No certified balance available.":"Certified balance"+(q.as_of?" as of "+dateText(q.as_of):"")+(live?".": " recorded in the filing calculation; may not be the current balance.");
      credit(live?"Certified balance":"Balance at filing/review",q?.balance==null?"—":adjustmentDays(q.balance),balanceHelp);
      const charge=q?.requested??(!r.calculation?.working_days_provisional&&!r.calculation?.requires_correction&&vl?r.calculation?.vl_charge_estimate:null);
      const provisional=openPeriod?provisionalCreditPreview(r.leave_type,q,r.calculation,r.start_date):null;
      if(openPeriod){
        const displayedCharge=charge??provisional?.charge;
        credit("Estimated deduction",displayedCharge==null?"—":adjustmentDays(displayedCharge),"No actual deduction until utilization is confirmed.");
        if(q?.vacation_fallback>0)credit("Estimated VL fallback",count(q.vacation_fallback)+" days","Sick Leave credits are exhausted first; subject to HR verification.");
        const estimate=q?.projected??provisional?.remaining;
        credit("Estimated remaining",estimate!=null&&!q?.needs_reconciliation&&!r.calculation?.requires_correction?adjustmentDays(estimate):"—","Projected balance after this filing only, using the displayed certified balance; excludes other pending requests. Not an actual deduction.",estimate!=null&&!q?.needs_reconciliation&&!r.calculation?.requires_correction);
        if(provisional)credit.note("Provisional estimates. Work calendar confirmation is pending.");
        else if(charge==null||estimate==null||q?.needs_reconciliation||r.calculation?.requires_correction)credit.note(q?.needs_reconciliation?"Reconcile prior leave records.":r.calculation?.working_days_provisional?"Estimates are pending confirmation of the work calendar.":q?.balance==null?"No certified balance available.":r.calculation?.requires_correction?"Correct the requested leave dates before calculating credits.":"Credit estimate unavailable. Verify the balance and chargeable days.");
      }else if(r.utilization_confirmed&&r.calculation?.verified_credit_split){
        const split=r.calculation.verified_credit_split;
        credit("Deducted from SL",count(split.sick)+" days","Verified utilization recorded.");
        if(split.vacation>0)credit("Deducted from VL",count(split.vacation)+" days","Verified Section 56 fallback.");
        if(split.unpaid>0)credit("Authorized without pay",count(split.unpaid)+" days");
        if(r.calculation?.verified_utilization_days!=null)credit("Actual utilization",count(r.calculation.verified_utilization_days)+" days");
      }else if(r.utilization_confirmed&&charge!=null){
        credit("Deducted for this leave",adjustmentDays(r.calculation?.verified_utilization_days??charge),"Verified utilization recorded.");
      }
      }
    }
    if(m&&r.status!=="deferred"){
      const report=m.used==null?m.reported:null;
      const used=m.used??report?.used,remaining=m.used!=null?m.remaining:report?.remaining;
      const explanation=report?"Historical reported utilization; HR certification pending.":"Mandatory leave compliance count in the filing calculation.";
      const needsVerification=m.obligation==="unverified"||m.used==null||m.needs_reconciliation||m.uncertain;
      const verificationHelp=needsVerification?(m.needs_reconciliation||m.uncertain?"HR reconciliation required for prior leave records. ": "Annual mandatory leave certification is pending. ")+explanation:"";
      const mandatory=group("Mandatory Leave compliance");
      mandatory(report?"Reported use":"Recorded use",used==null?"Awaiting verification":count(used)+"/5",explanation);
      mandatory("Remaining days",remaining==null?"Awaiting verification":adjustmentDays(remaining),explanation+" Included in the Vacation Leave deduction. No separate credit charge.");
      if(openPeriod){
        const estimate=filingComplianceEstimate(r,m);
        const help="Projected annual utilization if this filing is fully utilized and verified. Excludes other scheduled filings. No additional credit deduction."+(estimate?.reported?" Based on historical reported usage, not certified utilization.":"");
        mandatory("Estimated use",estimate?count(estimate.used)+"/5":"Review needed",estimate?help:"A reliable estimate requires verified qualifying dates and an annual compliance baseline.",!!estimate);
        if(estimate&&r.leave_type==="Mandatory/Forced Leave"&&estimate.excess>0)mandatory("Classification",adjustmentDays(estimate.additional)+" toward compliance. "+adjustmentDays(estimate.excess)+" require ordinary VL classification review.","No additional deduction or automatic reclassification.");
      }
      if(admin&&(m.needs_reconciliation||m.uncertain))mandatory("Prior leave records","Review needed",verificationHelp);
    }
    if(admin&&!["Special Privilege Leave","Wellness Leave","Special Emergency (Calamity) Leave"].includes(r.leave_type)&&r.can_approve_and_complete&&!approvalAttendanceClear(r)){
      const conflicts=r.approval_attendance_conflicts;
      const dates=Object.keys(conflicts).sort();
      const note=createAttendanceConflictNote();
      renderAttendanceConflictNote(note,{utilization_attendance_conflicts:conflicts},dates,dates,false);
      history.append(note.conflictNote);
    }
    if(purposeTypes.has(r.leave_type))field("Purpose of leave",r.details);
    else if(!mappedDetailTypes.has(r.leave_type))field(r.retrospective_solo_parent||r.retrospective_paternity?"Reason for retrospective filing":"Purpose of leave",r.details);
    if((isAllocation(r.leave_type,r.details)||r.leave_type===allocationLabel)&&!r.maternity_verified)field("Allocation verification","Approved CS Form 6a, recipient and remaining days must be verified by HR.");
    // Historical recommendation remains in the audit record, not a current workflow stage.
    if(r.status==="disapproval_recorded")field("Internal note",r.review_note);
    if(r.status==="returned")field("Reason for return",r.review_note);
    if(r.cancellation_requested){
      if(r.cancellation_auto_eligible&&r.cancellation_deadline)field("Auto-cancels on",filedText(r.cancellation_deadline));
    }
    if(r.status==="cancelled"){
      field("Leave outcome",statusLabel(r));
      if(r.auto_cancelled_at)field("Cancelled on",filedText(r.auto_cancelled_at),"Automatically cancelled after seven (7) days without HR action, before the leave began.");
      if(r.cancelled_after_approval)field("Previous status","Approved");
    }
    if(r.status==="deferred"){
      const result=document.createElement("div"),label=document.createElement("strong"),date=document.createElement("span");
      result.className="leave-deferred-result";label.textContent=r.utilization_voided?"Utilization voided":"No credits deducted";
      date.textContent=r.deferred_at?filedText(r.deferred_at):"";
      
      result.append(label,date);history.append(result);
    }
    if(r.leave_type==="10-Day VAWC Leave"&&admin&&["pending","recommended"].includes(r.status)){
      const plan=r.vawc_review;
      if(plan?.error){field("Entitlement verification",plan.error);}
      else if(plan?.extension_dates?.length){
        if(!vawcCreditSection){
          field("Basic paid entitlement",remainingWorkingDaysText(plan.basic_dates.length));
          field("Extension requiring authorization",remainingWorkingDaysText(plan.extension_dates.length));
        }
        const section=document.createElement("div");section.className="maternity-review vawc-extension-treatment";(vawcCreditSection||history).append(section);
        const choices=[["","Select pay treatment"],["vacation","Vacation Leave credits"],["sick","Sick Leave credits"],["unpaid","Without pay"]];
        const pay=maternityField(section,"Extension pay treatment","select",[...choices,...(plan.extension_dates.length>1?[["mixed","Mixed pay treatment"]]:[])]);
        const hint=document.createElement("small");hint.id="vawc-extension-required-note";hint.className="vawc-extension-required-note";hint.textContent="Select the authorized pay treatment before approval.";
        const mixed=document.createElement("div");mixed.className="vawc-mixed-allocation";mixed.hidden=true;section.append(mixed,hint);
        const allocation={};
        pay.input.setAttribute("aria-describedby",hint.id);
        pay.wrap.querySelector(".profile-select-trigger")?.setAttribute("aria-describedby",hint.id);
        vawcDraft={reference:r.reference,pay,allocation};
        const syncTreatment=()=>{
          const isMixed=pay.input.value==="mixed";
          mixed.hidden=!isMixed;
          if(isMixed&&!Object.keys(allocation).length){
            for(const day of plan.extension_dates)allocation[day]=maternityField(mixed,dateText(day),"select",choices);
          }
          for(const f of Object.values(allocation))markReviewSelection(f,isMixed,!f.input.value);
          const required=!vawcReady();
          markReviewSelection(pay,true,!pay.input.value);section.dataset.required=String(required);hint.hidden=!required;
          hint.textContent=isMixed?"Assign the signed treatment to every extension date using at least two treatments.":"Select the authorized pay treatment before approval.";
        };
        syncTreatment();
        section.addEventListener("change",()=>{syncTreatment();$("leave-certification-verified").checked=false;updateReviewActions();});
      }
    }
    if(r.leave_type==="10-Day VAWC Leave"&&r.calculation?.vawc_entitlement_verified){
      const calc=r.calculation;
      if(calc.vawc_paid_basis==="extension"){
        field("Basic paid entitlement",remainingWorkingDaysText((r.utilization_confirmed?calc.verified_vawc_basic_dates:calc.vawc_basic_dates)?.length??0));
        field("Authorized extension",remainingWorkingDaysText((r.utilization_confirmed?calc.verified_vawc_extension_dates:calc.vawc_extension_dates)?.length??0));
        field("Extension pay treatment",({vacation:"Vacation Leave credits",sick:"Sick Leave credits",unpaid:"Without pay",mixed:"Mixed pay treatment"})[calc.vawc_extension_pay]);
        if(calc.vawc_extension_pay==="mixed"){
          const split=r.utilization_confirmed?calc.verified_credit_split:Object.values(calc.vawc_extension_treatments||{}).reduce((counts,pay)=>(counts[pay]=(counts[pay]||0)+1,counts),{});
          for(const [bucket,days] of Object.entries(split||{}))if(days)field(({sick:"Sick Leave credits",vacation:"Vacation Leave credits",unpaid:"Without pay"})[bucket],adjustmentDays(days));
        }
      }else field("Pay treatment","Basic paid entitlement. No VL or SL deduction.");
      if(r.utilization_confirmed)field("Actual utilized days",remainingWorkingDaysText(r.calculation?.verified_utilization_days));
      if(admin&&r.can_confirm_utilization)createPaternityUtilization(r,history);
    }
    if(r.leave_type==="Adoption Leave"){
      field("Entitlement basis","Case-based paid leave");
      field("Authorization",r.calculation?.adoption_verified?"Verified signed authorization":"Requires HR verification");
      if(r.calculation?.adoption_verified)field("Authorized calendar days",r.calculation.adoption_authorized_calendar_days);
      const a=r.calculation?.adoption_authorization,ctx=r.adoption_context;
      if(a){
        field("Claimant",a.claimant==="primary"?"Primary adoptive parent":"Eligible spouse");
        field("Authorized period",dateText(a.window_start)+" – "+dateText(a.window_end));
        field("Authorized entitlement",a.authorized_days+" "+a.unit+" days");
        field("Authorized arrangement",a.arrangement==="continuous"?"Continuous":"Intermittent");
        field("Granted for this filing",r.calculation.adoption_granted_days+" "+a.unit+" days");
        if(ctx&&!ctx.needs_reconciliation){
          field("Prior days outside system",ctx.prior);
          field("Approved awaiting utilization",ctx.approved_reserved??ctx.reserved);
          field("Pending reserved days",ctx.pending??0);
          field("Utilized in system",ctx.used);
          field("Remaining case entitlement",ctx.remaining+" "+a.unit+" days");
        }else if(ctx?.needs_reconciliation)field("Case accounting","Requires reconciliation");
      }
      if(admin&&["pending","recommended"].includes(r.status)){
        if(r.calculation?.adoption_case_ref&&a)adoptionDraft={reference:r.reference,linked:a};
        else createAdoptionReview(r,history);
      }
      if(r.utilization_confirmed)field("Actual utilized working days",r.calculation?.verified_utilization_days);
    }
    if(r.leave_type==="Special Leave Benefits for Women"){
      field("Surgery date",r.calculation?.women_surgery_date?dateText(r.calculation.women_surgery_date):"Requires HR reconciliation");
      if(r.women_review?.error)field("Required reconciliation",r.women_review.error);
      if(r.women_outcome_error)field("Required reconciliation",r.women_outcome_error);
      if(r.women_accounting_pending)field("Authorization","Original authorization requires HR reconciliation.");
      if(admin&&["pending","recommended"].includes(r.status))for(const ctx of r.women_annual_context||[])if(ctx.approved||ctx.reserved)field(ctx.year+" recorded prior leave",ctx.approved+" approved calendar days · "+ctx.reserved+" reserved");
      if(admin&&r.can_confirm_utilization)createPaternityUtilization(r,history);
      if(admin&&r.calculation?.women_early_return)field("Early return","Verify payroll treatment with HR. No automatic entitlement release.");
    }
    if(r.leave_type==="Rehabilitation Privilege"){
      field("Accident date",r.calculation?.rehabilitation_accident_date?dateText(r.calculation.rehabilitation_accident_date):"Requires HR reconciliation");
      if(r.calculation?.rehabilitation_late_filing)field("Filing period","Beyond one (1) week. Verify justified delay.");
      if(r.rehabilitation_accounting_pending)field("Authorization","Original authorization requires HR reconciliation.");
      if(admin&&["pending","recommended"].includes(r.status)){
        const prior=r.rehabilitation_prior_filings||[];
        if(prior.length)field("Prior rehabilitation filings",prior.length+" recorded. Verify cumulative duration, including any unrecorded availments.");
        for(const p of prior){
          const relation=p.relation==="same_accident_date"?"Same accident date":p.relation==="different_accident_date"?"Different accident date":"Accident date unverified";
          const status=p.status==="utilization_confirmed"?"Utilization confirmed":p.status==="approval_recorded"?"Approved":"For approval";
          field(relation,filingDates(p)+" ("+status+")"+(p.working_days!=null?" · "+adjustmentDays(p.working_days)+" (recorded working duration)":"")+(p.verified?"":" (verification required)"));
        }
        if(r.rehabilitation_review?.error)field("Required reconciliation",r.rehabilitation_review.error);
      }
      if(r.rehabilitation_outcome_error)field("Required reconciliation",r.rehabilitation_outcome_error);
      if(r.utilization_confirmed)field("Actual utilized working days",adjustmentDays(r.calculation?.verified_utilization_days));
      if(admin&&r.utilization_confirmed&&r.calculation?.rehabilitation_nonaccrual_dates?.length)field("Non-accrual record",adjustmentDays(r.calculation.verified_utilization_days)+" recorded for HR reconciliation. No automatic balance adjustment.");
      if(admin&&r.utilization_voided)field("Non-accrual correction","Reconcile any previously certified accrual with HR.");
      if(admin&&r.can_confirm_utilization)createPaternityUtilization(r,history);
    }
    if(r.vawc_accounting_pending)field("Entitlement verification","Confidential entitlement and actual absence dates require reconciliation by authorized HR before utilization or credit reversal can be recorded.");
    if(r.utilization_confirmed)field("Leave outcome",statusLabel(r));
    if(r.leave_type!=="Study Leave"&&r.calculation?.verified_utilization_dates?.length)field(r.utilization_voided?"Previously verified dates":"Verified absence dates",r.calculation.verified_utilization_dates.map(dateText).join(", "));
    if(r.utilization_voided){
      const correction=r.calculation?.voided_utilization;
      const restored=Object.entries(correction?.restored_credits||{}).map(([bucket,days])=>count(days)+" "+({sick:"SL",vacation:"VL",wellness:"Wellness",special_privilege:"SPL",solo_parent:"Solo Parent",emergency:"Calamity",vawc:"VAWC"}[bucket]||bucket)+" day(s)");
      field("Credit correction",restored.length?restored.join(" · ")+" restored":"No linked credit deduction");
      field("Correction reason",correction?.reason);
    }
    field("Previous office reference",r.decision_reference);
    if(r.void_request)field("Void request",r.void_request.decision==="pending"?"Awaiting HR review":r.void_request.decision==="declined"?"Declined":"Approved");
    history.hidden=!history.childElementCount;
  }
  let requestedLeaveReference="";
  async function open(reference,markSeen=true){
    if(busy||archiveBusy||!identity())return;
    const owner=identity(),token=++generation;setBusy(true);
    try{
      // The document response already contains the authorized current filing.
      // Show list metadata immediately, but enable decisions only after the
      // current document and credit assessment have arrived.
      requestedLeaveReference=reference;
      clearMaternitySelects();selected=null;sickAdjustment=null;maternityDraft=null;maternityOutcome=null;closeLeavePreview();
      const listedRow=rows.find(row=>row.reference===reference);
      text("leave-review-reference",reference);text("leave-review-employee",listedRow?.employee_name);text("leave-review-dates",filingDates(listedRow));
      $("leave-review-dates").previousElementSibling.textContent="Inclusive dates";
      $("leave-review-dates").classList.remove("leave-review-date-chips");
      const initialStatus=$("leave-review-status");
      initialStatus.dataset.status=listedRow?statusKey(listedRow):"pending";
      initialStatus.textContent=listedRow?statusLabel(listedRow):"Loading";
      $("leave-review-working-dates").hidden=true;
      $("leave-review-history").replaceChildren();$("leave-review-history").hidden=true;
      error("leave-review-error","");
      if(admin){
        for(const id of ["leave-review-controls","leave-outcome-controls","leave-defer-row","leave-modal-archive-row"])$(id).hidden=true;
        resetLeaveReason();
        dialog.querySelector(".filing-void-review")?.remove();
        error("leave-outcome-error","");
      }else dialog.querySelectorAll("[data-leave-action]").forEach(b=>b.hidden=true);
      preview.classList.add("is-loading");
      $("leave-form-preview-loading").hidden=false;
      const loading=$("leave-form-preview-loading");
      loading.replaceChildren(document.createElement("span"),document.createTextNode("Preparing document…"));
      if(!dialog.open)dialog.showModal();
      dialog.querySelector(".admin-aja-review-panel").scrollTop=0;
      const route=listPath+"/"+encodeURIComponent(reference);
      const documentResult=await request(route+"/document");
      const r=documentResult.filing;
      if(!r||r.reference!==reference)throw Error("The current filing could not be loaded.");
      const documentRequest=Promise.resolve({value:documentResult});
      if(!isCurrent(owner,token)||!["leave-history","leave-management"].includes(activePage()))return;
      selected=r;
      const status=$("leave-review-status");status.dataset.status=statusKey(r);status.textContent=statusLabel(r);
      text("leave-review-reference",r.reference);text("leave-review-employee",r.employee_name);text("leave-review-dates",filingDates(r));
      const vawc=r.leave_type==="10-Day VAWC Leave";
      const vawcDates=vawc&&!r.calculation?.requires_correction&&Array.isArray(r.calculation?.chargeable_dates)&&r.calculation.chargeable_dates.length?r.calculation.chargeable_dates:null;
      const exact=vawc?null:intermittentDates(r)||r.form_working_dates;
      const dateNode=$("leave-review-dates");
      dateNode.previousElementSibling.textContent="Inclusive dates";
      dateNode.removeAttribute("aria-label");
      dateNode.classList.toggle("leave-review-date-chips",!vawc&&!!(exact?.length||r.start_date&&r.end_date));
      if(vawc){
        // A continuous inclusive period is not a list of chargeable dates.
        // Keep its entire range visible, including intervening nonwork days.
        dateNode.textContent=filingDates({start_date:r.start_date,end_date:r.end_date,session:r.session});
      }else if(exact?.length){
        renderDateChips(dateNode,exact);
        if(r.session!=="full"){const session=document.createElement("span");session.className="leave-review-date-session";session.textContent=r.session==="am"?"Half-day AM":"Half-day PM";dateNode.append(session);}
      }else if(r.start_date&&r.end_date){
        const chip=document.createElement("span");chip.className="aja-ticket-date-chip";chip.textContent=filingDates(r);
        dateNode.replaceChildren(chip);
      }
      const chargeable=vawc?(vawcDates?workingDatesLabel(r.calculation,r.start_date,r.end_date):""):exact?.length||r.leave_type==="Study Leave"?"":workingDatesLabel(r.calculation,r.start_date,r.end_date);
      const workingField=$("leave-review-working-dates");
      workingField.hidden=!chargeable;
      text("leave-review-working-dates-label",r.calculation?.working_days_provisional?"Estimated working dates":vawc||r.leave_type==="Rehabilitation Privilege"?"Selected working dates":"Chargeable working dates");
      text("leave-review-working-dates-value",chargeable);
      const chargeableNode=$("leave-review-working-dates-value");
      const chipChargeable=!!chargeable&&Array.isArray(r.calculation?.chargeable_dates);
      chargeableNode.classList.toggle("leave-review-date-chips",chipChargeable);
      chargeableNode.classList.toggle("leave-review-vawc-date-grid",vawc&&chipChargeable);
      const compactYear=vawc&&r.start_date?.slice(0,4)===r.end_date?.slice(0,4)?r.start_date.slice(0,4):"";
      chargeableNode.classList.toggle("leave-review-vawc-compact-year",!!compactYear&&chipChargeable);
      if(chipChargeable)renderDateChips(chargeableNode,r.calculation.chargeable_dates,"",compactYear);
      showReviewHistory(r);
      error("leave-review-error","");
      if(admin)error("leave-outcome-error","");
      if(admin){
        const listed=rows.find(row=>row.reference===reference);
        $("leave-modal-archive-row").hidden=!$("leave-credit-register").hidden||r.void_requested||!(listed?.archived||listed?.can_archive);
        $("leave-modal-archive").dataset.action=listed?.archived?"restore":"archive";
        $("leave-modal-archive").querySelector("span").textContent=listed?.archived?"Restore":"Archive";
         $("leave-review-controls").hidden=r.cancellation_requested||!["pending","recommended"].includes(r.status);
        $("leave-outcome-controls").hidden=!(r.cancellation_requested||r.can_confirm_utilization);
        $("leave-outcome-title").textContent=r.cancellation_requested?"Cancellation request":"Confirm utilization";
        const verifyOutstandingDocs=r.can_confirm_utilization&&r.document_requirements?.length&&!r.supporting_documents_recorded;
        $("leave-outcome-check-text").textContent=r.cancellation_requested?(r.maternity_case?"I verified the authorized correction and actual outcome. Cancellation does not extinguish statutory entitlement.":"I reviewed the request. Approve only if no leave was utilized."):r.leave_type==="Adoption Leave"?"I verified full actual utilization of the authorized Adoption Leave period. No Vacation or Sick Leave credits are charged.":r.leave_type==="Special Leave Benefits for Women"?"I verified the actual recovery period, outstanding medical documents and medical fitness to return to work.":r.leave_type==="Rehabilitation Privilege"?"I verified actual rehabilitation utilization and the applicable non-accrual period. No accumulated VL or SL credits are charged.":r.leave_type==="Study Leave"?(verifyOutstandingDocs?"I verified actual utilization against the current work calendar and the required supporting documents.":"I verified actual Study Leave utilization against the current work calendar."):verifyOutstandingDocs?"I verified actual utilization, the applicable credit charge and required supporting documents: "+r.document_requirements.map(item=>formalLeaveNote(item).replace(/\.?$/,".")).join(" "):"I verified actual leave utilization and the applicable credit charge.";
        $("leave-outcome-verified").checked=false;

        $("leave-outcome-confirm").hidden=!r.can_confirm_utilization;
        $("leave-outcome-cancel").hidden=!r.cancellation_requested;
        $("leave-outcome-decline").hidden=!r.cancellation_requested;
        resetDeferChoice();
        FilingVoid.reviewPanel(dialog.querySelector(".admin-aja-review-panel"),"leave",r,(path,body)=>api(path,{method:"POST",body:JSON.stringify(body)}),decision=>{if(isCurrent(owner,token)){dialog.close();notify(decision==="approved"?"Leave voided.":"Void request declined.");void load();}});
        syncSickException();
        syncOutcomeActions();
        resetLeaveReason();$("leave-certification-verified").checked=false;updateReviewActions();
      }
      if(admin)syncReviewChoice();
      else {
        const listed=rows.find(row=>row.reference===reference);
        const archived=!!(r.archived||listed?.archived);
        const canVoid=!!r.can_request_void&&!archived;
        $("leave-preview-void").hidden=!canVoid;
        $("leave-preview-cancel").hidden=canVoid||!(r.can_cancel||r.can_withdraw_cancellation)||archived;
      }
      if(!admin)$("leave-preview-cancel").querySelector("span").textContent=r.can_withdraw_cancellation?"Withdraw request":r.status==="pending"?"Cancel filing":"Request cancellation";
      closeLeavePreview();
      if(!dialog.open)dialog.showModal();
      dialog.querySelector(".admin-aja-review-panel").scrollTop=0;
      void loadLeavePreview(r.reference,owner,documentRequest);

      if(markSeen&&admin&&rows.some(row=>row.reference===reference&&row.unread)){
        try{await api("/api/admin/filings/leave/"+encodeURIComponent(reference)+"/seen",{method:"POST",body:JSON.stringify({})});
          if(isCurrent(owner,token)){rows=rows.map(row=>row.reference===reference?{...row,unread:false}:row);render();}
        }catch(e){if(isCurrent(owner,token))notify(e.message);}
      }
    }catch(e){if(isCurrent(owner,token)){if(dialog.open){preview.classList.remove("is-loading");preview.classList.add("preview-failed");$("leave-form-preview-loading").hidden=false;$("leave-form-preview-loading").textContent="Document preview unavailable";$("leave-form-preview-error").textContent=e.message;$("leave-form-preview-error").hidden=false;$("leave-form-retry").hidden=false;}else text("leave-count",e.message);}}
    finally{if(isCurrent(owner,token))setBusy(false)}
  }
  const preview=dialog,paper=$("leave-form-preview-image"),backPaper=$("leave-form-back-image"),pagesHost=$("leave-form-pages"),stage=$("leave-form-preview-stage");
  let formPages=[],formCanExport=false,formPreviewEpoch=0,formScale=.75,formRef="",formVersion="",printFrame=null,printLoading=false,downloadLoading=false;
  function clearLeavePrint(){printFrame?.remove();printFrame=null;}
  function syncLeavePreviewControls(){
    const ready=formPages.length===2;
    for(const id of ["leave-form-zoom-out","leave-form-zoom-in","leave-form-zoom-fit"])$(id).disabled=busy||!ready;
    if(!admin){const allowed=ready&&formCanExport&&!!selected;const locked=busy||!allowed||printLoading||downloadLoading;$("leave-form-print").disabled=locked;$("leave-form-download").disabled=locked;$("leave-form-print").title=allowed?"Print Leave Form on Folio paper":"Unavailable for closed filings or pending cancellations";$("leave-form-download").title=allowed?"Download PDF":"Unavailable for closed filings or pending cancellations";$("leave-form-download").setAttribute("aria-busy",String(downloadLoading));}
    $("leave-form-retry").disabled=busy;
  }
  function closeLeavePreview(){
    formPreviewEpoch++;clearLeavePrint();printLoading=false;downloadLoading=false;
    formCanExport=false;formPages=[];formRef="";formVersion="";pagesHost.hidden=true;paper.removeAttribute("src");backPaper.removeAttribute("src");
    preview.classList.remove("is-loading","is-refreshing","preview-failed");
    $("leave-form-preview-loading").hidden=true;$("leave-form-preview-zoom").hidden=true;
    $("leave-form-preview-error").hidden=true;$("leave-form-preview-warnings").hidden=true;$("leave-form-preview-warnings").textContent="";$("leave-form-retry").hidden=true;
    syncLeavePreviewControls();if(admin)updateReviewActions();
  }
  function applyLeaveZoom(){
    if(!formPages.length||!preview.open)return;
    if(formScale===null){
      const style=getComputedStyle(stage),px=v=>parseFloat(v)||0;
      const width=stage.clientWidth-px(style.paddingLeft)-px(style.paddingRight),height=stage.clientHeight-px(style.paddingTop)-px(style.paddingBottom);
      if(width>0&&height>0)fitScale=Math.max(.12,Math.min(width/816,height/1248,1));
    }
    const zoom=formScale??fitScale;
    for(const page of [paper,backPaper]){page.style.width=Math.round(816*zoom)+"px";page.style.height=Math.round(1248*zoom)+"px";}
    $("leave-form-zoom-value").textContent=Math.round(zoom*100)+"%";
    $("leave-form-zoom-fit").setAttribute("aria-pressed",String(formScale===null));
  }
  let fitScale=.75;
  function showLeavePages(){
    if(formPages.length!==2)return;
    paper.src="data:image/png;base64,"+formPages[0];
    backPaper.src="data:image/png;base64,"+formPages[1];
    pagesHost.hidden=false;
    stage.scrollTop=0;stage.scrollLeft=0;applyLeaveZoom();requestAnimationFrame(applyLeaveZoom);syncLeavePreviewControls();
  }
  $("leave-form-zoom-fit").addEventListener("click",()=>{formScale=null;applyLeaveZoom();});
  $("leave-form-zoom-out").addEventListener("click",()=>{formScale=Math.max(.12,(formScale??fitScale)-.15);applyLeaveZoom();});
  $("leave-form-zoom-in").addEventListener("click",()=>{formScale=Math.min(2,(formScale??fitScale)+.15);applyLeaveZoom();});
  if(typeof ResizeObserver!=="undefined")new ResizeObserver(()=>{if(preview.open&&formScale===null)applyLeaveZoom();}).observe(stage);
  $("leave-form-retry").addEventListener("click",()=>{if(!busy&&identity()&&requestedLeaveReference)void open(requestedLeaveReference);});
  async function loadLeavePreview(ref,owner,documentRequest=null,keepPosition=false){
    const position=keepPosition?{scale:formScale,fit:fitScale,top:stage.scrollTop,left:stage.scrollLeft}:null;
    closeLeavePreview();const epoch=++formPreviewEpoch;
    formRef=ref;formScale=position?position.scale:.75;fitScale=position?position.fit:.75;
    preview.classList.add(keepPosition?"is-refreshing":"is-loading");
    $("leave-form-preview-loading").hidden=false;
    const loading=$("leave-form-preview-loading");loading.replaceChildren();const spinner=document.createElement("span");spinner.setAttribute("aria-hidden","true");loading.append(spinner,document.createTextNode("Preparing document…"));
    try{
      const outcome=documentRequest?await documentRequest:{value:await request(listPath+"/"+encodeURIComponent(ref)+"/document")};
      if(outcome.error)throw outcome.error;
      const result=outcome.value;
      if(epoch!==formPreviewEpoch||owner!==identity()||!preview.open||selected?.reference!==ref)return;
      if(result.filing&&JSON.stringify(result.filing)!==JSON.stringify(selected))throw Error("This filing changed. Close and reopen the application to view its current document.");
      if(!Array.isArray(result.previews)||result.previews.length!==2)throw Error("Expected two original Folio pages.");
      formPages=result.previews;formVersion=result.version||"";
      preview.classList.remove("is-loading","is-refreshing");loading.hidden=true;
      $("leave-form-preview-zoom").hidden=false;
      // Routine policy explanations belong to the filing rules and original
      // reverse page. Only actionable exceptions appear in the viewer.
      const routine=new Set([
        "Maternity duration includes weekends and holidays; Section 6.C retains the scheduled working-day count, not the statutory calendar-day benefit. HR must confirm the applicable period and form convention.",
        "The selected date span is not an entitlement calculation. HR must verify the applicable leave period and chargeable days."
      ]);
      // The mandatory summary already conveys these verification requirements.
      // Keep the original warnings in the backend calculation and HR checks.
      if(selected.calculation?.mandatory_preview){
        routine.add("HR must certify annual mandatory leave applicability (10 VL credits or applicable exception).");
        routine.add("Annual mandatory leave utilization has not yet been certified.");
        routine.add("Prior VL/FL filings require annual compliance reconciliation.");
      }
      const activeReview=["pending","recommended"].includes(selected.status);
      // Closed, returned or archived applications no longer require review.
      // For approved forms keep only actual missing printable-field warnings.
      const archived=rows.some(r=>r.reference===ref&&r.archived);
      if(admin&&selected.leave_type==="Study Leave"&&activeReview)routine.add("Check the applicable clearance requirements on the original form.");
      if(selected.leave_type==="Special Leave Benefits for Women"){
        routine.add("Check the applicable clearance requirements on the original form.");
        routine.add("Working-day estimate uses announced holidays; later proclamations may change it.");
      }
      if(selected.leave_type==="Rehabilitation Privilege"){
        // Filing rules and HR verification retain policy reminders. The
        // document viewer only shows actionable document/calendar exceptions.
        routine.add("Check the applicable clearance requirements on the original form.");
        routine.add("Applicable clearance requires HR verification.");
        routine.add("Working-day estimate uses announced holidays; later proclamations may change it.");
        routine.add("Working-day estimate uses announced holidays. Later proclamations may change it.");
        if(selected.calculation?.rehabilitation_late_filing)routine.add("Application is beyond one week from the accident. HR must verify the justified delay.");
      }
      const exceptions=(result.warnings||[]).filter(w=>!routine.has(w)&&!archived&&(
        activeReview||(selected.status==="approval_recorded"&&(/too long for its original field|Position requires a shorter HR-approved designation|could not be positioned safely|^Working-day count unavailable/i.test(w)))
      )).map(conciseLeaveNote);
      const notice=$("leave-form-preview-warnings");
      notice.replaceChildren(...exceptions.map(message=>{
        const line=document.createElement("span");line.className="leave-preview-warning-line";line.textContent=message;return line;
      }));notice.hidden=!exceptions.length;
      formCanExport=!admin&&result.can_export===true;
      showLeavePages();
      if(position){stage.scrollTop=position.top;stage.scrollLeft=position.left;}
    }catch(e){if(epoch===formPreviewEpoch&&preview.open){formPages=[];pagesHost.hidden=true;preview.classList.remove("is-loading","is-refreshing");preview.classList.add("preview-failed");loading.hidden=false;loading.textContent="Document preview unavailable";$("leave-form-preview-error").textContent=e.message;$("leave-form-preview-error").hidden=false;$("leave-form-retry").hidden=false;}}
    finally{if(epoch===formPreviewEpoch){syncLeavePreviewControls();if(admin)updateReviewActions();}}
  }
  if(!admin){
    $("leave-form-download").addEventListener("click",async()=>{
      if(busy||!formCanExport||!selected||!identity()||formPages.length!==2||printLoading||downloadLoading)return;
      const owner=identity(),epoch=formPreviewEpoch,ref=formRef;
      downloadLoading=true;syncLeavePreviewControls();
      try{
        const fresh=await request(listPath+"/"+encodeURIComponent(ref)+"/document?download_ready=true");
        if(owner!==identity()||epoch!==formPreviewEpoch||!preview.open)return;
        if(!fresh.can_export||fresh.version!==formVersion||!fresh.pdf)throw Error("This filing changed. Reopen the preview.");
        const bytes=Uint8Array.from(atob(fresh.pdf),ch=>ch.charCodeAt(0)),url=URL.createObjectURL(new Blob([bytes],{type:"application/pdf"}));
        const a=document.createElement("a");a.href=url;a.download=fresh.filename||("Leave - "+(selected.employee_name||"Employee")+" - "+ref+".pdf");document.body.append(a);a.click();a.remove();setTimeout(()=>URL.revokeObjectURL(url),1000);
      }catch(e){if(epoch===formPreviewEpoch&&preview.open){$("leave-form-preview-error").textContent=e.message;$("leave-form-preview-error").hidden=false;}}
      finally{if(epoch===formPreviewEpoch){downloadLoading=false;syncLeavePreviewControls();}}
    });
    $("leave-form-print").addEventListener("click",async()=>{
      if(busy||!formCanExport||!selected||!identity()||formPages.length!==2||printFrame||printLoading||downloadLoading)return;
      const owner=identity(),epoch=formPreviewEpoch,button=$("leave-form-print");printLoading=true;syncLeavePreviewControls();
      try{
        const fresh=await request(listPath+"/"+encodeURIComponent(formRef)+"/document?print_ready=true");
        if(owner!==identity()||epoch!==formPreviewEpoch||!preview.open)return;
        if(fresh.version!==formVersion)throw Error("This filing changed. Close and reopen its preview before printing.");
        if(!Array.isArray(fresh.previews)||fresh.previews.length!==2)throw Error("Expected two original Folio pages.");
        const frame=document.createElement("iframe");printFrame=frame;frame.className="aja-print-frame";frame.title="Printable leave form";frame.setAttribute("aria-hidden","true");frame.tabIndex=-1;document.body.append(frame);
        const doc=frame.contentDocument;doc.open();
        doc.write('<!doctype html><html><head><meta charset="utf-8"><title>Application for Leave</title><style>@page{size:215.9mm 330.2mm;margin:0}html,body{margin:0;padding:0;width:215.9mm;background:#fff}img{display:block;width:215.9mm;height:330.2mm;object-fit:contain;break-inside:avoid;break-after:page;page-break-after:always}img:last-child{break-after:auto;page-break-after:auto}</style></head><body></body></html>');doc.close();
        const images=fresh.previews.map(page=>{const img=doc.createElement("img");img.src="data:image/png;base64,"+page;doc.body.append(img);return img;});
        await Promise.all(images.map(img=>img.decode()));
        if(owner!==identity()||epoch!==formPreviewEpoch||!preview.open)return;
        frame.contentWindow.focus();frame.contentWindow.print();
      }catch(e){if(epoch===formPreviewEpoch&&preview.open){$("leave-form-preview-error").textContent=e.message;$("leave-form-preview-error").hidden=false;}}
      finally{if(epoch===formPreviewEpoch){clearLeavePrint();printLoading=false;syncLeavePreviewControls();}}
    });
  }
  const cancellationPrompt=row=>row.cancellation_auto_available?"HR will review your request. If no action is taken within seven (7) days, the leave will be automatically cancelled, provided it has not started.":"HR will review your cancellation request. Your leave application will remain active until the request is approved.";
  function openLeaveCancellation(row,trigger,kind="leave",onDone=null){
    if(admin||busy||archiveBusy||!identity()||!row||(kind==="leave"?!(row.can_cancel||row.can_withdraw_cancellation):row.status!=="pending")||row.archived||$("leave-cancel-dialog").open)return false;
    const withdrawing=kind==="leave"&&row.can_withdraw_cancellation===true;
    const requested=kind==="leave"&&row.status!=="pending"&&!withdrawing;
    cancelContext={reference:row.reference,owner:identity(),trigger,token:generation,kind,onDone,recordId:row.id,requested,withdrawing,autoAvailable:!!row.cancellation_auto_available,requestId:row.cancellation_request_id,status:row.status};
    text("leave-cancel-heading",withdrawing?"Withdraw request?":requested?"Request cancellation?":"Cancel filing?");
    text("leave-cancel-description",withdrawing?"Only the cancellation request will be withdrawn. Your original leave application will remain active.":requested?cancellationPrompt(row):"Are you sure you want to cancel this filing?");
    text("leave-cancel-submit",withdrawing?"Withdraw request":requested?"Request cancellation":"Cancel filing");
    text("leave-cancel-back",withdrawing?"Back":"Keep filing");
    error("leave-cancel-error","");
    text("leave-cancel-reference",row.reference);
    $("leave-cancel-dialog").showModal();
    if(typeof placeFilingToast==="function")placeFilingToast();
    $("leave-cancel-back").focus({preventScroll:true});return true;
  }
  function closeLeaveCancellation(force=false){
    if(admin||(!force&&writing))return;
    const context=cancelContext;cancelContext=null;
    if($("leave-cancel-dialog").open)$("leave-cancel-dialog").close();
    if(!force&&context?.trigger?.isConnected)context.trigger.focus({preventScroll:true});
  }
  if(!admin){
    const cancelDialog=$("leave-cancel-dialog"),submit=$("leave-cancel-submit"),back=$("leave-cancel-back");
    back.addEventListener("click",()=>closeLeaveCancellation());
    cancelDialog.addEventListener("cancel",e=>{e.preventDefault();closeLeaveCancellation();});
    cancelDialog.addEventListener("click",e=>{if(e.target===cancelDialog){const r=cancelDialog.getBoundingClientRect();if(e.clientX<r.left||e.clientX>r.right||e.clientY<r.top||e.clientY>r.bottom)closeLeaveCancellation();}});
    submit.addEventListener("click",async()=>{
      const context=cancelContext;
      if(!context||busy||!isCurrent(context.owner,context.token))return;
      let feedback=null;
      writing=true;setBusy(true);submit.disabled=back.disabled=true;error("leave-cancel-error","");
      try{
        if(context.kind==="leave"){
          const fresh=await request(listPath+"/"+encodeURIComponent(context.reference));
          if(!isCurrent(context.owner,context.token))return;
          rows=rows.map(row=>row.reference===fresh.reference?{...row,status:fresh.status,can_cancel:fresh.can_cancel,cancellation_requested:fresh.cancellation_requested,utilization_confirmed:fresh.utilization_confirmed}:row);
          if(context.withdrawing){
            if(!fresh.can_withdraw_cancellation||fresh.cancellation_request_id!==context.requestId){
              closeLeaveCancellation(true);if(dialog.open)dialog.close();notify("Cancellation request status changed. Review the updated filing.");void load();return;
            }
          }else if(!fresh.can_cancel){
            closeLeaveCancellation(true);
            if(dialog.open)dialog.close();
            notify(fresh.status==="cancelled"?"Leave application already cancelled.":fresh.cancellation_requested?"Cancellation request already submitted.":fresh.utilization_confirmed?"Utilization confirmed. Contact HR for a correction.":"Filing status changed. Cancellation is no longer available.");
            void load();return;
          }
          if(!context.withdrawing&&(fresh.status!==context.status||!!fresh.cancellation_auto_available!==context.autoAvailable)){
            context.autoAvailable=!!fresh.cancellation_auto_available;
            context.status=fresh.status;context.requested=fresh.status!=="pending";
            text("leave-cancel-heading",context.requested?"Request cancellation?":"Cancel filing?");
            text("leave-cancel-description",context.requested?cancellationPrompt(fresh):"Are you sure you want to cancel this filing?");
            text("leave-cancel-submit",context.requested?"Request cancellation":"Cancel filing");
            error("leave-cancel-error","Filing status updated. Please confirm the updated action.");
            return;
          }
        }
        feedback=beginActionFeedback(submit,context.withdrawing?"Withdrawing…":context.requested?"Requesting…":"Cancelling…",context.withdrawing?"Withdrawn":context.requested?"Requested":"Cancelled",!context.requested&&!context.withdrawing);
        const result=context.kind==="wfh"?await call("wfh/requests/"+encodeURIComponent(context.recordId)+"/cancel",{}):context.kind==="travel"?await call("travel/orders/"+encodeURIComponent(context.reference)+"/cancel",{}):context.withdrawing?await request(listPath+"/"+encodeURIComponent(context.reference)+"/withdraw-cancellation?request_id="+encodeURIComponent(context.requestId),{}):await request(listPath+"/"+encodeURIComponent(context.reference)+"/cancel",{expected_status:context.status});
        if(!isCurrent(context.owner,context.token))return;
        await feedback.success();
        if(!isCurrent(context.owner,context.token))return;
        feedback.reset();closeLeaveCancellation(true);
        if(context.kind==="travel"||context.kind==="wfh"){context.onDone?.(result);notify(context.kind==="wfh"?"WFH filing cancelled.":"Travel Order cancelled.");}
        else{if(dialog.open)dialog.close();notify(context.withdrawing?"Cancellation request withdrawn.":result?.cancellation_requested?"Cancellation requested.":"Leave application cancelled.");void load();}
      }catch(e){if(isCurrent(context.owner,context.token))error("leave-cancel-error",e.message);}
      finally{feedback?.reset();submit.disabled=back.disabled=false;if(context.owner===identity()){writing=false;setBusy(false);}}
    });
  }
  function closeLeaveDefer(force=false){
    if(!admin||(!force&&writing))return;
    const context=deferContext;deferContext=null;
    const modal=$("leave-defer-dialog");
    if(modal.open)modal.close();
    if(!force&&context?.trigger?.isConnected&&dialog.open)context.trigger.focus({preventScroll:true});
    syncOutcomeActions();
  }
  function resetDeferChoice(){
    if(!admin)return;
    closeLeaveDefer(true);
    $("leave-defer-row").hidden=!selected?.can_defer;
     $("leave-defer-start").textContent="Defer leave";
    error("leave-defer-error","");
  }
  function syncOutcomeActions(){
    if(!admin)return;
    for(const id of ["leave-outcome-confirm","leave-outcome-cancel","leave-outcome-decline"])
      $(id).disabled=busy||!!deferContext||!$("leave-outcome-verified").checked||(id==="leave-outcome-confirm"&&(selected?.vawc_accounting_pending||!sickAdjustmentValid()||!maternityOutcomeReady("confirm_utilization")||!paternityOutcomeReady()||!splReviewReady()))||(id==="leave-outcome-cancel"&&!maternityOutcomeReady("approve_cancellation"));
    $("leave-defer-start").disabled=busy||!!deferContext||!selected?.can_defer;
    updateReviewActions();
  }
  if(admin){
    const deferModal=$("leave-defer-dialog"),deferBack=$("leave-defer-back"),deferSubmit=$("leave-defer-confirm");
    const reason=$("leave-return-reason");
    const openDeferOrReturn=(event)=>{
      const returning=event.currentTarget.id==="leave-return-button";
      if(busy||writing||archiveBusy||!(returning?availableReviewAction("return"):selected?.can_defer)||!identity()||!dialog.open||deferModal.open)return;
      deferContext={owner:identity(),token:generation,reference:selected.reference,trigger:event.currentTarget,returning};
      deferModal.dataset.action=returning?"return":"defer";
      text("leave-defer-heading",returning?"Return application?":"Defer leave?");
      text("leave-defer-description",returning?"Return this application to the employee for correction.":"Confirm that the approved leave was not utilized. No leave credits will be deducted.");
      $("leave-return-reason-field").hidden=!returning;
      reason.value="";reason.disabled=false;
      deferBack.textContent=returning?"Cancel":"Keep filing";
      deferSubmit.textContent=returning?"Return":"Defer leave";
      text("leave-defer-reference",selected.reference);
      error("leave-defer-error","");
      deferBack.disabled=false;deferSubmit.disabled=returning;
      if(!returning)$("leave-outcome-verified").checked=false;
      deferModal.showModal();syncOutcomeActions();
      deferBack.focus({preventScroll:true});
    };
    $("leave-defer-start").addEventListener("click",openDeferOrReturn);
    $("leave-return-button").addEventListener("click",openDeferOrReturn);
    reason.addEventListener("input",()=>{if(deferContext?.returning&&!writing)deferSubmit.disabled=!reason.value.trim();});
    deferBack.addEventListener("click",()=>closeLeaveDefer());
    deferModal.addEventListener("cancel",e=>{e.preventDefault();closeLeaveDefer();});
    deferModal.addEventListener("click",e=>{
      if(e.target===deferModal){const r=deferModal.getBoundingClientRect();if(e.clientX<r.left||e.clientX>r.right||e.clientY<r.top||e.clientY>r.bottom)closeLeaveDefer();}
    });
    deferSubmit.addEventListener("click",async()=>{
      const context=deferContext;
      if(busy||!context||!deferModal.open||!isCurrent(context.owner,context.token)||selected?.reference!==context.reference||!(context.returning?availableReviewAction("return"):selected?.can_defer))return;
      const note=context.returning?reason.value.trim():"HR confirmed the original leave was not utilized.";
      if(context.returning&&!note)return;
      const feedback=beginActionFeedback(deferSubmit,context.returning?"Returning…":"Deferring…",context.returning?"Returned":"Deferred",false,true);
      writing=true;setBusy(true);deferSubmit.disabled=deferBack.disabled=reason.disabled=true;error("leave-defer-error","");
      try{
        await request(listPath+"/"+encodeURIComponent(context.reference)+"/review",context.returning?{action:"return",note}:{action:"defer_leave",utilization_verified:true,note});
        if(!isCurrent(context.owner,context.token))return;
        await feedback.success();
        if(!isCurrent(context.owner,context.token))return;
        feedback.reset();closeLeaveDefer(true);dialog.close();notify(context.returning?"Leave application returned.":"Leave deferred. No credits deducted.");void load();
      }catch(e){if(isCurrent(context.owner,context.token))error("leave-defer-error",e.message);}
      finally{
        feedback.reset();deferBack.disabled=reason.disabled=false;deferSubmit.disabled=!!(context.returning&&!reason.value.trim());
        if(context.owner===identity()){writing=false;setBusy(false);syncOutcomeActions();}
      }
    });
    $("leave-outcome-verified").addEventListener("change",syncOutcomeActions);
    for(const [id,action] of [["leave-outcome-confirm","confirm_utilization"],["leave-outcome-cancel","approve_cancellation"],["leave-outcome-decline","decline_cancellation"]]){
      $(id).addEventListener("click",async()=>{
        if(busy||deferContext||!selected||!$("leave-outcome-verified").checked||!maternityOutcomeReady(action)||(action==="confirm_utilization"&&(!sickAdjustmentValid()||!paternityOutcomeReady()||!splReviewReady())))return;
        const owner=identity(),token=generation,ref=selected.reference,button=$(id);
        const feedback=beginActionFeedback(button,"Recording…","Recorded",false,true);
        const correction=selected.maternity_case&&action==="approve_cancellation";
        const paid=selected.maternity_case&&action==="confirm_utilization"&&!!maternityOutcome?.charge;
        const payload={action,utilization_verified:true,supporting_documents_verified:action==="confirm_utilization"&&!!selected.document_requirements?.length&&!selected.supporting_documents_recorded,
          note:correction?maternityOutcome.reason.input.value.trim():"",
          ...(correction?{signed_decision_verified:true}:{}),
          ...(paid?{maternity_credit_days:Number(maternityOutcome.charge.input.value),authorized_unpaid_days:Number(maternityOutcome.unpaid.input.value)}:action==="confirm_utilization"&&["Paternity Leave","Solo Parent Leave","10-Day VAWC Leave","Rehabilitation Privilege","Special Leave Benefits for Women"].includes(selected.leave_type)?{actual_dates:paternityActual.boxes.filter(b=>b.checked).map(b=>b.value)}:action==="confirm_utilization"?sickExceptionPayload():{})};
        if(action==="confirm_utilization"&&selected.leave_type==="10-Day VAWC Leave")payload.vawc_reallocated_basic_dates=vawcOutcomeAllocation(selected,payload.actual_dates).shifted;
        writing=true;setBusy(true);error("leave-outcome-error","");
        try{
          await request(listPath+"/"+encodeURIComponent(ref)+"/review",payload);
          if(!isCurrent(owner,token))return;
          await feedback.success();
          if(!isCurrent(owner,token))return;
          feedback.reset();dialog.close();notify(action==="confirm_utilization"?"Utilization confirmed. Applicable credits updated.":"Cancellation decision recorded.");void load();
        }catch(e){if(isCurrent(owner,token))error("leave-outcome-error",e.message+(e.message?.startsWith("Attendance evidence conflicts")?" Reopen the filing to refresh attendance evidence.":""));}
        finally{feedback.reset();if(owner===identity()){writing=false;setBusy(false);syncOutcomeActions();}}
      });
    }
  }
  function close(){if(!busy&&dialog.open)dialog.close()}
  $("leave-close").addEventListener("click",close);
  dialog.addEventListener("cancel",e=>{if(busy)e.preventDefault()});
  dialog.addEventListener("click",e=>{if(e.target===dialog){const r=dialog.getBoundingClientRect();if(e.clientX<r.left||e.clientX>r.right||e.clientY<r.top||e.clientY>r.bottom)close()}});
  dialog.addEventListener("close",()=>{if(dialog.open)return;clearMaternitySelects();maternityDraft=null;maternityOutcome=null;closeLeaveDefer(true);closeReviewCreditTooltip();closeLeavePreview();selected=null;sickAdjustment=null;$("leave-review-history").replaceChildren();$("leave-review-history").hidden=true;if(admin){resetLeaveReason();$("leave-certification-verified").checked=false;updateReviewActions()}});
  dialog.querySelectorAll("[data-leave-action]").forEach(b=>b.addEventListener("click",async()=>{
    if(busy||!selected)return;
    const action=b.dataset.leaveAction,owner=identity(),token=generation,ref=selected.reference;
    if(action==="void"){
      const filing=selected;
      if(admin||!owner||!dialog.open||b.hidden||b.disabled||!filing.can_request_void||filing.archived||rows.find(r=>r.reference===ref)?.archived||printLoading||downloadLoading)return;
      FilingVoid.requestDialog("leave",filing,call,()=>{
        if(!isCurrent(owner,token))return;
        if(dialog.open&&selected?.reference===ref)dialog.close();
        notify("Void requested.");void load();
      });
      return;
    }
    if(action==="cancel"){
      if(admin||!(selected.can_cancel||selected.can_withdraw_cancellation)||selected.archived)return;
      openLeaveCancellation(selected,b);
      return;
    }
    if(!admin||action==="return"||!availableReviewAction(action)||(action==="record_approved"&&!sickAdjustmentValid()))return;
    const checked=$("leave-certification-verified").checked;
    if(action==="record_approved"&&!splReviewReady()){error("leave-review-error","Resolve the leave credit or calendar verification issue before approval.");return;}
    if(action==="record_approved"&&!approvalAttendanceClear()){error("leave-review-error","Verify conflicting attendance or return the application for correction.");return;}
    if(action==="record_approved"&&!paternityReady()){error("leave-review-error","Resolve the delivery record or leave-day conflict before approval.");return;}
    if(action==="record_approved"&&!vawcReady()){error("leave-review-error","Verify the basic entitlement and select the authorized extension pay treatment.");return;}
    if(action==="record_approved"&&!maternityReady()){error("leave-review-error","Complete maternity entitlement verification.");return;}
    if(action.startsWith("record_")&&!checked){
      error("leave-review-error","Confirm the final decision on the signed physical form first.");return;
    }
    // Approve records the verified signed decision; Return has its own modal.
    if(reasonActions.has(action)&&reasonAction!==action){
      animateFilingChange($("leave-review-actions"),()=>{
        reasonAction=action;
        $("leave-reason-field").hidden=true;
        $("leave-review-note").value="";
        syncReviewChoice();updateReviewActions();error("leave-review-error","");
      });
      return;
    }
    const payload={action,note:"",
      signed_decision_verified:action.startsWith("record_")&&checked,
      supporting_documents_verified:action==="record_approved"&&checked&&!!selected.document_requirements?.length,
      utilization_verified:action==="record_approved"&&checked&&!!selected.can_approve_and_complete,
      ...(action==="record_approved"&&selected.can_approve_and_complete?sickExceptionPayload():{}),
      ...(action==="record_approved"&&selected.maternity_case?{maternity:maternityPayload()}: {}),
      ...(action==="record_approved"&&selected.leave_type==="Adoption Leave"?{adoption:adoptionPayload()}:{}),
      ...(action==="record_approved"&&selected.leave_type==="10-Day VAWC Leave"&&selected.vawc_review?.extension_dates?.length?{vawc_extension_pay:vawcDraft.pay.input.value,...(vawcDraft.pay.input.value==="mixed"?{vawc_extension_treatments:Object.fromEntries(Object.entries(vawcDraft.allocation).map(([day,f])=>[day,f.input.value]))}:{})}:{}),
      };
 
    const copy={return:["Returning…","Returned"],record_approved:selected.can_approve_and_complete?["Completing…","Completed"]:["Approving…","Approved"],record_disapproved:["Disapproving…","Disapproved"]}[action]||["Saving…","Saved"];
    error("leave-review-error","");
    const feedback=beginActionFeedback(b,copy[0],copy[1],["return","record_disapproved"].includes(action),true);
    writing=true;setBusy(true);
    try{
      const saved=await request(listPath+"/"+encodeURIComponent(ref)+(admin?"/review":"/cancel"),payload);
      if(!isCurrent(owner,token))return;
      await feedback.success();
      if(!isCurrent(owner,token))return;
      feedback.reset();
      dialog.close();notify(action==="record_approved"?(saved?.utilization_confirmed?"Leave completed. Applicable balances updated.":"Leave approval recorded."):action==="record_disapproved"?"Leave disapproval recorded.":"Leave application returned.");void load();
    }catch(e){if(isCurrent(owner,token))error("leave-review-error",e.message+(e.message?.startsWith("Attendance evidence conflicts")?" Reopen the filing to refresh attendance evidence.":""))}
    finally{feedback.reset();if(owner===identity()){writing=false;setBusy(false)}}
  }));
  if(admin){
    const reportDialog=$("leave-report-dialog"),reportForm=$("leave-report-form"),reportPreview=$("leave-report-preview");
    const startInput=$("leave-report-start"),endInput=$("leave-report-end"),reportStage=$("leave-report-stage"),reportPages=$("leave-report-pages");
    const printButton=$("leave-report-print"),downloadButton=$("leave-report-download"),loading=$("leave-report-loading"),zoomBar=$("leave-report-preview-zoom");
    let reportEpoch=0,reportData=null,reportRange=null,reportScale=.75,reportFit=.75,reportPrinting=false,reportFrame=null,reportAbort=null;
    function reportControls(){
      const ready=!!reportData&&reportPreview.open;
      printButton.disabled=downloadButton.disabled=!ready||reportPrinting;
      printButton.setAttribute("aria-busy",String(reportPrinting));
      for(const id of ["leave-report-zoom-in","leave-report-zoom-out","leave-report-zoom-fit"])$(id).disabled=!ready;
    }
    function reportError(message){
      const node=$("leave-report-preview-error");node.textContent=message||"";node.hidden=!message;
    }
    function clearReport(){
      reportEpoch++;reportAbort?.abort();reportAbort=null;reportData=null;reportRange=null;reportPrinting=false;
      reportFrame?.remove();reportFrame=null;reportPages.replaceChildren();reportPages.hidden=true;zoomBar.hidden=true;
      reportControls();
    }
    function closeReportSettings(){closePickers();if(reportDialog.open)reportDialog.close();}
    resetReport=()=>{closeReportSettings();if(reportPreview.open)reportPreview.close();clearReport();};
    function updateReportRange(){
      if(startInput.value&&endInput.value&&endInput.value<startInput.value)endInput.value="";
      endInput.min=startInput.value||"2000-01-01";
      startInput.max=endInput.max;
      dateControl?.refresh();
    }
    for(const input of [startInput,endInput])input.addEventListener("change",updateReportRange);
    $("leave-report-open").addEventListener("click",()=>{
      if(busy||archiveBusy||!identity())return;
      const today=localReportDay(),month=today.slice(0,7);
      startInput.min="2000-01-01";startInput.max=endInput.max=today;startInput.value=month+"-01";endInput.value=today;
      updateReportRange();error("leave-report-error","");reportDialog.showModal();
    });
    for(const id of ["leave-report-close","leave-report-x"])$(id).addEventListener("click",closeReportSettings);
    reportDialog.addEventListener("close",closePickers);
    reportDialog.addEventListener("cancel",e=>{e.preventDefault();closeReportSettings();});
    function closePreview(){if(reportPreview.open)reportPreview.close();clearReport();}
    $("leave-report-preview-close").addEventListener("click",closePreview);
    reportPreview.addEventListener("close",()=>{if(!reportPreview.open)clearReport();});
    reportPreview.addEventListener("cancel",e=>{e.preventDefault();closePreview();});
    function applyReportZoom(){
      if(!reportData||!reportPreview.open)return;
      if(reportScale===null){
        const style=getComputedStyle(reportStage),px=v=>parseFloat(v)||0;
        const w=reportStage.clientWidth-px(style.paddingLeft)-px(style.paddingRight),h=reportStage.clientHeight-px(style.paddingTop)-px(style.paddingBottom);
        if(w>0&&h>0)reportFit=Math.max(.12,Math.min(w/816,h/1248,1));
      }
      const scale=reportScale??reportFit;
      for(const img of reportPages.children){img.style.width=Math.round(816*scale)+"px";img.style.height=Math.round(1248*scale)+"px";}
      $("leave-report-zoom-value").textContent=Math.round(scale*100)+"%";
      $("leave-report-zoom-fit").setAttribute("aria-pressed",String(reportScale===null));
    }
    $("leave-report-zoom-out").addEventListener("click",()=>{reportScale=Math.max(.12,(reportScale??reportFit)-.15);applyReportZoom();});
    $("leave-report-zoom-in").addEventListener("click",()=>{reportScale=Math.min(2,(reportScale??reportFit)+.15);applyReportZoom();});
    $("leave-report-zoom-fit").addEventListener("click",()=>{reportScale=null;applyReportZoom();});
    if(typeof ResizeObserver!=="undefined")new ResizeObserver(()=>{if(reportScale===null)applyReportZoom();}).observe(reportStage);
    async function loadReport(start,end){
      clearReport();const epoch=reportEpoch,owner=identity();
      reportRange={start,end};reportScale=.75;reportFit=.75;
      text("leave-report-period",conflictDateRange(start,end)+(start.slice(0,4)===end.slice(0,4)?", "+start.slice(0,4):""));
      text("leave-report-page-count","—");reportError("");$("leave-report-retry").hidden=true;
      loading.replaceChildren(document.createElement("span"),document.createTextNode("Preparing document…"));loading.hidden=false;
      reportPreview.classList.add("is-loading");if(!reportPreview.open)reportPreview.showModal();
      reportControls();reportAbort=new AbortController();
      try{
        const data=await api("/api/leave/adjustment-report?"+new URLSearchParams({start,end,preview:"true"}),{cache:"no-store",signal:reportAbort.signal});
        if(epoch!==reportEpoch||owner!==identity()||!reportPreview.open)return;
        if(!Array.isArray(data.previews)||!data.previews.length||!data.pdf||!data.version)throw Error("The report could not be prepared.");
        reportData=data;
        const pages=data.previews.map((page,i)=>{const img=document.createElement("img");img.alt="Report page "+(i+1);img.src="data:image/png;base64,"+page;return img;});
        reportPages.replaceChildren(...pages);reportPages.hidden=false;loading.hidden=true;zoomBar.hidden=false;
        reportPreview.classList.remove("is-loading");text("leave-report-page-count",String(pages.length));
        reportStage.scrollTop=reportStage.scrollLeft=0;applyReportZoom();requestAnimationFrame(applyReportZoom);
      }catch(e){
        if(epoch===reportEpoch&&reportPreview.open){reportPreview.classList.remove("is-loading");loading.textContent="Document preview unavailable";reportError(e.message);$("leave-report-retry").hidden=false;}
      }finally{if(epoch===reportEpoch){reportAbort=null;reportControls();}}
    }
    captureReportLocation=()=>reportPreview.open&&reportRange?{step:"preview",...reportRange,scale:reportScale,scroll:reportStage.scrollTop}:reportDialog.open?{step:"form",start:startInput.value,end:endInput.value}:null;
    restoreReportLocation=async saved=>{
      if(!saved||!identity())return;
      const today=localReportDay(),valid=value=>typeof value==="string"&&/^\d{4}-\d{2}-\d{2}$/.test(value)&&Number.isFinite(Date.parse(value));
      if(saved.step==="preview"&&valid(saved.start)&&valid(saved.end)&&saved.start<=saved.end&&saved.end<=today&&(Date.parse(saved.end)-Date.parse(saved.start))/86400000<=366){
        await loadReport(saved.start,saved.end);
        if(reportPreview.open&&reportData){
          if(saved.scale===null||Number.isFinite(saved.scale)){reportScale=saved.scale===null?null:Math.max(.12,Math.min(2,saved.scale));applyReportZoom();}
          reportStage.scrollTop=Number.isFinite(saved.scroll)?Math.max(0,saved.scroll):0;
        }
      }else if(saved.step==="form"){
        startInput.min="2000-01-01";startInput.max=endInput.max=today;
        startInput.value=valid(saved.start)?saved.start:"";endInput.value=valid(saved.end)?saved.end:"";
        updateReportRange();error("leave-report-error","");reportDialog.showModal();
      }
    };
    $("leave-report-retry").addEventListener("click",()=>{if(reportRange)void loadReport(reportRange.start,reportRange.end);});
    reportForm.addEventListener("submit",e=>{
      e.preventDefault();if(!identity())return;
      const start=startInput.value,end=endInput.value;
      if(!start||!end||end<start||(Date.parse(end)-Date.parse(start))/86400000>366){
        error("leave-report-error","Select a valid reporting period of up to 367 days.");return;
      }
      closeReportSettings();void loadReport(start,end);
    });
    downloadButton.addEventListener("click",()=>{
      if(!reportData||!identity()||reportPrinting)return;
      const bytes=Uint8Array.from(atob(reportData.pdf),ch=>ch.charCodeAt(0)),url=URL.createObjectURL(new Blob([bytes],{type:"application/pdf"}));
      const a=document.createElement("a");a.href=url;a.download=reportData.filename||"Leave Adjustment Report.pdf";document.body.append(a);a.click();a.remove();setTimeout(()=>URL.revokeObjectURL(url),1000);
    });
    printButton.addEventListener("click",async()=>{
      if(!reportData||!reportRange||reportPrinting||!identity())return;
      const epoch=reportEpoch,owner=identity(),version=reportData.version;
      reportPrinting=true;reportControls();reportError("");
      try{
        const fresh=await api("/api/leave/adjustment-report?"+new URLSearchParams({...reportRange,print_ready:"true",version}),{cache:"no-store"});
        if(epoch!==reportEpoch||owner!==identity()||!reportPreview.open)return;
        if(fresh.version!==version||fresh.previews?.length!==reportData.previews.length)throw Error("The report changed. Reopen the preview before printing.");
        const frame=document.createElement("iframe");reportFrame=frame;frame.className="aja-print-frame";frame.title="Printable leave adjustment report";frame.setAttribute("aria-hidden","true");frame.tabIndex=-1;document.body.append(frame);
        const doc=frame.contentDocument;doc.open();
        doc.write('<!doctype html><html><head><meta charset="utf-8"><title>Leave Adjustment Report</title><style>@page{size:215.9mm 330.2mm;margin:0}html,body{margin:0;padding:0;width:215.9mm;background:#fff}img{display:block;width:215.9mm;height:330.2mm;object-fit:contain;break-inside:avoid;break-after:page;page-break-after:always}img:last-child{break-after:auto;page-break-after:auto}</style></head><body></body></html>');doc.close();
        const images=fresh.previews.map(page=>{const img=doc.createElement("img");img.src="data:image/png;base64,"+page;doc.body.append(img);return img;});
        await Promise.all(images.map(img=>img.decode()));
        if(epoch!==reportEpoch||owner!==identity()||!reportPreview.open)return;
        frame.contentWindow.focus();frame.contentWindow.print();
      }catch(e){if(epoch===reportEpoch&&reportPreview.open)reportError(e.message);}
      finally{if(epoch===reportEpoch){reportFrame?.remove();reportFrame=null;reportPrinting=false;reportControls();}}
    });
  }
  $("leave-filter-form").addEventListener("submit",e=>e.preventDefault());
  $("leave-search").addEventListener("input",render);$("leave-filter").addEventListener("change",render);
  window.NcscLeave={
    busy:()=>writing||creditPageBusy(),
    refreshSharedPickers:refreshPickers,
    closeSharedPickers:closePickers,
    cancelTravel:(row,trigger,onDone)=>openLeaveCancellation(row,trigger,"travel",onDone),
    cancelWFH:(row,trigger,onDone)=>openLeaveCancellation(row,trigger,"wfh",onDone),
    reset,
    captureNavigation:()=>({archived:showArchived,search:$("leave-search").value,filter:$("leave-filter").value,
      credit:captureCreditLocation(),report:captureReportLocation(),reference:dialog.open?requestedLeaveReference:null}),
    async enter(page,before=false,restored=null){
      closePickers();closeActionMenu();
      if(admin&&(before||page!=="leave-management")){resetReport();resetCreditPage();}
      if(before||!["leave-history","leave-management"].includes(page)){if(!archiveBusy){showArchived=false;leaveSelection?.reset();}if(!writing){closeLeaveCancellation(true);closeLeaveDefer(true);}closeLeavePreview();generation++;if(!writing){setBusy(false);if(dialog.open)dialog.close();}}
      if(before||!["leave","leave-history","leave-management"].includes(page))return;
      if(page==="leave"&&form){quoteKey="";void loadEmployeeCredits();void loadAdoptionCases();const user=identity();if(user){text("leave-employee-name",user.name);text("leave-avatar",user.name?.split(",").map(part=>part.trim()[0]||"").join("").toUpperCase());text("leave-employee-position",user.position);text("leave-employee-department",user.department);}refreshForm();}
      else if(page==="leave-history"||page==="leave-management"){
        if(!restored){void load();return;}
        const owner=identity();
        if(admin)showArchived=restored.archived===true;
        $("leave-search").value=typeof restored.search==="string"?restored.search.slice(0,300):"";
        const filter=$("leave-filter");if([...filter.options].some(o=>o.value===restored.filter))filter.value=restored.filter;
        refreshPickers();
        await load();
        if(owner!==identity()||activePage()!==page)return;
        if(admin&&restored.credit)await restoreCreditLocation(restored.credit);
        else if(admin&&restored.report)await restoreReportLocation(restored.report);
        else if(typeof restored.reference==="string"&&rows.some(row=>row.reference===restored.reference))await open(restored.reference,false);
      }
    }
  };
  if(form){
    updateOptions();
    enhanceSelect(form.elements.leave_type);
    enhanceSelect($("leave-maternity-entitlement"));
    enhanceSelect($("leave-adoption-case"));
    enhanceSelect($("leave-paternity-delivery"));
    enhanceSelect($("leave-paternity-spouse"));
    enhanceChoice($("leave-paternity-arrangement"),()=>"segments");
    enhanceChoice($("leave-solo-parent-arrangement"),()=>"segments");
     enhanceChoice($("leave-calamity-arrangement"),()=>"segments");
    enhanceSelect($("leave-allocation-days"));
    enhanceChoice(form.elements.session,()=>"segments");
    enhanceChoice(form.elements.commutation,()=>"radio");
    enhanceChoice(form.elements.detail_option,()=>form.elements.leave_type.value==="Study Leave"?"radio-stack":"radio");
    dateControl=enhanceDates();refreshForm();
  }
  enhanceSelect($("leave-filter"));
  leaveSelection=createAjaArchiveSelection({host:rowsNode,archived:()=>showArchived,busy:()=>busy||archiveBusy,reference:row=>row.dataset.leaveReference,restore:refs=>changeSelectedLeave(refs,false),archive:refs=>changeSelectedLeave(refs,true),eligible:ref=>rows.some(r=>r.reference===ref&&!r.archived&&r.can_archive)});
  window.addEventListener("resize",()=>{closePickers();closeActionMenu();});
  $("leave-list-panel").querySelector(".table-wrap").addEventListener("scroll",()=>{closePickers();closeActionMenu();},{passive:true});
  form?.querySelector(".aja-form-body").addEventListener("scroll",()=>pickerControls.forEach(c=>c.close()),{passive:true});
})();
