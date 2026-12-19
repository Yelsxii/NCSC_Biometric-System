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
// Reuse the actual DTR document preview shell, controls and icons.
const result=q("payroll-result"),registerScroll=result.querySelector(".payroll-table-wrap");
const detailPage=q("dtr-preview-dialog").cloneNode(true);
detailPage.id="payroll-detail";
const detailIds=new Map([["dtr-preview-name","payroll-detail-title"],["dtr-preview-back","payroll-detail-close"]]);
for(const el of detailPage.querySelectorAll("[id]")){
  const old=el.id,newId=detailIds.get(old)||old.replace(/^dtr-/,"payroll-slip-");
  detailIds.set(old,newId);el.id=newId;
}
for(const el of [detailPage,...detailPage.querySelectorAll("[aria-labelledby],[aria-describedby],[for]")]){
  for(const attr of ["aria-labelledby","aria-describedby","for"]){
    if(el.hasAttribute(attr))el.setAttribute(attr,el.getAttribute(attr).split(/\s+/).map(id=>detailIds.get(id)||id).join(" "));
  }
}
q("payroll-detail").replaceWith(detailPage);
const back=q("payroll-detail-close"),title=q("payroll-detail-title"),period=q("payroll-slip-preview-context");
const stage=detailPage.querySelector(".export-preview-stage"),canvas=q("payroll-slip-paper-canvas"),frame=q("payroll-slip-preview-frame");
const printButton=q("payroll-slip-preview-print"),downloadButton=q("payroll-slip-preview-download");
const zoomOut=q("payroll-slip-zoom-out"),zoomIn=q("payroll-slip-zoom-in"),zoomFit=q("payroll-slip-zoom-fit"),zoomValue=q("payroll-slip-zoom-value");
title.textContent="Payroll slip";
back.setAttribute("aria-label","Close payroll slip preview");
frame.title="Printable payroll slip";
downloadButton.setAttribute("aria-label","Download payroll slip as PDF");
const fields=detailPage.querySelector(".preview-fields"),settings=detailPage.querySelector(".preview-controls");
function setting(label,value){
  const field=node("div",null,"preview-category-field");
  field.append(node("span",label),node("output",value,"preview-category-value"));
  return field;
}
fields.replaceChildren(setting("Paper Size","A4 · Portrait"),setting("Template margins","20 mm left/right · 10 mm top/bottom"),
  node("p","Print at actual size (100%). Select A4, margins None, background graphics on, and headers/footers off.","payroll-print-guide"));
