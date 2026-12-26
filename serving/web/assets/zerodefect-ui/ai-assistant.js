(() => {
  const $=id=>document.getElementById(id);
  let user=null,screen='inspect',request=null,epoch=0;
  function clear(){epoch++;request?.abort();request=null;$("ai-facts").textContent="";$("ai-evidence").disabled=false;$("ai-messages").replaceChildren();$("ai-status").textContent="";$("ai-send").disabled=false;}
  function message(role,text){const item=document.createElement('article');item.className='field-message';const label=document.createElement('strong');label.textContent=role==='user'?'질문':'AI';const body=document.createElement('p');body.textContent=text;item.append(label,body);$("ai-messages").append(item);item.scrollIntoView?.({block:'nearest'});}
  function facts(context) {
    if (!context) return;
    const when = date => new Date(date).toLocaleString("ko-KR", {timeZone:"Asia/Seoul"});
    const rows = ["DB 조회 " + when(context.observed_at) + " KST"];
    const labels = {normal:"정상",defect:"불량",pending:"재검토 대기",cancelled:"취소",finalized:"최종 판정",not_required:"검토 불필요"};
    const lot = context.lot;
    if (lot) {
      rows.push(lot.code + " · 확정 " + lot.counts.completed + "/" + lot.target_count + " (" + lot.progress_percent + "%) · 재검토 대기 " + lot.counts.pending);
      rows.push("조회 가능한 자동 검사 실패 " + context.visible_failures + "건");
      for (const job of context.recent_failures) rows.push("작업 " + job.job_id + " · 시도 " + job.attempts + (job.retry_at ? " · 재시도 예정 " + when(job.retry_at) : ""));
      rows.push(context.recent_inspections.length ? "최근 검사 근거 (최대 5건)" : "조회 가능한 검사 기록 없음");
      for (const record of context.recent_inspections) rows.push(record.id + " · " + (labels[record.result] || labels[record.review_status] || "판정 미확인"));
    }
    if (context.inspection) {
      const r = context.inspection;
      rows.push("선택 검사 " + r.id + " · " + labels[r.review_status] + " · 모델 " + (labels[r.prediction] || "—") + " · 최종 검토 " + (labels[r.reviewed_label] || "—"));
    } else if (!lot) {
      rows.push(context.visible_lots?.length ? context.visible_lots.map(l => l.code + " · 확정 " + l.counts.completed + "/" + l.target_count).join("\n") : "참고 LOT 또는 검사 요청 ID를 선택하세요.");
    }
    $("ai-facts").textContent = rows.join("\n");
  }
  $("ai-evidence").onclick = () => ask(true);
  $("ai-chat-form").addEventListener("submit", event => { event.preventDefault(); ask(false); });
  async function ask(evidenceOnly) {
    if(!user||request)return;
    const question=evidenceOnly?"근거 자료 조회":$("ai-question").value.trim();if(!question)return;
    const current=epoch,controller=new AbortController();request=controller;
    $("ai-facts").textContent="";
    $("ai-evidence").disabled=true;
    $("ai-send").disabled=true;$("ai-status").textContent='LLM 응답 생성 중 · CPU 환경에서는 지연될 수 있습니다.';
    if (evidenceOnly) $('ai-status').textContent='근거 자료 조회 중…';
    else message('user',question);
    try{
      const response=await window.ZeroDefectApi.request(evidenceOnly?'/api/assistant/context':'/api/assistant/chat',{method:'POST',credentials:'same-origin',headers:{'Content-Type':'application/json'},signal:controller.signal,timeoutMs:105000,
        body:JSON.stringify({question,screen,lot_id:$("ai-lot").value||null,request_id:$("ai-request").value.trim()||null})});
      const data=await response.json().catch(error=>{
        if(error.name==='TimeoutError'||error.name==='AbortError')throw error;
        return {};
      });
      if(current!==epoch)return;
      if(response.status===401)window.ZeroDefectApi.notifySessionExpired(response);
      if(!response.ok)throw new Error(typeof data.detail==='string'?data.detail:`AI 요청 실패 (HTTP ${response.status})`);
      facts(data.context);
      if (evidenceOnly) {
        $("ai-status").textContent = "서버 자료 조회 완료 · LLM 미호출";
        return;
      }
      if(typeof data.answer!=='string')throw new Error('AI 응답 형식을 확인하세요.');
      message('assistant',data.answer);
      $("ai-question").value='';$("ai-status").textContent=`${data.model} · ${data.notice}`;
    }catch(error){if(current===epoch)$("ai-status").textContent=(controller.signal.aborted||error.name==='TimeoutError')?'응답 대기를 중단했습니다. 서버 생성 작업은 아직 진행 중일 수 있습니다.':error.message;}
    finally{if(current===epoch){request=null;$("ai-send").disabled=false;$("ai-evidence").disabled=false;}}
  }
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
