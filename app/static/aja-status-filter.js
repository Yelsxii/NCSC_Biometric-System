'use strict';
// Filter choices are derived from the displayed statuses in the current archive scope.
// Search text must not affect the available status choices.
function ajaFilterValue(filing,label){
  return 'status:'+label(filing.status,filing);
}
function matchesAjaStatusFilter(filing,filter,label){
  return filter==='all'||filter===ajaFilterValue(filing,label);
}
function syncAjaStatusFilter(select,filings,label){
  const labels=[...new Set(filings.map(f=>label(f.status,f)))].sort((a,b)=>a.localeCompare(b,'en'));
  const choices=[['all','All filings'],...labels.map(text=>['status:'+text,text])];
  const previous=select.value;
  const current=[...select.options].map(o=>[o.value,o.textContent]);
  if(JSON.stringify(current)!==JSON.stringify(choices)){
    select.replaceChildren(...choices.map(([value,text])=>{
      const option=document.createElement('option');option.value=value;option.textContent=text;return option;
    }));
  }
  select.value=choices.some(([value])=>value===previous)?previous:'all';
  return select.value;
}
