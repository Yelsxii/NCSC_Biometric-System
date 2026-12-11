'use strict';
// Shared selection for AJA histories; active-list archiving is opt-in.
function createAjaArchiveSelection({host,archived,busy,reference,restore,archive=null,eligible=()=>true}){
  const panel=host.closest('#aja-filings-panel,#employee-travel-panel,#admin-travel-panel,#leave-list-panel'),toolbar=panel.querySelector('.admin-aja-toolbar');
  const header=host.closest('table').tHead.rows[0].cells[0];
  const controls=document.createElement('div');controls.className='aja-selection-controls';controls.hidden=true;
  const count=document.createElement('span');count.className='aja-selection-count';count.setAttribute('role','status');
  const toggle=document.createElement('button');toggle.type='button';toggle.className='button outline aja-selection-toggle';toggle.textContent='Select';toggle.setAttribute('aria-pressed','false');
  const action=document.createElement('button');action.type='button';action.className='button primary aja-selection-restore';action.textContent='Restore';action.hidden=true;
  controls.append(count,toggle,action);toolbar.append(controls);
  let mode=false,working=false,selected=new Set(),lastScope=archived();
  function rows(){return [...host.rows].map(row=>({row,ref:reference(row)})).filter(x=>x.ref);}
  function checkbox(cell,label){
    let input=cell.querySelector('.aja-selection-check');
    if(!input){
      const number=document.createElement('span');number.className='aja-selection-number';
      number.textContent=cell.textContent;cell.replaceChildren(number);
      input=document.createElement('input');input.type='checkbox';input.className='aja-selection-check';cell.append(input);
    }
    input.setAttribute('aria-label',label);return input;
  }
  function uncheck(cell){const number=cell.querySelector('.aja-selection-number');if(number)cell.replaceChildren(document.createTextNode(number.textContent));}
  function sync(){
    const inArchive=archived(),enabled=inArchive||!!archive,allRows=rows(),list=allRows.filter(x=>inArchive||eligible(x.ref)),available=new Set(list.map(x=>x.ref));
    if(lastScope!==inArchive||!enabled){mode=false;selected.clear();lastScope=inArchive;}
    if(!working)selected=new Set([...selected].filter(ref=>available.has(ref)));
    controls.hidden=!enabled;toggle.hidden=!mode&&!allRows.length;toggle.disabled=!enabled||working||busy();
    toggle.textContent=mode?'Cancel':'Select';toggle.setAttribute('aria-pressed',String(mode));
    action.hidden=!mode;action.disabled=!enabled||!mode||working||!selected.size||busy();action.textContent=working?(inArchive?'Restoring…':'Archiving…'):(inArchive?'Restore':'Archive')+(selected.size?' ('+selected.size+')':'');
    count.hidden=!mode;count.textContent=mode?selected.size+' selected':'';
    panel.classList.toggle('aja-selection-mode',mode);
    if(mode){
      const all=checkbox(header,inArchive?'Select all visible archived filings':'Select all eligible visible filings');
      all.checked=list.length>0&&list.every(x=>selected.has(x.ref));all.indeterminate=!all.checked&&list.some(x=>selected.has(x.ref));all.disabled=working||!list.length;
      all.onchange=()=>{if(working)return;selected=new Set(all.checked?list.map(x=>x.ref):[]);sync();};
    }else uncheck(header);
    for(const {row,ref} of allRows){
      const canSelect=available.has(ref);
      row.classList.toggle('aja-selection-selected',mode&&canSelect&&selected.has(ref));
      if(!mode){uncheck(row.cells[0]);continue;}
      const input=checkbox(row.cells[0],canSelect?'Select filing '+ref:'Filing '+ref+' is not eligible for archiving');input.checked=canSelect&&selected.has(ref);input.disabled=working||!canSelect;
      input.title=canSelect?'':'This filing cannot be archived in its current status.';
      input.classList.toggle('aja-selection-ineligible',!canSelect);
      input.onchange=()=>{if(working||!canSelect)return;if(input.checked)selected.add(ref);else selected.delete(ref);sync();};
    }
  }
  toggle.addEventListener('click',()=>{if(working||busy()||(!archived()&&!archive))return;mode=!mode;selected.clear();sync();});
  // Checkbox changes remain native; clicks elsewhere on a row toggle it.
  host.addEventListener('click',event=>{
    if(!mode||event.target.closest('input'))return;
    const row=event.target.closest('tr'),ref=row&&reference(row);if(!ref)return;
    event.preventDefault();event.stopImmediatePropagation();if(working||(!archived()&&!eligible(ref)))return;
    if(selected.has(ref))selected.delete(ref);else selected.add(ref);sync();
  },true);
  host.addEventListener('dblclick',event=>{if(mode){event.preventDefault();event.stopImmediatePropagation();}},true);
  action.addEventListener('click',async()=>{
    const inArchive=archived(),perform=inArchive?restore:archive;
    if(!mode||working||busy()||!selected.size||!perform)return;
    const refs=[...selected];working=true;sync();
    try{const failed=await perform(refs);if(lastScope===inArchive&&archived()===inArchive){selected=new Set(failed);mode=failed.length>0;}}
    catch(error){if(archived()===inArchive)selected=new Set(refs);}
    finally{working=false;sync();if(!mode&&!controls.hidden&&!toggle.hidden)toggle.focus({preventScroll:true});}
  });
  // Also cover loading/empty states that replace tbody outside regular rendering.
  new MutationObserver(sync).observe(host,{childList:true});
  sync();return {sync,reset(){mode=false;selected.clear();sync();}};
}
