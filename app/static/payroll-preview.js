(() => {
"use strict";
const q=id=>document.getElementById(id),form=q("payroll-preview-form"),importDialog=q("payroll-import-dialog");
const menu=q("payroll-action-menu"),tabs=q("payroll-type-tabs"),carousel=q("payroll-history-cards"),jump=q("payroll-jump-select"),yearSelect=q("payroll-year-select");
const jumpControl=initializeDirectorySelect({selectId:"payroll-jump-select",prefix:"payroll-jump",labelId:"payroll-jump-label",fallback:"Go to month"});
const yearControl=initializeDirectorySelect({selectId:"payroll-year-select",prefix:"payroll-year",labelId:"payroll-year-label",fallback:"Year"});
let selectedYear="";
let generation=0,pending=null,archiveGeneration=0,archivePending=null,activeFeedback=null,history=[],filter="all",menuTrigger=null,menuItem=null,indicatorFrame=0;
const node=(tag,text,cls)=>{const el=document.createElement(tag);if(text!=null)el.textContent=text;if(cls)el.className=cls;return el;};
const fmt=value=>Number(value).toLocaleString("en-PH",{style:"currency",currency:"PHP"});
const monthLabel=month=>attendanceMonthFull.format(new Date(month+"-01T00:00:00Z"));
const allowed=()=>currentPage==="payroll"&&session?.role==="admin"&&session?.payroll_access;
const fileUrl=item=>"/api/payroll/history/"+encodeURIComponent(item.id)+"/file";
function closeMenu(focus=false){
  if(menu.matches(":popover-open"))menu.hidePopover();
  if(menuTrigger){menuTrigger.setAttribute("aria-expanded","false");if(focus&&menuTrigger.isConnected)menuTrigger.focus({preventScroll:true});}
  menuTrigger=null;menuItem=null;
}
function openMenu(trigger,item){
  if(!allowed())return;
  if(menuTrigger===trigger){closeMenu(true);return;}
  closeMenu();menuTrigger=trigger;menuItem=item;q("payroll-menu-review").hidden=Boolean(item.special);menu.showPopover();positionDirectoryActionMenu(trigger,menu);trigger.setAttribute("aria-expanded","true");q(item.special?"payroll-menu-download":"payroll-menu-review").focus({preventScroll:true});
}
function download(item){const a=node("a");a.href=fileUrl(item);a.download="";document.body.append(a);a.click();a.remove();}
function queueIndicator(){if(!indicatorFrame)indicatorFrame=requestAnimationFrame(()=>{indicatorFrame=0;positionProfileTabIndicator(tabs);});}
if(typeof ResizeObserver==="function"){const observer=new ResizeObserver(queueIndicator);observer.observe(tabs);for(const b of tabs.querySelectorAll("button"))observer.observe(b);}
function clearFeedback(){activeFeedback?.reset();activeFeedback=null;q("payroll-preview-submit").disabled=false;q("payroll-preview-submit").removeAttribute("aria-busy");}
function cancelPreview(){generation++;pending?.abort();pending=null;clearFeedback();}
function closeJump(){jumpControl?.close();yearControl?.close();}
function refreshYears(){
  const years=[...new Set(history.map(item=>item.month.slice(0,4)))].sort((a,b)=>b.localeCompare(a));
  if(!years.includes(selectedYear))selectedYear=years[0]||"";
  yearSelect.replaceChildren(...(years.length?years.map(year=>new Option(year,year)):[new Option("Year","")]));
  yearSelect.value=selectedYear;yearControl?.refresh();q("payroll-year-field").hidden=!years.length;
}
function archiveCards(){return [...carousel.querySelectorAll(".payroll-month-card")];}
function jumpToMonth(){
  const card=archiveCards().find(x=>x.dataset.sourceId===jump.value);if(!card)return;
  closeMenu();
  const top=card.getBoundingClientRect().top-carousel.getBoundingClientRect().top+carousel.scrollTop-12;
  const reduced=matchMedia("(prefers-reduced-motion: reduce)").matches;
  carousel.scrollTo({top:Math.max(0,top),behavior:reduced?"instant":"smooth"});
  if(!reduced&&typeof card.animate==="function"){
    card.animate([{boxShadow:"0 0 0 2px #6393ce88,0 5px 15px #4d7fb824"},{boxShadow:"0 0 0 0 #6393ce00,0 3px 10px #4d7fb814"}],{duration:850,easing:"ease-out"});
  }
}
function refreshJump(items){
  closeJump();jump.replaceChildren(new Option("Go to month",""),...items.map(item=>new Option(monthLabel(item.month)+(item.special?" · Special":""),item.id)));
  jump.value="";jumpControl?.refresh();q("payroll-archive-toolbar").hidden=!items.length;
}
function clearPreview(){for(const id of ["payroll-summary","payroll-warnings","payroll-rows","payroll-detail-content"])q(id).replaceChildren();if(q("payroll-detail").open)q("payroll-detail").close();q("payroll-result").hidden=true;q("payroll-history").hidden=false;queueIndicator();}
function clearImport(){form.reset();setAttendanceMonth("payroll-month",currentMonth());q("payroll-file-name").textContent="No file selected";q("payroll-import-error").hidden=true;q("payroll-import-error").textContent="";}
function clearError(){q("payroll-error").hidden=true;q("payroll-error").replaceChildren();}
function reset(){
  cancelPreview();archiveGeneration++;archivePending?.abort();archivePending=null;closeMenu();closeJump();history=[];filter="all";selectedYear="";refreshYears();
  if(importDialog.open)importDialog.close();if(q("payroll-guide").open)q("payroll-guide").close();
  clearPreview();clearImport();clearError();q("payroll-history-cards").replaceChildren();refreshJump([]);q("payroll-history-count").textContent="";q("payroll-history-note").textContent="";
  for(const key of ["all","monthly","special"])q("payroll-"+key+"-count").textContent="0";
  updateTabs();q("payroll-history-refresh").disabled=false;q("payroll-history-refresh").removeAttribute("aria-busy");
}
function enter(){reset();void loadHistory();}
function updateTabs(){
  for(const b of tabs.querySelectorAll("[data-payroll-type]")){const selected=b.dataset.payrollType===filter;b.classList.toggle("active",selected);b.setAttribute("aria-pressed",String(selected));}
  queueIndicator();
}
function historyMessage(message){const empty=node("div",message,"payroll-empty-card");q("payroll-history-cards").replaceChildren(empty);refreshJump([]);}
function renderHistory(){
  closeMenu();closeJump();updateTabs();const grid=carousel;grid.replaceChildren();grid.scrollTop=0;
  refreshYears();const yearHistory=history.filter(x=>x.month.startsWith(selectedYear+"-"));
  const regular=yearHistory.filter(x=>!x.special),special=yearHistory.filter(x=>x.special);
  for(const [key,count] of [["all",yearHistory.length],["monthly",regular.length],["special",special.length]])q("payroll-"+key+"-count").textContent=String(count);
  const visible=filter==="monthly"?regular:filter==="special"?special:yearHistory;
  const periods=new Set(visible.map(x=>x.month)).size;q("payroll-history-count").textContent=periods+" "+(periods===1?"period":"periods");
  q("payroll-history-note").textContent=history.length?selectedYear+" payroll archive":"No archived source workbooks";
  if(!visible.length)historyMessage(history.length?"No matching payroll workbooks.":"No historical payroll workbooks available.");
  const years=new Map(),quarters=new Map(),quarterNames=["January–March","April–June","July–September","October–December"];
  const ordered=[...visible].sort((a,b)=>b.month.localeCompare(a.month)||a.id.localeCompare(b.id));
  for(const item of ordered){
    const year=item.month.slice(0,4),quarter=Math.ceil(Number(item.month.slice(5,7))/3),key=year+"-"+quarter;
    if(!years.has(year)){
      const section=node("section",null,"payroll-year"),heading=node("header",null,"sr-only"),groups=node("div",null,"payroll-quarter-grid");
      const count=new Set(ordered.filter(x=>x.month.startsWith(year+"-")).map(x=>x.month)).size;
      section.dataset.complete=String(count===12&&ordered.filter(x=>x.month.startsWith(year+"-")).length===12);
      heading.append(node("h3",year),node("span",count+" "+(count===1?"period":"periods")));
      section.append(heading,groups);grid.append(section);years.set(year,groups);
    }
    if(!quarters.has(key)){
      const section=node("section",null,"payroll-quarter"),heading=node("header",null,"payroll-quarter-heading"),months=node("div",null,"payroll-quarter-months");
      section.setAttribute("aria-label",year+" quarter "+quarter);section.dataset.quarter=key;
      heading.append(node("h4","Quarter "+quarter),node("span",quarterNames[quarter-1]));
      section.append(heading,months);years.get(year).append(section);quarters.set(key,months);
    }
    const period=monthLabel(item.month),card=node("article",null,"payroll-month-card");
    card.dataset.sourceId=item.id;card.dataset.special=String(item.special);
    const glass=node("div",null,"payroll-month-glass");glass.setAttribute("aria-hidden","true");
    // Deterministic variations keep every month visually distinct across refreshes.
    let seed=2166136261;for(const char of item.id){seed=Math.imul(seed^char.charCodeAt(0),16777619)>>>0;}
    const random=()=>{seed=(Math.imul(seed,1664525)+1013904223)>>>0;return seed/4294967296;};
    // Closely related blue shades, varied brightness and reflection direction.
    const monthIndex=Number(item.month.slice(5,7))-1;
    card.style.setProperty("--glass-angle",String(115+monthIndex*11)+"deg");
    card.style.setProperty("--glass-hue",String(209+(monthIndex%3)*2));
    card.style.setProperty("--glass-depth",String(75+(monthIndex%4)*2)+"%");
    const pct=value=>value.toFixed(1)+"%";
    // Broad, separated organic light pools, including a restrained rose
    // accent and occasional white reflection. Vary their positions per file.
    const clamp=(value,min,max)=>Math.max(min,Math.min(max,value));
    const between=(min,max)=>min+random()*(max-min);
    const count=3+Math.floor(random()*2);
    const used=[];
    function samplePoint(kind){
      let best=null,bestDistance=-1;
      for(let attempt=0;attempt<128;attempt++){
        const gx=between(5,95),gy=between(5,95);
        const edge=Math.min(gx,gy,100-gx,100-gy);
        if(kind==="outer"&&edge>20)continue;
        if(kind==="inner"&&(edge<18||edge>44))continue;
        const distance=used.length?Math.min(...used.map(([x,y])=>Math.hypot(gx-x,gy-y))):100;
        if(distance>bestDistance){best=[gx,gy];bestDistance=distance;}
        if(distance>=30&&attempt>=3)break;
      }
      const point=best||(kind==="outer"?[between(5,15),between(12,88)]:[between(24,76),between(24,76)]);
      used.push(point);return point;
    }
    for(let i=0;i<count;i++){
      const kind=i===0?"outer":i===1?"inner":"any";
      const [gx,gy]=samplePoint(kind);
      const rose=i===2,reflection=i===3;
      const soft=i===1&&Math.hypot(gx-50,gy-50)<25;
      const glow=node("span",null,"payroll-glow"+(rose?" glow-rose":reflection?" glow-reflection":soft?" glow-soft":""));
      const size=Math.round(i===0?between(118,148):soft?between(98,120):rose?between(94,126):reflection?between(106,140):between(96,126));
      const ratio=between(.86,1.10);
      const opacity=rose?between(.32,.46):reflection?between(.52,.66):soft?between(.48,.60):between(.64,.78);
      glow.style.setProperty("--glow-x",pct(gx));
      glow.style.setProperty("--glow-y",pct(gy));
      glow.style.setProperty("--glow-w",size+"px");
      glow.style.setProperty("--glow-h",Math.round(size*ratio)+"px");
      glow.style.setProperty("--glow-opacity",opacity.toFixed(2));
      glow.style.setProperty("--glow-active",Math.min(rose?.52:.85,opacity+.08).toFixed(2));
      glow.style.setProperty("--glow-hue",String(Math.round(between(208,214))));
      glow.style.setProperty("--glow-light",pct(between(62,70)));
      glow.style.setProperty("--lobe-x",pct(between(34,44)));
      glow.style.setProperty("--lobe-y",pct(between(36,47)));
      glow.style.setProperty("--glow-angle",between(-30,30).toFixed(1)+"deg");
      glow.style.setProperty("--glow-scale-a",between(1.07,1.16).toFixed(2));
      glow.style.setProperty("--glow-scale-b",between(1.08,1.17).toFixed(2));
      glow.style.setProperty("--glow-duration",between(15,22).toFixed(2)+"s");
      const amplitude=soft?between(6,11):between(10,20);
      const angle=between(0,Math.PI*2),direction=random()<.5?-1:1;
      for(let step=1;step<=3;step++){
        const phase=angle+direction*step*Math.PI/2.3;
        glow.style.setProperty("--glow-x"+step,pct(clamp(gx+amplitude*Math.cos(phase),0,100)-gx));
        glow.style.setProperty("--glow-y"+step,pct(clamp(gy+amplitude*Math.sin(phase),0,100)-gy));
      }
      glass.append(glow);
    }
    const open=node("button",null,"payroll-month-open");open.type="button";open.setAttribute("aria-label",(item.special?"Actions for special payroll ":"Review payroll for ")+period);
    const icon=node("span",null,"payroll-month-icon");icon.setAttribute("aria-hidden","true");icon.innerHTML='<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"><rect x="3" y="5" width="18" height="16" rx="3"/><path d="M8 3v4m8-4v4M3 10h18M8 14h3m3 0h2m-8 3h3"/></svg>';
    const copy=node("span",null,"payroll-month-copy");copy.append(node("strong",period.replace(/\s+\d{4}$/,""),"payroll-month-name"),node("span",item.special?"Special payroll":"Monthly payroll","payroll-month-type"));open.append(icon,copy);
    const more=node("button",null,"profile-more");more.type="button";more.dataset.payrollSource=item.id;
    more.setAttribute("aria-haspopup","true");more.setAttribute("aria-expanded","false");more.setAttribute("aria-controls","payroll-action-menu");more.setAttribute("aria-label","Actions for "+period);
    more.innerHTML='<svg viewBox="0 0 24 24" fill="currentColor" aria-hidden="true"><circle cx="5" cy="12" r="1.8"/><circle cx="12" cy="12" r="1.8"/><circle cx="19" cy="12" r="1.8"/></svg>';
    more.addEventListener("click",()=>openMenu(more,item));
    open.addEventListener("click",()=>{if(!allowed())return;if(item.special)openMenu(more,item);else void reviewHistory(item,open);});
    card.append(glass,open,more);quarters.get(key).append(card);
  }
  refreshJump(ordered);
}
async function loadHistory(){
  const serial=++archiveGeneration,account=session;archivePending?.abort();const controller=new AbortController();archivePending=controller;
  const valid=()=>serial===archiveGeneration&&allowed()&&session===account;
  const refresh=q("payroll-history-refresh");refresh.disabled=true;refresh.setAttribute("aria-busy","true");
  clearError();
  try{const data=await api("/api/payroll/history",{signal:controller.signal});if(!valid())return;history=data.items;renderHistory();}
  catch(e){if(valid()&&e.name!=="AbortError"){if(!history.length)historyMessage("Historical payroll could not be loaded.");q("payroll-history-note").textContent="Refresh failed. "+e.message;q("payroll-error").replaceChildren(notice("Refresh failed. "+e.message));q("payroll-error").hidden=false;}}
  finally{if(serial===archiveGeneration){archivePending=null;refresh.disabled=false;refresh.removeAttribute("aria-busy");}}
}
function details(row){
  const holder=q("payroll-detail-content");holder.replaceChildren();
  holder.append(node("p",row.name+" · "+row.employee_no),node("p","Source row "+row.source_row+" · "+row.position,"registry-summary"));
  const grid=node("dl",null,"payroll-breakdown");
  const items=[["Basic salary",row.basic],["LWOP (source sign)",row.earnings[1]],["Adjusted salary (source)",row.earnings[2]],["RA",row.earnings[3]],["TA",row.earnings[4]],["PERA",row.earnings[5]],...row.deduction_items.map(x=>[x.label+" (column "+x.column+")",x.amount]),["Refund",row.refund],["Net salary",row.net],["First cutoff",row.first],["Second cutoff",row.second]];
  for(const [label,amount] of items)grid.append(node("dt",label),node("dd",fmt(amount)));
  holder.append(grid);for(const issue of row.issues)holder.append(notice(issue));q("payroll-detail").showModal();
}
function notice(message){const el=node("div",null,"import-message payroll-warning");el.append(node("span","i","notice-icon"),node("span",message));return el;}
function render(data){
  q("payroll-result-title").textContent=monthLabel(data.month)+" payroll";
  q("payroll-summary").textContent=data.rows.length+" employee(s) · "+data.review_count+" requiring review";
  const warnings=q("payroll-warnings");warnings.replaceChildren(node("p","Source period: "+(data.source_period||"Not found"),"registry-summary"));
  for(const issue of data.warnings)warnings.append(notice(issue));
  const tbody=q("payroll-rows");tbody.replaceChildren();
  for(const row of data.rows){
    const tr=node("tr"),employee=node("td",null,"employee-name-cell"),identity=node("div",null,"register-identity"),avatar=node("span",registerInitials(row.name),"name-avatar"),copy=node("span");avatar.setAttribute("aria-hidden","true");copy.append(node("strong",row.name),node("small",row.employee_no));identity.append(avatar,copy);employee.append(identity);tr.append(employee);
    for(const val of [row.sg??"—",row.step??"—",...["basic","gross","deductions","net","first","second"].map(k=>fmt(row[k]))])tr.append(node("td",String(val)));
    const action=node("td",null,"directory-action-cell"),button=node("button",row.issues.length?"Review":"View","button row-action admin-aja-review-action");button.type="button";button.dataset.actionKind=row.issues.length?"review":"view";button.addEventListener("click",()=>details(row));action.append(button);tr.append(action);tbody.append(tr);
  }
  closeMenu();q("payroll-history").hidden=true;q("payroll-result").hidden=false;q("payroll-close-result").focus({preventScroll:true});
}
form.addEventListener("submit",async event=>{
  event.preventDefault();if(!allowed())return;const payload=new FormData(form);
  cancelPreview();const serial=++generation,controller=new AbortController();pending=controller;q("payroll-import-error").hidden=true;
  const button=q("payroll-preview-submit");button.disabled=true;button.setAttribute("aria-busy","true");const feedback=beginActionFeedback(button,"Checking payroll…","Review ready");activeFeedback=feedback;
  try{const data=await api("/api/payroll/preview",{method:"POST",body:payload,signal:controller.signal});
    if(serial!==generation||!allowed())return;await feedback.success();if(serial!==generation||!allowed())return;pending=null;importDialog.close();render(data);
  }catch(e){if(serial===generation&&e.name!=="AbortError"){q("payroll-import-error").textContent=e.message;q("payroll-import-error").hidden=false;}}
  finally{feedback.reset();if(activeFeedback===feedback)activeFeedback=null;if(serial===generation){pending=null;clearFeedback();}}
});
async function reviewHistory(item,button){
  cancelPreview();clearError();closeMenu();const serial=++generation,controller=new AbortController();pending=controller;const account=session;
  button.disabled=true;button.setAttribute("aria-busy","true");
  try{const data=await api("/api/payroll/history/"+encodeURIComponent(item.id)+"/preview",{signal:controller.signal});
    if(serial===generation&&allowed()&&session===account)render(data);
  }catch(e){if(serial===generation&&e.name!=="AbortError"){q("payroll-error").replaceChildren(notice(e.message));q("payroll-error").hidden=false;}}
  finally{button.disabled=false;button.removeAttribute("aria-busy");if(serial===generation)pending=null;}
}
q("payroll-import-open").addEventListener("click",()=>{if(!allowed())return;cancelPreview();clearImport();closeMenu();importDialog.showModal();});
for(const id of ["payroll-import-close","payroll-clear"])q(id).addEventListener("click",()=>importDialog.close());
importDialog.addEventListener("close",()=>{if(pending&&activeFeedback)cancelPreview();});
q("payroll-file-trigger").addEventListener("click",()=>q("payroll-file").click());
q("payroll-file").addEventListener("change",()=>{q("payroll-file-name").textContent=q("payroll-file").files[0]?.name||"No file selected";q("payroll-import-error").hidden=true;});
for(const id of ["payroll-detail-close","payroll-detail-back"])q(id).addEventListener("click",()=>q("payroll-detail").close());
q("payroll-guide-open").addEventListener("click",()=>{if(allowed()){closeMenu();q("payroll-guide").showModal();}});
for(const id of ["payroll-guide-close","payroll-guide-back"])q(id).addEventListener("click",()=>q("payroll-guide").close());
q("payroll-close-result").addEventListener("click",()=>{cancelPreview();clearPreview();q("payroll-import-open").focus({preventScroll:true});});
q("payroll-history-refresh").addEventListener("click",loadHistory);
tabs.addEventListener("click",e=>{const b=e.target.closest("[data-payroll-type]");if(b&&allowed()){cancelPreview();clearError();filter=b.dataset.payrollType;renderHistory();}});
q("payroll-menu-review").addEventListener("click",()=>{const item=menuItem,trigger=menuTrigger;closeMenu(true);if(item&&!item.special&&trigger&&allowed())void reviewHistory(item,trigger);});
q("payroll-menu-download").addEventListener("click",()=>{const item=menuItem;closeMenu(true);if(item&&allowed())download(item);});
document.addEventListener("pointerdown",e=>{if(menuTrigger&&!menu.contains(e.target)&&!menuTrigger.contains(e.target))closeMenu();});
document.addEventListener("keydown",e=>{if(e.key==="Escape"&&menuTrigger){e.preventDefault();closeMenu(true);}});
window.addEventListener("resize",()=>{closeMenu();closeJump();queueIndicator();});
carousel.addEventListener("scroll",()=>closeMenu(),{passive:true});
jump.addEventListener("change",jumpToMonth);
yearSelect.addEventListener("change",()=>{if(!allowed())return;cancelPreview();clearError();selectedYear=yearSelect.value;renderHistory();});
window.NcscPayroll={enter,reset};
})();