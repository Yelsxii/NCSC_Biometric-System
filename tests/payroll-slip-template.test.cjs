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
