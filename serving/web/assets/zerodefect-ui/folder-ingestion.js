(() => {
  const detail=document.getElementById('lot-detail');
  if (!detail || !window.LotConsole) return;
  const {api,json}=window.LotConsole;
  const section=document.createElement('section');
  section.innerHTML='<h3>폴더 자동 검사</h3><p>입력 폴더는 이 Lot과 등록 계정에 고정 연결됩니다. 원본 파일은 삭제하지 않습니다.</p><button type="button" id="folder-register">입력 폴더 등록</button> <button type="button" id="folder-refresh">상태 새로고침</button><p role="status" id="folder-status"></p><div id="folder-sources"></div>';
  detail.append(section);
  const status=section.querySelector('#folder-status'),box=section.querySelector('#folder-sources'),create=section.querySelector('#folder-register');
  let lot=null,generation=0,timer,loadingGeneration=null;
  async function load() {
    if(!lot || detail.hidden || loadingGeneration===generation)return;
    const current=generation,id=lot.id;
    loadingGeneration=current;
    try {
      const result=await api(`/lots/${id}/folder-sources`);
      if(current!==generation)return;
      status.textContent=result.worker_enabled?'서버 자동 검사 활성 · 약 5초 이상 파일 안정 확인 후 처리':'자동 검사 비활성 · 서버 폴더 설정이 필요합니다.';
      box.replaceChildren();
      if(!result.items.length)box.textContent='등록된 입력 폴더가 없습니다.';
      for(const source of result.items){
        const card=document.createElement('div'),path=document.createElement('p');
        path.textContent=`${source.line_id!==lot.line_id?'라인 변경 · 재등록 필요':source.enabled?'활성':'중지'} · 컨테이너 입력 경로: ${source.input_directory}`;card.append(path);
        const hint=document.createElement('p');hint.textContent=`NFS 입력 루트 아래 폴더명: ${source.id}`;card.append(hint);
        if(lot.can_manage){
          const toggle=document.createElement('button');toggle.type='button';toggle.textContent=source.enabled?'수집 중지':'수집 재개';
          toggle.onclick=()=>mutate(`/lots/${id}/folder-sources/${source.id}`,json('PATCH',{enabled:!source.enabled}));
          const retry=document.createElement('button');retry.type='button';retry.textContent='실패 건 다시 시도';retry.onclick=()=>mutate(`/lots/${id}/folder-sources/${source.id}/retry`,{method:'POST'});
          card.append(toggle,retry);
        }
        const list=document.createElement('ul');
        for(const job of source.jobs){const item=document.createElement('li');item.textContent=`${job.filename} · ${{COMPLETED:'검사 완료',REVIEW:'검토 대상으로 저장',FAILED:'실패'}[job.status]||job.status} · 시도 ${job.attempts}${job.error?' · '+job.error:''}`;list.append(item);}
        card.append(list);box.append(card);
      }
    }catch(error){if(current===generation)status.textContent=error.message;}
    finally{if(loadingGeneration===current)loadingGeneration=null;}
  }
  async function mutate(path,options){
    const current=generation;
    try{await api(path,options);if(current===generation)await load();}
    catch(error){if(current===generation)status.textContent=error.message;}
  }
  create.onclick=()=>lot&&mutate(`/lots/${lot.id}/folder-sources`,{method:'POST'});
  section.querySelector('#folder-refresh').onclick=load;
  window.addEventListener('lot-detail-selected',event=>{
    generation++;lot=event.detail;box.replaceChildren();status.textContent='';
    create.hidden=!lot?.can_manage;create.disabled=!lot?.line_id||lot.state!=='OPEN'||lot.shipment==='RELEASED';
    clearInterval(timer);if(lot){load();timer=setInterval(()=>{if(!document.hidden)load();},10000);}
  });
  window.addEventListener('console-session-reset',()=>{generation++;lot=null;clearInterval(timer);box.replaceChildren();status.textContent='';});
})();
