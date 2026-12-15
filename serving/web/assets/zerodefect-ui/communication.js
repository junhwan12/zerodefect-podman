(() => {
  const $ = id => document.getElementById(id);
  const api = (...args) => window.LotConsole.api(...args);
  const json = (...args) => window.LotConsole.json(...args);
  const category = {NOTE: "특이사항", HANDOVER: "인수인계", REVIEW: "재검토 요청"};
  let lotId = "", thread = null, page = 1, messagePage = 1, epoch = 0, detailEpoch = 0;
  let listSequence = 0, messageSequence = 0;
  let timer, busy = false, user = null, requestId = null, requestBody = null;
  let replyId = null, replyBody = null;
  function uuid() {
    const bytes = crypto.getRandomValues(new Uint8Array(16));
    bytes[6] = (bytes[6] & 15) | 64; bytes[8] = (bytes[8] & 63) | 128;
    const h = [...bytes].map(b => b.toString(16).padStart(2,"0")).join("");
    return `${h.slice(0,8)}-${h.slice(8,12)}-${h.slice(12,16)}-${h.slice(16,20)}-${h.slice(20)}`;
  }
  function notice(text, error = false) {
    $("field-status").textContent = text;
    $("field-status").classList.toggle("error", error);
  }
  function clearThread() {
    detailEpoch++;thread = null;messagePage=1;
    $("field-thread-detail").hidden = true;$("field-messages").replaceChildren();
    $("field-thread-title").textContent="대화";$("field-thread-reference").textContent="";
    $("field-reply-form").reset();replyId=null;replyBody=null;
  }
  function setTab(name, focus = false) {
    for (const key of ["ai","field"]) {
      const selected = key === name, button = $("aux-tab-"+key);
      button.setAttribute("aria-selected",String(selected));button.tabIndex=selected ? 0 : -1;
      $("aux-panel-"+key).hidden = !selected;
      if(selected && focus) button.focus();
    }
    window.dispatchEvent(new CustomEvent("console-aux-tab-changed",{detail:{name}}));
    if(name==="field") refresh();
  }
  for (const name of ["ai","field"]) {
    $("aux-tab-"+name).addEventListener("click",()=>setTab(name));
    $("aux-tab-"+name).addEventListener("keydown",event=>{
      if(["ArrowLeft","ArrowRight","Home","End"].includes(event.key)){
        event.preventDefault();setTab(event.key==="Home" ? "ai" : event.key==="End" ? "field" : name==="ai" ? "field" : "ai",true);
      }
    });
  }
  function selectLot() {
    epoch++;lotId=$("field-lot").value;page=1;clearThread();
    $("field-threads").replaceChildren();$("field-thread-form").reset();
    requestId=null;requestBody=null;notice(lotId ? "스레드 조회 중" : "소통할 Lot을 선택하세요.");
    refresh();
  }
  async function loadMessages(current = epoch, selectedEpoch = detailEpoch) {
    if(!lotId||!thread)return;
    const id=thread.id, sequence=++messageSequence;
    const data=await api(`/lots/${lotId}/threads/${id}/messages?page=${messagePage}`);
    if(current!==epoch||selectedEpoch!==detailEpoch||thread?.id!==id||sequence!==messageSequence)return;
    thread=data.thread;
    $("field-thread-title").textContent=`${category[thread.category]} · ${thread.title}`;
    $("field-thread-reference").textContent=thread.request_id ? `검사 요청 ${thread.request_id}` : "연결된 검사 없음";
    const messages=$("field-messages"), nearBottom=messages.scrollHeight-messages.scrollTop-messages.clientHeight<60;
    messages.replaceChildren();
    for(const message of data.items){
      const entry=document.createElement("article");entry.className="field-message";
      const author=document.createElement("strong");author.textContent=message.author_name;
      const date=document.createElement("time");date.dateTime=message.created_at;
      date.textContent=new Date(message.created_at).toLocaleString("ko-KR",{timeZone:"Asia/Seoul"});
      const body=document.createElement("p");body.textContent=message.body;
      entry.append(author,date,body);messages.append(entry);
    }
    if(nearBottom)messages.scrollTop=messages.scrollHeight;
    $("field-message-prev").disabled=messagePage===1;$("field-message-next").disabled=!data.has_next;
    const lot=window.LotConsole.getLots().find(item=>item.id===lotId);
    $("field-resolve").hidden=!(lot?.can_manage||thread.author_id===user?.id);
    $("field-resolve").textContent=thread.resolved ? "스레드 다시 열기" : "스레드 종료";
    $("field-reply-form").hidden=thread.resolved;
    $("field-thread-detail").hidden=false;
  }
  async function refresh() {
    clearTimeout(timer);
    if(!user||document.hidden||$("aux-panel-field").hidden||!$("aux-panel-field").getClientRects().length){schedule();return;}
    if(!lotId){notice("소통할 Lot을 선택하세요.");schedule();return;}
    if(busy){schedule();return;}
    const current=epoch, sequence=++listSequence;
    try{
      const data=await api(`/lots/${lotId}/threads?page=${page}`);
      if(current!==epoch||sequence!==listSequence)return;
      const focused=document.activeElement?.dataset.threadId;
      $("field-threads").replaceChildren();
      for(const item of data.items){
        const button=document.createElement("button");button.type="button";button.className="secondary field-thread";
        button.textContent=`${item.resolved ? "완료" : "진행"} · ${category[item.category]} · ${item.title}`;
        button.dataset.threadId=item.id;button.setAttribute("aria-pressed",String(thread?.id===item.id));
        button.addEventListener("click",async()=>{
          clearThread();thread=item;const selectedEpoch=detailEpoch;
          try{await loadMessages(current,selectedEpoch);}catch(error){if(current===epoch&&selectedEpoch===detailEpoch)notice(error.message,true);}
        });
        $("field-threads").append(button);
        if(item.id===focused)button.focus({preventScroll:true});
      }
      if(!data.items.length)$("field-threads").textContent="등록된 스레드가 없습니다.";
      $("field-prev").disabled=page===1;$("field-next").disabled=!data.has_next;
      await loadMessages(current);
      if(current===epoch)notice("최근 갱신 "+new Date().toLocaleTimeString("ko-KR"));
    }catch(error){
      if(current!==epoch||sequence!==listSequence)return;
      $("field-threads").replaceChildren();clearThread();notice(error.message,true);
    }finally{schedule();}
  }
  function schedule(){clearTimeout(timer);if(user)timer=setTimeout(refresh,10000);}
  async function send(action){
    if(busy||!lotId||!user)return;
    const current=epoch;busy=true;let saved=false;
    for(const button of document.querySelectorAll("#aux-panel-field form button"))button.disabled=true;
    try{await action();saved=true;if(current===epoch){notice("저장 완료");}}
    catch(error){if(current===epoch)notice(error.message,true);}
    finally{
      if(current===epoch){busy=false;for(const button of document.querySelectorAll("#aux-panel-field form button"))button.disabled=false;if(saved)refresh();else schedule();}
    }
  }
  $("field-thread-form").addEventListener("submit",event=>{
    event.preventDefault();if(!lotId){notice("Lot을 선택하세요.",true);return;}
    const form=event.currentTarget;
    const payload={category:form.elements.category.value,title:form.elements.title.value.trim(),body:form.elements.body.value.trim(),request_id:form.elements.request_id.value.trim()||null};
    const serialized=JSON.stringify(payload);if(requestBody!==serialized){requestId=uuid();requestBody=serialized;}
    const current=epoch, targetLot=lotId;
    send(async()=>{
      const result=await api(`/lots/${targetLot}/threads`,json("POST",{...payload,id:requestId}));
      if(current!==epoch)return;
      form.reset();requestId=null;requestBody=null;clearThread();thread=result;
      await loadMessages(current);page=1;
    });
  });
  $("field-reply-form").addEventListener("submit",event=>{
    event.preventDefault();if(!thread)return;
    const form=event.currentTarget,body=form.elements.body.value.trim(),targetLot=lotId,targetThread=thread.id;
    if(replyBody!==body){replyId=uuid();replyBody=body;}
    const current=epoch,selectedEpoch=detailEpoch;
    send(async()=>{
      await api(`/lots/${targetLot}/threads/${targetThread}/messages`,json("POST",{id:replyId,body}));
      if(current!==epoch||selectedEpoch!==detailEpoch)return;
      form.reset();replyId=null;replyBody=null;messagePage=1;await loadMessages(current,selectedEpoch);
    });
  });
  $("field-resolve").addEventListener("click",()=>{
    if(!thread)return;const current=epoch,selectedEpoch=detailEpoch;
    const path=`/lots/${lotId}/threads/${thread.id}`,resolved=!thread.resolved;
    send(async()=>{await api(path,json("PATCH",{resolved}));if(current===epoch)await loadMessages(current,selectedEpoch);});
  });
  $("field-lot").addEventListener("change",selectLot);
  $("field-refresh").addEventListener("click",refresh);
  for(const [id,delta]of[["field-prev",-1],["field-next",1]])$(id).addEventListener("click",()=>{page=Math.max(1,page+delta);refresh();});
  for(const [id,delta]of[["field-message-prev",-1],["field-message-next",1]])$(id).addEventListener("click",()=>{messagePage=Math.max(1,messagePage+delta);loadMessages().catch(error=>notice(error.message,true));});
  window.addEventListener("field-open-lot",event=>{
    if($("inspection-screen").classList.contains("aux-collapsed"))$("toggle-aux-panel").click();
    $("field-lot").value=event.detail.lotId;selectLot();setTab("field");
  });
  window.addEventListener("session-ready",event=>{user=event.detail;schedule();});
  window.addEventListener("console-session-reset",()=>{
    epoch++;detailEpoch++;user=null;lotId="";thread=null;busy=false;requestId=null;requestBody=null;replyId=null;replyBody=null;
    clearTimeout(timer);$("field-threads").replaceChildren();clearThread();$("field-thread-form").reset();notice("");
    for(const button of document.querySelectorAll("#aux-panel-field form button"))button.disabled=false;
  });
  window.addEventListener("lots-updated",()=>{
    if(lotId&&!window.LotConsole.getLots().some(lot=>lot.id===lotId)){$("field-lot").value="";selectLot();}
  });
  document.addEventListener("visibilitychange",()=>{if(!document.hidden)refresh();});
  window.ConsoleCommunication = {setTab};
  $("toggle-aux-panel").addEventListener("click",()=>setTimeout(refresh,0));
})();
