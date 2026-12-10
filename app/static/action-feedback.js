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



/* Animate action changes horizontally. Notes have independent reveal motion.
   Never resize the containing footer or translate a button vertically. */
const filingTransitionAnimations=new WeakMap();
function animateFilingChange(root,change){
  if(!root||typeof root.animate!=="function"||matchMedia("(prefers-reduced-motion: reduce)").matches||!root.getClientRects().length){
    change();return;
  }
  const elements=()=>root.matches("button")?[root]:[...root.querySelectorAll("button,#leave-reason-field")];
  const visible=node=>node.getClientRects().length>0&&getComputedStyle(node).visibility!=="hidden";
  const before=new Map(elements().filter(visible).map(node=>[node,{rect:node.getBoundingClientRect(),text:node.textContent,parent:node.parentElement}]));
  filingTransitionAnimations.get(root)?.forEach(a=>a.cancel());
  change();
  if(!root.getClientRects().length)return;
  // Measure the final positions before starting any animation.
  const after=elements().filter(visible).map(node=>({node,rect:node.getBoundingClientRect()}));
  const animations=[],timing={duration:250,easing:"cubic-bezier(.22,.75,.25,1)"};
  const play=(node,frames,options=timing)=>animations.push(node.animate(frames,options));
  const center=rect=>rect.left+rect.width/2;
  for(const {node,rect} of after){
    const prior=before.get(node);
    if(!node.matches("button")){
      if(!prior)play(node,[{opacity:0},{opacity:1}],{...timing,duration:190});
      continue;
    }
    if(node===root){
      if(prior&&prior.text!==node.textContent)play(node,[{width:prior.rect.width+"px",opacity:.75},{width:rect.width+"px",opacity:1}]);
      continue;
    }
    const oldGroup=[...before].filter(([b,p])=>b.matches("button")&&p.parent===node.parentElement).map(([,p])=>p.rect).sort((a,b)=>a.left-b.left);
    const newGroup=after.filter(x=>x.node.matches("button")&&x.node.parentElement===node.parentElement);
    // A pair spreads left from the original right-hand action. Returning to
    // one action starts at the former Back position and travels right.
    const origin=prior?.rect||(newGroup.length===1?oldGroup[0]:oldGroup.at(-1));
    const dx=origin?center(origin)-center(rect):0;
    const changed=!prior||prior.text!==node.textContent;
    if(Math.abs(dx)>1||changed){
      play(node,[{opacity:changed ? .65 : 1,transform:"translateX("+dx+"px)"},{opacity:1,transform:"translateX(0px)"}]);
    }
  }
  filingTransitionAnimations.set(root,animations);
  Promise.allSettled(animations.map(a=>a.finished)).then(()=>{if(filingTransitionAnimations.get(root)===animations)filingTransitionAnimations.delete(root);});
}

/* Shared inline confirmation for HR filing decisions. The existing verification
   and API submission remain owned by the calling module. */
const inlineDeclineControls=new WeakMap();
function resetInlineDeclines(dialog,motion=false){
  for(const control of inlineDeclineControls.get(dialog)||[])control.reset(motion);
}
function bindInlineDecline({dialog,negative,positive,confirmation,submit,busy,verification}){
  const group=negative.parentElement,original=negative.textContent;
  let armed=false;
  negative.dataset.inlineDeclineButton="";
  positive.dataset.inlineDeclinePositive="";
  const change=value=>{
    armed=value;
    group.toggleAttribute("data-inline-decline",value);
    negative.textContent=value?confirmation:original;
  };
  const reset=(motion=false)=>{
    if(!armed)return;
    if(motion)animateFilingChange(group,()=>change(false));else change(false);
  };
  const controls=inlineDeclineControls.get(dialog)||[];
  controls.push({reset});inlineDeclineControls.set(dialog,controls);
  negative.addEventListener("click",()=>{
    if(negative.disabled||negative.hidden||!dialog.open||busy())return;
    if(armed){void submit();return;}
    resetInlineDeclines(dialog);
    animateFilingChange(group,()=>change(true));
  });
  dialog.addEventListener("pointerdown",e=>{if(armed&&!busy()&&!group.contains(e.target))reset(true);});
  dialog.addEventListener("cancel",e=>{if(armed&&!busy()){e.preventDefault();reset(true);negative.focus({preventScroll:true});}});
  dialog.addEventListener("close",()=>reset());
  verification?.addEventListener("change",()=>{if(!busy())reset(true);});
}
