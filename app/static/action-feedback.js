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



/* Inline confirmation changes share restrained motion in both portals.
   The underlying state changes synchronously. Animations never gate a
   decision, delay a request, or leave hidden buttons keyboard-accessible. */
const filingTransitionAnimations=new WeakMap();
function animateFilingChange(root,change,resize=false){
  if(!root||typeof root.animate!=="function"||matchMedia("(prefers-reduced-motion: reduce)").matches||!root.getClientRects().length){
    change();return;
  }
  const selector="button,#leave-defer-confirmation,#leave-reason-field";
  const elements=()=>root.matches("button")?[root]:[...root.querySelectorAll(selector)];
  const visible=node=>node.getClientRects().length>0&&getComputedStyle(node).visibility!=="hidden";
  const before=new Map(elements().filter(visible).map(node=>[node,{rect:node.getBoundingClientRect(),text:node.textContent}]));
  const oldBounds=root.getBoundingClientRect();
  filingTransitionAnimations.get(root)?.forEach(a=>a.cancel());
  change();
  if(!root.getClientRects().length)return;
  const newBounds=root.getBoundingClientRect(),animations=[];
  const timing={duration:250,easing:"cubic-bezier(.22,.75,.25,1)"};
  const play=(node,frames,options=timing)=>{animations.push(node.animate(frames,options));};
  if(resize&&Math.abs(oldBounds.height-newBounds.height)>1){
    play(root,[{height:oldBounds.height+"px",overflow:"clip"},{height:newBounds.height+"px",overflow:"clip"}]);
  }
  const previousButtons=[...before].filter(([node])=>node.matches("button"));
  for(const node of elements().filter(visible)){
    const prior=before.get(node),rect=node.getBoundingClientRect();
    if(node===root&&node.matches("button")){
      if(prior&&prior.text!==node.textContent)play(node,[{width:prior.rect.width+"px",opacity:.65},{width:rect.width+"px",opacity:1}]);
      continue;
    }
    if(!prior){
      if(node.matches("button")){
        const origin=previousButtons.length===1?previousButtons[0][1].rect:null;
        const dx=origin?(origin.left+origin.width/2)-(rect.left+rect.width/2):0;
        play(node,[{opacity:0,transform:"translate("+dx+"px, 3px) scale(.96)"},{opacity:1,transform:"translate(0,0) scale(1)"}]);
      }else{
        play(node,[{opacity:0,clipPath:"inset(100% 0 0 0)",transform:"translateY(4px)"},{opacity:1,clipPath:"inset(0 0 0 0)",transform:"translateY(0)"}]);
      }
    }else if(node.matches("button")){
      const dx=prior.rect.left-rect.left,dy=resize?0:prior.rect.top-rect.top;
      if(Math.abs(dx)>1||Math.abs(dy)>1||prior.text!==node.textContent){
        play(node,[{opacity:prior.text!==node.textContent ? .7 : 1,transform:"translate("+dx+"px,"+dy+"px)"},{opacity:1,transform:"translate(0,0)"}]);
      }
    }
  }
  filingTransitionAnimations.set(root,animations);
  Promise.allSettled(animations.map(a=>a.finished)).then(()=>{if(filingTransitionAnimations.get(root)===animations)filingTransitionAnimations.delete(root);});
}