const holdMessage=node("p",null,"payroll-print-hold");
holdMessage.hidden=true;holdMessage.setAttribute("role","status");
const body=node("div",null,"payroll-slip-admin");body.id="payroll-detail-content";
settings.append(holdMessage,body);
const paperWidth=210/25.4*96,standardHeight=297/25.4*96;
let selected=null,slipReady=false,exporting=false,zoomMode="fit",zoomScale=1,paperHeight=standardHeight;
function updateSlipZoom(){
  if(!selected||!detailPage.open)return;
  if(zoomMode==="fit"){
    zoomScale=Math.max(.15,Math.min(1,(stage.clientWidth-32)/paperWidth,(stage.clientHeight-74)/paperHeight));
  }
  canvas.style.width=paperWidth*zoomScale+"px";
  canvas.style.height=paperHeight*zoomScale+"px";
  frame.style.width=paperWidth+"px";
  frame.style.height=paperHeight+"px";
  frame.style.transform="scale("+zoomScale+")";
  zoomValue.textContent=Math.round(zoomScale*100)+"%";
  zoomFit.setAttribute("aria-pressed",String(zoomMode==="fit"));
  zoomOut.disabled=zoomScale<=.15;
  zoomIn.disabled=zoomScale>=2;
}
function zoomSlip(direction){
  zoomMode=direction?"manual":"fit";
  if(direction)zoomScale=Math.max(.15,Math.min(2,Math.round((zoomScale+direction*.15)*100)/100));
  updateSlipZoom();
}
zoomOut.addEventListener("click",()=>zoomSlip(-1));
zoomIn.addEventListener("click",()=>zoomSlip(1));
zoomFit.addEventListener("click",()=>zoomSlip(0));
if(typeof ResizeObserver!=="undefined")new ResizeObserver(updateSlipZoom).observe(stage);
window.addEventListener("resize",updateSlipZoom);
function syncSlipActions(){
  const hold=selected?.hold||"";
  holdMessage.textContent=hold;
  holdMessage.hidden=!hold;
  printButton.disabled=!selected||!slipReady||Boolean(hold)||exporting;
  downloadButton.disabled=printButton.disabled;
}
function emptySlip(){
  slipReady=false;exporting=false;paperHeight=standardHeight;body.replaceChildren();
  title.textContent="Payroll slip";period.textContent="";
  frame.removeAttribute("srcdoc");frame.hidden=true;canvas.hidden=true;q("payroll-slip-zoom-controls").hidden=true;
  downloadButton.removeAttribute("aria-busy");syncSlipActions();
}
function backToRegister(){
  if(!selected)return;
  const {index,top,left}=selected;
  selected=null;
  clearPayrollToast();
  emptySlip();
  if(detailPage.open)detailPage.close();
  result.hidden=false;
  registerScroll.scrollTop=top;registerScroll.scrollLeft=left;
  const trigger=q("payroll-rows").rows[index]?.querySelector("button");
  (trigger||q("payroll-close-result")).focus({preventScroll:true});
}
back.addEventListener("click",backToRegister);
detailPage.addEventListener("cancel",event=>{event.preventDefault();backToRegister();});
detailPage.addEventListener("close",()=>{if(!detailPage.open&&selected)backToRegister();});
frame.addEventListener("load",async ()=>{
  const current=selected,doc=frame.contentDocument;
  if(!current||!doc?.querySelector(".pay-paper"))return;
  try{
    await doc.fonts?.ready;
    const seal=doc.querySelector(".slip-letterhead img");
    await seal.decode();
    if(!seal.naturalWidth)throw new Error("Seal unavailable.");
    if(current!==selected||doc!==frame.contentDocument||!allowed())return;
    frame.hidden=false;canvas.hidden=false;q("payroll-slip-zoom-controls").hidden=false;
    const paper=doc.querySelector(".pay-paper"),slip=doc.querySelector(".pay-slip");
    paperHeight=Math.max(standardHeight,paper.getBoundingClientRect().height);
    if(slip.getBoundingClientRect().bottom>standardHeight-10/25.4*96+1){
      current.hold="This payslip exceeds the original A4 print area. Review the source layout.";
    }
    slipReady=true;updateSlipZoom();syncSlipActions();
  }catch(e){
    if(current===selected&&allowed()){
      current.hold="The original payslip seal or document could not be loaded.";
      syncSlipActions();warn(current.hold,detailPage);
    }
  }
});
printButton.addEventListener("click",()=>{
  if(printButton.disabled||!allowed()||!detailPage.open)return;
  frame.contentWindow.focus();frame.contentWindow.print();
});
function loadSlipPdf(){
  const win=frame.contentWindow,doc=frame.contentDocument;
  if(typeof win.html2pdf==="function")return Promise.resolve(win.html2pdf);
  return new Promise((resolve,reject)=>{
    const script=doc.createElement("script");
    script.src="/static/vendor/html2pdf.bundle.min.js";
    script.onload=()=>typeof win.html2pdf==="function"?resolve(win.html2pdf):reject(new Error("PDF renderer unavailable."));
    script.onerror=()=>reject(new Error("PDF renderer unavailable."));
    doc.head.append(script);
  });
}
downloadButton.addEventListener("click",async ()=>{
  if(downloadButton.disabled||!allowed()||!detailPage.open)return;
  const current=selected,doc=frame.contentDocument;
  exporting=true;downloadButton.setAttribute("aria-busy","true");syncSlipActions();
  try{
    const renderPdf=await loadSlipPdf();
    if(current!==selected||doc!==frame.contentDocument||!allowed())return;
    const options={margin:0,html2canvas:{scale:2,backgroundColor:"#fff",useCORS:true,logging:false},
      jsPDF:{unit:"mm",format:"a4",orientation:"portrait"},image:{type:"png"}};
    const worker=renderPdf().set(options).from(doc.querySelector(".pay-paper")).toContainer();
    const clone=await worker.get("container"),overlay=clone.parentElement;
    let source;
    try{source=await worker.toCanvas().get("canvas");}
    finally{if(overlay?.isConnected)overlay.remove();}
    if(current!==selected||doc!==frame.contentDocument||!allowed())return;
    // Match A4 exactly and avoid rounding into an extra blank page.
    const page=doc.createElement("canvas");
    page.width=1680;page.height=2375;
    const ctx=page.getContext("2d");ctx.fillStyle="#fff";ctx.fillRect(0,0,page.width,page.height);
    ctx.drawImage(source,0,0,page.width,page.height);
    const pdf=await renderPdf().set(options).from(page,"canvas").toPdf().get("pdf");
    if(current!==selected||doc!==frame.contentDocument||!allowed())return;
    if(pdf.internal.getNumberOfPages()!==1)throw new Error("The PDF did not fit the original A4 page.");
    const safeName=String(current.row.name).replace(/[^a-z0-9 ,._-]/gi,"").trim()||"Employee";
    pdf.save("Payroll slip - "+safeName+" - "+current.data.month+".pdf");
  }catch(e){
    if(current===selected&&allowed())warn("PDF download failed. "+e.message,detailPage);
  }finally{
    if(current===selected){exporting=false;downloadButton.removeAttribute("aria-busy");syncSlipActions();}
  }
});

