/* global formatInspectionBox:readonly */
(() => {
  function createHistory({ getRole, showTab }) {
    const historyButton = document.getElementById("load-history");
    const historyStatus = document.getElementById("history-status");
    const historyTable = document.getElementById("history-table");
    const historyRows = document.getElementById("history-rows");
    const historyDetail = document.getElementById("history-detail");
    const historyDetailSelection = document.getElementById("history-detail-selection");
    const historyDetailData = document.getElementById("history-detail-data");

    const historySearch = document.getElementById("history-search");
    const historyPeriod = document.getElementById("history-period");
    const scoreRanges = document.querySelectorAll(".history-score-range");
    for (const range of scoreRanges) {
      const track = range.querySelector(".history-score-track");
      const [lower, upper] = track.querySelectorAll('input[type="range"]');
      const output = range.querySelector("output");
      const minimum = Number(lower.min);
      const maximum = Number(upper.max);

      const render = () => {
        const start = lower.valueAsNumber;
        const end = upper.valueAsNumber;
        track.style.setProperty("--range-start", `${100 * (start - minimum) / (maximum - minimum)}%`);
        track.style.setProperty("--range-end", `${100 * (end - minimum) / (maximum - minimum)}%`);
        track.dataset.atMax = String(start === maximum);
        output.value = `${start.toFixed(4)} ~ ${end.toFixed(4)}`;
        lower.setAttribute("aria-valuetext", start.toFixed(4));
        upper.setAttribute("aria-valuetext", end.toFixed(4));
      };
      lower.addEventListener("input", () => {
        lower.value = Math.min(lower.valueAsNumber, upper.valueAsNumber);
        render();
      });
      upper.addEventListener("input", () => {
        upper.value = Math.max(upper.valueAsNumber, lower.valueAsNumber);
        render();
      });
      track.addEventListener("pointerdown", event => {
        if (event.target !== track || event.button !== 0) return;
        const { left, width } = track.getBoundingClientRect();
        const ratio = Math.max(0, Math.min(1, (event.clientX - left - 8) / Math.max(1, width - 16)));
        const value = minimum + ratio * (maximum - minimum);
        const slider = value <= (lower.valueAsNumber + upper.valueAsNumber) / 2 ? lower : upper;
        const step = Number(slider.step);
        slider.value = (minimum + Math.round((value - minimum) / step) * step).toFixed(4);
        slider.dispatchEvent(new Event("input"));
        slider.focus({ preventScroll: true });
      });
      render();
    }

    const pagination = document.getElementById("history-pagination");
    const workerField = document.getElementById("history-worker-field");
    const workerSelect = document.getElementById("history-worker-select");
    let historySession = 0;
    let historyRequestSequence = 0;
    let workerListState = "idle";
    const historyDate = new Intl.DateTimeFormat("ko-KR", {
      dateStyle: "short", timeStyle: "medium", timeZone: "Asia/Seoul", hourCycle: "h23",
    });
    const defectNames = { brown: "갈적색", blue: "청색", black: "흑색", surface: "표면" };
    let historyFilters = new URLSearchParams();
    let activeHistoryButton;

    for (const select of historySearch.querySelectorAll("[data-hour], [data-minute]")) {
      const count = select.hasAttribute("data-hour") ? 24 : 60;
      for (let number = 0; number < count; number++) {
        const value = String(number).padStart(2, "0");
        select.add(new Option(value, value));
      }
    }

    function resetHistory() {
      document.getElementById("history-lot-filter").value = "";
      document.getElementById("history-lot-label").hidden = true;
      document.getElementById("history-lot-clear").hidden = true;
      ++historySession;
      workerListState = "idle";
      workerField.hidden = true;
      workerSelect.disabled = true;
      workerSelect.replaceChildren(new Option("전체 작업자", ""));
      historyFilters = new URLSearchParams();
      historyRows.replaceChildren();
      historyTable.hidden = true;
      historyDetailSelection.textContent = "검사 기록의 행을 선택하세요.";
      historyDetailData.replaceChildren();
      historyDetailData.hidden = true;
      pagination.replaceChildren();
      pagination.hidden = true;
      activeHistoryButton = undefined;
      historyStatus.textContent = "";
      historyButton.disabled = false;
    }

    window.addEventListener("lot-history-filter", event => {
      const lotId = event.detail?.lotId;
      if (!lotId) return;
      showTab("history");
      document.getElementById("history-lot-filter").value = lotId;
      document.getElementById("history-lot-label").textContent = `Lot 필터: ${lotId}`;
      document.getElementById("history-lot-label").hidden = false;
      document.getElementById("history-lot-clear").hidden = false;
      historyFilters = new URLSearchParams({lot_id: lotId});
      if (event.detail.requestId) {
        historyFilters.set("request_id", event.detail.requestId);
        document.getElementById("history-lot-label").textContent += " · 요청 " + event.detail.requestId;
      }
      loadHistory(1);
    });

    document.getElementById("history-lot-clear").addEventListener("click", () => {
      document.getElementById("history-lot-filter").value = "";
      document.getElementById("history-lot-label").hidden = true;
      document.getElementById("history-lot-clear").hidden = true;
      historyFilters.delete("lot_id");
      historyFilters.delete("request_id");
      loadHistory(1);
    });

    async function loadHistoryWorkers() {
      if (getRole() !== "admin" || workerListState !== "idle") return;
      const session = historySession;
      workerListState = "loading";
      workerField.hidden = false;
      workerSelect.replaceChildren(new Option("작업자 불러오는 중…", ""));
      try {
        const response = await window.ZeroDefectApi.request("/api/inference/history/workers", { cache: "no-store" });
        if (session !== historySession) return;
        if (response.status === 401) {
          window.ZeroDefectApi.notifySessionExpired(response);
        }
        if (!response.ok) throw new Error("작업자 목록 조회 실패");
        const { workers } = await response.json();
        if (!Array.isArray(workers)) throw new Error("작업자 목록 형식 오류");
        if (session !== historySession) return;
        const names = new Map();
        for (const { worker_account } of workers) {
          names.set(worker_account, (names.get(worker_account) ?? 0) + 1);
        }
        workerSelect.replaceChildren(new Option("전체 작업자", ""), ...workers.map(
          ({ worker_id, worker_account }) => new Option(
            names.get(worker_account) > 1 ? `${worker_account} (#${worker_id})` : worker_account,
            String(worker_id)
          )
        ));
        workerSelect.disabled = false;
        workerListState = "loaded";
      } catch {
        if (session !== historySession) return;
        workerSelect.replaceChildren(new Option("목록 조회 실패 · 이력 탭 다시 열기", ""));
        workerListState = "idle";
      }
    }

    function addHistoryRecord(record) {
      const row = historyRows.insertRow();
      const values = [
        record.worker_account || "계정명 미기록",
        record.detector_version == null ? "—" : `v${record.detector_version}`,
        record.classifier_version == null ? "—" : `v${record.classifier_version}`,
        record.prediction === "normal" ? "정상" : "불량",
        defectNames[record.defect_type] ?? (record.prediction === "normal" ? "해당 없음" : "분류 결과 없음"),
        historyDate.format(new Date(record.created_at)),
      ];
      const filenameCell = row.insertCell();
      for (const value of values) row.insertCell().textContent = value;
      row.cells[4].dataset.verdict = record.prediction === "normal" ? "normal"
        : defectNames[record.defect_type] ? "defect" : "untyped";

      const button = document.createElement("button");
      button.type = "button";
      button.className = "history-view-button";
      button.textContent = record.filename;
      button.setAttribute("aria-label", `${record.filename} 상세 보기`);
      button.setAttribute("aria-controls", "history-detail");
      button.setAttribute("aria-pressed", "false");
      row.addEventListener("click", event => {
        const selection = window.getSelection();
        if (event.target !== button && selection && !selection.isCollapsed &&
            row.contains(selection.anchorNode)) return;
        activeHistoryButton?.setAttribute("aria-pressed", "false");
        activeHistoryButton = button;
        button.setAttribute("aria-pressed", "true");
        showHistoryDetail(record);
      });
      filenameCell.append(button);
    }

    function historyCard(title, fields) {
      const card = document.createElement("section");
      card.className = "history-detail-card";
      const heading = document.createElement("h4");
      heading.textContent = title;
      card.append(heading);
      if (fields.length) {
        const list = document.createElement("dl");
        for (const [label, value] of fields) {
          const row = document.createElement("div");
          const term = document.createElement("dt");
          const detail = document.createElement("dd");
          term.textContent = label;
          detail.textContent = value ?? "—";
          row.append(term, detail);
          list.append(row);
        }
        card.append(list);
      }
      return card;
    }

    function showHistoryDetail(record) {
      const duration = (value) => value == null ? "—" : `${value} ms`;
      const score = (value) => {
        if (typeof value === "string" && value.trim()) value = Number(value);
        return Number.isFinite(value) ? value.toFixed(4) : "미기록";
      };
      const storedRegions = Array.isArray(record.regions) ? record.regions : [];
      const regionScores = storedRegions.map((region, index) => [
        `영역 ${index + 1} 분류 점수`, score(region?.score),
      ]);
      const defect = record.is_defect == null ? "탐지 결과 없음"
        : record.is_defect ? "탐지 결함 있음" : "탐지 결함 없음";
      historyDetailSelection.textContent = `${record.filename} · ${defect}`;
      const models = document.createElement("div");
      models.className = "history-detail-grid";
      models.append(
        historyCard("이상치 탐지", [
          ["이상 점수", score(record.anomaly_score)],
          ["판정 기준", score(record.detector_threshold)],
          ["모델 URI", record.detector_name],
        ]),
        historyCard("결함 분류", [
          ...(regionScores.length ? regionScores : [["대표 분류 점수", score(record.confidence)]]),
          ["모델 URI", record.classifier_name],
        ])
      );

      const regions = historyCard("결함 위치", []);
      if (storedRegions.length) {
        const table = document.createElement("table");
        table.setAttribute("aria-label", "결함 위치");
        const header = table.createTHead().insertRow();
        for (const label of ["영역", "바운딩 박스 좌표"]) {
          const th = document.createElement("th");
          th.scope = "col";
          th.textContent = label;
          header.append(th);
        }
        const body = table.createTBody();
        storedRegions.forEach((region, index) => {
          const box = Array.isArray(region) ? region : region?.bbox;
          const row = body.insertRow();
          row.insertCell().textContent = String(index + 1);
          row.insertCell().textContent = formatInspectionBox(box);
        });
        regions.append(table);
      } else {
        const empty = document.createElement("p");
        empty.textContent = record.regions == null ? "기록된 결함 위치 없음" : "표시할 결함 영역 없음";
        regions.append(empty);
      }

      historyDetailData.replaceChildren(
        models,
        regions,
        historyCard("처리 시간", [
          ["전체", duration(record.total_latency_ms)],
          ["탐지", duration(record.detector_latency_ms)],
          ["분류", duration(record.classifier_latency_ms)],
        ]),
        historyCard("기록 및 검토", [
          ["요청 ID", record.id],
          ["모델 판정", ({ normal: "정상", defect: "불량" })[record.model_prediction ?? record.prediction] ?? "—"],
          ["모델 분류 유형", defectNames[record.model_defect_type] ?? "—"],
          ["최종 판정", ({ normal: "최종 정상", defect: "최종 불량" })[record.reviewed_label] ?? "작업자 판정 없음"],
          ["작업자 결함 유형", defectNames[record.reviewed_defect_type] ?? null],
          ["최종 판정 시각", record.reviewed_at ? historyDate.format(new Date(record.reviewed_at)) : null],
        ]),
        ...(record.reviewed_boxes?.length ? [
          historyCard("작업자 지정 결함 위치", record.reviewed_boxes.map(
            (box, index) => [`위치 ${index + 1}`, formatInspectionBox(box)]
          ))
        ] : [])
      );
      historyDetailData.hidden = false;
      if (getComputedStyle(historyDetail).position !== "sticky") historyDetail.focus();
    }

    function renderHistoryPages(page, totalPages) {
      pagination.replaceChildren();
      pagination.hidden = totalPages === 0;
      if (!totalPages) return;

      function addButton(label, target, accessibleLabel, disabled = false, current = false) {
        const button = document.createElement("button");
        button.type = "button";
        button.textContent = label;
        button.setAttribute("aria-label", accessibleLabel);
        button.disabled = disabled;
        if (current) button.setAttribute("aria-current", "page");
        button.addEventListener("click", () => loadHistory(target));
        pagination.append(button);
      }
      addButton("<<", 1, "첫 페이지", page <= 1);
      addButton("<", page - 1, "이전 페이지", page <= 1);
      const first = Math.floor((page - 1) / 10) * 10 + 1;
      for (let number = first; number <= Math.min(first + 9, totalPages); number++) {
        addButton(String(number), number, `${number}페이지`, number === page, number === page);
      }
      addButton(">", page + 1, "다음 페이지", page >= totalPages);
      addButton(">>", totalPages, "마지막 페이지", page >= totalPages);
    }

    async function loadHistory(page, filters = historyFilters) {
      const session = historySession;
      const sequence = ++historyRequestSequence;
      const isCurrent = () =>
        session === historySession &&
        sequence === historyRequestSequence;

      historyFilters = new URLSearchParams(filters);

      historyRows.replaceChildren();
      historyTable.hidden = true;
      historyDetailData.replaceChildren();
      historyDetailData.hidden = true;
      historyDetailSelection.textContent = "검사 이력을 불러오는 중입니다.";
      pagination.replaceChildren();
      pagination.hidden = true;
      activeHistoryButton = undefined;
      historyStatus.textContent = "검사 이력을 불러오는 중입니다.";
      try {
        const params = new URLSearchParams(historyFilters);
        params.set("page", page);
        const response = await window.ZeroDefectApi.request(`/api/inference/history?${params}`);
        if (!isCurrent()) return;
        if (response.status === 401) {
          window.ZeroDefectApi.notifySessionExpired(response);
          throw new Error("다시 로그인해 주세요.");
        }
        if (response.status === 422) throw new Error("검색 조건과 날짜 범위를 확인해 주세요.");
        if (!response.ok) throw new Error(`검사 이력 조회 실패 (${response.status})`);

        const { records, total, total_pages: totalPages } = await response.json();
        if (!isCurrent()) return;
        if (!Number.isInteger(totalPages) || !Number.isInteger(total)) {
          throw new Error("페이지 정보를 반환하는 API 버전을 배포해 주세요.");
        }
        renderHistoryPages(page, totalPages);
        historyRows.replaceChildren();
        activeHistoryButton = undefined;
        historyDetailSelection.textContent = records.length
          ? "검사 기록의 행을 선택하세요."
          : "표시할 검사 기록이 없습니다.";
        historyDetailData.replaceChildren();
        historyDetailData.hidden = true;
        for (const record of records) addHistoryRecord(record);
        historyTable.hidden = records.length === 0;
        if (historyFilters.has("request_id") && records.length === 1) showHistoryDetail(records[0]);
        historyStatus.textContent = records.length
          ? `총 ${total.toLocaleString("ko-KR")}건 · ${page}/${totalPages}페이지 · 현재 ${records.length}건`
          : `총 ${total.toLocaleString("ko-KR")}건 · 표시할 검사 이력이 없습니다.`;
      } catch (error) {
        if (isCurrent()) {
          historyStatus.textContent = error.message;
          historyDetailSelection.textContent = "검사 이력 조회에 실패했습니다.";
        }
      }
    }

    historySearch.addEventListener("submit", (event) => {
      event.preventDefault();
      const formData = new FormData(historySearch);
      const filters = new URLSearchParams();
      const lotFilter = document.getElementById("history-lot-filter").value;
      if (lotFilter) {
        filters.set("lot_id", lotFilter);
        document.getElementById("history-lot-label").textContent = "LOT · " + lotFilter;
      }
      const names = [
        "date_from", "date_to", "filename", "prediction", "worker_id", "reviewed",
      ];
      for (const name of names) {
        const value = formData.get(name)?.trim();
        if (value) filters.set(name, value);
      }

      for (const kind of ["anomaly", "confidence"]) {
        const lower = historySearch.elements[`${kind}_min`];
        const upper = historySearch.elements[`${kind}_max`];
        if (lower.valueAsNumber > Number(lower.min) || upper.valueAsNumber < Number(upper.max)) {
          filters.set(lower.name, lower.value);
          filters.set(upper.name, upper.value);
        }
      }

      for (const suffix of ["from", "to"]) {
        const date = filters.get(`date_${suffix}`);
        const hour = formData.get(`hour_${suffix}`);
        const minute = formData.get(`minute_${suffix}`);
        if ((hour || minute) && !date) {
          historyPeriod.open = true;
          historyStatus.textContent = "시각을 지정하려면 해당 날짜도 선택해 주세요.";
          return;
        }
        if (!hour && minute) {
          historyPeriod.open = true;
          historyStatus.textContent = "분을 지정하려면 시도 선택해 주세요.";
          return;
        }
        if (hour) filters.set(`time_${suffix}`, `${hour}:${minute || "00"}`);
      }

      const start = filters.get("date_from");
      const end = filters.get("date_to");
      if (start && end && `${start}T${filters.get("time_from") ?? "00:00"}`
        > `${end}T${filters.get("time_to") ?? "23:59"}`) {
        historyPeriod.open = true;
        historyStatus.textContent = "종료 일시를 시작 일시와 같거나 이후로 선택해 주세요.";
        return;
      }
      historyPeriod.open = false;
      loadHistory(1, filters);
    });

    return { reset: resetHistory, loadWorkers: loadHistoryWorkers };
  }
  window.ZeroDefectHistory = Object.freeze({ create: createHistory });
})();
