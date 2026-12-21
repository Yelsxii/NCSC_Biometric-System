/* Shared fit-aware geometry for employee and HR field pickers.
 * Preserve existing theme, keyboard controls and calendar state. */
(function(){
  "use strict";
  const reserves=new WeakMap();
  function choosePlacement(rect,height,viewportHeight,gap=5,margin=8){
    const below=Math.max(0,viewportHeight-rect.bottom-gap-margin);
    const above=Math.max(0,rect.top-gap-margin);
    // Prefer below only when the full picker fits; otherwise use the larger side.
    const up=below<height&&above>below;
    const available=up?above:below;
    const size=Math.min(height,available);
    return {direction:up?"up":"down",height:size,top:Math.max(margin,up?rect.top-gap-size:rect.bottom+gap)};
  }
  function release(menu){
    const reserve=reserves.get(menu);
    if(!reserve)return;
    reserves.delete(menu);
    if(reserve.previous)reserve.body.style.setProperty("--aja-picker-space",reserve.previous);
    else reserve.body.style.removeProperty("--aja-picker-space");
  }
  function place(anchor,menu,{reveal=false,maxHeight=Infinity,gap=5,margin=8,horizontal=true}={}){
    if(!anchor||!menu)return;
    const vh=window.innerHeight,vw=window.innerWidth;
    menu.style.maxHeight="none";
    const height=Math.min(maxHeight,menu.offsetHeight||menu.scrollHeight||0,Math.max(0,vh-2*margin));
    let rect=anchor.getBoundingClientRect();
    if(reveal){
      const body=anchor.closest(".aja-form-body");
      const shortage=Math.ceil(height-(vh-rect.bottom-gap-margin));
      // Do not scroll the form to force a downward opening when above already fits.
      if(body&&shortage>0&&rect.top-gap-margin<height){
        const visible=body.getBoundingClientRect();
        const shift=Math.max(0,Math.min(shortage,Math.floor(rect.top-Math.max(margin,visible.top)-8)));
        if(shift>0){
          if(!reserves.has(menu))reserves.set(menu,{body,previous:body.style.getPropertyValue("--aja-picker-space")});
          const existing=parseFloat(body.style.getPropertyValue("--aja-picker-space"))||0;
          body.style.setProperty("--aja-picker-space",Math.max(existing,Math.ceil(body.scrollTop+shift-(body.scrollHeight-body.clientHeight)+existing))+"px");
          body.scrollTop+=shift;
          rect=anchor.getBoundingClientRect();
        }
      }
    }
    const result=choosePlacement(rect,height,vh,gap,margin);
    if(horizontal)menu.style.left=Math.max(margin,Math.min(rect.left,vw-menu.offsetWidth-margin))+"px";
    menu.dataset.direction=result.direction;
    menu.style.maxHeight=result.height+"px";
    menu.style.top=result.top+"px";
    return result;
  }
  window.NCSCPickerPosition={place,release,choosePlacement};
})();
