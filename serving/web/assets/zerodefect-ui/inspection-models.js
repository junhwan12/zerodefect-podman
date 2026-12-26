(() => {
  "use strict";

  function createInspectionModels({ isRunning, getBatchChoice, syncControls, inspectionRequestError }) {
    const $ = id => document.getElementById(id);
    const chosenVersions = { detector: "", classifier: "" };
    let modelRefreshTimer = null;
    let modelRefreshRequest = null;
    let modelSessionActive = false;
    const modelListKeys = { detector: "", classifier: "" };
    const modelDropdowns = ["detector", "classifier"];
    let healthRequest = 0;
    let modelPreparation = null;

    function setInspectionServiceState(message, tone = "") {
      const label = $("inspection-service-label");
      label.textContent = message;
      label.dataset.tone = tone;
      $("inspection-service-spinner").hidden = tone !== "loading";
      $("inspection-service-recheck").hidden = tone !== "connection";
      syncAuxSummaries(message);
    }

    async function checkInspectionService() {
      if (isRunning() || modelPreparation) return;
      const request = ++healthRequest;
      setInspectionServiceState("검사 서버 확인 중");

      try {
        const response = await window.ZeroDefectApi.request("/api/health", {
          cache: "no-store",
          timeoutMs: 5000,
        });
        if (!response.ok) throw new Error("Health request failed");
        const health = await response.json();
        if (typeof health.model_loaded !== "boolean" ||
            typeof health.classifier_loaded !== "boolean") {
          throw new Error("Invalid health response");
        }
        if (request !== healthRequest) return;
        setInspectionServiceState(selectedModelChoice() || getBatchChoice()
          ? "검사 서버 연결됨 · 시작 시 모델 확인"
          : "검사 서버 연결됨 · 모델 버전 선택");
      } catch {
        if (request === healthRequest) {
          setInspectionServiceState("검사 서버 상태 확인 실패", "connection");
        }
      }
    }

    function syncAuxSummaries(serviceText) {
      const modelEl = $("aux-model-summary");
      const serviceEl = $("aux-service-summary");
      if (modelEl) {
        const { detector, classifier } = chosenVersions;
        modelEl.textContent = detector && classifier
          ? `탐지 v${detector} · 분류 v${classifier}`
          : detector ? `탐지 v${detector} · 분류 미선택`
          : classifier ? `탐지 미선택 · 분류 v${classifier}`
          : "미선택";
      }
      if (serviceEl && serviceText) {
        serviceEl.textContent = serviceText;
      }
    }

    function prepareRegistryModel(choice) {
      if (!choice.startsWith("registry-")) return Promise.resolve(true);
      if (modelPreparation?.choice === choice) return modelPreparation.promise;

      modelPreparation?.controller.abort();
      ++healthRequest;
      const controller = new AbortController();
      const preparation = { choice, controller };
      modelPreparation = preparation;
      preparation.promise = pollModelPreparation(choice, controller.signal)
        .catch((error) => {
          if (controller.signal.aborted) return false;
          throw error;
        })
        .finally(() => {
          if (modelPreparation === preparation) modelPreparation = null;
        });
      return preparation.promise;
    }

    async function prepareSelectedModel() {
      if (isRunning()) return;
      const choice = selectedModelChoice();
      if (!choice) {
        checkInspectionService();
        return;
      }

      try {
        await prepareRegistryModel(choice);
      } catch (error) {
        if (isRunning() || selectedModelChoice() !== choice) return;
        if (error.httpStatus === 401) {
          setInspectionServiceState("다시 로그인한 뒤 모델을 확인하세요.", "error");
          if (error.response) window.ZeroDefectApi.notifySessionExpired(error.response);
        } else {
          setInspectionServiceState(error.message, "connection");
        }
      }
    }

    async function pollModelPreparation(choice, signal) {
      setInspectionServiceState("선택 모델 확인 중…", "loading");
      const deadline = Date.now() + 300000;
      while (!signal.aborted && Date.now() < deadline) {
        const response = await window.ZeroDefectApi.request(`/api/models/${encodeURIComponent(choice)}/prepare`, {
          method: "POST",
          signal,
          timeoutMs: 15000,
        });
        if (signal.aborted) return false;
        if (!response.ok) {
          const message = response.status === 409
            ? "선택한 모델 버전을 다시 확인하세요."
            : `모델 준비 요청 실패 (HTTP ${response.status})`;
          throw inspectionRequestError(response, message);
        }

        const { status } = await response.json();
        if (signal.aborted) return false;
        if (status === "ready") {
          setInspectionServiceState("선택 모델 준비 완료", "ready");
          return true;
        }
        if (status === "failed") throw new Error("모델 로드 실패");
        if (!["loading", "busy"].includes(status)) throw new Error("모델 준비 상태 확인 실패");
        setInspectionServiceState(status === "busy" ? "다른 모델 준비가 끝나기를 기다리는 중…" : "선택 모델을 불러오는 중…", "loading");

        await new Promise((resolve) => setTimeout(resolve, 3000));
      }
      if (signal.aborted) return false;
      throw new Error("모델 준비 시간 초과");
    }

    function selectedModelChoice() {
      const { detector, classifier } = chosenVersions;
      return detector && classifier ? `registry-d${detector}-c${classifier}` : "";
    }

    function renderVersionOptions(role, versions) {
      const entries = versions.map(({ version, status }) => ({ version: String(version), status }));
      if (JSON.stringify(entries) === modelListKeys[role]) return;
      modelListKeys[role] = JSON.stringify(entries);

      const selected = entries.find((entry) => entry.version === chosenVersions[role]);
      if (!selected || selected.status !== "READY") chosenVersions[role] = "";
      $(`${role}-label`).textContent = chosenVersions[role] ? `v${chosenVersions[role]}` : "버전 선택";

      const options = $(`${role}-options`);
      if (!entries.length) {
        options.textContent = "등록된 버전이 없습니다.";
        return;
      }

      options.replaceChildren(...entries.map(({ version, status }) => {
        const label = document.createElement("label");
        const input = document.createElement("input");
        input.type = "radio";
        input.name = `${role}-version`;
        input.checked = chosenVersions[role] === version;
        input.disabled = status !== "READY";
        input.addEventListener("change", () => {
          chosenVersions[role] = version;
          $(`${role}-label`).textContent = `v${version}`;
          $(`${role}-dropdown`).open = false;
          $(`${role}-dropdown`).querySelector("summary").focus();
          syncControls();
          prepareSelectedModel();
        });
        label.append(input, status === "READY" ? `v${version}` : `v${version} · ${status}`);
        return label;
      }));
    }

    async function loadModelInfo() {
      if (!modelSessionActive || modelRefreshRequest) return;

      const controller = new AbortController();
      modelRefreshRequest = controller;

      const isCurrent = () =>
        modelSessionActive &&
        modelRefreshRequest === controller &&
        !controller.signal.aborted;
      const message = $("model-info");

      try {
        const response = await window.ZeroDefectApi.request("/api/models/versions", {
          cache: "no-store",
          signal: controller.signal,
          timeoutMs: 8000,
        });
        if (!response.ok) throw new Error(`HTTP ${response.status}`);
        const data = await response.json();
        if (!isCurrent()) return;

        if (!Array.isArray(data.detectors) || !Array.isArray(data.classifiers)) {
          throw new Error("Invalid model version list");
        }
        const previousChoice = selectedModelChoice();
        renderVersionOptions("detector", data.detectors);
        renderVersionOptions("classifier", data.classifiers);
        if (!isRunning() && previousChoice && !selectedModelChoice()) {
          modelPreparation?.controller.abort();
          modelPreparation = null;
          checkInspectionService();
        }
        message.hidden = true;
        syncControls();
      } catch {
        if (isCurrent()) {
          message.textContent = "모델 버전 목록 조회 실패 · 목록 다시 열기";
          message.hidden = false;
        }
      } finally {
        if (modelRefreshRequest === controller) {
          modelRefreshRequest = null;
        }
      }
    }


    function bindDropdowns() {
      for (const role of modelDropdowns) {
        const dropdown = $(`${role}-dropdown`);
        dropdown.addEventListener("toggle", () => {
          if (!modelSessionActive) return;

          if (dropdown.open) {
            loadModelInfo();
            if (modelRefreshTimer === null) modelRefreshTimer = setInterval(loadModelInfo, 10000);
          } else if (!modelDropdowns.some((name) => $(`${name}-dropdown`).open)) {
            clearInterval(modelRefreshTimer);
            modelRefreshTimer = null;
          }
        });
      }
    }

    function setLocked(locked) {
      for (const role of modelDropdowns) {
        const dropdown = $(`${role}-dropdown`);
        dropdown.inert = locked;
        dropdown.setAttribute("aria-disabled", String(locked));
        if (locked) dropdown.open = false;
      }
    }

    function reset() {
      modelSessionActive = false;

      clearInterval(modelRefreshTimer);
      modelRefreshTimer = null;

      modelRefreshRequest?.abort();
      modelRefreshRequest = null;

      for (const role of modelDropdowns) {
        $(`${role}-dropdown`).open = false;
      }
    }

    function start() {
      modelSessionActive = true;
      loadModelInfo();
    }

    return {
      syncAuxSummaries, setInspectionServiceState, checkInspectionService,
      prepareRegistryModel, prepareSelectedModel, selectedModelChoice,
      bindDropdowns, setLocked, reset, start,
      invalidateHealth() { ++healthRequest; },
      abortPreparation() { modelPreparation?.controller.abort(); },
    };
  }
  window.ZeroDefectInspectionModels = Object.freeze({ create: createInspectionModels });
})();
