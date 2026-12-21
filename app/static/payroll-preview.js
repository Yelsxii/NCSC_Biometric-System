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
let activeSource=null;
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
const preparation=node("section",null,"payroll-preparation");
preparation.id="payroll-preparation";preparation.hidden=true;preparation.tabIndex=-1;
preparation.setAttribute("aria-label","Employee payroll preparation");
result.append(preparation);
let preparing=null;
const registerBack=q("payroll-close-result");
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
const paperSelect=q("payroll-slip-preview-paper");
fields.replaceChildren(paperSelect.closest("label"));
paperSelect.value="a4";
const loading=node("div",null,"admin-aja-loading");loading.id="payroll-slip-loading";
loading.append(node("span"),document.createTextNode("Preparing document…"));
loading.setAttribute("role","status");loading.hidden=true;stage.prepend(loading);
const holdMessage=node("p",null,"payroll-print-hold");
holdMessage.hidden=true;holdMessage.setAttribute("role","status");
settings.append(holdMessage);
const standardWidth=210/25.4*96,standardHeight=297/25.4*96;
let selected=null,slipReady=false,exporting=false,zoomMode="manual",zoomScale=.75,paperWidth=standardWidth,paperHeight=standardHeight;
let slipSequence=0,slipController=null,exportController=null,sealReady=null;
function updateSlipZoom(){
  if(!selected||!detailPage.open)return;
  if(zoomMode==="fit"){
    const style=getComputedStyle(stage),px=v=>parseFloat(v)||0;
    const width=stage.clientWidth-px(style.paddingLeft)-px(style.paddingRight),height=stage.clientHeight-px(style.paddingTop)-px(style.paddingBottom);
    if(width>0&&height>0)zoomScale=Math.max(.12,Math.min(1,width/paperWidth,height/paperHeight));
  }
  canvas.style.width=paperWidth*zoomScale+"px";
  canvas.style.height=paperHeight*zoomScale+"px";
  frame.style.width=paperWidth*zoomScale+"px";
  frame.style.height=paperHeight*zoomScale+"px";
  zoomValue.textContent=Math.round(zoomScale*100)+"%";
  zoomFit.setAttribute("aria-pressed",String(zoomMode==="fit"));
  zoomOut.disabled=zoomScale<=.12;
  zoomIn.disabled=zoomScale>=2;
}
function zoomSlip(direction){
  zoomMode=direction?"manual":"fit";
  if(direction)zoomScale=Math.max(.12,Math.min(2,Math.round((zoomScale+direction*.15)*100)/100));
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
  paperSelect.disabled=exporting;
  downloadButton.disabled=printButton.disabled;
}
function cancelSlip(){
  slipSequence++;slipController?.abort();slipController=null;exportController?.abort();exportController=null;slipReady=false;exporting=false;
}
function emptySlip(){
  cancelSlip();exporting=false;paperWidth=standardWidth;paperHeight=standardHeight;loading.hidden=true;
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
  if(preparing&&preparing.data===activeSource?.data){
    preparation.querySelector("#payroll-prepare-preview")?.focus({preventScroll:true});
    return;
  }
  registerScroll.scrollTop=top;registerScroll.scrollLeft=left;
  const trigger=q("payroll-rows").rows[index]?.querySelector("button");
  (trigger||q("payroll-close-result")).focus({preventScroll:true});
}
back.addEventListener("click",backToRegister);
detailPage.addEventListener("cancel",event=>{event.preventDefault();backToRegister();});
detailPage.addEventListener("close",()=>{if(!detailPage.open&&selected)backToRegister();});
function slipFailure(error,current,serial){
  if(current!==selected||serial!==slipSequence||!allowed())return;
  loading.hidden=true;slipReady=false;frame.hidden=true;canvas.hidden=true;
  current.hold="Could not prepare the payroll slip.";
  syncSlipActions();warn(current.hold+" "+error.message,detailPage);
}
function slipPayload(current,source,paper,previewOnly=false){
  if(!source||source.data!==current.data||!current.data.sha256)throw new Error("Reopen the monthly payroll register.");
  const payload=new FormData();
  for(const [key,value] of Object.entries({employee_no:current.row.employee_no,month:current.data.month,sha256:current.data.sha256,paper,
    new_deductions_confirmed:Boolean(current.row.new_deductions_confirmed),preview_only:previewOnly}))payload.append(key,value);
  if(source.id)payload.append("source_id",source.id);
  else payload.append("file",source.file);
  return payload;
}
function validateSlipPreview(preview){
  if(!preview||![preview.width,preview.height,preview.paper_width,preview.paper_height].every(v=>Number.isFinite(v)&&v>0&&v<10000)||typeof preview.svg!=="string")throw new Error("Invalid document dimensions.");
  return preview;
}
function prepareSlipSeal(){
  if(!sealReady){
    const seal=new Image();seal.src="/static/images/payroll-slip-seal.webp?v=2";
    sealReady=seal.decode().catch(error=>{sealReady=null;throw error;});
  }
  return sealReady;
}
async function requestSlip(){
  if(!selected||!allowed()||!detailPage.open||exporting)return;
  const current=selected,source=activeSource,paper=paperSelect.value,serial=++slipSequence;
  const valid=()=>current===selected&&serial===slipSequence&&allowed()&&detailPage.open;
  slipReady=false;current.hold="";frame.hidden=true;canvas.hidden=true;loading.hidden=Boolean(current.previews);
  q("payroll-slip-zoom-controls").hidden=true;
  syncSlipActions();
  void prepareSlipSeal().catch(()=>{}); // Load the shared image alongside the source request.
  try{
    if(!current.previews&&!current.previewRequest){
      const controller=new AbortController();slipController=controller;
      current.previewRequest=api("/api/payroll/slip",{method:"POST",body:slipPayload(current,source,paper,true),signal:controller.signal})
        .then(result=>{
          const previews={a4:validateSlipPreview(result.previews?.a4),folio:validateSlipPreview(result.previews?.folio)};
          if(current===selected&&allowed()&&detailPage.open)current.previews=previews;
          return previews;
        }).finally(()=>{current.previewRequest=null;if(slipController===controller)slipController=null;});
    }
    const previews=current.previews||await current.previewRequest;
    if(!valid())return;
    const preview=previews[paper];
    current.hold=preview.hold||"";
    paperWidth=preview.width*96/72;paperHeight=preview.height*96/72;
    frame.srcdoc=slipFrameDocument(preview,serial,paper);
    updateSlipZoom();syncSlipActions();
  }catch(e){if(valid()&&e.name!=="AbortError")slipFailure(e,current,serial);}
}
paperSelect.addEventListener("change",()=>{void requestSlip();});
frame.addEventListener("load",async ()=>{
  const current=selected,doc=frame.contentDocument,serial=slipSequence;
  if(!current||doc?.body?.dataset.slip!==String(serial))return;
  try{
    await Promise.all([doc.fonts?.ready,prepareSlipSeal()]);
    if(current!==selected||serial!==slipSequence||doc!==frame.contentDocument||!allowed()||!detailPage.open)return;
    loading.hidden=true;frame.hidden=false;canvas.hidden=false;
    q("payroll-slip-zoom-controls").hidden=false;
    slipReady=true;updateSlipZoom();syncSlipActions();
  }catch(e){slipFailure(e,current,serial);}
});
printButton.addEventListener("click",()=>{
  if(printButton.disabled||!allowed()||!detailPage.open)return;
  frame.contentWindow.focus();frame.contentWindow.print();
});
downloadButton.addEventListener("click",async ()=>{
  if(downloadButton.disabled||!allowed()||!detailPage.open)return;
  const current=selected,source=activeSource,paper=paperSelect.value,serial=slipSequence;
  const controller=new AbortController();exportController=controller;
  const valid=()=>current===selected&&serial===slipSequence&&allowed()&&detailPage.open;
  exporting=true;downloadButton.setAttribute("aria-busy","true");syncSlipActions();
  try{
    const preview=await api("/api/payroll/slip",{method:"POST",body:slipPayload(current,source,paper),signal:controller.signal});
    if(!valid())return;
    if(preview.hold||!preview.pdf){current.hold=preview.hold||"Could not prepare the PDF.";throw new Error(current.hold);}
    const bytes=Uint8Array.from(atob(preview.pdf),char=>char.charCodeAt(0));
    const url=URL.createObjectURL(new Blob([bytes],{type:"application/pdf"}));
    const safeName=String(current.row.name).replace(/[^a-zA-Z0-9 ,._-]/g,"").trim()||"Employee";
    const a=node("a");a.href=url;a.download="Payroll slip - "+safeName+" - "+current.data.month+".pdf";
    document.body.append(a);a.click();a.remove();setTimeout(()=>URL.revokeObjectURL(url),1000);
  }catch(e){if(valid()&&e.name!=="AbortError")warn("PDF download failed. "+e.message,detailPage);}
  finally{if(exportController===controller)exportController=null;if(valid()){exporting=false;downloadButton.removeAttribute("aria-busy");syncSlipActions();}}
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
  activeSource=null;clearPayrollToast();
  resetPreparation();selected=null;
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
function captureNavigation(){
  return {year:selectedYear,source:activeSource?.id||null,employee:preparing?.row?.employee_no||null,
    slip:detailPage.open, paper:paperSelect.value,archiveScroll:carousel.scrollTop,registerScroll:registerScroll.scrollTop,
    detailScroll:preparation.querySelector('.payroll-prep-left')?.scrollTop||0};
}
async function enter(restored){
  reset();const owner=session;
  if(typeof restored?.year==='string'&&/^\d{4}$/.test(restored.year))selectedYear=restored.year;
  await loadHistory();
  if(!restored||!allowed()||session!==owner)return;
  carousel.scrollTop=workspaceScroll(restored.archiveScroll);
  const item=history.find(item=>!item.special&&item.id===restored.source);
  if(!item)return; // A local file selection cannot be restored on reload.
  await reviewHistory(item,null);
  if(!allowed()||session!==owner||activeSource?.id!==item.id)return;
  registerScroll.scrollTop=workspaceScroll(restored.registerScroll);
  const data=activeSource.data,row=data.rows.find(row=>row.employee_no===restored.employee);
  if(!row)return;
  openPreparation(row,data);
  const pane=preparation.querySelector('.payroll-prep-left');if(pane)pane.scrollTop=workspaceScroll(restored.detailScroll);
  if(restored.slip&&!needsNewDeductionVerification(row))details(row,data,restored.paper);
}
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
function salaryPanel(row,data,metrics){
  const section=node("section",null,"salary-review");
  const items=row.salary_history||[];
  const effective=data.month+"-01";
  const baseline=items.find(item=>item.effective<=effective)||row;
  const actions=node("div",null,"payroll-salary-actions");
  const message=node("span",null,"payroll-salary-status");
  message.setAttribute("role","status");
  const toggle=node("button",null,"leave-adjust-trigger");
  toggle.type="button";toggle.id="payroll-salary-change";
  toggle.innerHTML='<svg viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" aria-hidden="true"><path d="M3 5h14M3 10h14M3 15h14"/><circle cx="7" cy="5" r="2" fill="currentColor" stroke="none"/><circle cx="13" cy="10" r="2" fill="currentColor" stroke="none"/><circle cx="8" cy="15" r="2" fill="currentColor" stroke="none"/></svg>';
  toggle.append(node("span","Adjust"));
  const dialog=node("dialog",null,"app-dialog edit-dialog");
  dialog.id="payroll-salary-dialog";dialog.setAttribute("aria-labelledby","payroll-salary-title");
  toggle.setAttribute("aria-haspopup","dialog");toggle.setAttribute("aria-controls",dialog.id);
  const head=node("div",null,"app-dialog-head"),heading=node("div",null,"dialog-heading");
  const title=node("h2","Adjust salary");title.id="payroll-salary-title";heading.append(title);
  const close=node("button",null,"preview-close");close.type="button";close.id="payroll-salary-close";
  close.setAttribute("aria-label","Close salary adjustment");
  close.innerHTML='<svg width="18" height="18" viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.8" stroke-linecap="round" aria-hidden="true"><path d="M6 6l12 12M18 6L6 18"/></svg>';
  head.append(heading,close);
  const edit=node("form");edit.id="payroll-salary-form";
  const body=node("div",null,"app-dialog-body"),fields=node("div",null,"profile-form-grid");
  const error=node("p",null,"form-error");error.setAttribute("role","alert");error.hidden=true;
  let historyToggle=null, records=null;
  toggle.addEventListener("click",()=>{
    if(!allowed()||preparing?.saving||dialog.open)return;
    grade.value=String(baseline.sg??"");step.value=String(baseline.step??"");
    syncSaveState();
    error.hidden=true;error.textContent="";message.textContent="";
    dialog.showModal();grade.focus();
  });
  const dismiss=()=>{if(!preparing?.saving)dialog.close();};
  close.addEventListener("click",dismiss);
  dialog.addEventListener("cancel",event=>{if(preparing?.saving)event.preventDefault();});
  dialog.addEventListener("close",()=>{if(preparation.contains(section))toggle.focus({preventScroll:true});});
  actions.append(toggle);
  if(items.length){
    historyToggle=node("button","Salary records","leave-adjust-trigger");
    historyToggle.type="button";historyToggle.id="payroll-salary-records-open";
    records=node("div",null,"payroll-salary-records");
    records.id="payroll-salary-records";records.hidden=true;
    historyToggle.setAttribute("aria-expanded","false");
    historyToggle.setAttribute("aria-controls",records.id);
    const table=node("table",null,"records-table");
    const heading=node("thead"),headerRow=node("tr");
    for(const headingText of ["Effective date","SG","Step","Record source / reference"])headerRow.append(node("th",headingText));
    heading.append(headerRow);
    const body=node("tbody");
    for(const item of items){
      const tr=node("tr"),future=item.effective.slice(0,7)>data.month;
      for(const value of [item.effective+(future?" (future)":""),String(item.sg),String(item.step),item.reference])tr.append(node("td",value));
      body.append(tr);
    }
    table.append(heading,body);records.append(table);
    historyToggle.addEventListener("click",()=>{
      records.hidden=!records.hidden;historyToggle.setAttribute("aria-expanded",String(!records.hidden));
    });
    actions.append(historyToggle);
  }
  const salaryHeader=node("div",null,"payroll-salary-heading");
  salaryHeader.append(node("h3","Salary information"),actions);
  section.append(salaryHeader,metrics,message);
  edit.autocomplete="off";
  function field(title,type,attrs={}){
    const label=node("label",title), input=node("input");
    input.type=type;input.required=true;
    Object.assign(input,attrs);
    label.append(input);fields.append(label);return input;
  }
  const grade=field("Salary grade","number",{min:1,max:33,step:1}), step=field("Step","number",{min:1,max:8,step:1});
  const cancel=node("button","Cancel","button outline");cancel.type="button";cancel.addEventListener("click",dismiss);
  const submit=node("button","Save adjustment","button primary");submit.type="submit";submit.id="payroll-salary-save";submit.disabled=true;
  function canSave(){
    const sg=Number(grade.value),st=Number(step.value);
    return Number.isInteger(sg)&&sg>=1&&sg<=33&&Number.isInteger(st)&&st>=1&&st<=(sg===33?2:8)&&
      (sg!==baseline.sg||st!==baseline.step);
  }
  function syncSaveState(){
    step.max=Number(grade.value)===33?2:8;
    submit.disabled=Boolean(preparing?.saving)||!canSave();
  }
  for(const input of [grade,step])for(const event of ["input","change"])input.addEventListener(event,()=>{error.hidden=true;error.textContent="";syncSaveState();});
  const footer=node("div",null,"app-dialog-footer");footer.append(cancel,submit);
  body.append(fields);
  if(baseline!==row&&(baseline.sg!==row.sg||baseline.step!==row.step))body.append(node("p","Based on the recorded salary grade and step.","payroll-salary-hint"));
  body.append(node("p","Effective "+effective+" (start of selected payroll month). For approved full-month changes only; correct and re-import the Accounting workbook before issuing the revised payslip.","payroll-salary-hint"),error);
  edit.append(body,footer);dialog.append(head,edit);
  edit.addEventListener("submit",async event=>{
    event.preventDefault();
    if(!dialog.open||!allowed()||submit.disabled||!canSave()||preparing?.row!==row||preparing?.data!==data)return;
    const change={employee_no:row.employee_no,sg:Number(grade.value),step:Number(step.value),
      month:data.month,workbook_sg:row.sg,workbook_step:row.step};
    error.hidden=true;error.textContent="";
    const account=session,serial=generation,current=preparing;
    current.saving=true;syncPreparationActions();
    submit.disabled=toggle.disabled=close.disabled=cancel.disabled=grade.disabled=step.disabled=true;if(historyToggle)historyToggle.disabled=true;submit.textContent="Saving…";
    try{
      const saved=await api("/api/payroll/salary-history",{method:"POST",body:JSON.stringify(change)});
      if(session!==account||!allowed()||generation!==serial)return;
      row.salary_history=saved.records;
      if(row.history_issue){
        row.issues=row.issues.filter(issue=>issue!==row.history_issue);
        row.review_details=row.review_details.filter(issue=>issue!==row.history_issue);
      }
      row.history_issue=saved.history_issue;
      if(row.history_issue){row.issues.push(row.history_issue);row.review_details.push(row.history_issue);}
      data.review_count=data.rows.filter(r=>r.issues.length).length;
      render(data,true);
      if(preparing===current){
        current.saving=false;dialog.close();renderPreparation(true);
        preparation.querySelector(".salary-review button")?.focus({preventScroll:true});
      }
    }catch(e){
      if(session===account&&generation===serial&&preparing===current&&preparation.contains(section)){
        error.textContent=e.message;error.hidden=false;
      }
    }
    finally{current.saving=false;submit.textContent="Save adjustment";toggle.disabled=close.disabled=cancel.disabled=grade.disabled=step.disabled=false;if(historyToggle)historyToggle.disabled=false;syncSaveState();if(preparing===current)syncPreparationActions();}
  });
  section.append(dialog);if(records)section.append(records);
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
    for(const text of [row.position]){
      if(text)meta.append(node("span",text));
    }
    copy.append(meta,node("small","Employee no. "+row.employee_no,"pay-employee-no"));
  }
  identity.append(avatar,copy);
  return identity;
}

function slipFrameDocument(preview,serial,paper){
  const size=paper==="folio"?"8.5in 13in":"A4 portrait";
  // No canvas or screenshot: the same point-based geometry is used in the PDF.
  return `<!doctype html><html lang="en"><head><meta charset="utf-8"><title>Payroll slip</title><style>
    @page{size:${size};margin:0}
    html,body{margin:0;padding:0;background:#fff;width:100%;height:100%;overflow:hidden}
    svg{display:block;width:100%;height:100%;print-color-adjust:exact;-webkit-print-color-adjust:exact}
    @media print{html,body,svg{width:${preview.paper_width}pt;height:${preview.paper_height-.05}pt}}
    </style></head><body data-slip="${serial}">${preview.svg}</body></html>`;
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

function preparationAlerts(row,data){
  const alerts=[...(data.warnings||[]),...(row.review_details??row.issues??[])];
  if(data.unresolved_amounts&&!data.warnings?.length)alerts.push("Resolve the source amounts before issuing payslips.");
  if(row.deduction_items.some(item=>item.classification_pending)){
    alerts.push("The register says GSIS Policy and the payslip says EML. Confirm the loan type before issuing.");
  }
  return [...new Set(alerts)];
}
function prepAmount(item){
  if(item.placeholder)return String(item.placeholder);
  return item.blank?"":fmt(item.amount);
}
function prepGroup(title,entries){
  const section=node("section",null,"payroll-prep-group");
  if(title)section.append(node("h3",title));
  const list=node("dl",null,"payroll-prep-values");
  for(const [label,value,cls] of entries){
    list.append(node("dt",label),node("dd",value,cls));
  }
  section.append(list);return section;
}
function resetPreparation(){
  const salaryDialog=preparation.querySelector("#payroll-salary-dialog");
  if(salaryDialog?.open)salaryDialog.close();
  preparing=null;preparation.replaceChildren();preparation.hidden=true;
  registerScroll.hidden=false;registerBack.disabled=false;
  registerBack.setAttribute("aria-label","Back to payroll archive");
}
function backToEmployeeList(){
  if(!preparing||preparing.saving)return;
  const {index,top,left,data}=preparing;
  resetPreparation();clearPayrollToast();
  q("payroll-result-title").textContent=monthLabel(data.month)+" payroll";
  registerScroll.scrollTop=top;registerScroll.scrollLeft=left;
  (q("payroll-rows").rows[index]?.querySelector("button")||registerBack).focus({preventScroll:true});
}
function needsNewDeductionVerification(row){
  return Boolean(row.new_deduction_columns?.length&&!row.new_deductions_confirmed);
}
function syncPreparationActions(){
  if(!preparing)return;
  registerBack.disabled=Boolean(preparing.saving);
  const preview=q("payroll-prepare-preview"),correct=q("payroll-correct-source");
  if(preview)preview.disabled=Boolean(preparing.saving||needsNewDeductionVerification(preparing.row));
  if(correct)correct.disabled=Boolean(preparing.saving);
}
function openPreparation(row,data){
  if(!allowed()||activeSource?.data!==data||preparing?.saving)return;
  preparing={row,data,index:data.rows.indexOf(row),top:registerScroll.scrollTop,left:registerScroll.scrollLeft,saving:false};
  clearPayrollToast();renderPreparation();
  // Each employee starts at the top, including after reviewing a long ledger.
  for(const pane of [preparation,preparation.querySelector(".payroll-prep-left"),preparation.querySelector(".payroll-prep-paycard")]){
    if(pane){pane.scrollTop=0;pane.scrollLeft=0;}
  }
  preparation.focus({preventScroll:true});
  const alerts=preparationAlerts(row,data);
  if(alerts.length)warn(reviewMessage(alerts[0]));
}
function renderPreparation(saved=false){
  if(!preparing)return;
  const {row,data}=preparing;
  const alerts=preparationAlerts(row,data);
  const held=alerts.length>0||["basic","gross","deductions","net","first","second"].some(k=>row[k]==null);
  registerScroll.hidden=true;preparation.hidden=false;
  q("payroll-result-title").textContent="Payroll details";
  registerBack.setAttribute("aria-label","Back to employee payroll register");
  const head=node("div",null,"payroll-prep-head");
  const identity=employeeIdentity(row,true);
  const period=node("div",null,"payroll-prep-period");
  period.append(node("span","Pay period"),node("strong",monthLabel(data.month)));
  head.append(identity,period);

  const salary=row.salary_check;
  const salaryEntries=[["Salary grade",String(row.sg??"—"),"payroll-grade-value"],["Step",String(row.step??"—"),"payroll-grade-value"],
    ["Basic salary",fmt(row.basic),"payroll-basic-value"]];
  if(salary)salaryEntries.push(["Rate check",salary.status==="match"?"✓ Matches schedule":"For verification",salary.status==="match"?"payroll-prep-match":"payroll-prep-review"]);
  const salaryGroup=node("section",null,"payroll-prep-salary");
  const metrics=node("dl",null,"payroll-prep-metrics");
  for(const [label,value,cls] of salaryEntries){
    const metric=node("div",null,"payroll-prep-metric");
    const dd=node("dd");
    if(label==="Rate check"){
      dd.append(node("span",value,"payroll-rate-status "+cls));
    }else dd.append(node("span",value,cls));
    metric.append(node("dt",label),dd);metrics.append(metric);
  }
  const salaryControls=salaryPanel(row,data,metrics);
  if(saved){
    salaryControls.querySelector("[role=status]").textContent="Salary record saved.";
  }
  salaryGroup.append(salaryControls);
  const deductions=(row.deduction_items||[]).filter(item=>!item.blank);
  const earningsLabels=["Basic salary","LWOP","Adjusted salary","RA","TA","PERA"];
  const earnings=(row.workbook_items||[]).slice(0,6).flatMap((item,i)=>item.blank?[]:[[earningsLabels[i],prepAmount(item)]]);
  if(!earnings.length)earnings.push(["Basic salary",fmt(row.basic)]);
  const pay=node("section",null,"payroll-prep-paycard");
  pay.append(node("h3","Payroll review"));
  const total=node("div",null,"live-kpi kpi-in payroll-net-total");
  const netText=node("div",null,"kpi-text");
  netText.append(node("small","Monthly net salary"),node("strong",fmt(row.net)));
  total.append(netText);
  pay.append(total);
  const totals=[["Gross pay",fmt(row.gross)],["Total deductions",row.deductions==null?fmt(null):"−"+fmt(row.deductions)]];
  if(row.refund==null||Number(row.refund)!==0)totals.push(["Refund",fmt(row.refund)]);
  if(row.due==null||row.due!==row.net)totals.push(["Net amount due",fmt(row.due)]);
  pay.append(prepGroup("",totals));
  // Display the proportion only for a complete, nonnegative and balanced split.
  // These figures are derived for presentation; they never change workbook pay.
  const gross=Number(row.gross), net=Number(row.net), deductedTotal=Number(row.deductions);
  if([row.gross,row.net,row.deductions].every(value=>value!=null&&value!==""&&Number.isFinite(Number(value)))&&
      gross>0&&net>=0&&deductedTotal>=0&&Math.round(gross*100)===Math.round(net*100)+Math.round(deductedTotal*100)){
    const share=net/gross*100;
    const split=node("div",null,"payroll-pay-split");
    const bar=node("div",null,"payroll-pay-bar"), fill=node("span");
    bar.setAttribute("aria-hidden","true");fill.setAttribute("style","--payroll-net-share:"+share+"%");
    if(share===0)fill.setAttribute("data-empty","true");
    bar.append(fill);
    const labels=node("div",null,"payroll-pay-share");
    labels.append(node("span","Net pay "+share.toFixed(1)+"%"),node("span","Deductions "+(100-share).toFixed(1)+"%"));
    split.append(bar,labels);pay.append(split);
  }
  const distribution=node("section",null,"payroll-cutoff-section");
  distribution.append(node("h3","Payment distribution"));
  const cutoffs=node("div",null,"payroll-cutoff-grid");
  for(const [label,value] of [["First cutoff",row.first],["Second cutoff",row.second]]){
    const cutoff=node("div",null,"payroll-cutoff");
    cutoff.append(node("span",label),node("strong",fmt(value)));cutoffs.append(cutoff);
  }
  distribution.append(cutoffs);pay.append(distribution);
  // Keep the actual confirmation immediately below the payment breakdown.
  // The PDF route continues to enforce this acknowledgement independently.
  const newColumns=row.new_deduction_columns||[];
  if(newColumns.length){
    const confirm=node("label",null,"admin-aja-verification payroll-new-confirm");
    const checkbox=node("input");checkbox.type="checkbox";checkbox.checked=Boolean(row.new_deductions_confirmed);
    const visual=node("span",null,"admin-aja-check-visual");visual.setAttribute("aria-hidden","true");
    visual.innerHTML='<svg viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="2.1" stroke-linecap="round" stroke-linejoin="round"><path d="m5 10 3.2 3.2L15 6.4" pathLength="1"/></svg>';
    checkbox.addEventListener("change",()=>{row.new_deductions_confirmed=checkbox.checked;syncPreparationActions();});
    confirm.append(checkbox,visual,node("span","I have verified the new deductions against Accounting's workbook."));
    pay.append(confirm);
  }
  // Preserve actionable hold reasons without taking over the entire page.
  if(held){
    const review=node("details",null,"payroll-source-checks");
    const periodMismatch=alerts.some(alert=>/against the selected period/.test(alert));
    review.append(node("summary",periodMismatch?"Pay period mismatch (export on hold)":"Source requires review (export on hold)"));
    const list=node("ul");
    for(const alert of alerts.length?alerts:["Verify the saved workbook amounts."])list.append(node("li",reviewMessage(alert)));
    const correct=node("button","Import corrected workbook","button outline");correct.type="button";correct.id="payroll-correct-source";
    correct.addEventListener("click",()=>{
      if(preparing?.saving||!allowed())return;
      clearPayrollToast();clearImport();setAttendanceMonth("payroll-month",data.month);importDialog.showModal();
    });
    review.append(list,node("p","Preview is available; printing and downloading remain on hold."),correct);
    pay.append(review);
  }
  const preview=node("button","View payslip","button primary record-create-action");
  preview.type="button";preview.id="payroll-prepare-preview";
  preview.addEventListener("click",()=>details(row,data));
  pay.append(preview);
  const groups=node("div",null,"payroll-prep-grid");
  const lines=node("div",null,"payroll-prep-lines");
  const ledgerHead=node("div",null,"payroll-ledger-title");
  ledgerHead.append(node("h3","Payroll breakdown"));
  const zeroToggle=node("button","Hide zero amounts","payroll-zero-toggle");
  zeroToggle.type="button";zeroToggle.setAttribute("aria-pressed","false");ledgerHead.append(zeroToggle);
  const ledger=node("div",null,"payroll-prep-ledger");
  function ledgerColumn(title,entries,amount,isDeduction){
    const column=node("section",null,"payroll-ledger-column");
    const heading=node("div",null,"payroll-ledger-heading "+(isDeduction?"payroll-deduction-heading":"payroll-earnings-heading"));
    // Same translucent surface/light layers as the monthly archive cards.
    const glass=node("div",null,"payroll-month-glass");glass.setAttribute("aria-hidden","true");
    glass.append(node("span",null,"payroll-glow payroll-ledger-pool"),node("span",null,"payroll-glow glow-reflection payroll-ledger-reflection"));
    const headingText=node("div");headingText.append(node("h3",title),node("strong",fmt(amount)));
    heading.append(glass,headingText,node("span",entries.length+" items","payroll-ledger-count"));
    const body=node("div",null,"payroll-ledger-body");
    const rows=entries.map(item=>{
      const [label,value,zero,extra]=isDeduction?[item.label,prepAmount(item),item.amount!=null&&Number(item.amount)===0,item]:
        [item[0],item[1],Number(String(item[1]).replace(/[^0-9.-]/g,""))===0,null];
      const line=node("div",null,"payroll-ledger-row"+(zero?" payroll-ledger-zero":""));line.append(node("span",label,"payroll-ledger-label"),node("strong",value));
      if(extra?.new_column)line.append(node("em","New","payroll-new-deduction"));
      body.append(line);return {line,zero};
    });
    column.append(heading,body);return {column,rows,count:heading.querySelector(".payroll-ledger-count")};
  }
  const earned=ledgerColumn("Earnings",earnings,row.gross,false);
  const deducted=ledgerColumn("Deductions",deductions.length?deductions:[{label:"No populated fields",amount:null}],row.deductions,true);
  ledger.append(earned.column,deducted.column);lines.append(ledgerHead,ledger);
  let hiddenZeros=false;
  zeroToggle.addEventListener("click",()=>{
    const hidden=hiddenZeros=!hiddenZeros;
    zeroToggle.setAttribute("aria-pressed",String(hidden));zeroToggle.textContent=hidden?"Show zero amounts":"Hide zero amounts";
    for(const group of [earned,deducted]){
      for(const {line,zero} of group.rows)line.hidden=hidden&&zero;
      group.count.textContent=group.rows.filter(x=>!x.line.hidden).length+" items";
    }
  });
  const employee=node("div",null,"payroll-prep-employee");employee.append(head,salaryGroup);
  preparation.replaceChildren();
  const left=node("div",null,"payroll-prep-left");left.setAttribute("role","region");left.setAttribute("aria-label","Employee information and payroll breakdown");left.tabIndex=0;left.append(employee,lines);
  pay.setAttribute("aria-label","Payroll review");
  // The review stays beside the entire employee and payroll breakdown surface.
  groups.append(left,pay);
  preparation.append(groups);
  syncPreparationActions();
}

function details(row,data,paper='a4'){
  if(!allowed()||preparing?.row!==row||preparing?.data!==data||preparing.saving||needsNewDeductionVerification(row))return;
  selected={row,data,index:preparing.index,top:preparing.top,left:preparing.left};
  zoomMode="manual";zoomScale=.75;paperSelect.value=paper==='folio'?'folio':'a4';
  selected.hold="";
  clearPayrollToast();
  title.textContent=row.name;
  period.textContent=monthLabel(data.month);
  if(!detailPage.open)detailPage.showModal();
  stage.scrollTop=0;stage.scrollLeft=0;
  void requestSlip();
  (title||back).focus({preventScroll:true});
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
  if(!background){resetPreparation();q("payroll-result-title").textContent=monthLabel(data.month)+" payroll";}
  const tbody=q("payroll-rows");tbody.replaceChildren();
  for(const row of data.rows){
    const tr=node("tr"),employee=node("td",null,"employee-name-cell");
    employee.append(employeeIdentity(row));
    tr.append(employee);
    const sg=node("td",String(row.sg??"—"));
    tr.append(sg);
    for(const val of [row.step??"—",...["basic","gross","deductions","net","first","second"].map(k=>fmt(row[k]))])tr.append(node("td",String(val)));
    const action=node("td",null,"directory-action-cell"),button=node("button",preparationAlerts(row,data).length?"Review":"View","button row-action admin-aja-review-action");button.type="button";button.dataset.actionKind=preparationAlerts(row,data).length?"review":"view";button.addEventListener("click",()=>openPreparation(row,data));action.append(button);tr.append(action);tbody.append(tr);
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
    if(serial!==generation||!allowed())return;await feedback.success();if(serial!==generation||!allowed())return;pending=null;importDialog.close();activeSource={data,file:payload.get("file")};render(data);
  }catch(e){if(serial===generation&&e.name!=="AbortError"){warn(e.message,importDialog);}}
  finally{feedback.reset();if(activeFeedback===feedback)activeFeedback=null;if(serial===generation){pending=null;clearFeedback();}}
});
async function reviewHistory(item,button){
  cancelPreview();clearPayrollToast();closeMenu();const serial=++generation,controller=new AbortController();pending=controller;const account=session;
  const caption=button?.querySelector(".payroll-month-type"),previousCaption=caption?.textContent;
  if(caption)caption.textContent="Opening payroll…";
  if(button){button.disabled=true;button.setAttribute("aria-busy","true");}
  try{const data=await api("/api/payroll/history/"+encodeURIComponent(item.id)+"/preview",{signal:controller.signal});
    if(serial===generation&&allowed()&&session===account){activeSource={data,id:item.id};render(data);}
  }catch(e){if(serial===generation&&e.name!=="AbortError"){warn(monthLabel(item.month)+": "+e.message);}}
  finally{if(caption)caption.textContent=previousCaption;if(button){button.disabled=false;button.removeAttribute("aria-busy");}if(serial===generation)pending=null;}
}
q("payroll-import-open").addEventListener("click",()=>{if(!allowed())return;cancelPreview();clearPayrollToast();clearImport();closeMenu();importDialog.showModal();});
for(const id of ["payroll-import-close","payroll-clear"])q(id).addEventListener("click",()=>importDialog.close());
importDialog.addEventListener("close",()=>{if(pending&&activeFeedback)cancelPreview();});
q("payroll-file-trigger").addEventListener("click",()=>q("payroll-file").click());
q("payroll-file").addEventListener("change",()=>{q("payroll-file-name").textContent=q("payroll-file").files[0]?.name||"No file selected";clearPayrollToast();});
// Reflect the original handover in the current, workbook-based workflow.
const guide=q("payroll-guide");
const guideSteps=guide.querySelector(".payroll-guide-steps");
if(guideSteps){
  guideSteps.replaceChildren(...[
    ["Receive the monthly workbook","Receive the authorized Excel payroll workbook from Accounting and retain the original in the designated Drive folder."],
    ["Prepare the source register","In Payroll_ROI, add SG after Step (column H) only if missing. Verify the current SG, Step, position and approved basic pay; update approved source values when necessary."],
    ["Import and verify payroll","Select the month and import the workbook. Open View or Review to check salary, earnings, deductions and both cutoffs. New deduction columns are shown by their workbook heading and require source confirmation before printing or downloading. Re-import a corrected source if needed."],
    ["Preview the payslip","Select View payslip after review. The system uses the saved register values instead of copying employee sheets into Google Sheets. Use Adjust only for an approved full-month grade or step change. Correct and re-import the authorized workbook before generating a revised payslip."],
    ["Print and file","After authorized review, print two copies: one for the employee and one signed at the back for filing."]
  ].map(([title,description])=>{const li=node("li");li.append(node("strong",title),node("p",description));return li;}));
  const note=guide.querySelector(".import-message");if(note){const span=note.querySelector("span:last-child");if(span)span.textContent="The system does not approve or alter payroll amounts. Verify the authorized source before issuing payslips.";}
}
q("payroll-guide-open").addEventListener("click",()=>{if(allowed()){closeMenu();guide.showModal();}});
for(const id of ["payroll-guide-close","payroll-guide-back"])q(id).addEventListener("click",()=>q("payroll-guide").close());
q("payroll-close-result").addEventListener("click",()=>{if(preparing){backToEmployeeList();return;}cancelPreview();clearPreview();q("payroll-import-open").focus({preventScroll:true});});
q("payroll-menu-review").addEventListener("click",()=>{const item=menuItem,trigger=menuTrigger;closeMenu(true);if(item&&!item.special&&trigger&&allowed())void reviewHistory(item,trigger);});
q("payroll-menu-download").addEventListener("click",()=>{const item=menuItem;closeMenu(true);if(item&&allowed())download(item);});
document.addEventListener("pointerdown",e=>{if(menuTrigger&&!menu.contains(e.target)&&!menuTrigger.contains(e.target))closeMenu();});
document.addEventListener("keydown",e=>{if(e.key==="Escape"&&menuTrigger){e.preventDefault();closeMenu(true);}});
window.addEventListener("resize",()=>{closeMenu();closeJump();});
carousel.addEventListener("scroll",()=>closeMenu(),{passive:true});
jump.addEventListener("change",jumpToMonth);
yearSelect.addEventListener("change",()=>{if(!allowed())return;cancelPreview();clearPayrollToast();selectedYear=yearSelect.value;renderHistory();});
window.NcscPayroll={enter,reset,captureNavigation};
})();
