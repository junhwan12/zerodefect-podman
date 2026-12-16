(() => {
  function createTraining() {
    const element = (id) => document.getElementById(`training-${id}`);
    const form = element("form");
    const model = element("model");
    const fold = element("fold");
    const register = element("register");
    const start = element("start");
    const stop = element("stop");
    const feedback = element("feedback");
    const current = element("current");
    const history = element("history");
    const empty = element("empty");
    const log = element("log");
    const logTitle = element("log-title");
    const detail = element("detail");
    const retry = element("retry");
    const progressBar = element("progress-bar");
    const progressPercent = element("progress-percent");
    const progressPhase = element("progress-phase");
    const logFacts = new Map();
    const models = { anomaly: "이상치 탐지", classifier: "결함 분류" };
    const states = {
      queued: "대기 중", running: "실행 중", stopping: "중단 중", succeeded: "완료",
      failed: "실패", cancelled: "중단됨", busy: "다른 학습 실행 중", unknown: "상태 확인 필요",
    };
    const dates = new Intl.DateTimeFormat("ko-KR", {
      dateStyle: "short", timeStyle: "medium", timeZone: "Asia/Seoul",
    });
    let visible = false;
    let timer;
    let request;
    let session = 0;
    let ready = false;
    let busy = false;
    let activeJob = null;
    let picked = null;
    let selectedJob = null;
    let displayedLogJob = null;
    let previousLogJob = null;

    function duration(seconds) {
      if (!Number.isInteger(seconds) || seconds < 0) return "—";
      const hours = Math.floor(seconds / 3600);
      const minutes = Math.floor(seconds / 60) % 60;
      return `${hours ? hours + "시간 " : ""}${minutes}분 ${seconds % 60}초`;
    }

    function readLogFacts(text) {
      const pattern = /^\[(\d{4}-\d\d-\d\d) (\d\d:\d\d:\d\d)\] (시작:|종료:)/gm;
      let begin, end;
      for (const match of text.matchAll(pattern)) {
        const timestamp = Date.parse(`${match[1]}T${match[2]}Z`);
        if (match[3] === "시작:") begin = timestamp;
        else end = timestamp;
      }
      const fold = text.match(/^\[[^\n]+\] 시작:[^\n]*(?:=|\s)--fold(?:=|\s+)(\d+)\b/m)?.[1];
      const runId = text.match(/View run[^\n]*\/(?:runs)\/([0-9a-f]{32})(?![0-9a-f])/i)?.[1];
      const facts = {};
      if (Number.isFinite(begin)) {
        facts.begin = begin;
        facts.phase = "학습 준비 중";
        facts.percent = null;
      }
      if (Number.isFinite(end)) facts.end = end;
      if (fold !== undefined) facts.fold = Number(fold);
      if (runId) facts.runId = runId;
      for (const sourceLine of text.split("\n")) {
        const line = sourceLine.trim();
        const coreset = line.match(/^coreset\s+(\d+)\/(\d+)$/);
        const epoch = line.match(/^ep\s*(\d+)\s+lr=/);
        const fineTune = line.match(/^epoch\s+(\d+).*val_AP=/);
        if (coreset && Number(coreset[2]) > 0 && Number(coreset[1]) <= Number(coreset[2])) {
          facts.phase = `코어셋 단계 · ${coreset[1]} / ${coreset[2]}`;
          facts.percent = Math.floor(100 * Number(coreset[1]) / Number(coreset[2]));
          continue;
        }
        let phase;
        if (epoch) phase = `결함 분류 학습 · Epoch ${epoch[1]} 완료`;
        else if (fineTune) phase = `이상치 탐지 학습 · Epoch ${fineTune[1]} 평가 완료`;
        else if (line.startsWith("coreset 후보 패치:")) phase = "코어셋 구성 중";
        else if (line.startsWith("파인튜닝 stage")) phase = "파인튜닝 중";
        else if (/^(memory bank 크기:|임계값 \[(val|test)\]|\[fold\d+\]\s+best|MLflow 기록 완료:)/.test(line)) {
          phase = "평가 및 결과 저장 중";
        }
        if (phase) {
          facts.phase = phase;
          facts.percent = null;
        }
      }
      return facts;
    }

    function jobDuration(job) {
      if (Number.isInteger(job.duration_seconds) && job.duration_seconds >= 0) {
        return job.duration_seconds;
      }
      const facts = logFacts.get(job.job_id);
      const started = job.started_at ? Date.parse(job.started_at) : NaN;
      if (["running", "stopping"].includes(job.status) && Number.isFinite(started)) {
        return Math.max(0, Math.floor((Date.now() - started) / 1000));
      }
      const finished = job.finished_at ? Date.parse(job.finished_at) : NaN;
      if (Number.isFinite(started) && Number.isFinite(finished) && finished >= started) {
        return Math.floor((finished - started) / 1000);
      }
      if (Number.isFinite(facts?.begin) && Number.isFinite(facts?.end) && facts.end >= facts.begin) {
        return Math.floor((facts.end - facts.begin) / 1000);
      }
      return null;
    }

    function renderProgress(job, fallback = "진행 중인 학습이 없습니다.") {
      const facts = job ? logFacts.get(job.job_id) : null;
      const percent = job?.status === "running" ? facts?.percent : null;
      progressBar.hidden = !job;
      if (Number.isInteger(percent)) progressBar.value = percent;
      else progressBar.removeAttribute("value");
      progressPercent.textContent = Number.isInteger(percent) ? `${percent}%` : "";
      const phase = job?.status === "stopping" ? "학습 중단 중" : facts?.phase ?? "학습 진행 확인 중";
      const elapsed = job ? duration(jobDuration(job)) : "—";
      progressPhase.textContent = job
        ? `${models[job.model] ?? job.model} · ${phase}${elapsed === "—" ? "" : " · " + elapsed}`
        : fallback;
    }

    function registration(job) {
      const labels = {
        not_requested: "등록 안 함", pending: "등록 대기",
        failed: "등록 실패", unconfirmed: "확인 안 됨",
      };
      return job.registered_model_version
        ? `v${job.registered_model_version}`
        : labels[job.registration_status] ?? "기록 없음";
    }

    function updateButtons() {
      start.disabled = !ready || busy || Boolean(activeJob);
      stop.disabled = !ready || busy || activeJob?.status !== "running";
      retry.disabled = start.disabled;
    }

    function notice(message, isError = false) {
      feedback.textContent = message;
      feedback.classList.toggle("error", isError);
    }

    async function api(suffix, options) {
      const response = await window.ZeroDefectApi.request("/api/training/jobs" + suffix, {
        credentials: "same-origin", cache: "no-store", ...options,
      });
      if (!response.ok) {
        if (response.status === 401) {
          window.ZeroDefectApi.notifySessionExpired(response);
        }
        const messages = {
          401: "세션이 만료되었습니다. 다시 로그인하세요.",
          403: "관리자 권한이 필요합니다.",
          404: "재학습 서비스 또는 요청한 작업을 찾을 수 없습니다.",
          409: "다른 학습이 실행 중이거나 작업 상태가 바뀌었습니다.",
          422: "입력한 학습 설정을 확인하세요.",
          502: "GPU 학습 서비스에서 응답을 받지 못했습니다.",
          503: "GPU 학습 서비스를 사용할 수 없습니다.",
        };
        throw new Error(messages[response.status] || "재학습 요청을 처리하지 못했습니다.");
      }
      return response.json();
    }

    function render(jobs) {
      activeJob = jobs.find(job => ["running", "stopping"].includes(job.status)) || null;
      selectedJob = jobs.find(job => job.job_id === picked) || activeJob || jobs[0] || null;
      current.textContent = activeJob
        ? `${models[activeJob.model] ?? activeJob.model} · ${states[activeJob.status]}`
        : "진행 중인 학습이 없습니다.";
      empty.textContent = jobs.length ? "" : "아직 학습 이력이 없습니다.";
      renderProgress(activeJob);

      const focusedJob = history.contains(document.activeElement)
        ? document.activeElement.dataset.trainingJob : null;
      let focusTarget = null;
      const rows = jobs.map(job => {
        const row = document.createElement("tr");
        const selected = job.job_id === selectedJob?.job_id;
        row.dataset.selected = String(selected);
        const started = job.started_at ? new Date(job.started_at) : null;
        row.insertCell().textContent = started && !Number.isNaN(started.getTime())
          ? dates.format(started) : "—";
        const button = document.createElement("button");
        button.type = "button";
        button.className = "history-view-button";
        button.textContent = models[job.model] ?? job.model;
        button.dataset.trainingJob = job.job_id;
        button.setAttribute("aria-pressed", String(selected));
        button.setAttribute("aria-label", `${button.textContent} 작업 상세 · ${job.job_id}`);
        if (focusedJob === job.job_id) focusTarget = button;
        row.insertCell().append(button);
        const values = [
          states[job.status] ?? "상태 확인 필요",
          duration(jobDuration(job)),
          job.model === "anomaly" ? "해당 없음" : job.fold ?? logFacts.get(job.job_id)?.fold ?? "—",
          registration(job),
        ];
        for (const value of values) row.insertCell().textContent = value;
        const run = row.insertCell();
        run.className = "training-run-id";
        run.textContent = job.run_id || logFacts.get(job.job_id)?.runId || "—";
        row.addEventListener("click", () => {
          picked = job.job_id;
          refresh();
        });
        return row;
      });
      history.replaceChildren(...rows);
      focusTarget?.focus({ preventScroll: true });

      if (selectedJob) {
        const fields = [models[selectedJob.model] ?? selectedJob.model,
          states[selectedJob.status] ?? "상태 확인 필요", duration(jobDuration(selectedJob))];
        if (selectedJob.registered_model_name) {
          fields.push(`${selectedJob.registered_model_name} ${registration(selectedJob)}`);
        }
        if (selectedJob.batch_id) {
          const waiting = jobs.some(job => job.batch_id === selectedJob.batch_id && job.status === "queued");
          if (waiting) fields.push("다음 모델 대기 중");
        }
        detail.textContent = fields.join(" · ");
        retry.hidden = !["cancelled", "failed", "busy"].includes(selectedJob.status)
          || typeof selectedJob.register_model !== "boolean";
      } else {
        detail.textContent = "선택한 작업이 없습니다.";
        retry.hidden = true;
      }
      updateButtons();
    }

    async function refresh() {
      clearTimeout(timer);
      request?.abort();
      if (!visible || busy) return;
      const control = new AbortController();
      request = control;
      const options = { signal: control.signal };
      try {
        const jobs = await api("", options);
        if (control.signal.aborted) return;
        ready = true;
        const jobIds = new Set(jobs.map(job => job.job_id));
        for (const id of logFacts.keys()) if (!jobIds.has(id)) logFacts.delete(id);
        render(jobs);
        const selected = selectedJob;
        if (!selected) {
          logTitle.textContent = "로그";
          log.textContent = "";
          displayedLogJob = null;
          previousLogJob = null;
          return;
        }
        logTitle.textContent = `로그 · ${selected.job_id}`;
        if (displayedLogJob !== selected.job_id) {
          log.textContent = "로그를 불러오는 중입니다.";
          displayedLogJob = selected.job_id;
          previousLogJob = null;
        }
        const targets = new Map();
        if (previousLogJob !== selected.job_id) targets.set(selected.job_id, selected);
        if (activeJob) targets.set(activeJob.job_id, activeJob);
        if (!targets.size) return;

        await Promise.all([...targets.values()].map(async (job) => {
          try {
            const result = await api(`/${encodeURIComponent(job.job_id)}/log`, options);
            if (control.signal.aborted) return;
            if (typeof result.log === "string" && result.log) {
              logFacts.set(job.job_id, { ...logFacts.get(job.job_id), ...readLogFacts(result.log) });
            }
            if (job.job_id === selected.job_id) {
              log.textContent = result.log || "아직 기록된 로그가 없습니다.";
              if (!["queued", "running", "stopping"].includes(job.status)) {
                previousLogJob = job.job_id;
              }
            }
          } catch (error) {
            if (!control.signal.aborted && job.job_id === selected.job_id) log.textContent = error.message;
          }
        }));
        if (!control.signal.aborted) render(jobs);
      } catch (error) {
        if (control.signal.aborted) return;
        ready = false;
        activeJob = null;
        selectedJob = null;
        displayedLogJob = null;
        previousLogJob = null;
        history.replaceChildren();
        detail.textContent = "학습 상세를 불러오지 못했습니다.";
        retry.hidden = true;
        log.textContent = "";
        logTitle.textContent = "로그";
        current.textContent = error.message;
        renderProgress(null, "학습 상태를 불러오지 못했습니다.");
        empty.textContent = "학습 이력을 불러오지 못했습니다.";
        updateButtons();
      } finally {
        if (!control.signal.aborted && visible) timer = setTimeout(refresh, 3000);
      }
    }

    async function change(suffix, payload, success) {
      if (!visible || !ready || busy) return;
      const currentSession = session;
      busy = true;
      request?.abort();
      clearTimeout(timer);
      notice("");
      updateButtons();
      try {
        const job = await api(suffix, {
          method: "POST",
          headers: { "Content-Type": "application/json" },
          body: JSON.stringify(payload),
        });
        if (currentSession === session) {
          picked = job.batch_id ? null : job.job_id;
          notice(success);
        }
      } catch (error) {
        if (currentSession === session) notice(error.message, true);
      } finally {
        if (currentSession === session) {
          busy = false;
          updateButtons();
          refresh();
        }
      }
    }

    model.addEventListener("change", () => {
      const classifier = model.value !== "anomaly";
      fold.disabled = !classifier;
      element("fold-field").hidden = !classifier;
    });
    form.addEventListener("submit", (event) => {
      event.preventDefault();
      if (start.disabled) return;
      const payload = { model: model.value, register_model: register.checked };
      if (!fold.disabled && fold.value !== "") payload.fold = Number(fold.value);
      change("", payload, "학습 시작 요청을 접수했습니다.");
    });
    retry.addEventListener("click", () => {
      if (retry.hidden || retry.disabled || !selectedJob) return;
      model.value = selectedJob.model;
      model.dispatchEvent(new Event("change"));
      fold.value = selectedJob.fold ?? 0;
      register.checked = selectedJob.register_model;
      notice("설정을 불러왔습니다. 검토한 뒤 학습 시작을 누르세요.");
      start.focus();
    });
    stop.addEventListener("click", () => {
      if (!stop.disabled && activeJob) {
        change(`/${encodeURIComponent(activeJob.job_id)}/stop`, {}, "학습 중단을 요청했습니다.");
      }
    });

    return {
      setVisible(value) {
        visible = value;
        ready = false;
        updateButtons();
        if (value) {
          refresh();
          return;
        }
        request?.abort();
        clearTimeout(timer);
      },
      reset() {
        session++;
        this.setVisible(false);
        ready = false;
        busy = false;
        activeJob = null;
        picked = null;
        selectedJob = null;
        displayedLogJob = null;
        previousLogJob = null;
        retry.hidden = true;
        detail.textContent = "선택한 작업이 없습니다.";
        register.checked = false;
        history.replaceChildren();
        current.textContent = "학습 상태를 불러오는 중입니다.";
        logFacts.clear();
        renderProgress(null, "학습 상태를 확인하는 중입니다.");
        empty.textContent = "학습 이력을 불러오는 중입니다.";
        logTitle.textContent = "로그";
        log.textContent = "";
        notice("");
        updateButtons();
      },
    };
  }

  window.ZeroDefectTraining = Object.freeze({
    create: createTraining,
  });
})();
