(() => {
  const $ = id => document.getElementById(id);
  const dates = value => value ? new Date(value).toLocaleString("ko-KR", {timeZone: "Asia/Seoul"}) : "—";
  const labels = {OPEN: "검사 중", CLOSED: "검사 마감", PENDING: "미판정", HOLD: "보류", REJECTED: "출하 불가", RELEASED: "출하 승인", normal: "양품", defect: "불량", pending: "검토 대기", cancelled: "취소", not_required: "검토 불필요", finalized: "확정"};
  let user = null, lots = [], next = null, selected = null, page = 1, eventsBefore = null;
  let epoch = 0, detailEpoch = 0, listSequence = 0, busy = false;
  const controls = new Set();
  const feedback = (text, error = false) => {
    $("lots-feedback").textContent = text;
    $("lots-feedback").classList.toggle("error", error);
  };
  async function api(path, options = {}) {
    const control = new AbortController(); controls.add(control);
    try {
      const response = await window.ZeroDefectApi.request("/api" + path, {
        cache: "no-store",
        credentials: "same-origin",
        ...options,
        signal: control.signal,
        timeoutMs: 15000,
      });
      const data = await response.json().catch(() => ({}));
      if (response.status === 401) window.ZeroDefectApi.notifySessionExpired(response);
      if (!response.ok) throw new Error(typeof data.detail === "string" ? data.detail : `요청 실패 (HTTP ${response.status})`);
      return data;
    } finally { controls.delete(control); }
  }
  const json = (method, payload) => ({method, headers: {"Content-Type": "application/json"}, body: JSON.stringify(payload)});
  function renderSelectors() {
    for (const id of ["inspection-lot", "field-lot"]) {
      const select = $(id), old = select.value;
      select.replaceChildren(new Option(id === "inspection-lot" ? "Lot 미지정 · 기존 검사" : "Lot 선택", ""));
      for (const lot of lots) {
        if (id === "inspection-lot" && (lot.state !== "OPEN" || lot.shipment === "RELEASED")) continue;
        select.append(new Option(`${lot.code} · ${lot.name}`, lot.id));
      }
      if ([...select.options].some(option => option.value === old)) select.value = old;
    }
    window.dispatchEvent(new CustomEvent("lots-updated", {detail: {lots}}));
  }
  function renderRows() {
    $("lot-rows").replaceChildren();
    for (const lot of lots) {
      const row = document.createElement("tr");
      const button = document.createElement("button"); button.type = "button"; button.className = "secondary";
      button.textContent = `${lot.code} · ${lot.name}`;
      button.addEventListener("click", () => selectLot(lot.id));
      row.insertCell().append(button);
      for (const value of [`${labels[lot.state]} / ${labels[lot.shipment]}`,
        `${lot.counts.normal} / ${lot.counts.defect} / ${lot.counts.pending}`,
        `${lot.counts.completed} / ${lot.target_count} (${lot.progress_percent}%)`]) row.insertCell().textContent = value;
      $("lot-rows").append(row);
    }
    if (!lots.length) {
      const cell = $("lot-rows").insertRow().insertCell(); cell.colSpan = 4;
      cell.textContent = "배정된 Lot이 없습니다. 관리자는 생성하고 작업자를 배정하세요.";
    }
    $("lots-more").hidden = !next;
  }
  async function loadLots(append = false) {
    if (!user) return;
    const current = epoch, sequence = ++listSequence;
    try {
      const data = await api(`/lots?limit=100${append && next ? "&after=" + encodeURIComponent(next) : ""}`);
      if (current !== epoch || sequence !== listSequence) return;
      lots = append ? [...lots, ...data.items] : data.items;
      next = data.next_after; renderRows(); renderSelectors();
      feedback(next ? "현재 목록 일부를 표시합니다. 더 보기로 다음 Lot을 불러오세요." : "Lot 목록 조회 완료");
    } catch (error) { if (current === epoch && sequence === listSequence) feedback(error.message, true); }
  }
  function resultLink(lotId, requestId, label) {
    const button = document.createElement("button");
    button.type = "button";
    button.className = "secondary";
    button.textContent = label;
    button.addEventListener("click", () => window.dispatchEvent(
      new CustomEvent("lot-history-filter", {detail: {lotId, requestId}})));
    return button;
  }

  let inspectionSequence = 0;
  async function loadInspections(current = detailEpoch) {
    if (!selected) return;
    const lotId = selected.id;
    const sequence = ++inspectionSequence;
    const data = await api(`/lots/${lotId}/inspections?page=${page}`);
    if (sequence !== inspectionSequence || current !== detailEpoch || selected?.id !== lotId) return;
    $("lot-inspections").replaceChildren();
    for (const item of data.items) {
      const row = $("lot-inspections").insertRow();
      const name = row.insertCell();
      if (["not_required", "finalized"].includes(item.review_status)) {
        name.append(resultLink(lotId, item.id, item.filename));
      } else name.textContent = item.filename;
      const reference = document.createElement("small"); reference.textContent = item.id;
      name.append(document.createElement("br"), reference);
      row.insertCell().textContent = labels[item.prediction] || "미확정";
      row.insertCell().textContent = labels[item.review_status] || item.review_status;
      row.insertCell().textContent = dates(item.created_at);
    }
    $("lot-inspections-prev").disabled = page === 1;
    $("lot-inspections-next").disabled = !data.has_next;
  }
  async function loadEvents(append = false, current = detailEpoch) {
    if (!selected?.can_manage) return;
    const lotId = selected.id;
    const data = await api(`/lots/${lotId}/events${append && eventsBefore ? "?before=" + eventsBefore : ""}`);
    if (current !== detailEpoch || selected?.id !== lotId) return;
    if (!append) $("lot-events").replaceChildren();
    for (const item of data.items) {
      const li = document.createElement("li");
      li.textContent = `${dates(item.created_at)} · ${item.action} · 사용자 ${item.actor_id} · ${item.reason || "생성/배정"} · ${JSON.stringify(item.detail)}`;
      $("lot-events").append(li);
    }
    eventsBefore = data.next_before; $("lot-events-more").hidden = !eventsBefore;
  }
  const lotSuccess = new Map();
  let lastLotUpdate;
  function renderProgress(lot) {
      $("lot-detail-summary").textContent = `${labels[lot.state]} · ${labels[lot.shipment]} · ${lot.progress_percent}% · 확정 ${lot.counts.completed}/${lot.target_count} · 양품 ${lot.counts.normal} · 불량 ${lot.counts.defect} · 대기 ${lot.counts.pending} · 취소 ${lot.counts.cancelled}`;
      $("lot-progress").value = lot.progress_percent;
  }
  function lotUpdated() {
    lastLotUpdate = dates(new Date());
    lotSuccess.set(selected.id, lastLotUpdate);
    $("lot-updated").textContent = "마지막 성공 " + lastLotUpdate + " KST";
  }
  let refreshing;
  async function refreshProgress() {
    if (!selected || !user || busy || refreshing === detailEpoch) return;
    refreshing = detailEpoch;
    const current = detailEpoch;
    try {
      const lot = await api("/lots/" + selected.id);
      if (current !== detailEpoch) return;
      if (selected.revision !== lot.revision) {
        $("lot-updated").textContent = "LOT 설정 변경 · 새로고침 필요 · 마지막 성공 " + (lastLotUpdate || "—");
        return;
      }
      await loadInspections(current);
      if (current !== detailEpoch) return;
      renderProgress(lot);
      const item = lots.find(entry => entry.id === lot.id);
      if (item) {
        Object.assign(item, {counts: lot.counts, progress_percent: lot.progress_percent});
        renderRows();
      }
      lotUpdated();
    } catch (error) {
      if (current === detailEpoch) $("lot-updated").textContent =
        "갱신 실패 · " + error.message + " · 마지막 성공 " + (lastLotUpdate || "—");
    } finally {
      if (refreshing === current) refreshing = undefined;
    }
  }
  async function selectLot(id) {
    lastLotUpdate = lotSuccess.get(id);
    $("lot-updated").textContent = "";
    $("lot-inspections").replaceChildren();
    const current = ++detailEpoch;
    window.dispatchEvent(new CustomEvent("lot-detail-selected", {detail:null}));
    $("lot-detail").hidden = true; selected = null; page = 1; eventsBefore = null;
    try {
      const lot = await api(`/lots/${id}`);
      if (current !== detailEpoch || !user) return;
      selected = lot;
      $("lot-detail-title").textContent = `${lot.code} · ${lot.name}`;
      renderProgress(lot);
      $("lot-use").disabled = lot.state !== "OPEN" || lot.shipment === "RELEASED";
      $("lot-members").textContent = "배정: " + lot.members.map(m => `${m.account_name} (${m.role}${m.active ? "" : " · 비활성"})`).join(", ");
      $("lot-line-form").hidden = !lot.can_manage || lot.shipment === "RELEASED";
      $("lot-line-change").value = lot.line_id || "";
      $("lot-member-form").hidden = !lot.can_manage;
      $("lot-state-form").hidden = !lot.can_manage || lot.shipment === "RELEASED";
      $("lot-events-panel").hidden = !lot.can_manage;
      $("lot-events").replaceChildren();
      $("lot-detail").hidden = false;
      window.dispatchEvent(new CustomEvent("lot-detail-selected", {detail:lot}));
      await Promise.all([loadInspections(current), loadEvents(false, current)]);
      if (current === detailEpoch) lotUpdated();
    } catch (error) {
      if (current === detailEpoch) feedback(error.message + " · 마지막 성공 " + (lastLotUpdate || "—"), true);
    }
  }
  async function mutate(action) {
    if (busy || !user) return;
    busy = true; const current = epoch;
    const buttons = [...document.querySelectorAll("#panel-lots form button")];
    for (const button of buttons) button.disabled = true;
    try {
      const result = await action();
      if (current !== epoch) return;
      await loadLots();
      if (result?.id) await selectLot(result.id);
      else if (selected) await selectLot(selected.id);
      feedback("저장 완료");
    } catch (error) { if (current === epoch) feedback(error.message, true); }
    finally {
      if (current === epoch) { busy = false; for (const button of buttons) button.disabled = false; }
    }
  }
  $("lot-create").addEventListener("submit", event => {
    event.preventDefault(); const form = event.currentTarget;
    mutate(async () => {
      const result = await api("/lots", json("POST", {line_id: Number(form.elements.line_id.value)||null, code: form.elements.code.value.trim(), name: form.elements.name.value.trim(), target_count: Number(form.elements.target_count.value)}));
      form.reset(); return result;
    });
  });
  $("lot-line-form").addEventListener("submit", event => {
    event.preventDefault();if(!selected)return;
    const id=selected.id,revision=selected.revision,line_id=Number(event.currentTarget.elements.line_id.value)||null;
    mutate(()=>api(`/lots/${id}/line`,json("PUT",{revision,line_id})));
  });
  window.addEventListener("lot-open-detail",event=>{
    document.querySelector('[data-tab="lots"]').click();selectLot(event.detail.lotId);
  });
  $("lot-member-form").addEventListener("submit", event => {
    event.preventDefault(); if (!selected) return; const form = event.currentTarget;
    const id = selected.id;
    mutate(() => api(`/lots/${id}/members`, json("PUT", {email: form.elements.email.value.trim(), role: form.elements.role.value, active: form.elements.active.checked})));
  });
  $("lot-state-form").addEventListener("submit", event => {
    event.preventDefault(); if (!selected) return;
    const form = event.currentTarget, action = form.elements.action.value;
    const payload = {revision: selected.revision, reason: form.elements.reason.value.trim()};
    if (!payload.reason) return;
    if (action === "RELEASED" && !window.confirm(`Lot ${selected.code} 출하 승인 · 불량 ${selected.counts.defect}건을 확인했습니까?`)) return;
    const id = selected.id;
    mutate(async () => {
      const result = ["OPEN", "CLOSE"].includes(action)
        ? await api(`/lots/${id}/state`, json("PATCH", {...payload, state: action === "CLOSE" ? "CLOSED" : "OPEN"}))
        : await api(`/lots/${id}/shipment`, json("POST", {...payload, decision: action}));
      form.elements.reason.value = ""; return result;
    });
  });
  $("lots-refresh").addEventListener("click", () => { loadLots(); if (selected) selectLot(selected.id); });
  $("lots-more").addEventListener("click", () => loadLots(true));
  $("lot-events-more").addEventListener("click", () => loadEvents(true).catch(e => feedback(e.message, true)));
  for (const [id,delta] of [["lot-inspections-prev",-1],["lot-inspections-next",1]]) {
    $(id).addEventListener("click", () => { page = Math.max(1,page+delta); loadInspections().catch(e => feedback(e.message,true)); });
  }
  $("lot-use").addEventListener("click", () => {
    if (!selected) return;
    $("inspection-lot").value = selected.id;
    document.querySelector('[data-tab="inspect"]').click();
    $("inspection-lot").dispatchEvent(new Event("change"));
  });
  $("lot-history").addEventListener("click", () => {
    if (selected) window.dispatchEvent(new CustomEvent("lot-history-filter", {detail: {lotId:selected.id}}));
  });
  $("lot-chat").addEventListener("click", () => {
    if (selected) window.dispatchEvent(new CustomEvent("field-open-lot", {detail: {lotId:selected.id}}));
  });
  $("inspection-lot").addEventListener("change", () => {
    const lot=lots.find(item=>item.id===$("inspection-lot").value);
    $("inspection-lot-note").textContent=lot ? `${lot.code} · 확정 ${lot.counts.completed}/${lot.target_count}` : "Lot 미지정 검사는 Lot 집계에 포함되지 않습니다.";
  });
  window.addEventListener("session-ready", event => {
    user = event.detail; $("lot-create").hidden = user?.role !== "admin"; loadLots();
  });
  let refreshTimer;

  window.addEventListener("console-session-reset", () => {
    clearTimeout(refreshTimer);
    refreshTimer = undefined;
    lotSuccess.clear();
    epoch++; detailEpoch++; user=null;lots=[];selected=null;next=null;busy=false;
    for (const control of controls) control.abort(); controls.clear();
    $("lot-rows").replaceChildren();$("lot-detail").hidden=true;$("lot-create").hidden=true;
    $("lot-create").reset();$("lot-member-form").reset();$("lot-state-form").reset();
    $("lot-inspections").replaceChildren();$("lot-events").replaceChildren();
    $("lot-detail-summary").textContent="";$("lot-members").textContent="";
    for (const button of document.querySelectorAll("#panel-lots form button")) button.disabled=false;
    feedback("");renderSelectors();
  });
  window.addEventListener("console-tab-changed", event => { if(event.detail.name==="lots") loadLots(); });
  window.addEventListener("lot-inspection-saved", () => {
    if (!user) return;
    const current = epoch;

    clearTimeout(refreshTimer);

    refreshTimer = setTimeout(() => {
      refreshTimer = undefined;

      if (!user || current !== epoch) return;

      loadLots();
      if (selected) selectLot(selected.id);
    }, 500);
  });
  window.LotConsole = {api, json, resultLink, refreshProgress, getLots:()=>lots, getUser:()=>user};
})();
