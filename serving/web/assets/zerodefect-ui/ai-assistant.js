(() => {
  const $=id=>document.getElementById(id);
  let user=null,screen='inspect',history=[],request=null,epoch=0;
  function clear(){epoch++;request?.abort();request=null;history=[];$("ai-messages").replaceChildren();$("ai-status").textContent="";$("ai-send").disabled=false;}
  function message(role,text){const item=document.createElement('article');item.className='field-message';const label=document.createElement('strong');label.textContent=role==='user'?'질문':'AI';const body=document.createElement('p');body.textContent=text;item.append(label,body);$("ai-messages").append(item);item.scrollIntoView?.({block:'nearest'});}
  $("ai-chat-form").addEventListener('submit',async event=>{
    event.preventDefault();if(!user||request)return;
    const question=$("ai-question").value.trim();if(!question)return;
    const current=epoch,controller=new AbortController();request=controller;
    $("ai-send").disabled=true;$("ai-status").textContent='LLM 응답 생성 중 · CPU 환경에서는 지연될 수 있습니다.';
    message('user',question);
    try{
      const response=await window.ZeroDefectApi.request('/api/assistant/chat',{method:'POST',credentials:'same-origin',headers:{'Content-Type':'application/json'},signal:controller.signal,timeoutMs:105000,
        body:JSON.stringify({question,screen,lot_id:$("ai-lot").value||null,request_id:$("ai-request").value.trim()||null,history:history.slice(-4)})});
      const data=await response.json().catch(error=>{
        if(error.name==='TimeoutError'||error.name==='AbortError')throw error;
        return {};
      });
      if(current!==epoch)return;
      if(response.status===401)window.dispatchEvent(new Event('inspection-session-expired'));
      if(!response.ok)throw new Error(typeof data.detail==='string'?data.detail:`AI 요청 실패 (HTTP ${response.status})`);
      if(typeof data.answer!=='string')throw new Error('AI 응답 형식을 확인하세요.');
      message('assistant',data.answer);history.push({role:'user',content:question.slice(0,1500)},{role:'assistant',content:data.answer.slice(0,1500)});history=history.slice(-4);
      $("ai-question").value='';$("ai-status").textContent=`${data.model} · ${data.notice}`;
    }catch(error){if(current===epoch)$("ai-status").textContent=(controller.signal.aborted||error.name==='TimeoutError')?'응답 대기를 중단했습니다. 서버 생성 작업은 아직 진행 중일 수 있습니다.':error.message;}
    finally{if(current===epoch){request=null;$("ai-send").disabled=false;}}
  });
  $("ai-clear").addEventListener('click',clear);
  $("ai-lot").addEventListener('change',()=>{clear();$("ai-request").value='';});
  $("ai-request").addEventListener('change',clear);
  window.addEventListener('lots-updated',event=>{
    const select=$("ai-lot"),old=select.value;select.replaceChildren(new Option('현재 화면의 일반 설명',''));
    for(const lot of event.detail.lots)select.append(new Option(`${lot.code} · ${lot.name}`,lot.id));
    if([...select.options].some(option=>option.value===old))select.value=old;else clear();
  });
  window.addEventListener('session-ready',event=>{user=event.detail;});
  window.addEventListener('console-session-reset',()=>{user=null;clear();$("ai-question").value='';$("ai-request").value='';});
  window.addEventListener('console-tab-changed',event=>{if(screen!==event.detail.name)clear();screen=event.detail.name;});
})();
