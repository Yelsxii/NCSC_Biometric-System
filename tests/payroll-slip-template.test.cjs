"use strict";
const test=require("node:test");
const assert=require("node:assert/strict");
const fs=require("node:fs");
const path=require("node:path");
const vm=require("node:vm");
const source=fs.readFileSync(path.join(__dirname,"../app/static/payroll-preview.js"),"utf8");
const start=source.indexOf("function slipFrameDocument("),end=source.indexOf("// Keep the original diagnostic text",start);
assert.ok(start>=0&&end>start);
const {slipFrameDocument}=vm.runInNewContext(source.slice(start,end)+"\n({slipFrameDocument})");
test("SVG preview keeps vector text and selected paper dimensions",()=>{
  const svg='<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 612 936"><text>QA amount 29,955.00</text></svg>';
  const html=slipFrameDocument({svg,paper_width:612,paper_height:936},7,"folio");
  assert.ok(html.includes("size:8.5in 13in;margin:0"));
  assert.ok(html.includes('data-slip="7"'));
  assert.ok(html.includes(svg));
  assert.ok(html.includes("width:612pt;height:935.95pt"));
  assert.match(slipFrameDocument({svg,paper_width:595.28,paper_height:841.89},2,"a4"),/size:A4 portrait/);
  assert.doesNotMatch(source,/html2pdf|html2canvas|\.toCanvas\(|Template margins|payroll-print-guide/);
});
test("Shared picker and actions, authenticated source and direct PDF download",()=>{
  assert.match(source,/dtr-preview-dialog"\)\.cloneNode\(true\)/);
  assert.match(source,/fields\.replaceChildren\(paperSelect\.closest\("label"\)\)/);
  assert.match(source,/api\("\/api\/payroll\/slip"/);
  assert.match(source,/sha256:current\.data\.sha256/);
  assert.match(source,/new Blob\(\[bytes\],\{type:"application\/pdf"\}\)/);
  assert.match(source,/frame\.style\.width=paperWidth\*zoomScale/);
  assert.doesNotMatch(source,/frame\.style\.transform/);
});


test("Both sizes share one in-flight vector request and later switches reuse the open snapshot",async()=>{
  const from=source.indexOf("function slipPayload("),to=source.indexOf('paperSelect.addEventListener("change"',from);
  const current={row:{employee_no:"QA-001",new_deductions_confirmed:true},data:{month:"2027-01",sha256:"a".repeat(64)}};
  const calls=[],controls={hidden:false};let resolve;
  const pending=new Promise(r=>{resolve=r;});
  const ctx={selected:current,activeSource:{data:current.data,id:"2027-01.xlsx"},paperSelect:{value:"a4"},detailPage:{open:true},
    allowed:()=>true,exporting:false,slipSequence:0,slipController:null,slipReady:false,sealReady:null,loading:{},frame:{},canvas:{},
    q:()=>controls,syncSlipActions:()=>{},updateSlipZoom:()=>{},slipFailure:e=>{throw e;},paperWidth:0,paperHeight:0,
    FormData,AbortController,Image:class{decode(){return Promise.resolve();}},slipFrameDocument:(_,serial,paper)=>`${serial}:${paper}`,
    api:async (url,opts)=>{calls.push([url,Object.fromEntries(opts.body.entries())]);return pending;}};
  vm.createContext(ctx);vm.runInContext(source.slice(from,to),ctx);
  const first=ctx.requestSlip();ctx.paperSelect.value="folio";const switching=ctx.requestSlip();
  assert.equal(calls.length,1);assert.equal(calls[0][1].preview_only,"true");assert.equal(calls[0][1].sha256,current.data.sha256);
  const a4={width:595,height:842,paper_width:595,paper_height:842,svg:"<svg/>"},folio={width:612,height:936,paper_width:612,paper_height:936,svg:"<svg/>"};
  resolve({previews:{a4,folio}});await Promise.all([first,switching]);
  assert.equal(ctx.frame.srcdoc,"2:folio"); assert.equal(ctx.paperHeight,936*96/72);
  ctx.paperSelect.value="a4";await ctx.requestSlip();
  assert.equal(calls.length,1);assert.equal(ctx.frame.srcdoc,"3:a4");assert.equal(ctx.paperHeight,842*96/72);
  assert.equal(ctx.slipPayload(current,ctx.activeSource,"a4").get("preview_only"),"false");
});
