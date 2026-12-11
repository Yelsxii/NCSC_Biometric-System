/* Shared connected sidebar selection motion. Navigation stays owned by each portal. */
(() => {
  'use strict';
  const sidebar=document.querySelector('#workspace .sidebar');
  const nav=sidebar?.querySelector('.nav');
  if(!nav||typeof MutationObserver!=='function')return;
  const compact=matchMedia('(max-width:1100px)');
  const reduced=matchMedia('(prefers-reduced-motion:reduce)');
  const workspace=sidebar.closest('#workspace');
  const layer=document.createElement('i');
  layer.className='nav-edge-highlight nav-moving-highlight';
  layer.setAttribute('aria-hidden','true');
  sidebar.append(layer);
  sidebar.classList.add('nav-motion-ready');
  let selected=null,frame=0,started=0,from=null,painted=null;
  function currentEdge(){
    const button=nav.querySelector('.nav-item[data-page].active');
    if(!button)return null;
    const group=button.closest('.employee-doc-group');
    const anchor=compact.matches&&group?group.querySelector('.employee-doc-toggle'):button;
    if(!anchor||(!compact.matches&&group&&!group.classList.contains('is-open')))return null;
    return anchor.querySelector('.nav-edge-highlight');
  }
  function geometry(edge){
    if(!edge||!sidebar.getClientRects().length||!edge.getClientRects().length)return null;
    const r=edge.getBoundingClientRect(),s=sidebar.getBoundingClientRect();
    if(r.width<1||r.height<1)return null;
    const scaleX=s.width/sidebar.offsetWidth||1,scaleY=s.height/sidebar.offsetHeight||1;
    return {x:(r.left-s.left)/scaleX-sidebar.clientLeft,y:(r.top-s.top)/scaleY-sidebar.clientTop,w:r.width/scaleX,h:r.height/scaleY};
  }
  function paint(g){
    painted=g;
    layer.style.left=g.x+'px';layer.style.top=g.y+'px';
    layer.style.width=g.w+'px';layer.style.height=g.h+'px';
  }
  function shape(edge){
    const style=getComputedStyle(edge);
    for(const name of ['--nav-join-radius','--nav-join-left'])layer.style.setProperty(name,style.getPropertyValue(name));
    layer.style.borderRadius=style.borderRadius;
  }
  function stop(){
    if(frame)cancelAnimationFrame(frame);
    frame=0;painted=null;from=null;
    sidebar.classList.remove('nav-motion-running');
  }
  function step(now){
    const target=geometry(selected);
    if(!target||reduced.matches){stop();return;}
    const t=Math.min(1,Math.max(0,(now-started)/380));
    const ease=1-Math.pow(1-t,3);
    const g={};
    for(const key of ['x','y','w','h'])g[key]=from[key]+(target[key]-from[key])*ease;
    paint(g);
    if(t>=1){stop();return;}
    frame=requestAnimationFrame(step);
  }
  function sync(){
    const next=currentEdge();
    if(next===selected)return;
    const origin=painted||geometry(selected);
    stop();selected=next;
    const target=geometry(next);
    if(!origin||!target||reduced.matches)return;
    if(['x','y','w','h'].every(k=>Math.abs(origin[k]-target[k])<.5))return;
    from=origin;shape(next);paint(origin);
    sidebar.classList.add('nav-motion-running');
    started=performance.now();frame=requestAnimationFrame(step);
  }
  const observer=new MutationObserver(sync);
  observer.observe(nav,{subtree:true,attributes:true,attributeFilter:['class','hidden','aria-current']});
  observer.observe(workspace,{attributes:true,attributeFilter:['class']});
  function reset(){stop();selected=currentEdge();}
  compact.addEventListener?.('change',reset);
  reduced.addEventListener?.('change',reset);
  window.addEventListener('resize',reset,{passive:true});
  reset();
})();
