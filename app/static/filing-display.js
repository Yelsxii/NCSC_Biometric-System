'use strict';
/* Shared display primitives for document-free filing reviews and exact calendar dates. */
(function(){
  function selectedDatesLabel(days){
    if(!Array.isArray(days)||!days.length)return "";
    const years=new Map(),monthLabel=new Intl.DateTimeFormat("en-US",{month:"short",timeZone:"UTC"});
    for(const day of [...new Set(days)].sort()){
      const year=day.slice(0,4),month=day.slice(0,7);
      if(!years.has(year))years.set(year,new Map());
      const months=years.get(year);
      if(!months.has(month))months.set(month,[]);
      const ranges=months.get(month),last=ranges.at(-1),n=Number(day.slice(8));
      if(last&&n===last.end+1)last.end=n;else ranges.push({start:n,end:n});
    }
    return [...years].map(([year,months])=>[...months].map(([month,ranges])=>monthLabel.format(new Date(month+"-01T00:00:00Z"))+" "+ranges.map(r=>r.start===r.end?String(r.start):r.start+"–"+r.end).join(", ")).join(", ")+", "+year).join(" / ");
  }
  function renderRecordFields(container,fields){
    container.replaceChildren();
    for(const [label,value,wide=false] of fields){
      const item=document.createElement("div"),dt=document.createElement("dt"),dd=document.createElement("dd");
      item.dataset.field=label;if(wide)item.dataset.wide="true";
      dt.textContent=label;dd.textContent=value??"—";
      item.append(dt,dd);container.append(item);
    }
  }
  window.NcscFilingDisplay={selectedDatesLabel,renderRecordFields};
})();
