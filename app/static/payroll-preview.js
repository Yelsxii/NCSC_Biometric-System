(() => {
"use strict";
const q=id=>document.getElementById(id),form=q("payroll-preview-form"),importDialog=q("payroll-import-dialog");
const menu=q("payroll-action-menu"),tabs=q("payroll-type-tabs"),carousel=q("payroll-history-cards"),jump=q("payroll-jump-select");
const jumpControl=initializeDirectorySelect({selectId:"payroll-jump-select",prefix:"payroll-jump",labelId:"payroll-jump-label",fallback:"Go to month"});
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
function closeJump(){jumpControl?.close();}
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
  cancelPreview();archiveGeneration++;archivePending?.abort();archivePending=null;closeMenu();closeJump();history=[];filter="all";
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
  const regular=history.filter(x=>!x.special),special=history.filter(x=>x.special);
  for(const [key,count] of [["all",history.length],["monthly",regular.length],["special",special.length]])q("payroll-"+key+"-count").textContent=String(count);
  const visible=filter==="monthly"?regular:filter==="special"?special:history;
  const periods=new Set(visible.map(x=>x.month)).size;q("payroll-history-count").textContent=periods+" "+(periods===1?"period":"periods");
  q("payroll-history-note").textContent=history.length?"Historical source workbooks":"No archived source workbooks";
  if(!visible.length)historyMessage(history.length?"No matching payroll workbooks.":"No historical payroll workbooks available.");
  const years=new Map(),quarters=new Map(),quarterNames=["January–March","April–June","July–September","October–December"];
  const ordered=[...visible].sort((a,b)=>b.month.localeCompare(a.month)||a.id.localeCompare(b.id));
  for(const item of ordered){
    const year=item.month.slice(0,4),quarter=Math.ceil(Number(item.month.slice(5,7))/3),key=year+"-"+quarter;
    if(!years.has(year)){
      const section=node("section",null,"payroll-year"),heading=node("header",null,"payroll-year-heading"),groups=node("div",null,"payroll-quarter-grid");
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
    // Distinct month surfaces, all within the same light blue family.
    const monthIndex=Number(item.month.slice(5,7))-1;
    const hues=[210,214,207,212,217,209,215,206,216,211,208,213];
    card.style.setProperty("--glass-hue",String(hues[monthIndex]??211));
    card.style.setProperty("--glass-angle",String(108+monthIndex*13)+"deg");
    const px=value=>value.toFixed(1)+"px";
    // Four soft, closed light pools per month. The first two sit near
    // opposite edges, so their faded silhouettes are partly cropped by the glass.
    const corner=monthIndex%4,anchors=[[96,8],[8,92],[88,90],[12,8]];
    for(let i=0;i<4;i++){
      const glow=node("span",null,"payroll-glow"),duration=4.8+random()*2.4;
      const angle=-18+random()*36;
      const anchor=anchors[i===0?corner:corner^1];
      const gx=i<2?anchor[0]+(random()-.5)*24:26+random()*54;
      const gy=i<2?anchor[1]+(random()-.5)*24:18+random()*64;
      const size=Math.round(110+random()*65),ratio=.88+random()*.24;
      glow.style.setProperty("--glow-x",gx.toFixed(1)+"%");
      glow.style.setProperty("--glow-y",gy.toFixed(1)+"%");
      glow.style.setProperty("--glow-w",size+"px");
      glow.style.setProperty("--glow-h",Math.round(size*ratio)+"px");
      const opacity=.48+random()*.18;
      glow.style.setProperty("--glow-opacity",opacity.toFixed(2));
      glow.style.setProperty("--glow-active",Math.min(.92,opacity+.25).toFixed(2));
      glow.style.setProperty("--glow-duration",duration.toFixed(2)+"s");
      glow.style.setProperty("--glow-delay",(-random()*duration).toFixed(2)+"s");
      glow.style.setProperty("--glow-angle",angle.toFixed(1)+"deg");
      glow.style.setProperty("--glow-turn",(angle+18).toFixed(1)+"deg");
      glow.style.setProperty("--glow-back",(angle-15).toFixed(1)+"deg");
      const dx=(random()<.5?-1:1)*(20+random()*25),dy=(random()<.5?-1:1)*(16+random()*22);
      glow.style.setProperty("--glow-dx",px(dx));
      glow.style.setProperty("--glow-dy",px(dy));
      glow.style.setProperty("--glow-y1",px(dy*.42));
      glow.style.setProperty("--glow-x2",px(dx*.3));
      glow.style.setProperty("--glow-x3",px(-dx*.72));
      glow.style.setProperty("--glow-y3",px(dy*.35));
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
  try{const data=await api("/api/payroll/history",{signal:controller.signal});if(!valid())return;history=data.items;renderHistory();}
  catch(e){if(valid()&&e.name!=="AbortError"){if(!history.length)historyMessage("Historical payroll could not be loaded.");q("payroll-history-note").textContent="Refresh failed. "+e.message;}}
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
window.NcscPayroll={enter,reset};
})();