(() => {
  const storageKey = "zerodefect.text-size";
  const themeKey = "zerodefect.theme";
  const sidebarKey = "zerodefect.sidebar-collapsed";
  const auxKey = "zerodefect.aux-collapsed";

  const sizes = [80, 90, 100, 110, 120, 130, 140, 150];
  const decrease = document.getElementById("text-size-decrease");
  const reset = document.getElementById("text-size-reset");
  const increase = document.getElementById("text-size-increase");
  const status = document.getElementById("text-size-status");
  let size = 100;

  try {
    const savedSize = Number(localStorage.getItem(storageKey));
    if (sizes.includes(savedSize)) size = savedSize;
  } catch {
    // Keep the default size when storage is unavailable.
  }

  function applySize() {
    document.documentElement.style.setProperty("--text-scale", size / 100);
    reset.textContent = `${size}%`;
    reset.setAttribute("aria-label", `기본 크기로 재설정: 현재 ${size}%`);
    decrease.disabled = size === sizes[0];
    increase.disabled = size === sizes[sizes.length - 1];
  }

  function changeSize(nextSize) {
    if (!sizes.includes(nextSize) || nextSize === size) return;
    size = nextSize;
    applySize();
    status.textContent = `글자 크기 ${size}%`;
    try {
      localStorage.setItem(storageKey, String(size));
    } catch {
      // The current page still supports resizing without storage.
    }
  }

  decrease.addEventListener("click", () => changeSize(sizes[sizes.indexOf(size) - 1]));
  reset.addEventListener("click", () => changeSize(100));
  increase.addEventListener("click", () => changeSize(sizes[sizes.indexOf(size) + 1]));
  applySize();

  // 라이트 / 다크 테마 전환
  const themeToggle = document.getElementById("theme-toggle");
  let theme = "light";
  try {
    const savedTheme = localStorage.getItem(themeKey);
    if (savedTheme === "dark" || savedTheme === "light") {
      theme = savedTheme;
    } else if (window.matchMedia?.("(prefers-color-scheme: dark)").matches) {
      theme = "dark";
    }
  } catch {
    // Keep default theme when storage is unavailable.
  }

  function applyTheme() {
    const isDark = theme === "dark";
    document.documentElement.dataset.theme = theme;
    if (themeToggle) {
      themeToggle.textContent = isDark ? "라이트 모드" : "다크 모드";
      themeToggle.setAttribute("aria-pressed", String(isDark));
      themeToggle.setAttribute("aria-label", isDark ? "라이트 모드로 전환" : "다크 모드로 전환");
    }
  }

  themeToggle?.addEventListener("click", () => {
    theme = theme === "dark" ? "light" : "dark";
    applyTheme();
    try {
      localStorage.setItem(themeKey, theme);
    } catch {
      // Ignore storage errors.
    }
  });
  applyTheme();

  // 좌측 사이드바 및 우측 보조 패널 접기/펼치기
  const shell = document.getElementById("inspection-screen");
  const sidebarToggle = document.getElementById("toggle-sidebar");
  const auxToggle = document.getElementById("toggle-aux-panel");
  const auxClose = document.getElementById("close-aux-panel");
  const sidebar = document.getElementById("console-sidebar");
  const backdrop = document.getElementById("sidebar-backdrop");
  const header = document.querySelector("header.console-header");
  function updateHeaderHeight() {
    if (header) document.documentElement.style.setProperty("--console-header-height", `${header.getBoundingClientRect().height}px`);
  }
  if (header && typeof ResizeObserver !== "undefined") {
    new ResizeObserver(updateHeaderHeight).observe(header);
  }
  updateHeaderHeight();

  const narrowScreen = window.matchMedia("(max-width: 900px)");
  let sidebarPeek = false;
  let sidebarTimer;
  const finePointer = window.matchMedia("(hover: hover) and (pointer: fine)");
  let sidebarCollapsed = narrowScreen.matches;
  let auxCollapsed = true;
  try {
    sidebarCollapsed = narrowScreen.matches || localStorage.getItem(sidebarKey) === "true";
    auxCollapsed = localStorage.getItem(auxKey) !== "false";
  } catch {
    // Ignore storage errors.
  }

  function applyShellPanels() {
    if (!shell) return;
    shell.classList.toggle("sidebar-collapsed", sidebarCollapsed);
    shell.classList.toggle("sidebar-peek", sidebarCollapsed && sidebarPeek);
    shell.classList.toggle("aux-collapsed", auxCollapsed);
    sidebarToggle?.setAttribute("aria-expanded", String(!sidebarCollapsed || sidebarPeek));
    auxToggle?.setAttribute("aria-expanded", String(!auxCollapsed));
    if (backdrop) backdrop.hidden = !narrowScreen.matches || sidebarCollapsed;
    if (sidebar) sidebar.inert = narrowScreen.matches && sidebarCollapsed;
  }

  sidebarToggle?.addEventListener("click", () => {
    sidebarPeek = false;
    sidebarCollapsed = !sidebarCollapsed;
    applyShellPanels();
    try {
      localStorage.setItem(sidebarKey, String(sidebarCollapsed));
    } catch {
      // Ignore storage errors.
    }
  });

  function setAuxCollapsed(next) {
    auxCollapsed = next;
    applyShellPanels();
    try {
      localStorage.setItem(auxKey, String(auxCollapsed));
    } catch {
      // Ignore storage errors.
    }
  }

  sidebarToggle?.addEventListener("pointerenter", () => {
    if (!finePointer.matches || narrowScreen.matches || !sidebarCollapsed) return;
    clearTimeout(sidebarTimer);
    sidebarTimer = setTimeout(() => { sidebarPeek = true; applyShellPanels(); }, 150);
  });
  function closeSidebarPeek() {
    clearTimeout(sidebarTimer);
    sidebarTimer = setTimeout(() => {
      if (sidebarToggle?.matches(":hover") || sidebar?.matches(":hover") || sidebar?.contains(document.activeElement)) return;
      sidebarPeek = false; applyShellPanels();
    }, 250);
  }
  sidebarToggle?.addEventListener("pointerleave", closeSidebarPeek);
  sidebar?.addEventListener("pointerenter", () => clearTimeout(sidebarTimer));
  sidebar?.addEventListener("pointerleave", closeSidebarPeek);
  sidebar?.addEventListener("focusout", closeSidebarPeek);
  window.addEventListener("console-session-reset", () => { sidebarPeek = false; applyShellPanels(); });

  auxToggle?.addEventListener("click", () => setAuxCollapsed(!auxCollapsed));
  auxClose?.addEventListener("click", () => setAuxCollapsed(true));
  backdrop?.addEventListener("click", () => {
    sidebarCollapsed = true;
    applyShellPanels();
    sidebarToggle?.focus();
  });
  document.querySelectorAll("#console-sidebar [data-tab]").forEach(button => {
    button.addEventListener("click", () => {
      if (!narrowScreen.matches) return;
      sidebarCollapsed = true;
      applyShellPanels();
      sidebarToggle?.focus();
    });
  });
  narrowScreen.addEventListener("change", () => {
    sidebarCollapsed = narrowScreen.matches;
    applyShellPanels();
  });
  document.addEventListener("keydown", event => {
    if (event.key !== "Escape") return;
    if (sidebarPeek) { sidebarPeek = false; applyShellPanels(); sidebarToggle?.focus(); return; }
    if (narrowScreen.matches && !sidebarCollapsed) {
      sidebarCollapsed = true;
      applyShellPanels();
      sidebarToggle?.focus();
    } else if (!auxCollapsed) {
      setAuxCollapsed(true);
      auxToggle?.focus();
    }
  });
  applyShellPanels();
})();
