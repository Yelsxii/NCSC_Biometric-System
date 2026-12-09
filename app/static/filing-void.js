/* Shared void request dialog and HR review panel. */
(() => {
  "use strict";
  const make=(tag,cls,text)=>{const n=document.createElement(tag);if(cls)n.className=cls;if(text!=null)n.textContent=text;return n;};
  const names={leave:"leave",aja:"AJA",travel:"Travel Order"};
  const path=(kind,ref)=>"filings/"+kind+"/"+encodeURIComponent(ref);
  const icon='<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round" aria-hidden="true"><path d="M9 4 4 9l5 5M4 9h10a6 6 0 0 1 0 12"/></svg>';
  function menuButton(id){const b=make("button","filing-void-menu");b.type="button";b.id=id;b.innerHTML=icon+"<span>Request void</span>";b.hidden=true;return b;}
  function requestDialog(kind,row,send,done){
    if(!row?.can_request_void||document.getElementById("filing-void-request-dialog"))return;
    const d=make("dialog","app-dialog filing-void-dialog");d.id="filing-void-request-dialog";d.dataset.action="defer";d.setAttribute("aria-labelledby","filing-void-title");d.setAttribute("aria-describedby","filing-void-reference filing-void-description");
    const body=make("div","app-dialog-body"),art=make("div","profile-archive-art");art.setAttribute("aria-hidden","true");art.innerHTML='<svg viewBox="0 0 144 120" xmlns="http://www.w3.org/2000/svg"><defs><linearGradient id="filing-void-amber" x1="0" y1="0" x2="1" y2="1"><stop stop-color="#ebc66e"/><stop offset="1" stop-color="#a47a30"/></linearGradient></defs><ellipse cx="72" cy="110" rx="43" ry="4" fill="#f3e8d6"/><g fill="none" stroke="#cba050" stroke-width="1.7" stroke-linecap="round"><path d="M27 28v8m-4-4h8M108 14v8m-4-4h8M17 68v8m-4-4h8"/><circle cx="119" cy="65" r="2"/></g><path d="M43 19h39l20 20v53a7 7 0 0 1-7 7H43a7 7 0 0 1-7-7V26a7 7 0 0 1 7-7Z" fill="#fff7e7" stroke="#cba050" stroke-width="2"/><path d="M82 19v14a6 6 0 0 0 6 6h14" fill="url(#filing-void-amber)"/><path d="M49 46h29M49 58h24M49 70h16" stroke="#e4c783" stroke-width="4" stroke-linecap="round"/><circle cx="96" cy="84" r="23" fill="#fff" stroke="#a47a30" stroke-width="3"/><path d="m94 72-9 9 9 9m-9-9h13a9 9 0 0 1 0 18" fill="none" stroke="#a47a30" stroke-width="3.5" stroke-linecap="round" stroke-linejoin="round"/></svg>';
    const title=make("h2","","Request void?");title.id="filing-void-title";
    const reference=make("strong","",row.reference),desc=make("p","","Request correction of this completed "+names[kind]+". "+(kind==="leave"?"Credits and attendance remain unchanged until HR approves.":"Filing evidence remains unchanged until HR approves."));reference.id="filing-void-reference";desc.id="filing-void-description";
    const field=make("div","filing-void-reason"),label=make("label","","Reason for request *"),input=make("textarea");input.id="filing-void-request-reason";input.rows=3;input.maxLength=500;input.required=true;input.minLength=3;input.placeholder="Explain what needs correction";label.htmlFor=input.id;field.append(label,input);
    const error=make("p","form-error hidden");error.setAttribute("role","alert");body.append(art,title,reference,desc,field,error);
    const footer=make("div","app-dialog-footer"),back=make("button","button outline","Keep filing"),submit=make("button","button primary","Request void");back.id="filing-void-back";submit.id="filing-void-submit";back.type=submit.type="button";back.autofocus=true;submit.disabled=true;footer.append(back,submit);d.append(body,footer);document.body.append(d);
    let saving=false;const close=()=>{if(!saving)d.close();};back.addEventListener("click",close);d.addEventListener("cancel",e=>{e.preventDefault();close();});d.addEventListener("click",e=>{if(e.target!==d)return;const r=d.getBoundingClientRect();if(e.clientX<r.left||e.clientX>r.right||e.clientY<r.top||e.clientY>r.bottom)close();});d.addEventListener("close",()=>d.remove());
    input.addEventListener("input",()=>{submit.disabled=saving||input.value.trim().length<3;});
    submit.addEventListener("click",async()=>{if(saving||input.value.trim().length<3)return;saving=true;input.disabled=back.disabled=submit.disabled=true;error.classList.add("hidden");const feedback=beginActionFeedback(submit,"Requesting…","Requested",false,true);
      try{await send(path(kind,row.reference)+"/request-void",{reason:input.value.trim()});await feedback.success();feedback.reset();saving=false;d.close();done?.();}
      catch(e){error.textContent=e.message;error.classList.remove("hidden");}
      finally{feedback.reset();saving=false;input.disabled=back.disabled=false;submit.disabled=input.value.trim().length<3;}
    });d.showModal();back.focus({preventScroll:true});
  }
  function reviewPanel(host,kind,row,send,done){
    if(!host)return;host.querySelector(".filing-void-review")?.remove();
    if(!row?.void_requested||!row.void_request)return;
    const panel=make("section","filing-void-review"),title=make("h4","","Void request"),reason=make("div","filing-void-reason-display");
    reason.append(make("small","","Employee's reason"),make("strong","",row.void_request.reason));panel.append(title,reason);
    if(kind!=="leave")panel.append(make("small","filing-void-warning","Independent attendance records are not reversed by this action; reconcile them separately if applicable."));
    const label=make("label","admin-aja-verification"),check=make("input");check.type="checkbox";const visual=make("span","admin-aja-check-visual");visual.setAttribute("aria-hidden","true");visual.innerHTML='<svg viewBox="0 0 20 20" fill="none" stroke="currentColor" stroke-width="2.1" stroke-linecap="round" stroke-linejoin="round"><path d="m5 10 3.2 3.2L15 6.4" pathLength="1"/></svg>';label.append(check,visual,make("span","","I verified the authorized correction and its applicable effects."));panel.append(label);
    const error=make("p","form-error hidden");error.setAttribute("role","alert");panel.append(error);
    const actions=make("div","filing-paired-actions filing-void-review-actions"),decline=make("button","button outline","Decline"),approve=make("button","button primary","Approve void");decline.type=approve.type="button";actions.append(decline,approve);panel.append(actions);host.append(panel);
    let saving=false;const sync=()=>{approve.disabled=saving||!check.checked;decline.disabled=saving;check.disabled=saving;};panel.syncVoidReview=sync;sync();check.addEventListener("change",sync);
    async function decide(decision,button){if(saving||(decision==="approved"&&!check.checked))return;saving=true;sync();error.classList.add("hidden");const feedback=beginActionFeedback(button,"Recording…",decision==="approved"?"Voided":"Declined",false,true);
      try{await send("/api/admin/"+path(kind,row.reference)+"/review-void",{request_id:row.void_request.id,decision,verified:check.checked});await feedback.success();feedback.reset();done?.(decision);}
      catch(e){error.textContent=e.message;error.classList.remove("hidden");}
      finally{feedback.reset();saving=false;sync();}
    }
    approve.addEventListener("click",()=>decide("approved",approve));decline.addEventListener("click",()=>decide("declined",decline));
  }
  window.FilingVoid={menuButton,requestDialog,reviewPanel};
})();
