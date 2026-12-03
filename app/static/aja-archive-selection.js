'use strict';
// Shared, scoped archive selection for the HR and employee AJA histories.
function createAjaArchiveSelection({host,archived,busy,reference,restore}){
  const panel=host.closest('#aja-filings-panel'),toolbar=panel.querySelector('.admin-aja-toolbar');
  const header=host.closest('table').tHead.rows[0].cells[0];
  const controls=document.createElement('div');controls.className='aja-selection-controls';controls.hidden=true;
  const count=document.createElement('span');count.className='aja-selection-count';count.setAttribute('role','status');
  const toggle=document.createElement('button');toggle.type='button';toggle.className='button outline aja-selection-toggle';toggle.textContent='Select';toggle.setAttribute('aria-pressed','false');
  const action=document.createElement('button');action.type='button';action.className='button primary aja-selection-restore';action.textContent='Restore';action.hidden=true;
  controls.append(count,toggle,action);toolbar.append(controls);
  let mode=false,working=false,selected=new Set();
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
    const inArchive=archived(),list=rows(),available=new Set(list.map(x=>x.ref));
    if(!inArchive){mode=false;selected.clear();}
    if(!working)selected=new Set([...selected].filter(ref=>available.has(ref)));
    controls.hidden=!inArchive;toggle.hidden=!mode&&!list.length;toggle.disabled=working;
    toggle.textContent=mode?'Cancel':'Select';toggle.setAttribute('aria-pressed',String(mode));
    action.hidden=!mode;action.disabled=working||!selected.size;action.textContent=working?'Restoring…':'Restore'+(selected.size?' ('+selected.size+')':'');
    count.hidden=!mode;count.textContent=mode?selected.size+' selected':'';
    panel.classList.toggle('aja-selection-mode',mode);
    if(mode){
      const all=checkbox(header,'Select all visible archived filings');
      all.checked=list.length>0&&list.every(x=>selected.has(x.ref));all.indeterminate=!all.checked&&list.some(x=>selected.has(x.ref));all.disabled=working||!list.length;
      all.onchange=()=>{if(working)return;selected=new Set(all.checked?list.map(x=>x.ref):[]);sync();};
    }else uncheck(header);
    for(const {row,ref} of list){
      row.classList.toggle('aja-selection-selected',mode&&selected.has(ref));
      if(!mode){uncheck(row.cells[0]);continue;}
      const input=checkbox(row.cells[0],'Select filing '+ref);input.checked=selected.has(ref);input.disabled=working;
      input.onchange=()=>{if(working)return;if(input.checked)selected.add(ref);else selected.delete(ref);sync();};
    }
  }
  toggle.addEventListener('click',()=>{if(working||busy()||!archived())return;mode=!mode;selected.clear();sync();});
  // Checkbox changes remain native; clicks elsewhere on a row toggle it.
  host.addEventListener('click',event=>{
    if(!mode||event.target.closest('input'))return;
    const row=event.target.closest('tr'),ref=row&&reference(row);if(!ref)return;
    event.preventDefault();event.stopImmediatePropagation();if(working)return;
    if(selected.has(ref))selected.delete(ref);else selected.add(ref);sync();
  },true);
  host.addEventListener('dblclick',event=>{if(mode){event.preventDefault();event.stopImmediatePropagation();}},true);
  action.addEventListener('click',async()=>{
    if(!mode||working||busy()||!selected.size||!archived())return;
    const refs=[...selected];working=true;sync();
    try{const failed=await restore(refs);selected=new Set(failed);mode=failed.length>0&&archived();}
    catch(error){selected=new Set(refs);}
    finally{working=false;sync();if(!mode&&archived()&&!toggle.hidden)toggle.focus({preventScroll:true});}
  });
  // Also cover loading/empty states that replace tbody outside regular rendering.
  new MutationObserver(sync).observe(host,{childList:true});
  sync();return {sync};
}
