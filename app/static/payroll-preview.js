(() => {
"use strict";
const q=id=>document.getElementById(id),form=q("payroll-preview-form"),importDialog=q("payroll-import-dialog");
// The shared page may still have the previous inline notification slots.
for(const id of ["payroll-summary","payroll-verification","payroll-error","payroll-import-error"]){
  q(id)?.remove();
}
const menu=q("payroll-action-menu"),carousel=q("payroll-history-cards"),jump=q("payroll-jump-select"),yearSelect=q("payroll-year-select");
const jumpControl=initializeDirectorySelect({selectId:"payroll-jump-select",prefix:"payroll-jump",labelId:"payroll-jump-label",fallback:"Go to month"});
const yearControl=initializeDirectorySelect({selectId:"payroll-year-select",prefix:"payroll-year",labelId:"payroll-year-label",fallback:"Year"});
let selectedYear="";
let generation=0,pending=null,archiveGeneration=0,archivePending=null,activeFeedback=null,history=[],menuTrigger=null,menuItem=null;
const node=(tag,text,cls)=>{const el=document.createElement(tag);if(text!=null)el.textContent=text;if(cls)el.className=cls;return el;};
const fmt=value=>value==null?"For verification":Number(value).toLocaleString("en-PH",{style:"currency",currency:"PHP"});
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
  closeJump();jump.replaceChildren(new Option("Go to month",""),...items.map(item=>new Option(monthLabel(item.month),item.id)));
  jump.value="";jumpControl?.refresh();q("payroll-archive-toolbar").hidden=!items.length;
}
// Use the same inline panel and Back control as the monthly register.
const result=q("payroll-result"), registerScroll=result.querySelector(".payroll-table-wrap");
const detailPage=node("section",null,"payroll-directory");
detailPage.id="payroll-detail";
detailPage.hidden=true;
detailPage.setAttribute("aria-labelledby","payroll-detail-title");
const header=result.querySelector(".panel-header").cloneNode(true);
const back=header.querySelector("button"), title=header.querySelector("h2");
back.id="payroll-detail-close";
back.setAttribute("aria-label","Back to monthly payroll");
back.title="Back to monthly payroll";
title.id="payroll-detail-title";
title.textContent="Employee reconciliation";
const period=node("span",null,"payroll-detail-period");
header.append(period);
const body=node("div",null,"payroll-detail-body");
body.id="payroll-detail-content";
detailPage.append(header,body);
q("payroll-detail").replaceWith(detailPage);
let selected=null;
function backToRegister(){
  if(!selected)return;
  const {index,top,left}=selected;
  selected=null;
  clearPayrollToast();
  detailPage.hidden=true;
  body.replaceChildren();
  result.hidden=false;
  registerScroll.scrollTop=top;
  registerScroll.scrollLeft=left;
  const trigger=q("payroll-rows").rows[index]?.querySelector("button");
  (trigger||q("payroll-close-result")).focus({preventScroll:true});
}
back.addEventListener("click",backToRegister);
detailPage.addEventListener("keydown",event=>{
  if(event.key==="Escape"&&!event.defaultPrevented&&!event.target.closest("form")){
    event.preventDefault();
    backToRegister();
  }
});

// Only the import form is modal. Employee details use the normal workspace toast.
const popup=q("toast"), popupHome=popup.parentNode;
let payrollMessage=null;
function clearPayrollToast(){
  if(payrollMessage!==null && q("toast-message").textContent===payrollMessage){
    popup.classList.add("hidden");
    q("toast-message").textContent="";
  }
  payrollMessage=null;
  if(popup.parentNode!==popupHome)popupHome.append(popup);
}
function warn(message,dialog){
  if(!message||!allowed()||(dialog&&!dialog.open))return;
  const host=dialog||popupHome;
  if(popup.parentNode!==host)host.append(popup);
  payrollMessage=message;
  toast(message,true);
  // Keep the payroll message addressable inside the live toast only.
  const content=node("span",message);
  content.id="payroll-warnings";
  q("toast-message").replaceChildren(content);
}
importDialog.addEventListener("close",()=>{
  if(!importDialog.open&&popup.parentNode===importDialog)clearPayrollToast();
});
function clearPreview(){
  clearPayrollToast();
  selected=null;
  detailPage.hidden=true;
  body.replaceChildren();
  q("payroll-rows").replaceChildren();
  result.hidden=true;q("payroll-history").hidden=false;
}
function clearImport(){
  form.reset();setAttendanceMonth("payroll-month",currentMonth());
  q("payroll-file-name").textContent="No file selected";
}
function reset(){
  cancelPreview();archiveGeneration++;archivePending?.abort();archivePending=null;closeMenu();closeJump();history=[];selectedYear="";refreshYears();
  if(importDialog.open)importDialog.close();if(q("payroll-guide").open)q("payroll-guide").close();
  clearPreview();clearImport();q("payroll-history-cards").replaceChildren();refreshJump([]);q("payroll-history-count").textContent="";q("payroll-history-note").textContent="";
}
function enter(){reset();void loadHistory();}
function historyMessage(message){const empty=node("div",message,"payroll-empty-card");q("payroll-history-cards").replaceChildren(empty);refreshJump([]);}
function renderHistory(){
  closeMenu();closeJump();const grid=carousel;grid.replaceChildren();grid.scrollTop=0;
  refreshYears();const visible=history.filter(x=>x.month.startsWith(selectedYear+"-"));
  const periods=new Set(visible.map(x=>x.month)).size;q("payroll-history-count").textContent=periods+" "+(periods===1?"period":"periods");
  q("payroll-history-note").textContent=history.length?selectedYear+" payroll archive":"No archived source workbooks";
  if(!visible.length)historyMessage(history.length?"No matching payroll workbooks.":"No historical payroll workbooks available.");
  const years=new Map(),quarters=new Map(),quarterNames=["January to March","April to June","July to September","October to December"];
  const ordered=[...visible].sort((a,b)=>b.month.localeCompare(a.month)||a.id.localeCompare(b.id));
  for(const item of ordered){
    const year=item.month.slice(0,4),quarter=Math.ceil(Number(item.month.slice(5,7))/3),key=year+"-"+quarter;
    if(!years.has(year)){
      const section=node("section",null,"payroll-year"),heading=node("header",null,"sr-only"),groups=node("div",null,"payroll-quarter-grid");
      const count=new Set(ordered.filter(x=>x.month.startsWith(year+"-")).map(x=>x.month)).size;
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
    card.dataset.sourceId=item.id;
    const glass=node("div",null,"payroll-month-glass");glass.setAttribute("aria-hidden","true");
    // Deterministic variations keep every month visually distinct across refreshes.
    let seed=2166136261;for(const char of item.id){seed=Math.imul(seed^char.charCodeAt(0),16777619)>>>0;}
    const random=()=>{seed=(Math.imul(seed,1664525)+1013904223)>>>0;return seed/4294967296;};
    // Airy glass with different spatial rhythms: same-side pairs, opposing
    // sides, top/bottom bands and both diagonals. No shared diagonal wash.
    // Base: light x/y, radial width/height, clear/mid stops, blue depth.
    // Fields: pigment, x, y, width, height, strength, angle.
    const monthIndex=Number(item.month.slice(5,7))-1;
    const compositions=[
      {base:[34,49,78,98,42,80,78],fields:[["blue",89,12,155,120,.78,-12],["blue",91,77,108,126,.55,9],["rose",16,61,94,88,.24,18]]},
      {base:[49,79,91,88,24,60,77],fields:[["blue",12,13,138,147,.72,26],["rose",72,81,124,106,.39,-15],["white",64,45,138,110,.46,35],["blue",82,12,100,120,.45,0]]},
      {base:[49,18,82,95,37,72,80],fields:[["blue",8,62,150,126,.72,12],["blue",94,61,100,110,.57,-27],["rose",62,82,106,98,.31,27]]},
      {base:[50,26,94,79,47,83,78],fields:[["blue",16,89,150,137,.80,-18],["blue",84,89,110,95,.59,32],["rose",43,7,115,100,.37,8],["white",49,55,120,110,.43,-15]]},
      {base:[78,52,80,90,20,65,76],fields:[["blue",9,86,162,134,.80,22],["rose",88,16,105,118,.40,-24],["blue",12,19,93,90,.47,-12]]},
      {base:[29,45,96,86,38,77,79],fields:[["blue",62,6,128,156,.73,0],["blue",55,93,116,96,.58,15],["rose",88,86,118,103,.33,-24],["soft",49,52,98,99,.35,18]]},
      {base:[30,72,84,98,29,68,76],fields:[["blue",89,43,148,155,.75,-18],["rose",31,15,126,102,.40,21],["blue",13,29,133,120,.53,-15]]},
      {base:[75,65,93,82,45,80,77],fields:[["blue",25,7,160,117,.75,14],["blue",7,52,101,92,.55,-22],["rose",90,54,98,117,.34,10],["white",58,56,125,108,.44,-24]]},
      {base:[39,35,81,92,25,62,78],fields:[["blue",81,12,116,103,.60,28],["blue",16,84,153,133,.72,-20],["rose",88,79,114,94,.42,12]]},
      {base:[61,67,96,95,40,76,76],fields:[["blue",91,87,155,132,.82,-25],["blue",22,24,119,142,.65,16],["rose",78,10,101,100,.35,-12],["white",42,60,115,105,.43,25]]},
      {base:[57,39,88,79,48,85,80],fields:[["blue",34,88,160,125,.75,24],["blue",37,12,100,95,.55,12],["rose",87,39,116,106,.43,-23]]},
      {base:[56,38,83,97,23,66,77],fields:[["blue",89,7,145,125,.73,-12],["blue",8,68,131,148,.71,18],["rose",61,91,103,94,.37,-27],["white",48,31,123,113,.66,10]]}
    ];
    const design=compositions[monthIndex]||compositions[0];
    const [lightX,lightY,rx,ry,clear,mid,depth]=design.base;
    const pct=value=>value.toFixed(1)+"%";
    const clamp=(value,min,max)=>Math.max(min,Math.min(max,value));
    const between=(min,max)=>min+random()*(max-min);
    card.style.setProperty("--glass-light-x",pct(lightX+between(-5,5)));
    card.style.setProperty("--glass-light-y",pct(lightY+between(-5,5)));
    card.style.setProperty("--glass-rx",pct(rx));
    card.style.setProperty("--glass-ry",pct(ry));
    card.style.setProperty("--glass-hue",String(209+(monthIndex%3)*2));
    card.style.setProperty("--glass-clear",pct(clear));
    card.style.setProperty("--glass-mid",pct(mid));
    card.style.setProperty("--glass-depth",pct(depth));
    // Limit the strong pools to a broad outer band, not literal corners.
    // Each pool keeps its own side and can wander along it or slightly inward.
    // No two strong pools converge on the center as the animation progresses.
    const edgeOf=(x,y)=>Math.min(x,y,100-x,100-y);
    function constrainPoint(x,y,side,limit){
      x=clamp(x,1,99);y=clamp(y,1,99);
      if(side===0)x=Math.min(x,limit);
      if(side===1)y=Math.min(y,limit);
      if(side===2)x=Math.max(x,100-limit);
      if(side===3)y=Math.max(y,100-limit);
      return [x,y];
    }
    for(const [pigment,x,y,w,h,strength,tilt] of design.fields){
      const interior=edgeOf(x,y)>28;
      const distances=[x,y,100-x,100-y];
      const side=distances.indexOf(Math.min(...distances));
      const jitter=monthIndex===11?7:10;
      const rawX=x+between(-jitter,jitter),rawY=y+between(-jitter,jitter);
      const [gx,gy]=interior?[clamp(rawX,29,71),clamp(rawY,29,71)]:constrainPoint(rawX,rawY,side,25);
      const rose=pigment==="rose",soft=pigment==="soft",reflection=pigment==="white";
      const glow=node("span",null,"payroll-glow"+(rose?" glow-rose":soft?" glow-soft":reflection?" glow-reflection":""));
      const sizeW=Math.round(w+between(-4,4)),sizeH=Math.round(h+between(-4,4));
      const opacity=clamp((rose?strength*.75:strength)+between(-.025,.025),.16,interior?.42:.85);
      glow.dataset.glowRegion=interior?"interior":"outer";
      glow.style.setProperty("--glow-x",pct(gx));
      glow.style.setProperty("--glow-y",pct(gy));
      glow.style.setProperty("--glow-w",sizeW+"px");
      glow.style.setProperty("--glow-h",sizeH+"px");
      glow.style.setProperty("--glow-opacity",opacity.toFixed(2));
      glow.style.setProperty("--glow-active",Math.min(interior?.46:rose?.40:.88,opacity+.07).toFixed(2));
      glow.style.setProperty("--pool-hue",String(Math.round(rose?between(346,354):between(208,214))));
      glow.style.setProperty("--pool-sat",pct(rose?between(49,58):between(70,80)));
      glow.style.setProperty("--pool-light",pct(rose?between(72,78):between(60,72)));
      // Independent gradient tiles remain within their own transparent perimeter.
      // Each organic pool can face horizontally, vertically or diagonally.
      const lobeDirections=[[1,0],[0,1],[-1,0],[0,-1],[1,1],[-1,1],[1,-1],[-1,-1]];
      const [lx,ly]=lobeDirections[Math.floor(random()*lobeDirections.length)];
      const anchor=(direction)=>direction===0?between(38,62):direction>0?between(0,28):between(72,100);
      glow.style.setProperty("--lobe-x",pct(anchor(lx)));
      glow.style.setProperty("--lobe-y",pct(anchor(ly)));
      glow.style.setProperty("--lobe-b-x",pct(anchor(-lx)));
      glow.style.setProperty("--lobe-b-y",pct(anchor(-ly)));
      glow.style.setProperty("--lobe-rx",pct(between(82,95)));
      glow.style.setProperty("--lobe-ry",pct(between(83,100)));
      glow.style.setProperty("--lobe-b-rx",pct(between(64,83)));
      glow.style.setProperty("--lobe-b-ry",pct(between(66,88)));
      glow.style.setProperty("--glow-angle",(tilt*.65+between(-6,6)).toFixed(1)+"deg");
      glow.style.setProperty("--glow-turn",between(3,9).toFixed(1)+"deg");
      glow.style.setProperty("--glow-back",between(-9,-3).toFixed(1)+"deg");
      glow.style.setProperty("--glow-scale-a",between(1.05,1.13).toFixed(2));
      glow.style.setProperty("--glow-scale-b",between(1.06,1.15).toFixed(2));
      glow.style.setProperty("--glow-duration",between(15,21).toFixed(2)+"s");
      const amplitude=interior?between(7,12):soft||reflection?between(9,14):rose?between(12,18):between(18,27);
      const phase=between(0,Math.PI*2),direction=random()<.5?-1:1;
      for(let step=1;step<=3;step++){
        const p=phase+direction*step*Math.PI/2.3;
        const tx=gx+amplitude*Math.cos(p),ty=gy+amplitude*Math.sin(p);
        const [nx,ny]=interior?[clamp(tx,29,71),clamp(ty,29,71)]:constrainPoint(tx,ty,side,28);
        glow.style.setProperty("--glow-x"+step,pct(nx-gx));
        glow.style.setProperty("--glow-y"+step,pct(ny-gy));
      }
      glass.append(glow);
    }
    const open=node("button",null,"payroll-month-open");open.type="button";open.setAttribute("aria-label",(item.special?"Open payroll workbook for ":"Review payroll for ")+period);
    const icon=node("span",null,"payroll-month-icon");icon.setAttribute("aria-hidden","true");icon.innerHTML='<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"><rect x="3" y="5" width="18" height="16" rx="3"/><path d="M8 3v4m8-4v4M3 10h18M8 14h3m3 0h2m-8 3h3"/></svg>';
    const copy=node("span",null,"payroll-month-copy");copy.append(node("strong",period.replace(/\s+\d{4}$/,""),"payroll-month-name"),node("span","Payroll workbook","payroll-month-type"));open.append(icon,copy);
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
  clearPayrollToast();
  try{const data=await api("/api/payroll/history",{signal:controller.signal});if(!valid())return;history=data.items;renderHistory();}
  catch(e){
    if(valid()&&e.name!=="AbortError"){
      if(!history.length)historyMessage("Historical payroll could not be loaded.");
      warn("Payroll refresh failed. "+e.message);
    }
  }
  finally{if(serial===archiveGeneration)archivePending=null;}
}
function salaryPanel(row,data){
  const check=row.salary_check, section=node("section",null,"salary-review");
  const source="SG "+(row.sg??"—")+" · Step "+(row.step??"—");
  const cells=[row.sg_cell,row.step_cell].filter(Boolean).join(" / ");
  const rate=check.expected==null?"Rate unavailable":fmt(check.expected);
  const label=check.year===2026?"DBM NBC 601":"EO 64";
  const outcome={match:"Basic pay matches",difference:"Check basic pay",incomplete:"Incomplete row",
    unavailable:"Schedule unavailable",invalid:"Check grade and step"}[check.status];
  const panel=node("div"), summary=node("h3"), timeline=node("ol"), message=node("p");
  section.append(node("strong",source),node("span",outcome,"salary-outcome"),panel);
  panel.append(node("p",[label+" · "+check.year,rate,cells,"Source row "+row.source_row].filter(Boolean).join(" · ")));
  for(const item of row.legacy_sg){
    panel.append(node("p","Legacy reference "+item.cell+" · "+(item.sg==null?"Check original cell":"SG "+item.sg),"salary-legacy"));
  }
  message.setAttribute("role","status");
  function refresh(){
    const items=row.salary_history||[];
    summary.textContent="Salary history ("+items.length+")";
    timeline.replaceChildren();
    for(const item of items){
      const li=node("li"), future=item.effective.slice(0,7)>data.month;
      li.append(node("strong",item.effective+" · SG "+item.sg+" · Step "+item.step),
        node("span",item.reference+(future?" · After this period":"")));
      timeline.append(li);
    }
  }
  refresh();
  const edit=node("form",null,"salary-form");
  edit.autocomplete="off";
  function field(title,type,attrs={}){
    const label=node("label",title), input=node("input");
    input.type=type;input.required=true;
    Object.assign(input,attrs);
    label.append(input);edit.append(label);return input;
  }
  const date=field("Effective date","date",{min:"2024-01-01",max:"2027-12-31"});
  const grade=field("SG","number",{min:1,max:33}), step=field("Step","number",{min:1,max:8});
  const reference=field("Approval reference","text",{maxLength:150,placeholder:"Document number or reference"});
  const submit=node("button","Save salary record","button primary record-create-action");
  submit.type="submit";edit.append(submit);
  edit.addEventListener("submit",async event=>{
    event.preventDefault();
    if(!allowed()||submit.disabled)return;
    if(!reference.value.trim()){warn("Enter the approval reference.");return;}
    const change={employee_no:row.employee_no,effective:date.value,sg:Number(grade.value),step:Number(step.value),
      reference:reference.value.trim(),month:data.month,workbook_sg:row.sg,workbook_step:row.step};
    if(!window.confirm("Save SG "+change.sg+", Step "+change.step+" for "+row.name+" ("+row.employee_no+") effective "+change.effective+"? This adds a permanent history entry."))return;
    const account=session,serial=generation;
    submit.disabled=true;message.textContent="Saving…";
    try{
      const saved=await api("/api/payroll/salary-history",{method:"POST",body:JSON.stringify(change)});
      if(session!==account||!allowed()||generation!==serial)return;
      row.salary_history=saved.records;
      if(row.history_issue){row.issues.pop();row.review_details.pop();}
      row.history_issue=saved.history_issue;
      if(row.history_issue){row.issues.push(row.history_issue);row.review_details.push(row.history_issue);}
      data.review_count=data.rows.filter(r=>r.issues.length).length;
      render(data,true);
      const holder=q("payroll-detail-content");
      if(holder.contains(section)&&selected?.row===row){
        details(row,data,true);
      }
    }catch(e){
      if(session===account&&generation===serial&&q("payroll-detail-content").contains(section)){
        warn(e.message);
      }
    }
    finally{submit.disabled=false;}
  });
  panel.append(summary,timeline,node("h3","Record an approved change"),edit,message);
  return section;
}
function deductionCell(item,row){
  if(item.cell)return item.cell;
  // Earlier previews supply a numeric column and the worksheet row separately.
  let name="";
  for(let col=item.column;Number.isInteger(col)&&col>0;col=Math.floor((col-1)/26)){
    name=String.fromCharCode(65+(col-1)%26)+name;
  }
  return name&&row.source_row?name+row.source_row:"column "+item.column;
}
function employeeIdentity(row,full=false){
  const identity=node("div",null,"register-identity");
  const avatar=node("span",registerInitials(row.name),"name-avatar");
  avatar.setAttribute("aria-hidden","true");
  const copy=node("span",null,"payroll-name");
  copy.append(node("strong",row.name));
  if(full){
    copy.append(node("span",row.position,"pay-position"));
    const meta=node("small",null,"pay-meta");
    for(const text of ["Employee no. "+row.employee_no,"SG "+(row.sg??"—"),"Step "+(row.step??"—")]){
      meta.append(node("span",text));
    }
    copy.append(meta);
  }
  identity.append(avatar,copy);
  return identity;
}

function sourceValue(item){
  if(item.placeholder)return item.placeholder;
  if(item.blank)return "Blank";
  return fmt(item.amount);
}

function workbookValues(row){
  const section=node("section",null,"pay-source");
  section.append(node("h3","Payroll_ROI · Row "+row.source_row));
  const table=node("table",null,"records-table profile-table pay-source-table");
  table.setAttribute("aria-label","Payroll workbook amounts");
  const heading=table.createTHead().insertRow();
  for(const text of ["Cell","Workbook field","Value"]){
    const th=node("th",text);
    th.scope="col";
    heading.append(th);
  }
  const rows=table.createTBody();
  for(const item of row.workbook_items){
    const tr=rows.insertRow();
    tr.append(node("td",item.cell,"id-cell"),node("td",item.label),
      node("td",sourceValue(item),item.blank?"pay-empty":null));
  }
  section.append(table);
  return section;
}

function payStrip(row){
  const strip=node("div",null,"pay-strip");
  const cuts=row.cutoff_check;
  for(const [label,value,cell] of [
    ["Net salary",row.net],["First cutoff",row.first,cuts?.first_cell],
    ["Second cutoff",row.second,cuts?.second_cell]
  ]){
    const block=node("div");
    if(cell)block.title=cell;
    block.append(node("span",label),node("strong",fmt(value)));
    strip.append(block);
  }
  return strip;
}

function hasValue(value){
  // Suppress only actual zeroes. Never turn an unavailable amount into zero.
  return value==null||value===""||Number(value)!==0;
}

function payGroup(label,total,items,kind){
  const group=node("section",null,"pay-group pay-"+kind);
  const heading=node("h3"), icon=node("span",kind==="income"?"+":"−","pay-sign");
  icon.setAttribute("aria-hidden","true");
  heading.append(icon,node("span",label),node("strong",fmt(total)));
  group.append(heading);
  const lines=node("dl");
  for(const item of items){
    const entry=node("div");
    if(item.cell)entry.title=item.cell;
    const unresolved=item.amount==null&&!item.placeholder;
    const cell=unresolved&&item.cell?" ("+item.cell+")":"";
    entry.append(node("dt",item.label+cell),node("dd",sourceValue(item)));
    lines.append(entry);
  }
  if(items.length)group.append(lines);
  return group;
}

function breakdown(row){
  const panel=node("div",null,"pay-overview");
  const grid=node("div",null,"pay-groups");
  const earnings=["Basic salary","LWOP","Adjusted salary","RA","TA","PERA"]
    .map((label,index)=>({label,amount:index===0?row.basic:row.earnings[index],cell:row.workbook_items?.[index]?.cell}))
    .filter(item=>hasValue(item.amount));
  const deductions=row.deduction_items
    .filter(item=>!item.blank&&(item.placeholder||hasValue(item.amount)))
    .map(item=>({...item,label:item.template_label||item.label,cell:deductionCell(item,row)}));
  const income=payGroup("Earnings",row.gross,earnings,"income");
  if(hasValue(row.refund)){
    const refund=node("div",null,"pay-refund");
    refund.append(node("span","Refund"),node("strong",fmt(row.refund)));
    income.append(refund);
  }
  grid.append(income,payGroup("Deductions",row.deductions,deductions,"withheld"));
  panel.append(payStrip(row),grid);
  return panel;
}

function details(row,data,saved=false){
  if(!allowed())return;
  const previousScroll=saved?body.scrollTop:0;
  if(!saved){
    selected={row,index:data.rows.indexOf(row),top:registerScroll.scrollTop,left:registerScroll.scrollLeft,view:"pay"};
  }
  clearPayrollToast();
  const identity=node("div",null,"employee-name-cell payroll-person");
  identity.append(employeeIdentity(row,true));
  period.textContent=monthLabel(data.month);
  const nav=node("div",null,"pay-switch");
  nav.setAttribute("role","group");
  nav.setAttribute("aria-label","Employee payroll view");
  identity.append(nav);
  body.replaceChildren(identity);

  const views=[];
  function show(key){
    selected.view=key;
    for(const view of views){
      const active=view.key===key;
      view.button.setAttribute("aria-pressed",String(active));
      view.panel.hidden=!active;
    }
  }
  function add(key,label,panel){
    panel.id="payroll-view-"+key;
    const button=node("button",label);
    button.type="button";
    button.setAttribute("aria-controls",panel.id);
    button.addEventListener("click",()=>show(key));
    views.push({key,button,panel});
    nav.append(button);
    body.append(panel);
  }
  add("pay","Pay breakdown",breakdown(row));
  if(row.workbook_items?.length)add("source","Workbook values",workbookValues(row));
  if(row.salary_check){
    const history=salaryPanel(row,data);
    if(saved)history.querySelector('[role="status"]').textContent="Salary record saved.";
    add("history","Salary history",history);
  }
  show(selected.view);
  result.hidden=true;
  detailPage.hidden=false;
  body.scrollTop=previousScroll;
  const target=saved?views.find(view=>view.key===selected.view).button:back;
  target.focus({preventScroll:true});
  const alerts=[...(row.review_details??row.issues)];
  const loan=row.deduction_items.find(item=>item.classification_pending);
  if(loan&&!saved)alerts.push(loan.cell+" is labelled Policy in the register and EML on the template. Confirm the loan type before issuing.");
  if(alerts.length)warn(alerts.join(" "));
}
function registerWarning(data){
  if(data.unresolved_amounts){
    const n=data.unresolved_amounts;
    const reason=data.warnings?.[0]||n+(n===1?" source amount requires":" source amounts require")+" verification.";
    return reason.includes("on hold")?reason:"Payslips on hold. "+reason;
  }
  if(data.warnings?.length)return data.warnings.join(" ");
  if(data.review_count)return data.review_count+(data.review_count===1?" employee needs":" employees need")+" review. Select Review for details.";
  const gaps=data.period_evidence?.cutoff_gaps;
  if(gaps)return "Check the cutoffs on "+gaps+(gaps===1?" original payslip":" original payslips")+" before reissuing. The register uses both cutoff columns.";
  return "";
}
function render(data,background=false){
  q("payroll-result-title").textContent=monthLabel(data.month)+" payroll";
  const tbody=q("payroll-rows");tbody.replaceChildren();
  for(const row of data.rows){
    const tr=node("tr"),employee=node("td",null,"employee-name-cell");
    employee.append(employeeIdentity(row));
    tr.append(employee);
    const sg=node("td",String(row.sg??"—"));
    if(row.sg_cell)sg.title="Workbook SG · "+row.sg_cell;
    tr.append(sg);
    for(const val of [row.step??"—",...["basic","gross","deductions","net","first","second"].map(k=>fmt(row[k]))])tr.append(node("td",String(val)));
    const action=node("td",null,"directory-action-cell"),button=node("button",row.issues.length?"Review":"View","button row-action admin-aja-review-action");button.type="button";button.dataset.actionKind=row.issues.length?"review":"view";button.addEventListener("click",()=>details(row,data));action.append(button);tr.append(action);tbody.append(tr);
  }
  closeMenu();q("payroll-history").hidden=true;result.hidden=Boolean(selected);
  if(!background){
    registerScroll.scrollTop=0;registerScroll.scrollLeft=0;
    clearPayrollToast();
    q("payroll-close-result").focus({preventScroll:true});
    warn(registerWarning(data));
  }
}
form.addEventListener("submit",async event=>{
  event.preventDefault();if(!allowed())return;const payload=new FormData(form);
  cancelPreview();const serial=++generation,controller=new AbortController();pending=controller;clearPayrollToast();
  const button=q("payroll-preview-submit");button.disabled=true;button.setAttribute("aria-busy","true");const feedback=beginActionFeedback(button,"Checking payroll…","Review ready");activeFeedback=feedback;
  try{const data=await api("/api/payroll/preview",{method:"POST",body:payload,signal:controller.signal});
    if(serial!==generation||!allowed())return;await feedback.success();if(serial!==generation||!allowed())return;pending=null;importDialog.close();render(data);
  }catch(e){if(serial===generation&&e.name!=="AbortError"){warn(e.message,importDialog);}}
  finally{feedback.reset();if(activeFeedback===feedback)activeFeedback=null;if(serial===generation){pending=null;clearFeedback();}}
});
async function reviewHistory(item,button){
  cancelPreview();clearPayrollToast();closeMenu();const serial=++generation,controller=new AbortController();pending=controller;const account=session;
  button.disabled=true;button.setAttribute("aria-busy","true");
  try{const data=await api("/api/payroll/history/"+encodeURIComponent(item.id)+"/preview",{signal:controller.signal});
    if(serial===generation&&allowed()&&session===account)render(data);
  }catch(e){if(serial===generation&&e.name!=="AbortError"){warn(monthLabel(item.month)+": "+e.message);}}
  finally{button.disabled=false;button.removeAttribute("aria-busy");if(serial===generation)pending=null;}
}
q("payroll-import-open").addEventListener("click",()=>{if(!allowed())return;cancelPreview();clearPayrollToast();clearImport();closeMenu();importDialog.showModal();});
for(const id of ["payroll-import-close","payroll-clear"])q(id).addEventListener("click",()=>importDialog.close());
importDialog.addEventListener("close",()=>{if(pending&&activeFeedback)cancelPreview();});
q("payroll-file-trigger").addEventListener("click",()=>q("payroll-file").click());
q("payroll-file").addEventListener("change",()=>{q("payroll-file-name").textContent=q("payroll-file").files[0]?.name||"No file selected";clearPayrollToast();});
q("payroll-guide-open").addEventListener("click",()=>{if(allowed()){closeMenu();q("payroll-guide").showModal();}});
for(const id of ["payroll-guide-close","payroll-guide-back"])q(id).addEventListener("click",()=>q("payroll-guide").close());
q("payroll-close-result").addEventListener("click",()=>{cancelPreview();clearPreview();q("payroll-import-open").focus({preventScroll:true});});
q("payroll-menu-review").addEventListener("click",()=>{const item=menuItem,trigger=menuTrigger;closeMenu(true);if(item&&!item.special&&trigger&&allowed())void reviewHistory(item,trigger);});
q("payroll-menu-download").addEventListener("click",()=>{const item=menuItem;closeMenu(true);if(item&&allowed())download(item);});
document.addEventListener("pointerdown",e=>{if(menuTrigger&&!menu.contains(e.target)&&!menuTrigger.contains(e.target))closeMenu();});
document.addEventListener("keydown",e=>{if(e.key==="Escape"&&menuTrigger){e.preventDefault();closeMenu(true);}});
window.addEventListener("resize",()=>{closeMenu();closeJump();});
carousel.addEventListener("scroll",()=>closeMenu(),{passive:true});
jump.addEventListener("change",jumpToMonth);
yearSelect.addEventListener("change",()=>{if(!allowed())return;cancelPreview();clearPayrollToast();selectedYear=yearSelect.value;renderHistory();});
window.NcscPayroll={enter,reset};
})();