// Payroll alerts stay in the shared bottom-right toast.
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
  emptySlip();
  if(detailPage.open)detailPage.close();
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
function salaryPanel(row,data,identity){
  const section=node("section",null,"salary-review");
  const items=row.salary_history||[];
  if(items.length){
    const timeline=node("ol");
    for(const item of items){
      const li=node("li"), future=item.effective.slice(0,7)>data.month;
      li.append(node("strong",item.effective+" · SG "+item.sg+" · Step "+item.step),
        node("span",item.reference+(future?" · After this period":"")));
      timeline.append(li);
    }
    section.append(node("h3","Salary history"),timeline);
  }
  const message=node("span");
  message.setAttribute("role","status");
  const toggle=node("button","Record salary change","button outline");
  toggle.type="button";
  toggle.setAttribute("aria-expanded","false");
  const edit=node("form",null,"salary-form");
  edit.id="payroll-salary-form";
  edit.hidden=true;
  toggle.setAttribute("aria-controls",edit.id);
  toggle.addEventListener("click",()=>{
    edit.hidden=!edit.hidden;
    toggle.setAttribute("aria-expanded",String(!edit.hidden));
    toggle.textContent=edit.hidden?"Record salary change":"Cancel";
    message.textContent="";
    if(edit.hidden)edit.reset();
    else date.focus();
  });
  identity.append(message,toggle);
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
    if(!reference.value.trim()){warn("Enter the approval reference.",detailPage);return;}
    const change={employee_no:row.employee_no,effective:date.value,sg:Number(grade.value),step:Number(step.value),
      reference:reference.value.trim(),month:data.month,workbook_sg:row.sg,workbook_step:row.step};
    if(!window.confirm("Save SG "+change.sg+", Step "+change.step+" for "+row.name+" ("+row.employee_no+") effective "+change.effective+"? This adds a permanent history entry."))return;
    const account=session,serial=generation;
    submit.disabled=toggle.disabled=true;message.textContent="Saving…";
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
        message.textContent="";
        warn(e.message,detailPage);
      }
    }
    finally{submit.disabled=toggle.disabled=false;}
  });
  section.append(edit);
  return section;
}
function employeeIdentity(row,full=false){
  const identity=node("div",null,"register-identity");
  const avatar=node("span",registerInitials(row.name),"name-avatar");
  avatar.setAttribute("aria-hidden","true");
  const copy=node("span",null,"payroll-name");
  copy.append(node("strong",row.name));
  if(full){
    const meta=node("small",null,"pay-meta");
    for(const text of [row.position,"SG "+(row.sg??"—"),"Step "+(row.step??"—")]){
      if(text)meta.append(node("span",text));
    }
    copy.append(meta,node("small","Employee no. "+row.employee_no,"pay-employee-no"));
  }
  identity.append(avatar,copy);
  return identity;
}

