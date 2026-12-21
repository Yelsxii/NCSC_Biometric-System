(() => {
  "use strict";
  const labels={am_in:"AM IN",am_out:"AM OUT",pm_in:"PM IN",pm_out:"PM OUT"};
  const statuses={pending:"Pending approval",approved:"Approved",declined:"Declined",cancelled:"Withdrawn"};
  const sessions=new WeakMap();
  function el(tag,text,cls){const e=document.createElement(tag);if(text!==undefined)e.textContent=text;if(cls)e.className=cls;return e;}
  const dateLabel=d=>new Date(d+"T00:00:00").toLocaleDateString("en-US",{month:"short",day:"numeric",year:"numeric"});
  function button(text,handler,primary=false){const b=el("button",text,"remote-button"+(primary?" remote-primary":""));b.type="button";b.onclick=handler;return b;}
  function field(label,type,name){const l=el("label",label);const input=el("input");input.type=type;input.name=name;input.required=true;l.append(input);return l;}
  function clear(root){if(!root)return;sessions.delete(root);root.replaceChildren();}
  async function mount(root,call){
    if(!root)return;clear(root);const token={};sessions.set(root,token);
    const layout=el("div",undefined,"remote-layout"),attendance=el("section",undefined,"remote-card"),filing=el("section",undefined,"remote-card"),history=el("section",undefined,"remote-card remote-full");
    const head=el("div",undefined,"remote-head");head.append(el("h2","Remote attendance"));
    const refresh=button("Refresh",()=>load());head.append(refresh);attendance.append(head);
    const today=el("p","Loading attendance…","remote-muted"),slots=el("div",undefined,"remote-slots"),notice=el("p","","remote-muted");
    attendance.append(today,slots,notice);filing.append(el("h2","Request work from home"),el("p","For optional work-from-home arrangements. An official work-from-home order does not require a separate request.","remote-muted"));
    const form=el("form",undefined,"remote-form"),period=el("div",undefined,"remote-period");
    period.append(field("From","date","start_date"),field("Through","date","end_date"));
    const reason=el("label","Reason / planned work"),area=el("textarea");area.name="reason";area.required=true;area.maxLength=500;area.rows=3;reason.append(area);
    const submit=el("button","Submit request","remote-button remote-primary");submit.type="submit";
    form.append(period,reason,submit);filing.append(form);
    const message=el("p","","remote-message");message.setAttribute("role","status");
    const rows=el("div",undefined,"remote-history");history.append(el("h2","My requests"),rows);
    layout.append(attendance,filing,history);root.append(message,layout);
    let busy=false;
    function report(text,error=false){message.textContent=text;message.classList.toggle("remote-error",error);}
    async function action(path,body,success){if(busy||sessions.get(root)!==token)return;busy=true;for(const b of root.querySelectorAll("button"))b.disabled=true;try{await call(path,body);if(sessions.get(root)!==token)return;report(success);await load();return true;}catch(e){if(sessions.get(root)===token){report(e.message,true);await load();}}finally{busy=false;submit.disabled=false;refresh.disabled=false;}}
    async function load(){
      try{
        const data=await call("wfh");if(sessions.get(root)!==token)return;
        today.textContent=dateLabel(data.date)+" — "+(data.authorized?"Authorized work from home":"No WFH authorization");
        notice.textContent=data.reason||"Select the available time entry. Time is recorded automatically.";
        for(const name of ["start_date","end_date"]){const input=form.elements[name];input.min=data.date;if(!input.value)input.value=data.date;}
        slots.replaceChildren();
        for(const [key,label] of Object.entries(labels)){
          const cell=el("div",undefined,"remote-slot");cell.append(el("span",label),el("strong",data.entries[key]?.slice(11,19)||"—"));
          const b=button(data.entries[key]?"Recorded":"Record",()=>action("wfh/punch",{slot:key},label+" recorded."),true);b.disabled=!data.allowed_slots.includes(key);cell.append(b);slots.append(cell);
        }
        rows.replaceChildren();
        if(!data.requests.length)rows.append(el("p","No requests yet.","remote-muted"));
        for(const r of data.requests){
          const item=el("article",undefined,"remote-request"),info=el("div"),status=el("span",statuses[r.status]||r.status,"remote-status remote-"+r.status);
          info.append(el("strong",dateLabel(r.start_date)+(r.start_date===r.end_date?"":" – "+dateLabel(r.end_date))),el("p",r.reason,"remote-muted"));
          if(r.review_note)info.append(el("p",r.review_note,"remote-muted"));
          item.append(info,status);
          if(r.status==="pending")item.append(button("Withdraw",()=>{if(confirm("Withdraw this request?"))action("wfh/requests/"+r.id+"/cancel",{},"Request withdrawn.");}));
          rows.append(item);
        }
      }catch(e){if(sessions.get(root)===token){notice.textContent=e.message;report(e.message,true);}}
    }
    form.onsubmit=async e=>{e.preventDefault();const values=Object.fromEntries(new FormData(form));if(await action("wfh/requests",values,"Request submitted for approval."))area.value="";};
    await load();
  }
  window.NcscRemoteAttendance={mount,clear};
  const standalone=document.querySelector("[data-ojt-remote]");
  if(!standalone)return;
  const login=document.getElementById("ojt-login"),content=document.getElementById("ojt-content"),error=document.getElementById("ojt-error"),identity=document.getElementById("ojt-name"),logout=document.getElementById("ojt-logout");
  let account=null;
  async function call(path,body){
    const headers={};if(body!==undefined){headers["Content-Type"]="application/json";if(account?.csrf)headers["X-CSRF-Token"]=account.csrf;}
    const response=await fetch("/api/employee-portal/"+path,{method:body===undefined?"GET":"POST",headers,cache:"no-store",credentials:"same-origin",...(body===undefined?{}:{body:JSON.stringify(body)})});
    const data=await response.json();if(!response.ok)throw Error(Array.isArray(data.detail)?data.detail.map(x=>x.msg).join("; "):data.detail||"Request failed.");return data;
  }
  async function show(user){account=user;const isOjt=!!user&&/\bOJT\b|intern/i.test(user.employment_type||"");if(user&&!isOjt){await call("logout",{});account=null;error.textContent="Use the Employee Portal for regular employee access.";}
    login.hidden=!(!account);content.hidden=!account;logout.hidden=!account;identity.textContent=account?.name||"";if(account)await mount(document.getElementById("ojt-wfh-root"),call);else clear(document.getElementById("ojt-wfh-root"));}
  login.onsubmit=async e=>{e.preventDefault();const b=login.querySelector("button");b.disabled=true;error.textContent="";try{await show(await call("login",Object.fromEntries(new FormData(login))));login.reset();}catch(e){error.textContent=e.message;}finally{b.disabled=false;}};
  logout.onclick=async()=>{try{await call("logout",{});await show(null);}catch(e){error.textContent=e.message;}};
  call("me").then(show).catch(()=>show(null));
})();
