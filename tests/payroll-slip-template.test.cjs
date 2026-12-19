"use strict";
const test=require("node:test");
const assert=require("node:assert/strict");
const fs=require("node:fs");
const path=require("node:path");
const vm=require("node:vm");
const source=fs.readFileSync(path.join(__dirname,"../app/static/payroll-preview.js"),"utf8");
const start=source.indexOf("function hasValue("),end=source.indexOf("// Keep the original diagnostic text",start);
assert.ok(start>=0&&end>start);
const {slipDocument,slipEarnings,slipDeductions,slipMoneyWords,slipPeriod,slipHold}=vm.runInNewContext(
  source.slice(start,end)+"\n({slipDocument,slipEarnings,slipDeductions,slipMoneyWords,slipPeriod,slipHold})",
  {fmt:n=>n==null?"For verification":Number(n).toLocaleString("en-PH",{style:"currency",currency:"PHP"})}
);
const row=()=>({
  name:"TEST <EMPLOYEE>",employee_no:"QA-01",position:"Sample position & role",sg:11,step:1,
  basic:"31000.00",earnings:["31000.00","0.00","0.00","0.00","0.00","2000.00"],
  workbook_items:[false,true,true,true,true,false].map(blank=>({blank})),
  gross:"33000.00",deductions:"3765.11",net:"29234.89",first:"14617.45",second:"14617.44",
  refund:"0.00",due:"29234.89",issues:[],
  deduction_items:[
    {label:"BIR Tax",amount:null,placeholder:"-",blank:false},
    {label:"GSIS-RLIP",amount:"2790.00",blank:false},
    {label:"GSIS Loan (MPL)",amount:"0.00",blank:true},
    {label:"PhilHealth",amount:"775.11",blank:false},
    {label:"PagIBIG",amount:"200.00",blank:false}
  ]
});
const data={month:"2026-12",unresolved_amounts:0,warnings:[]};
test("Source document includes all required fields and corrected independent cutoffs",()=>{
  const r=row(),html=slipDocument(r,data);
  for(const text of ["size:A4 portrait","Calibri","payroll-slip-seal.webp","#2f5496","#1d3795","December 1-31, 2026","PAYROLL SLIP",
    "TEST &lt;EMPLOYEE&gt;","QA-01","Sample position &amp; role","Representation Allowance:","Travel Allowance:",
    "GROSS COMPENSATIONS:","TOTAL DEDUCTIONS","₱29,234.89","14,617.45","14,617.44",
    "Twenty-nine thousand two hundred thirty-four Philippine pesos and eighty-nine centavos"])assert.ok(html.includes(text),text);
  assert.doesNotMatch(html,/Account No:|GSIS Loan \(MPL\)|<EMPLOYEE>/);
  assert.ok(html.includes('BIR Tax:</td><td class="money">-</td>'));
  assert.equal(JSON.stringify(r),JSON.stringify(row()));
});
test("Preserve additional earnings and every populated deduction without misclassifying source amounts",()=>{
  const r=row();
  r.earnings[1]="-100.00";r.earnings[2]="30900.00";
  r.workbook_items[1].blank=false;r.workbook_items[2].blank=false;
  r.deduction_items.push({label:"GSIS (Policy)",template_label:"GSIS Loan (EML)",classification_pending:true,amount:"125.00"},
    {label:"GSIS (GFAL)",template_label:"GSIS Loan (GFAL)",amount:"250.00"},
    {label:"PagIBIG Loan (Housing)",amount:"375.00"},{label:"Other",amount:null});
  r.refund="35.00";r.due="29200.00";
  const html=slipDocument(r,data);
  for(const text of ["LWOP","Adjusted salary","GSIS (Policy)","GSIS Loan (GFAL)","PagIBIG Loan (Housing)","₱125.00","₱250.00","₱375.00",
    "For verification","Refund","₱35.00","Net amount due","₱29,200.00"])assert.ok(html.includes(text),text);
  assert.doesNotMatch(html,/GSIS Loan \(EML\)/);
  assert.ok(slipHold(r,data));
});
test("Check date boundaries, money wording, and printable review status",()=>{
  assert.equal(slipPeriod("2028-02"),"February 1-29, 2028");
  assert.equal(slipMoneyWords("1.01"),"One Philippine peso and one centavo");
  assert.equal(slipMoneyWords("0.00"),"Zero Philippine pesos");
  assert.equal(slipMoneyWords("-2.50"),"Minus two Philippine pesos and fifty centavos");
  assert.equal(slipMoneyWords(null),"For verification");
  assert.equal(slipHold(row(),data),"");
  assert.ok(slipHold(row(),{...data,unresolved_amounts:1}));
  assert.ok(slipHold(row(),{...data,warnings:["Check period"]}));
  assert.ok(slipHold({...row(),first:null},data));
});
