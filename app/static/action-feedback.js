'use strict';
/* A shared, non-interactive decision surface over the original button pair.
   Original buttons retain their layout and disabled state throughout the request. */
function beginActionFeedback(buttonId,loadingText,successText,negative=false,expandSingle=false){
  const button=typeof buttonId==='string'?document.getElementById(buttonId):buttonId,group=button?.parentElement;
  if(!group||group.classList.contains('hr-decision-running'))return {async success(){},reset(){}};
  const bounds=group.getBoundingClientRect(),start=button.getBoundingClientRect();
  const pair=[...group.querySelectorAll(':scope > button')].filter(b=>b.getClientRects().length).map(b=>b.getBoundingClientRect());
  if(!pair.length||!bounds.width||!start.width)return {async success(){},reset(){}};
  const reduced=window.matchMedia('(prefers-reduced-motion: reduce)').matches;
  const now=performance.now();
  const surface=document.createElement('div');surface.className='hr-decision-feedback';
  if(negative)surface.dataset.tone='negative';
  surface.setAttribute('role','status');surface.setAttribute('aria-live','polite');surface.setAttribute('aria-atomic','true');
  const icon=document.createElement('span');icon.className='hr-decision-icon';icon.setAttribute('aria-hidden','true');
  icon.innerHTML='<span class="hr-decision-spinner"></span>';
  const label=document.createElement('span');label.textContent=loadingText;
  surface.append(icon,label);
  const left=expandSingle&&pair.length===1?0:Math.min(...pair.map(r=>r.left))-bounds.left,top=Math.min(...pair.map(r=>r.top))-bounds.top;
  const right=expandSingle&&pair.length===1?bounds.width:Math.max(...pair.map(r=>r.right))-bounds.left,bottom=Math.max(...pair.map(r=>r.bottom))-bounds.top;
  surface.style.fontSize=getComputedStyle(button).fontSize;
  const box={left:left+'px',top:top+'px',width:(right-left)+'px',height:(bottom-top)+'px'};
  Object.assign(surface.style,box);
  group.classList.add('hr-decision-running');group.append(surface);
  let motion=null,ended=false;
  if(!reduced&&typeof surface.animate==='function'){
    motion=surface.animate([{left:(start.left-bounds.left)+'px',top:(start.top-bounds.top)+'px',width:start.width+'px',height:start.height+'px'},{...box}],{duration:340,easing:'cubic-bezier(.22,.75,.25,1)'});
  }
  const delay=ms=>new Promise(resolve=>setTimeout(resolve,ms));
  return {
    async success(resultText=successText){
      if(ended||!surface.isConnected)return;
      if(!reduced)await delay(Math.max(0,360-(performance.now()-now)));
      if(ended||!surface.isConnected)return;
      surface.classList.add('is-success');
      icon.innerHTML='<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><circle class="hr-decision-ring" cx="12" cy="12" r="9.5" pathLength="1"/><path class="hr-decision-check" d="m7.5 12 3 3 6-6" pathLength="1"/></svg>';
      label.textContent=resultText;
      await delay(reduced?250:760);
    },
    reset(){
      if(ended)return;ended=true;motion?.cancel();surface.remove();group.classList.remove('hr-decision-running');
    }
  };
}