function hasValue(value){
  return value==null||value===""||Number(value)!==0;
}
function slipEscape(value){
  return String(value??"").replace(/[&<>"']/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
}
function slipCents(value){
  if(value==null||String(value).trim()==="")return null;
  const cents=Math.round(Number(value)*100);
  return Number.isSafeInteger(cents)?cents:null;
}
function slipMoney(value,blank=false,placeholder=null,currency=true){
  if(placeholder)return String(placeholder);
  if(blank)return "";
  if(slipCents(value)==null)return "For verification";
  return currency?fmt(value):Number(value).toLocaleString("en-PH",{minimumFractionDigits:2,maximumFractionDigits:2});
}
function slipMoneyWords(value){
  const cents=slipCents(value);
  if(cents==null)return "For verification";
  const small=["zero","one","two","three","four","five","six","seven","eight","nine","ten","eleven","twelve","thirteen","fourteen","fifteen","sixteen","seventeen","eighteen","nineteen"];
  const tens=["","","twenty","thirty","forty","fifty","sixty","seventy","eighty","ninety"];
  function words(n){
    if(n<20)return small[n];
    if(n<100)return tens[Math.floor(n/10)]+(n%10?"-"+words(n%10):"");
    if(n<1000)return words(Math.floor(n/100))+" hundred"+(n%100?" "+words(n%100):"");
    for(const [size,label] of [[1e12,"trillion"],[1e9,"billion"],[1e6,"million"],[1000,"thousand"]]){
      if(n>=size)return words(Math.floor(n/size))+" "+label+(n%size?" "+words(n%size):"");
    }
  }
  const absolute=Math.abs(cents),pesos=Math.floor(absolute/100),coins=absolute%100;
  const text=(cents<0?"minus ":"")+words(pesos)+" Philippine "+(pesos===1?"peso":"pesos")+
    (coins?" and "+words(coins)+" "+(coins===1?"centavo":"centavos"):"");
  return text[0].toUpperCase()+text.slice(1);
}
function slipPeriod(month){
  const [year,mon]=month.split("-").map(Number);
  const days=new Date(Date.UTC(year,mon,0)).getUTCDate();
  const label=new Intl.DateTimeFormat("en-US",{month:"long",timeZone:"UTC"}).format(new Date(Date.UTC(year,mon-1,1)));
  return label+" 1-"+days+", "+year;
}
function slipKey(label){return String(label||"").toLowerCase().replace(/[^a-z0-9]/g,"");}
function slipEarnings(row){
  const fields=[["Basic Salary:",0],["LWOP",1],["Adjusted salary",2],["P.E.R.A.:",5],["Representation Allowance:",3],["Travel Allowance:",4]];
  return fields.flatMap(([label,i])=>{
    const value=i===0?row.basic:row.earnings[i],item=row.workbook_items?.[i];
    if((i===1||i===2)&&!hasValue(value))return [];
    return [[label,slipMoney(value,i!==0&&Boolean(item?.blank),item?.placeholder)]];
  });
}
function slipDeductions(row){
  const labels={birtax:"BIR Tax:",gsisrlip:"GSIS-RLIP",gsisloanmpl:"GSIS Loan (MPL)",gsiscpl:"GSIS Loan (CPL)",
    gsisloancpl:"GSIS Loan (CPL)",gsismpllite:"GSIS MPL LITE",philhealth:"PhilHealth",pagibig:"PagIBIG",
    pagibigmp2:"PagIBIG MP2",pagibigloanmpl:"PagIBIG Loan (MPL)",pagibigloancalamity:"PagIBIG Loan (Calamity)"};
  const required=new Set(["birtax","gsisrlip","philhealth","pagibig"]);
  const result=[];
  for(const item of row.deduction_items){
    const key=slipKey(item.label);
    if(!required.has(key)&&(item.blank||(!item.placeholder&&!hasValue(item.amount))))continue;
    // Keep Policy vs EML explicit until the source classification is confirmed.
    const label=item.classification_pending?item.label:(item.template_label||labels[key]||item.label);
    result.push([label,slipMoney(item.amount,Boolean(item.blank),item.placeholder)]);
  }
  return result;
}
function slipHold(row,data){
  if(data.unresolved_amounts||data.warnings?.length)return "Check the payroll register before printing or downloading.";
  if(row.issues?.length||row.deduction_items.some(item=>item.classification_pending))return "Resolve the employee's review items before printing or downloading.";
  if([row.basic,row.gross,row.deductions,row.net,row.first,row.second].some(value=>slipCents(value)==null))return "Verify the saved payroll amounts before printing or downloading.";
  return "";
}
function slipDocument(row,data){
  const e=slipEscape;
  const line=([label,value],cls="")=>`<tr class="${cls}"><td>${e(label)}</td><td class="money">${e(value)}</td></tr>`;
  const info=[["NAME OF EMPLOYEE:",row.name],["EMPLOYEE NO:",row.employee_no],["POSITION:",row.position],
    ["PAY PERIOD:",slipPeriod(data.month)],["Salary Grade:",row.sg??"For verification"],["Step:",row.step??"For verification"]];
  const earnings=slipEarnings(row),deductions=slipDeductions(row);
  const extra=[];
  if(hasValue(row.refund))extra.push(["Refund",slipMoney(row.refund)]);
  if(row.due!==undefined&&row.due!==row.net)extra.push(["Net amount due",slipMoney(row.due)]);
  return `<!doctype html><html lang="en"><head><meta charset="utf-8"><title>Payroll slip</title><style>
  @page{size:A4 portrait;margin:0}
  html,body{margin:0;padding:0;background:#fff;color:#000}
  *{box-sizing:border-box}
  .pay-paper{position:relative;width:210mm;min-height:297mm;padding:16.6mm 20mm 10mm 43.3mm;background:#fff;
    font-family:Calibri,Carlito,"Segoe UI",Arial,sans-serif;font-size:9.75pt;line-height:1.17;
    -webkit-print-color-adjust:exact;print-color-adjust:exact}
  .pay-slip{width:114mm;border:1.5pt solid #000;min-width:0;break-inside:avoid}
  .slip-letterhead{min-height:27.8mm;display:grid;grid-template-columns:25% 75%;align-items:center;
    background:#2f5496;color:#fff;text-align:center;font-weight:700;padding:2pt 2pt 1pt}
  .slip-letterhead img{width:65.25pt;height:65.25pt;object-fit:contain;justify-self:center}
  .slip-header-text{min-width:0;display:flex;flex-direction:column;gap:2pt}
  .slip-republic{font-size:10.72pt;margin-bottom:3pt}
  .slip-agency{font-size:9.75pt;line-height:1.22}
  .slip-address{font-size:9.75pt;margin-top:2pt;line-height:1.2}
  .slip-title{font-size:12.67pt;line-height:1.15;margin:0}
  table{border-collapse:collapse;width:100%;table-layout:fixed}
  td{padding:1pt 2pt;vertical-align:middle;overflow-wrap:anywhere}
  .slip-info{margin-top:9.75pt}
  .slip-info td:first-child{width:33.3%}
  .slip-info td:nth-child(2){font-weight:700}
  .slip-info tr{height:15pt}
  .slip-info tr:nth-child(2),.slip-info tr:last-child{height:12.75pt}
  .slip-band{margin:0;background:#1d3795;color:#fff;font-size:9.75pt;line-height:15.75pt;text-align:center;font-weight:700}
  .slip-values{margin-top:8.25pt}
  .slip-values td:first-child{width:74.7%}
  .slip-values tr{height:15.75pt}
  .slip-values .money{border-left:.75pt solid #b7b7b7;text-align:right;white-space:normal;padding-right:5.5pt;
    font-variant-numeric:tabular-nums}
  .slip-values .total{font-weight:700}
  .slip-values .total td{padding-top:7.5pt;padding-bottom:7.5pt}
  .slip-deductions{margin-top:3pt}
  .slip-net{display:grid;grid-template-columns:74.7% 25.3%;align-items:center;min-height:18pt;padding:1pt 2pt}
  .slip-words{font-size:6.82pt;text-align:center;padding:0 2pt}
  .slip-net-amount{font-size:13.65pt;text-align:right;line-height:1.15;padding-right:3.5pt;overflow-wrap:anywhere}
  .slip-cutoffs{font-size:10.72pt;margin:0}
  .slip-cutoffs tr{height:15pt}
  .slip-cutoffs td:last-child{border-left:0}
  .slip-adjustments{margin-top:0}
  @media print{html,body{width:210mm}.pay-paper{min-height:296.8mm}}
  </style></head><body><main class="pay-paper"><article class="pay-slip" aria-label="Payroll slip">
  <header class="slip-letterhead"><img src="/static/images/payroll-slip-seal.webp" alt="NCSC seal">
  <div class="slip-header-text"><div class="slip-republic">Republic of the Philippines</div>
  <div class="slip-agency">NATIONAL COMMISSION OF SENIOR CITIZENS<br>REGION I</div>
  <div class="slip-address">2nd Floor Shania Tower, City of San Fernando, La Union</div>
  <h1 class="slip-title">PAYROLL SLIP</h1></div></header>
  <table class="slip-info" aria-label="Employee information"><tbody>${info.map(([label,value])=>`<tr><td>${e(label)}</td><td>${e(value)}</td></tr>`).join("")}</tbody></table>
  <h2 class="slip-band">EARNINGS</h2><table class="slip-values" aria-label="Earnings"><tbody>
  ${earnings.map(item=>line(item)).join("")}${line(["GROSS COMPENSATIONS:",slipMoney(row.gross)],"total")}</tbody></table>
  <h2 class="slip-band">DEDUCTIONS</h2><table class="slip-values slip-deductions" aria-label="Deductions"><tbody>
  ${deductions.map(item=>line(item)).join("")}${line(["TOTAL DEDUCTIONS",slipMoney(row.deductions)],"total")}</tbody></table>
  <h2 class="slip-band">NET SALARY</h2><div class="slip-net"><span class="slip-words">${e(slipMoneyWords(row.net))}</span><strong class="slip-net-amount">${e(slipMoney(row.net))}</strong></div>
  ${extra.length?`<table class="slip-values slip-adjustments" aria-label="Other payment amounts"><tbody>${extra.map(item=>line(item)).join("")}</tbody></table>`:""}
  <table class="slip-values slip-cutoffs" aria-label="Payment distribution"><tbody>
  ${line(["1st Half Pay:",slipMoney(row.first,false,null,false)])}${line(["2nd Half Pay:",slipMoney(row.second,false,null,false)])}</tbody></table>
  </article></main></body></html>`;
}

// Keep the original diagnostic text in the API. Use field names in the review toast.
function reviewMessage(message){
  return message
    .replace(/^Cutoffs [A-Z]+\d+ \+ [A-Z]+\d+/,"Combined cutoffs")
    .replace(/^Check [A-Z]+\d+ against the selected period/,"Check the workbook heading against the selected period")
    .replace(/^Multiple period references \([^)]+\)/,"Multiple period references")
    .replace(/^Check [A-Z]+\d+ separately\. The historical GFAL line uses [A-Z]+\d+\./,"Verify the first GFAL amount separately. The historical payslip uses the second GFAL amount.")
    .replace(/^Check [A-Z]+\d+(?= against the payslip|\. No unique payslip)/,"Check the GSIS deduction")
    .replace(/^[A-Z]+\d+ differs from the/,"Basic pay differs from the")
    .replace(/ at [A-Z]+\d+\./g,".")
    .replace(/ \([A-Z]+\d+\)/g,"");
}

function details(row,data,saved=false){
  if(!allowed())return;
  if(!saved){
    selected={row,data,index:data.rows.indexOf(row),top:registerScroll.scrollTop,left:registerScroll.scrollLeft};
    zoomMode="fit";
  }
  if(!selected)return;
  // Continue to use the register's saved values, even after a salary history entry.
  selected.hold=slipHold(row,data);
  clearPayrollToast();
  title.textContent=row.name;
  period.textContent=monthLabel(data.month);
  body.replaceChildren();
  if(row.salary_check){
    const actions=node("div",null,"payroll-slip-salary-actions");
    body.append(actions,salaryPanel(row,data,actions));
    if(saved)actions.querySelector('[role="status"]').textContent="Salary record saved.";
  }
  slipReady=false;
  frame.hidden=false;canvas.hidden=false;q("payroll-slip-zoom-controls").hidden=false;
  frame.srcdoc=slipDocument(row,data);
  if(!detailPage.open)detailPage.showModal();
  stage.scrollTop=0;stage.scrollLeft=0;
  updateSlipZoom();syncSlipActions();
  const target=saved?body.querySelector("button"):title;
  (target||back).focus({preventScroll:true});
  const alerts=(row.review_details??row.issues).map(reviewMessage);
  if(row.deduction_items.some(item=>item.classification_pending)){
    alerts.push("The register says GSIS Policy and the payslip says EML. Confirm the loan type before issuing.");
  }
  if(alerts.length)warn(alerts.join(" "),detailPage);
}
function registerWarning(data){
  if(data.unresolved_amounts){
    const n=data.unresolved_amounts;
    const reason=data.warnings?.[0]||n+(n===1?" source amount requires":" source amounts require")+" verification.";
    return reason.includes("on hold")?reason:"Payslips on hold. "+reason;
  }
  if(data.warnings?.length)return data.warnings.map(reviewMessage).join(" ");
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
    tr.append(sg);
    for(const val of [row.step??"—",...["basic","gross","deductions","net","first","second"].map(k=>fmt(row[k]))])tr.append(node("td",String(val)));
    const action=node("td",null,"directory-action-cell"),button=node("button",row.issues.length?"Review":"View","button row-action admin-aja-review-action");button.type="button";button.dataset.actionKind=row.issues.length?"review":"view";button.addEventListener("click",()=>details(row,data));action.append(button);tr.append(action);tbody.append(tr);
  }
  closeMenu();q("payroll-history").hidden=true;result.hidden=false;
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