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
  const modern = () => !["armor", "ink"].includes(root.dataset.theme);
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
      (!dailyLayout && !modern()) ||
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
  const historyHead = document.createElement("div");
  historyHead.className = "historyHead";
  $("nav").before(historyHead);
  historyHead.append(recent, $("#cleanTests"));
  $("#cleanTests").textContent = "批量归档";
  $("#cleanTests").ariaLabel = "批量归档对话";
  iconLabel(action(quick, "设置提醒", () => planner()), "calendar", "设置提醒");
  let secondary = quick;
  if (dailyLayout) {
    input.placeholder = "说说你想办的事…";
    // 输入框和快捷操作在日程之前，键盘顺序与视觉顺序保持一致。
    quick.after($("#dailyHome"));
    const find = action(quick, "找上次的内容", () => {
      if (matchMedia("(max-width:760px)").matches) $("#menu").click();
      else if (root.classList.contains("navCollapsed")) toggle.click();
      searchBox.focus();
      searchBox.select();
    });
    iconLabel(find, "search", "找上次的内容");
    const more = add(quick, "button", "");
    more.type = "button";
    more.id = "quickMore";
    more.setAttribute("aria-controls", "quickExtras");
    secondary = add(quick, "div", "");
    secondary.id = "quickExtras";
    secondary.popover = "auto";
    secondary.setAttribute("role", "group");
    secondary.setAttribute("aria-label", "更多快捷操作");
    function showState(open) {
      more.ariaExpanded = String(open);
      iconLabel(more, open ? "fold" : "more", open ? "收起" : "更多");
    }
    showState(false);
    function placeExtras() {
      if (!secondary.matches(":popover-open")) return;
      const anchor = more.getBoundingClientRect();
      const bounds = history.getBoundingClientRect();
      if (!anchor.width || anchor.bottom <= bounds.top || anchor.top >= bounds.bottom) {
        secondary.hidePopover();
        return;
      }
      const room = innerHeight - anchor.bottom;
      const above = room < secondary.offsetHeight + 16 && anchor.top > room;
      const left = anchor.right - secondary.offsetWidth;
      secondary.style.left = `${Math.max(8, Math.min(left, innerWidth - secondary.offsetWidth - 8))}px`;
      secondary.style.top = `${above ? Math.max(8, anchor.top - secondary.offsetHeight - 8) : anchor.bottom + 8}px`;
    }
    secondary.onbeforetoggle = (e) => {
      showState(e.newState === "open");
      if (e.newState === "open") requestAnimationFrame(placeExtras);
    };
    secondary.ontoggle = () => {
      const listen = secondary.matches(":popover-open") ? "addEventListener" : "removeEventListener";
      window[listen]("resize", placeExtras);
      history[listen]("scroll", placeExtras);
    };
    // 原生弹层通过触发按钮关联，点外部或按 Esc 时自动关闭并同步按钮状态。
    more.popoverTargetElement = secondary;
    secondary.addEventListener("click", (e) => {
      if (e.target.closest("button")) secondary.hidePopover();
    }, true);
    iconLabel(action(secondary, "产物", () => desk("产物")), "library", "产物");
    // iOS 的软键盘只改变可视视口，保留同一输入框及光标位置。
    const viewport = window.visualViewport;
    function resizeComposer() {
      const editing = document.activeElement === input && innerWidth <= 760;
      if (editing && viewport && viewport.scale === 1) {
        document.body.style.height = `${viewport.height}px`;
        $("#chat").scrollIntoView({ block: "nearest" });
      } else document.body.style.removeProperty("height");
    }
    viewport?.addEventListener("resize", resizeComposer);
    input.addEventListener("focus", resizeComposer);
    input.addEventListener("blur", resizeComposer);
  }
  for (const [label, icon, run] of [
    ["管理目标", "compass", () => desk("目标")],
    ["检索记忆", "memory", () => $("#lookup").click()],
    ["找点灵感", "ideas", () => daily.openIdeas()],
  ])
    iconLabel(action(secondary, label, run), icon, label);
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
  // 仅带主题插画的配色使用此背景层。
  const art = add(welcome, "div", "", "skyLines");
  art.setAttribute("aria-hidden", "true");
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
