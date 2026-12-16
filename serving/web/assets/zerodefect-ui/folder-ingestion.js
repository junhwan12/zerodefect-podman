(() => {
  const detail=document.getElementById('lot-detail');
  if (!detail || !window.LotConsole) return;
  const {api,json,resultLink,refreshProgress}=window.LotConsole;
  const section=document.createElement('section');
  section.innerHTML='<h3>NFS 자동 검사 · 폴더 작업</h3><p class="hint">등록 폴더별 처리 상태입니다. 완료는 판정 종류와 무관하며 수동 검사는 제외됩니다. 원본 파일은 유지됩니다.</p><p class="hint">API 워커와 PostgreSQL 폴더 작업 · 10초마다 갱신 · 시각은 KST</p><button type="button" id="folder-register">입력 폴더 등록</button> <button type="button" id="folder-refresh">상태 새로고침</button><p role="status" id="folder-status"></p><div id="folder-sources"></div>';
  document.getElementById("folder-panel").append(section);
  const date = value => value ? new Date(value).toLocaleString("ko-KR", {timeZone:"Asia/Seoul"}) : "—";
  const success = new Map();
  let lastSuccess;
  const status=section.querySelector('#folder-status'),box=section.querySelector('#folder-sources'),create=section.querySelector('#folder-register');
  let lot=null,generation=0,timer,loadingGeneration=null;
  async function load() {
    if(!lot || detail.hidden || loadingGeneration===generation)return;
    const current=generation,id=lot.id;
    loadingGeneration=current;
    try {
      const result=await api(`/lots/${id}/folder-sources`);
      if(current!==generation)return;
      const state = !result.worker_enabled ? "자동 검사 비활성" :
        result.scan_error || (result.last_scan_at ? "자동 검사 설정 켜짐" : "자동 검사 설정 켜짐 · 스캔 미확인");
      lastSuccess = date(new Date());
      success.set(id, lastSuccess);
      status.textContent = state + " · 서버 마지막 스캔 " + date(result.last_scan_at) + " · 조회 성공 " + lastSuccess;
      status.classList.toggle("error", Boolean(result.scan_error));
      box.replaceChildren();
      if(!result.items.length)box.textContent='등록된 입력 폴더가 없습니다.';
      for(const source of result.items){
        const card=document.createElement('div'),path=document.createElement('p');
        card.className = "folder-source";
        const mode = source.line_id !== lot.line_id ? "라인 변경 · 재등록 필요" :
          !source.enabled ? "중지" : source.directory_present === false ? "입력 폴더 없음" :
          lot.state !== "OPEN" || lot.shipment === "RELEASED" ? "LOT 검사 종료" : "수집 설정 켜짐";
        const counts = source.counts;
        const summary = document.createElement("strong");
        summary.textContent = mode + " · 완료 " + (counts?.completed ?? "—") + " · 검토 이관 " +
          (counts?.review ?? "—") + " · 실패 " + (counts?.failed ?? "—");
        path.textContent = "마지막 처리 " + date(source.last_processed_at);
        card.append(summary, path);
        const directory = document.createElement("p");
        directory.textContent = "입력 경로 " + source.input_directory;
        card.append(directory);
        const hint=document.createElement('p');hint.textContent=`NFS 입력 루트 아래 폴더명: ${source.id}`;card.append(hint);
        if(lot.can_manage){
          const toggle=document.createElement('button');toggle.type='button';toggle.textContent=source.enabled?'수집 중지':'수집 재개';
          toggle.onclick=()=>mutate(`/lots/${id}/folder-sources/${source.id}`,json('PATCH',{enabled:!source.enabled}));
          const retry=document.createElement('button');retry.type='button';retry.textContent='실패 건 다시 시도';retry.onclick=()=>mutate(`/lots/${id}/folder-sources/${source.id}/retry`,{method:'POST'});
          card.append(toggle,retry);
        }
        const list=document.createElement('ul');
        const heading = document.createElement("h4");
        heading.textContent = source.jobs.length ? "최근 작업 · 최대 20건" : "처리된 파일 없음";
        card.append(heading);
        for (const job of source.jobs) {
          const item = document.createElement("li");
          const state = {COMPLETED:"완료", REVIEW:"검토 이관", FAILED:"실패"}[job.status] || job.status;
          item.textContent = [job.filename, state, date(job.updated_at), "시도 " + job.attempts, job.error].filter(Boolean).join(" · ");
          if (job.request_id && job.status === "COMPLETED") item.append(" ", resultLink(id, job.request_id, "검사 결과 보기"));
          list.append(item);
        }
        card.append(list);box.append(card);
      }
    } catch (error) {
      if (current !== generation) return;
      box.replaceChildren();
      status.classList.add("error");
      status.textContent = "조회 실패 · " + error.message + " · 마지막 성공 " + (lastSuccess || "—");
    }
    finally{if(loadingGeneration===current)loadingGeneration=null;}
  }
  async function mutate(path,options){
    const current=generation;
    try{await api(path,options);if(current===generation)await load();}
    catch(error){if(current===generation)status.textContent=error.message;}
  }
  create.onclick=()=>lot&&mutate(`/lots/${lot.id}/folder-sources`,{method:'POST'});
  section.querySelector('#folder-refresh').onclick=()=>{load();refreshProgress();};
  window.addEventListener('lot-detail-selected',event=>{
    lastSuccess = success.get(event.detail?.id);
    generation++;lot=event.detail;box.replaceChildren();status.textContent='';
    create.hidden=!lot?.can_manage;create.disabled=!lot?.line_id||lot.state!=='OPEN'||lot.shipment==='RELEASED';
    clearInterval(timer);
    if (lot) {
      load();
      timer = setInterval(() => {
        if (document.hidden || document.getElementById("panel-lots").hidden) return;
        load();
        refreshProgress();
      }, 10000);
    }
  });
  window.addEventListener('console-session-reset',()=>{success.clear();generation++;lot=null;clearInterval(timer);box.replaceChildren();status.textContent='';});
})();
