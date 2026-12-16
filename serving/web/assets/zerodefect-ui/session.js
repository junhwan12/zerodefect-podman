(() => {
  const form = document.getElementById("login-form");
  const status = document.getElementById("login-status");
  const screen = document.getElementById("inspection-screen");
  const inviteForm = document.getElementById("invite-form");
  const registerForm = document.getElementById("register-form");
  const registerStatus = document.getElementById("register-status");
  let inviteToken = new URLSearchParams(window.location.hash.slice(1)).get("invite");
  const submit = form.querySelector('button[type="submit"]');

  let currentRole = null;
  let currentAccountId = null;
  let currentPlatformAdmin = false;

  const tabDescriptions = {
    lines: {title: "작업장 · 생산 라인", hint: "등록된 라인의 Lot과 검사 집계를 한 화면에 표시합니다."},
    lots: {title: "Lot 관리", hint: "배정된 생산 Lot의 검사 건수·진행 상태·출하 판정을 관리합니다."},
    inspect: {
      title: "이미지 검사",
      hint: "이상치 탐지·결함 분류 모델 버전을 선택한 뒤 이미지를 업로드해 검사를 시작합니다.",
    },
    history: {
      title: "검사 이력",
      hint: "기간, 판정 결과, 이상 점수 및 분류 점수 구간으로 과거 검사 기록을 검색합니다.",
    },
    monitor: {
      title: "모니터링",
      hint: "Grafana 대시보드를 통해 실시간 검사 처리량과 불량률 추이를 확인합니다.",
    },
    training: {
      title: "재학습",
      hint: "이상치 탐지 및 결함 분류 모델 재학습을 실행하고 MLflow 버전 등록을 관리합니다.",
    },
    invite: {
      title: "사용자 관리",
      hint: "사용자 현황을 확인하고 일회용 초대 링크를 발급합니다.",
    },
    workspaces: {
      title: "인프라 상태",
      hint: "작업장별 Kubernetes 배포(Deployment), Pod, Service, PVC 상태를 표로 점검합니다.",
    },
  };

  function updateAuxTabContext(name) {
    const info = tabDescriptions[name];
    const titleEl = document.getElementById("aux-active-tab");
    const hintEl = document.getElementById("aux-active-hint");
    if (info && titleEl && hintEl) {
      titleEl.textContent = info.title;
      hintEl.textContent = info.hint;
    }
    if (info) {
      const groups = {inspect: "품질 검사", history: "품질 검사", lots: "품질 검사", lines: "운영", monitor: "운영", training: "운영", workspaces: "운영", invite: "관리"};
      document.getElementById("console-page-title").textContent = info.title;
      document.getElementById("console-breadcrumb").textContent = `${groups[name]} / ${info.title}`;
      document.getElementById("console-page-note").textContent = info.hint;
    }
  }

  const workspaces = window.ZeroDefectWorkspaces.create({
    isPlatformAdmin: () => currentPlatformAdmin,
  });

  const tabs = [...document.querySelectorAll("[data-tab]")];
  const monitoringViews = document.getElementById("monitoring-views");
  const monitorPanel = document.getElementById("panel-monitor");
  const monitorViews = [...monitoringViews.querySelectorAll("[data-monitor-view]")].map(button => {
    const panel = document.getElementById(button.getAttribute("aria-controls"));
    return { button, panel, frames: panel.querySelectorAll("iframe[data-src]") };
  });
  let selectedMonitorView = "worker";

  function canOpenTab(name) {
    if (name === "invite") return currentPlatformAdmin || currentRole === "admin";
    if (name === "workspaces") return currentPlatformAdmin;
    if (name === "inspect" || name === "history" || name === "lots" || name === "lines") return true;
    if (name === "monitor") return currentRole === "worker" || currentRole === "admin";
    return currentRole === "admin";
  }

  const training = window.ZeroDefectTraining.create();
  const element = id => document.getElementById(id);
  let users = [];
  let userRequest;

  function renderUsers() {
    const query = element("user-search").value.trim().toLowerCase();
    const role = element("user-role").value;
    const body = element("user-rows");
    body.replaceChildren();
    for (const user of users) {
      const fields = [user.email, user.label, user.organizations.join(", "), user.lines.join(", "), null, null];
      if ((role && role !== user.label) || !fields.join(" ").toLowerCase().includes(query)) continue;
      const row = body.insertRow();
      fields.forEach((value, i) => {
        const cell = row.insertCell();
        cell.dataset.label = body.closest("table").tHead.rows[0].cells[i].textContent;
        cell.textContent = value || "—";
      });
    }
    element("user-feedback").textContent = body.rows.length ? "" : "조건에 맞는 사용자가 없습니다.";
  }

  function resetUsers() {
    userRequest?.abort();
    users = [];
    element("user-overview").hidden = true;
    element("user-rows").replaceChildren();
    element("user-metrics").replaceChildren();
    element("review-warning").hidden = true;
    element("user-search").value = element("user-role").value = "";
  }

  async function loadUsers() {
    element("user-overview").hidden = false;
    const feedback = element("user-feedback");
    feedback.textContent = "사용자 조회 중…";
    userRequest = new AbortController();
    const {signal} = userRequest;
    try {
      const response = await window.ZeroDefectApi.request("/api/admin/user-overview", {signal, cache:"no-store"});
      if (signal.aborted || window.ZeroDefectApi.notifySessionExpired(response)) return;
      if (!response.ok) throw new Error(response.status === 403 ? "사용자 조회 권한이 없습니다." : "사용자 조회 실패");
      const data = await response.json();
      if (signal.aborted) return;
      const warning = element("review-warning");
      warning.hidden = !(data.overdue_reviews > 0);
      warning.textContent = warning.hidden ? "" : "7일 초과 재검토 대기 " + data.overdue_reviews + "건 · 최종 판정 전까지 이미지를 보호합니다.";
      users = data.items.map(user => ({...user, label: user.role === "admin" || user.platform_admin ? "관리자" : "작업자"}));
      const admins = users.filter(user => user.label === "관리자").length;
      for (const [label, value] of [["전체 사용자", users.length], ["관리자", admins],
          ["작업자", users.length - admins], ["활성 세션", data.active_sessions]]) {
        const card = document.createElement("div");
        const count = document.createElement("strong");
        count.textContent = value ?? "—";
        card.append(label, count);
        element("user-metrics").append(card);
      }
      renderUsers();
    } catch (error) {
      if (!signal.aborted) feedback.textContent = error.message;
    }
  }

  for (const id of ["user-search", "user-role"]) {
    element(id).addEventListener("input", () => { if (users.length) renderUsers(); });
  }
  window.addEventListener("console-session-reset", resetUsers);

  function resetMonitoring() {
    selectedMonitorView = "worker";
    for (const { panel, frames } of monitorViews) {
      panel.hidden = true;
      for (const frame of frames) frame.removeAttribute("src");
    }
  }

  function showMonitorView(name) {
    if (monitorPanel.hidden || !canOpenTab("monitor")) return;
    if (name === "admin" && currentRole !== "admin") return;

    selectedMonitorView = name;
    for (const { button, panel, frames } of monitorViews) {
      const active = button.dataset.monitorView === name;
      button.setAttribute("aria-pressed", String(active));
      panel.hidden = !active;
      if (!active) continue;
      for (const frame of frames) {
        if (!frame.hasAttribute("src")) frame.src = frame.dataset.src;
      }
    }
  }

  for (const { button } of monitorViews) {
    button.addEventListener("click", () => showMonitorView(button.dataset.monitorView));
  }

  function showTab(name) {
    if (!canOpenTab(name)) return;
    for (const button of tabs) {
      const active = button.dataset.tab === name;
      document.getElementById(`panel-${button.dataset.tab}`).hidden = !active;
      button.setAttribute("aria-pressed", String(active));
      if (active) button.setAttribute("aria-current", "page");
      else button.removeAttribute("aria-current");
    }
    updateAuxTabContext(name);
    window.dispatchEvent(new CustomEvent("console-tab-changed", {detail: {name}}));
    resetUsers();
    if (name === "invite" && currentPlatformAdmin) loadUsers();
    if (name === "workspaces") workspaces.load();
    else workspaces.reset();
    if (name === "monitor") showMonitorView(selectedMonitorView);
    training.setVisible(name === "training");
    if (name === "history" && currentRole === "admin") history.loadWorkers();
  }
  for (const button of tabs) {
    button.addEventListener("click", () => showTab(button.dataset.tab));
  }
  document.getElementById("console-home")?.addEventListener("click", () => {
    showTab("inspect");
  });

  async function refreshSession() {
    currentPlatformAdmin = false;
    window.dispatchEvent(new Event("console-session-reset"));
    workspaces.reset();
    document.querySelector('[data-tab="workspaces"]').hidden = true;
    document.getElementById("panel-workspaces").hidden = true;
    const response = await window.ZeroDefectApi.request("/api/auth/me", {cache: "no-store"});
    if (response.ok) {
      const user = await response.json();

      if (user.id == null) {
        throw new Error("계정 식별 정보를 확인할 수 없습니다.");
      }

      if (currentAccountId !== null && currentAccountId !== user.id) {
        screen.style.display = "none";
        form.hidden = true;
        registerForm.hidden = true;
        window.location.reload();
        return;
      }

      currentAccountId = user.id;

      const accountName = document.getElementById("account-name");
      const account = user.account_name || user.email || "";
      accountName.textContent = account.split("@", 1)[0];
      accountName.hidden = !accountName.textContent;
      document.getElementById("logout-button").hidden = false;
      const roleChanged = currentRole !== user.role;
      currentRole = user.role;
      currentPlatformAdmin = user.platform_admin === true;
      const roleBadge = document.getElementById("sidebar-role-badge");
      if (roleBadge) {
        roleBadge.textContent = currentPlatformAdmin
          ? "PLATFORM ADMIN"
          : (currentRole || "worker").toUpperCase();
      }
      if (roleChanged) {
        history.reset();
        training.reset();
        resetMonitoring();
      }
      monitoringViews.hidden = currentRole !== "admin";
      for (const button of tabs) button.hidden = !canOpenTab(button.dataset.tab);
      for (const group of document.querySelectorAll(".console-nav-group")) {
        group.hidden = ![...group.querySelectorAll("[data-tab]")].some(button => !button.hidden);
      }
      document.getElementById("history-title").textContent = user.role === "admin" ? "전체 검사 이력" : "내 검사 이력";
      showTab("inspect");
      inviteForm.hidden = user.role !== "admin";
      form.hidden = true;
      registerForm.hidden = true;
      screen.style.removeProperty("display");
      window.dispatchEvent(new CustomEvent("session-ready", {detail: {id: user.id, role: user.role, platform_admin: user.platform_admin === true}}));
      return;
    }
    if (response.status !== 401) {
      throw new Error("로그인 상태를 확인할 수 없습니다.");
    }
    const accountName = document.getElementById("account-name");
    currentRole = null;
    training.reset();
    resetMonitoring();
    monitoringViews.hidden = true;
    history.reset();
    accountName.textContent = "";
    accountName.hidden = true;
    document.getElementById("logout-button").hidden = true;
    inviteForm.hidden = true;
    form.hidden = Boolean(inviteToken);
    registerForm.hidden = !inviteToken;
    screen.style.display = "none";
  }

  let sessionExpirationRefresh = null;

  window.addEventListener("inspection-session-expired", () => {
    if (sessionExpirationRefresh) return;

    sessionExpirationRefresh = Promise.resolve()
      .then(refreshSession)
      .then(() => {
        if (!form.hidden) status.textContent = "세션이 만료되었습니다. 다시 로그인한 뒤 검사 재개를 누르세요.";
      })
      .catch((error) => {
        status.textContent = error.message;
      })
      .finally(() => {
        sessionExpirationRefresh = null;
      });
  });

  form.addEventListener("submit", async (event) => {
    event.preventDefault();
    submit.disabled = true;
    status.textContent = "";

    try {
      const response = await window.ZeroDefectApi.request("/api/auth/login", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          email: form.elements.email.value.trim(),
          password: form.elements.password.value,
        }),
      });

      if (response.status === 401) {
        status.textContent = "이메일 또는 비밀번호가 올바르지 않습니다.";
        return;
      }
      if (!response.ok) {
        throw new Error("로그인 요청이 실패했습니다.");
      }

      form.reset();
      await refreshSession();
      if (!form.hidden) {
        status.textContent = "세션을 확인할 수 없습니다. 접속 주소가 HTTPS인지 확인하세요.";
      }
    } catch (error) {
      status.textContent = error.message;
    } finally {
      submit.disabled = false;
    }
  });

  inviteForm.addEventListener("submit", async (event) => {
    event.preventDefault();
    const button = inviteForm.querySelector('button[type="submit"]');
    const link = document.getElementById("invite-link");
    const status = document.getElementById("invite-status");
    button.disabled = true;
    link.value = "";
    status.textContent = "";

    try {
      const response = await window.ZeroDefectApi.request("/api/auth/invitations", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ email: inviteForm.elements.email.value.trim() }),
      });
      if (response.status !== 201) {
        throw new Error(`초대 발급 실패 (${response.status})`);
      }

      const { invite_token } = await response.json();
      const url = new URL(window.location.pathname, window.location.origin);
      url.hash = new URLSearchParams({ invite: invite_token }).toString();
      link.value = url.href;
      status.textContent = "초대 링크가 발급되었습니다.";
    } catch (error) {
      status.textContent = error.message;
    } finally {
      button.disabled = false;
    }
  });

  const logoutButton = document.getElementById("logout-button");
  const logoutStatus = document.getElementById("logout-status");

  logoutButton.addEventListener("click", async () => {
    logoutButton.disabled = true;
    logoutStatus.textContent = "";

    try {
      const response = await window.ZeroDefectApi.request("/api/auth/logout", { method: "POST" });
      if (!response.ok) {
        throw new Error("로그아웃이 실패했습니다. 다시 시도하세요.");
      }
      window.location.reload();
    } catch (error) {
      logoutStatus.textContent = error.message;
      logoutButton.disabled = false;
    }
  });

  registerForm.addEventListener("submit", async (event) => {
    event.preventDefault();
    const button = registerForm.querySelector('button[type="submit"]');
    button.disabled = true;
    registerStatus.textContent = "";

    try {
      const response = await window.ZeroDefectApi.request("/api/auth/register", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({
          invite_token: inviteToken,
          password: registerForm.elements.password.value,
        }),
      });

      if (response.status === 400) {
        throw new Error("유효하지 않거나 이미 사용된 초대입니다.");
      }
      if (response.status === 409) {
        throw new Error("이미 등록된 계정입니다.");
      }
      if (response.status !== 201) {
        throw new Error(`가입에 실패했습니다 (${response.status}).`);
      }

      inviteToken = null;
      window.history.replaceState(
        null, "", window.location.pathname + window.location.search,
      );
      registerForm.reset();
      registerForm.hidden = true;
      form.hidden = false;
      status.textContent = "가입이 완료되었습니다. 초대받은 이메일로 로그인하세요.";
    } catch (error) {
      registerStatus.textContent = error.message;
    } finally {
      button.disabled = false;
    }
  });

  const history = window.ZeroDefectHistory.create({
    getRole: () => currentRole,
    showTab,
  });

  refreshSession().catch((error) => {
    form.hidden = false;
    status.textContent = error.message;
  });
})();
