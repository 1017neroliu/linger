// 空白页与聊天共用同一个编辑器，保留草稿、附件和语音状态。
(() => {
  const root = document.documentElement;
  const intro = $("#intro"),
    main = $("main"),
    bottom = $(".bottom");
  const welcome = $(".welcome"),
    quick = $("#quickActions"),
    toggle = $("#toggleNav");
  const feed = $("#examples"),
    history = $("#conversation");
  const modern = () => ["studio", "geek"].includes(root.dataset.theme);
  const sidebar = lineIcon("menu");
  sidebar
    .querySelector("path")
    .setAttribute(
      "d",
      "M3 5a2 2 0 0 1 2-2h14a2 2 0 0 1 2 2v14a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2zM9 3v18",
    );
  toggle.append(sidebar);
  function sidebarState(collapsed) {
    root.classList.toggle("navCollapsed", collapsed);
    toggle.ariaExpanded = String(!collapsed);
    toggle.ariaLabel = toggle.title = collapsed ? "展开侧栏" : "收起侧栏";
  }
  sidebarState(localStorage.getItem("linger.navCollapsed") === "1");
  toggle.onclick = () => {
    const collapsed = !root.classList.contains("navCollapsed");
    sidebarState(collapsed);
    localStorage.setItem("linger.navCollapsed", collapsed ? "1" : "0");
  };
  const searchBox = $("#searchSessions");
  searchBox.title = "搜索对话 (Ctrl / ⌘ + K)";
  searchBox.setAttribute("aria-keyshortcuts", "Control+k Meta+k");
  document.addEventListener("keydown", (event) => {
    if (
      !modern() ||
      event.isComposing ||
      event.key.toLowerCase() !== "k" ||
      !(event.metaKey || event.ctrlKey) ||
      document.querySelector("dialog[open]")
    )
      return;
    event.preventDefault();
    if (matchMedia("(max-width:760px)").matches) $("#menu").click();
    else if (root.classList.contains("navCollapsed")) toggle.click();
    searchBox.focus();
    searchBox.select();
  });
  for (const id of ["chatLook", "voice", "shortcuts"]) {
    const button = document.getElementById(id);
    if (!button.title) button.title = button.textContent.trim();
  }
  const search = lineIcon("search");
  $(".sessionTools").prepend(search);
  const recent = document.createElement("h4");
  recent.className = "historyTitle";
  recent.textContent = "历史对话";
  $("nav").before(recent);
  for (const [label, icon, run] of [
    ["设置提醒", "calendar", () => planner()],
    ["管理目标", "compass", () => desk("目标")],
    ["检索记忆", "memory", () => $("#lookup").click()],
    ["找点灵感", "ideas", () => daily.ideas()],
  ])
    iconLabel(action(quick, label, run), icon, label);
  $("#dailyToggle").append(lineIcon("fold"));
  $("#dailyToggle").onclick = () => {
    feed.focus({ preventScroll: true });
    feed.scrollIntoView({
      block: "start",
      behavior: matchMedia("(prefers-reduced-motion: reduce)").matches
        ? "instant"
        : "smooth",
    });
  };
  // 细线随画布宽度伸展。中间留白，避免压住标题和控件。
  const ns = "http://www.w3.org/2000/svg";
  const wave = document.createElementNS(ns, "svg");
  wave.classList.add("skyLines");
  wave.setAttribute("viewBox", "0 0 1000 260");
  wave.setAttribute("preserveAspectRatio", "none");
  wave.setAttribute("aria-hidden", "true");
  for (let i = 0; i < 36; i++) {
    const path = document.createElementNS(ns, "path");
    path.setAttribute(
      "d",
      `M-10 ${55 + i * 4} C180 ${240 - i * 3} 210 ${10 + i * 3} 500 135 S810 ${268 - i * 5} 1010 ${66 + i * 4}`,
    );
    wave.append(path);
  }
  welcome.prepend(wave);
  function layout() {
    const home =
      modern() &&
      !intro.hidden &&
      !$("#dresser").classList.contains("chat-fitting");
    const parent = home ? welcome : main;
    if (!home) back.hidden = true;
    if (bottom.parentElement !== parent) {
      const before = home ? quick : null;
      if (parent.moveBefore) parent.moveBefore(bottom, before);
      else parent.insertBefore(bottom, before);
      if (home) history.scrollTop = 0;
    }
  }
  // 从下方概览返回时，恢复编辑位置，保留输入中的内容。
  const back = action($("#conversation"), "返回输入框", () => {
    history.scrollTop = 0;
    input.focus({ preventScroll: true });
  });
  back.id = "backToInput";
  back.prepend(lineIcon("send"));
  back.hidden = true;
  history.addEventListener(
    "scroll",
    () => {
      back.hidden =
        !modern() ||
        intro.hidden ||
        bottom.parentElement !== welcome ||
        bottom.getBoundingClientRect().bottom >
          history.getBoundingClientRect().top;
    },
    { passive: true },
  );
  const observer = new MutationObserver(layout);
  observer.observe(intro, { attributes: true, attributeFilter: ["hidden"] });
  observer.observe($("#dresser"), {
    attributes: true,
    attributeFilter: ["class"],
  });
  observer.observe(root, { attributes: true, attributeFilter: ["data-theme"] });

  layout();
})();
