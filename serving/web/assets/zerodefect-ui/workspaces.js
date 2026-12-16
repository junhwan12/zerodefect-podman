(() => {
  function createWorkspaces({ isPlatformAdmin }) {
    let workspaceGeneration = 0;
    let workspaceRequest = null;
    let selectedWorkspace = null;
    let lastWorkspaceUpdate = null;

    function setWorkspaceConnection(text, tone = "") {
      const badge = document.getElementById("workspace-connection");
      badge.textContent = text;
      badge.className = `ws-pill ${tone}`;
    }

    function clearWorkspaceDetail() {
      document.getElementById("workspace-detail-empty").hidden = false;
      const fields = document.getElementById("workspace-detail-fields");
      fields.hidden = true;
      fields.replaceChildren();
    }

    function resetWorkspaces() {
      workspaceGeneration++;
      workspaceRequest?.abort();
      workspaceRequest = null;
      selectedWorkspace = null;
      lastWorkspaceUpdate = null;
      document.getElementById("workspace-list").replaceChildren();
      document.getElementById("workspace-resources").replaceChildren();
      document.getElementById("workspace-status").textContent = "";
      document.getElementById("workspace-updated").textContent = "최근 성공 조회 없음";
      setWorkspaceConnection("미조회");
      clearWorkspaceDetail();
    }

    function workspaceSummary(key, row) {
      let state = row.phase || row.type || "미확인";
      let detail = "—";
      let tone = "";
      if (key === "deployments") {
        state = `준비 ${row.ready ?? 0} / 희망 ${row.desired ?? 0}`;
        tone = row.ready === row.desired ? "ok" : "warn";
        detail = row.desired === 0 ? "희망 복제본 0" : "복제본 수 기준";
      } else if (key === "pods") {
        tone = row.phase === "Failed" ? "error" :
          row.phase === "Succeeded" ? "" :
          row.phase === "Running" && row.ready === row.containers ? "ok" : "warn";
        detail = `준비 ${row.ready ?? 0}/${row.containers ?? 0} · 재시작 ${row.restarts ?? 0}회`;
      } else if (key === "persistentvolumeclaims") {
        tone = row.phase === "Bound" ? "ok" : "warn";
        detail = row.capacity || "용량 미확인";
      } else if (key === "services") {
        detail = "서비스 유형 · 통신 상태는 별도 확인";
      }
      return {state, detail, tone};
    }

    function selectWorkspaceResource(button, key, title, row) {
      for (const item of document.querySelectorAll(".workspace-resource-select")) {
        item.setAttribute("aria-pressed", String(item === button));
        item.closest("tr").classList.toggle("is-selected", item === button);
      }
      const summary = workspaceSummary(key, row);
      const fields = document.getElementById("workspace-detail-fields");
      fields.replaceChildren();
      for (const [label, value] of [
        ["종류", title], ["이름", row.name],
        ["상태", summary.state], ["상세", summary.detail],
        ["작업장", selectedWorkspace?.id || "—"],
        ["namespace", selectedWorkspace?.namespace || "—"],
      ]) {
        const term = document.createElement("dt");
        const definition = document.createElement("dd");
        term.textContent = label;
        definition.textContent = value;
        fields.append(term, definition);
      }
      document.getElementById("workspace-detail-empty").hidden = true;
      fields.hidden = false;
    }

    function buildWorkspaceResourceTable(key, title, items, workspace = null) {
      const group = document.createElement("section");
      group.className = "workspace-resource-group";
      const header = document.createElement("div");
      header.className = "workspace-resource-header";
      const heading = document.createElement("h3");
      heading.textContent = title;
      const count = document.createElement("span");
      count.className = "workspace-resource-count";
      count.textContent = `${items.length}건`;
      header.append(heading, count);
      const scroll = document.createElement("div");
      scroll.className = "workspace-table-scroll";
      const table = document.createElement("table");
      table.className = "workspace-table";
      const caption = table.createCaption();
      caption.className = "console-sr-only";
      caption.textContent = title + " 목록 · 자원 이름을 누르면 상세 정보 표시";
      const head = table.createTHead().insertRow();
      for (const label of ["이름", "상태", "요약"]) {
        const th = document.createElement("th");
        th.scope = "col";
        th.textContent = label;
        head.append(th);
      }
      const body = table.createTBody();
      if (!items.length) {
        const cell = body.insertRow().insertCell();
        cell.colSpan = 3;
        cell.textContent = "조회된 자원이 없습니다.";
      }
      for (const row of items) {
        const tr = body.insertRow();
        const button = document.createElement("button");
        button.type = "button";
        button.className = "workspace-resource-select secondary";
        button.textContent = row.name;
        button.setAttribute("aria-pressed", "false");
        button.setAttribute("aria-controls", "workspace-detail-fields");
        button.addEventListener("click", () => { if(workspace) selectedWorkspace=workspace; selectWorkspaceResource(button, key, title, row); });
        tr.insertCell().append(button);
        const summary = workspaceSummary(key, row);
        const badge = document.createElement("span");
        badge.className = `ws-pill ${summary.tone}`;
        badge.textContent = summary.state;
        tr.insertCell().append(badge);
        tr.insertCell().textContent = summary.detail;
      }
      scroll.append(table);
      group.append(header, scroll);
      return group;
    }

    async function fetchWorkspaceData(path, controller) {
      const timer = setTimeout(() => controller.abort("timeout"), 45000);
      try {
        const response = await window.ZeroDefectApi.request(path, {cache: "no-store", signal: controller.signal});
        if (!response.ok) {
          const message = response.status === 401 ? "세션이 만료됐습니다. 다시 로그인하세요." :
            response.status === 403 ? "작업장 조회 권한이 없습니다." :
            response.status === 504 ? "Kubernetes 조회 시간 초과 (HTTP 504)" :
            `작업장 조회 실패 (HTTP ${response.status})`;
          const error = new Error(message);
          error.status = response.status;
          error.response = response;
          throw error;
        }
        return await response.json();
      } finally {
        clearTimeout(timer);
      }
    }

    function workspaceError(error, controller) {
      setWorkspaceConnection(error.status === 403 ? "권한 없음" :
        error.status === 401 ? "세션 만료" : "조회 실패", "error");
      document.getElementById("workspace-status").textContent =
        controller.signal.reason === "timeout" ? "조회 시간이 초과됐습니다. 연결을 확인한 뒤 다시 조회하세요." : error.message;
      if (lastWorkspaceUpdate) {
        document.getElementById("workspace-updated").textContent =
          `마지막 성공 ${lastWorkspaceUpdate} · 현재 상태 미확인`;
      }
      if (error.status === 401 && error.response) {
        window.ZeroDefectApi.notifySessionExpired(error.response);
      }
    }

    async function loadWorkspaces() {
      resetWorkspaces();
      if (!isPlatformAdmin()) return;
      const generation = workspaceGeneration;
      const controller = new AbortController();workspaceRequest=controller;
      const target=document.getElementById("workspace-resources");
      const status=document.getElementById("workspace-status");
      setWorkspaceConnection("인프라 자동 조회 중");
      try {
        const list=await fetchWorkspaceData("/api/admin/workspaces",controller);
        if(generation!==workspaceGeneration)return;
        if(!Array.isArray(list.items))throw new Error("인프라 목록 형식 오류");
        const queue=list.items.map(item=>{
          const card=document.createElement("section");card.className="infrastructure-card";
          const heading=document.createElement("h3");heading.textContent=`${item.id} · ${item.namespace}`;
          const feedback=document.createElement("p");feedback.setAttribute("role","status");feedback.textContent="조회 대기";
          const content=document.createElement("div");card.append(heading,feedback,content);target.append(card);
          return {item,feedback,content};
        });
        let failed=0,complete=0;
        async function worker(){
          while(queue.length && generation===workspaceGeneration){
            const {item,feedback,content}=queue.shift();feedback.textContent="Kubernetes 조회 중…";
            // Each target gets its own request deadline; cancel all on session/tab reset.
            try {
              const response=await window.ZeroDefectApi.request(`/api/admin/workspaces/${encodeURIComponent(item.id)}/status`,{
                cache:"no-store",signal:controller.signal,timeoutMs:45000});
              if(generation!==workspaceGeneration)return;
              if(response.status===401){window.ZeroDefectApi.notifySessionExpired(response);return;}
              if(!response.ok)throw new Error(response.status===504 ? "연결 시간 초과 (HTTP 504) · DEV에서 Kubernetes API 경로 확인 필요" : `조회 실패 (HTTP ${response.status})`);
              const data=await response.json();
              if(generation!==workspaceGeneration)return;
              for(const [key,title]of[["deployments","Deployment"],["pods","Pod"],["services","Service"],["persistentvolumeclaims","PVC"]]){
                if(!Array.isArray(data.resources?.[key]))throw new Error("자원 응답 형식 오류");
                content.append(buildWorkspaceResourceTable(key,title,data.resources[key],item));
              }
              feedback.textContent="조회 완료 · "+new Date().toLocaleTimeString("ko-KR");
            }catch(error){
              if(generation!==workspaceGeneration)return;
              failed++;content.replaceChildren();feedback.textContent=error.name==="TimeoutError" ? "연결 시간 초과 · 경로를 확인하세요." : error.message;feedback.classList.add("error");
            }finally{complete++;}
          }
        }
        await Promise.all([worker(),worker()]);
        if(generation!==workspaceGeneration)return;
        status.textContent=complete ? `전체 ${complete}개 · 성공 ${complete-failed} · 실패 ${failed}` : "등록된 인프라가 없습니다.";
        setWorkspaceConnection(failed ? "일부 인프라 조회 실패" : complete ? "전체 조회 완료" : "미등록",failed?"error":"");
        document.getElementById("workspace-updated").textContent="조회 시각 "+new Date().toLocaleString("ko-KR");
      }catch(error){if(generation===workspaceGeneration)workspaceError(error,controller);}
    }
    document.getElementById("workspace-refresh").addEventListener("click",loadWorkspaces);

    return { reset: resetWorkspaces, load: loadWorkspaces };
  }
  window.ZeroDefectWorkspaces = Object.freeze({ create: createWorkspaces });
})();
