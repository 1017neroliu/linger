// 标题只影响列表显示，保留用户命名和测试标记。
function sessionLabel(s) {
  if (!s.automatic || /^\[/.test(s.title)) return s.title;
  const command =
    /^\/(写入|读取|命令|记住|回忆|搜索|网页|浏览|记忆|时间|帮助|摘要)(?:\s|$)/.exec(
      s.title,
    );
  if (command)
    return (
      {
        写入: "保存文件",
        读取: "查看文件",
        命令: "执行操作",
        记住: "记录偏好",
        回忆: "检索记忆",
        搜索: "搜索信息",
      }[command[1]] || command[1]
    );
  const topic = s.title
    .replace(/^一起开始「([^」]+)」.*/, "$1")
    .replace(
      /^(?:你好[，,！! ]*|麻烦你?|请你?|能不能|可以|帮我|给我|我想要?|我需要|一下|\s)+/,
      "",
    )
    .split(/[，,。？！?!\n]/)[0]
    .trim();
  const intent =
    /^(写|整理|制作|生成|分析|总结|设计|检查|规划)(?:一下|一份|一篇|一个|下)?(.+)/.exec(
      topic,
    );
  return intent
    ? Array.from(intent[2]).slice(0, 13).join("") + " · " + intent[1]
    : Array.from(topic || s.title)
        .slice(0, 18)
        .join("");
}
// 已打开的工作区直接切到确认或大图视图，返回时保留表单、焦点和滚动位置。
let dismissSubview;
function showSubview(view, focus, finish) {
  if (dismissSubview) return;
  const origin = document.activeElement;
  const standalone = !dialog.open;
  const host = standalone ? document.createElement("dialog") : dialog;
  const top = host.scrollTop;
  const label = host.getAttribute("aria-labelledby");
  if (standalone) document.body.append(host);
  host.classList.add("subview");
  host.setAttribute("aria-labelledby", view.getAttribute("aria-labelledby"));
  if (view.id === "dangerConfirm") {
    host.setAttribute("role", "alertdialog");
    host.setAttribute("aria-describedby", "dangerDetail");
  }
  host.append(view);
  view.hidden = false;
  view.setAttribute("open", "");
  const cancel = (event) => {
    event.preventDefault();
    dismissSubview();
  };
  host.addEventListener("cancel", cancel);
  host.addEventListener("close", cancel);
  dismissSubview = (accepted = false) => {
    dismissSubview = null;
    host.removeEventListener("cancel", cancel);
    host.removeEventListener("close", cancel);
    view.hidden = true;
    view.removeAttribute("open");
    document.body.append(view);
    host.classList.remove("subview");
    if (standalone) {
      host.close();
      host.remove();
    } else {
      host.setAttribute("aria-labelledby", label);
      host.removeAttribute("role");
      host.removeAttribute("aria-describedby");
      host.scrollTop = top;
    }
    origin?.focus({ preventScroll: true });
    finish(accepted === true);
  };
  if (standalone) host.showModal();
  host.scrollTop = 0;
  focus.focus({ preventScroll: true });
}
function confirmChange(title, detail, accept = "确认操作") {
  if (dismissSubview) return Promise.resolve(false);
  $("#dangerTitle").textContent = title;
  $("#dangerDetail").textContent = detail;
  $("#dangerAccept").textContent = accept;
  return new Promise((resolve) => {
    $("#dangerCancel").onclick = () => dismissSubview();
    $("#dangerAccept").onclick = () => dismissSubview(true);
    showSubview($("#dangerConfirm"), $("#dangerCancel"), resolve);
  });
}
const workspace = (() => {
  const drawerEl = $("#inboxView");
  const routes = {
    形象与运行状态: "settings/profile",
    检索记忆: "settings/search",
    联网推荐与兴趣画像: "settings/discovery",
    记忆手册: "settings/memory",
    操作记录: "settings/history",
    "浏览器与 MCP": "settings/tools",
    通知节奏: "activity/notifications",
    任务中心: "activity/tasks",
    新任务: "activity/plan",
    设置: "settings",
  };
  const sections = {
    目标: "activity/goals",
    巡检: "activity/watch",
    关系: "activity/people",
    产物: "library",
    整理: "settings/organize",
    预算: "settings/budget",
  };
  const path = () => location.hash.slice(1).split("?")[0] || "chat";
  function filters(page) {
    return new URLSearchParams(path() === page ? location.hash.split("?")[1] : "");
  }
  function setFilters(page, values) {
    if (path() !== page) return;
    const query = new URLSearchParams(values).toString();
    const hash = "#" + page + (query ? "?" + query : "");
    if (location.hash !== hash) history.replaceState(null, "", hash);
  }
  function mark(page) {
    if (path() !== page) history.pushState(null, "", "#" + page);
    if (dialog.open) dialog.dataset.route = page;
    const ids = {
      chat: "conversations",
      activity: "inbox",
      news: "news",
      ideas: "ideas",
      library: "library",
      settings: "preferences",
    };
    for (const id of Object.values(ids))
      document
        .getElementById(id)
        .setAttribute("aria-current", String(ids[page.split("/")[0]] === id));
  }
  function closeButton(head) {
    const button = action(head, "关闭", close);
    button.className = "drawerClose";
    button.prepend(lineIcon("close"));
  }
  let drawerOrigin;
  function close() {
    dismissSubview?.();
    const restoreFocus = !drawerEl.hidden && drawerEl.contains(document.activeElement);
    drawerEl.hidden = true;
    if (dialog.open) dialog.close();
    const origin = $(".destinations [aria-current=true]");
    mark("chat");
    $("#hide").click();
    if (restoreFocus) {
      const target = [drawerOrigin, $("#menu"), origin, $("#moreDestinations"), input].find(
        (el) => el?.getClientRects().length,
      );
      target?.focus({ preventScroll: true });
    }
  }
  function drawer(page) {
    if (drawerEl.hidden) {
      const trigger = document.activeElement;
      drawerOrigin = trigger?.closest("aside") && $("#menu").getClientRects().length
        ? $("#menu") : trigger?.closest("button");
    }
    if (dialog.open) dialog.close();
    $("#hide").click();
    if (drawerEl.hidden || path() !== page) drawerEl.scrollTop = 0;
    drawerEl.hidden = false;
    drawerEl.ariaLabel = ({ideas:"点子",news:"新闻"})[page] || "动态";
    mark(page);
    drawerEl.focus({ preventScroll: true });
  }
  const settingsGroups = {
    "settings/profile": "appearance",
    "settings/poses": "appearance",
    "settings/models": "models",
    "settings/model-roles": "models",
    "settings/technical": "models",
    "settings/budget": "models",
    "settings/images": "models",
    "settings/extensions": "connections",
    "settings/tools": "connections",
    "settings/channels": "connections",
    "settings/google": "connections",
    "settings/search": "memory",
    "settings/memory": "memory",
    "settings/organize": "memory",
    "settings/discovery": "memory",
    "settings/history": "data",
    "settings/migration": "data",
    "settings/local-files": "data",
    "settings/backup": "data",
    "settings/schedule": "automation",
    "settings/watch": "automation",
    "settings/review": "automation",
  };
  // 仅恢复已注册的分类，避免将地址参数直接拼接到选择器。
  function showSettingsGroup(group, focus = false) {
    const index = $("#settingsIndex");
    if (!index) return;
    if (!Object.values(settingsGroups).includes(group)) group = "";
    if (focus || group) setFilters("settings", group ? { group } : {});
    if (!group) delete index.dataset.group;
    else index.dataset.group = group;
    for (const el of index.querySelectorAll(".settingsGroupPanel"))
      el.hidden = el.dataset.panel !== group;
    const groups = index.querySelector(".settingsGroups");
    if (groups) groups.hidden = !!group;
    const view = index.closest("dialog");
    if (view) view.scrollTop = 0;
    if (!focus) return;
    const first = index.querySelector(
      group
        ? `.settingsGroupPanel[data-panel="${group}"] .settingsBack`
        : ".settingsGroup",
    );
    first?.focus({ preventScroll: true });
  }
  function prepare(title, page) {
    dismissSubview?.();
    page ||= routes[title];
    dialog.classList.toggle(
      "page",
      !["开始这件事", "生成新点子"].includes(title) || !!page,
    );
    dialog.scrollTop = 0;
    $("#settingsIndex").hidden = page !== "settings";
    if (page === "settings") showSettingsGroup(filters("settings").get("group"));
    $("#up").hidden = !page?.includes("/") || page.startsWith("library/");
    $("#up").onclick = () => {
      const parent = page.split("/")[0];
      visit(parent);
      if (parent === "settings" && settingsGroups[page])
        showSettingsGroup(settingsGroups[page]);
    };
    if (page) {
      drawerEl.hidden = true;
      if (!page.startsWith("library/")) mark(page);
    }
    dialog.dataset.route = path();
  }
  function visit(page) {
    dismissSubview?.();
    if (page === "settings/schedule") return planner(true);
    if (page === "settings/watch") return desk("巡检", true);
    if (page === "settings/review") return desk("整理", true);
    if (page === "settings/technical") return openModels(true);
    if (page === "settings/backup") return extensions("加密备份与恢复");
    if (page === "settings/migration") return extensions("数据安全检查");
    if (page === "settings/channels") return extensions("私聊渠道");
    if (page === "settings/google") return extensions("Google 服务");
    if (page === "settings/images") return chatLook.settings();
    if (page === "settings/poses")
      return portrait.info()
        ? portrait.preview()
        : api("profile").then((data) => {
            if (path() === page) {
              applyIdentity(data);
              portrait.preview();
            }
          });
    if (page === "settings/discovery") return discovery.settings();
    if (page === "settings") return modal("设置");
    if (page === "activity") return daily.inbox();
    if (page === "ideas") return daily.ideas();
    if (page === "news") return newsDesk.open();
    if (page === "activity/tasks") return tasks();
    if (page === "activity/plan") return planner();
    if (page === "activity/notifications") return daily.rhythm();
    const tab = Object.keys(sections).find((k) => sections[k] === page);
    if (tab) return desk(tab);
    const draft = /^library\/(\d+)(?:\/(\d+)\/(\d+))?$/.exec(page);
    if (draft)
      return showDraft(+draft[1], draftTabs[+draft[2]] || "预览", +draft[3]);
    const id = {
      "settings/local-files": "localFiles",
      "settings/profile": "personal",
      "settings/models": "config",
      "settings/model-roles": "modelRoles",
      "settings/extensions": "extensions",
      "settings/search": "lookup",
      "settings/memory": "memory",
      "settings/history": "audit",
      "settings/tools": "tools",
    }[page];
    if (id) return document.getElementById(id).click();
    close();
  }
  $("#preferences").onclick = () => visit("settings");
  $("#scheduleSettings").onclick = () => planner(true);
  $("#watchSettings").onclick = () => desk("巡检", true);
  $("#reviewSettings").onclick = () => desk("整理", true);
  $("#backup").onclick = () => extensions("加密备份与恢复");
  $("#migration").onclick = () => extensions("数据安全检查");
  $("#technical").onclick = () => openModels(true);
  $("#organize").onclick = () => desk("整理");
  $("#discoverySettings").onclick = () => {
    if (typeof discovery !== "undefined") discovery.settings();
  };
  $("#budget").onclick = () => desk("预算");
  $("#conversations").onclick = () => {
    close();
    input.focus();
  };
  document.addEventListener("keydown", (e) => {
    if (e.key !== "Escape" || e.isComposing || e.defaultPrevented || $("dialog[open]")) return;
    if ($("aside").classList.contains("open")) {
      $("#hide").click();
      $("#menu").focus();
    } else if (!drawerEl.hidden) close();
    else if (!$("#occasional").hidden && $(".destinations").contains(document.activeElement)) {
      $("#moreDestinations").click();
      $("#moreDestinations").focus();
    } else if (!$("#rail").inert) portrait.uncover();
  });
  function start() {
    const restore = () => {
      if (path() === "chat") {
        const archived = filters("chat").get("archived") === "1";
        if (archiveMode !== archived) $("#archives").click();
      }
      visit(path());
    };
    window.addEventListener("hashchange", restore);
    window.addEventListener("pagehide", () => {
      const view = dialog.open ? dialog : drawerEl;
      if (path() !== "chat")
        sessionStorage.setItem(
          "linger.position",
          JSON.stringify({ page: path(), top: view.scrollTop }),
        );
    });
    const saved = JSON.parse(
      sessionStorage.getItem("linger.position") || "null",
    );
    sessionStorage.removeItem("linger.position");
    restore();
    if (saved?.page === path() && saved.top) {
      const adjust = () => {
        if (saved.page !== path()) return;
        const view = dialog.open ? dialog : drawerEl;
        view.scrollTop = saved.top;
        if (view.scrollTop >= saved.top - 1) observer.disconnect();
      };
      const observer = new MutationObserver(adjust);
      for (const el of [drawerEl, panel])
        observer.observe(el, { childList: true, subtree: true });
      setTimeout(() => observer.disconnect(), 2000);
      requestAnimationFrame(adjust);
    }
  }
  return {
    start,
    filters,
    setFilters,
    drawer,
    closeButton,
    close,
    mark,
    prepare,
    showSettingsGroup,
    tabRoute: (tab) => sections[tab],
    closed() {
      // 原生 close 事件可能晚于下一次导航，不能覆盖新地址。
      if (drawerEl.hidden && dialog.dataset.route === path()) mark("chat");
    },
  };
})();
const draftTabs = ["预览", "编辑正文", "历史版本", "提交修改意见"];
function userTerms(text) {
  const labels = {
    time: "查询时间",
    mcp: "外部工具（MCP）",
    slack: "Slack 团队消息",
    telegram: "Telegram 私聊",
    gmail: "Google 邮箱",
    calendar: "日历",
    drive: "云端硬盘",
    google: "Google 服务",
    search: "搜索网页",
    fetch: "读取网页",
    recall: "检索记忆",
    remember: "保存记忆",
    shell: "执行本机命令",
    openai: "云端模型",
    ollama: "本机模型",
    profile: "自定义模型",
    cpu: "处理器",
    memory: "内存",
    disk: "磁盘",
    browse: "浏览网页",
    read: "读取文件",
    write: "写入文件",
    watch: "巡检",
    schedule: "安排任务",
    agent: "后台分析",
    reminder: "提醒",
    curate: "整理记忆",
    artifact: "保存产物",
    offline: "离线模式",
  };
  return String(text ?? "").replace(/\b[a-z]+\b/gi, (word) =>
    Object.hasOwn(labels, word.toLowerCase())
      ? labels[word.toLowerCase()]
      : word,
  );
}
function readableStep(text) {
  text = userTerms(
    String(text ?? "")
      .replace(/MEMORY\.md/g, "长期记忆")
      .replace(/ · [a-f0-9]{10}$/, ""),
  );
  if (/selector|选择器|\{.*\}|提示词|^\w+\(/i.test(text))
    return "已记录这一步的操作，可在设置中查看操作记录。";
  return text
    .replace(/USER\.md/g, "用户档案")
    .replace(/(?:^|\s)(?:[A-Za-z]:[\\/]|\/)[^\s]+/g, " 相关文件")
    .replace(/#\d+\s*/g, "")
    .replace(/工作台/g, "动态");
}
function friendlyError(value) {
  const text = typeof value === "string" ? value : "";
  if (/模拟网络断开/.test(text))
    return "模拟网络断开中，请在模型设置关闭模拟后重试。";
  if (/Failed to fetch|NetworkError|ECONN|网络连接失败|连接中断/.test(text))
    return "网络连接中断，请检查网络与本机服务后重试。";
  if (/401|鉴权|Unauthorized/i.test(text))
    return "服务鉴权失败，请在设置中核对密钥后重试。";
  if (/429|限流/.test(text)) return "服务暂时限流，请稍后重试。";
  if (
    !/[\u4e00-\u9fff]/.test(text) ||
    /Traceback|https?:\/\/|\{.*\}|HTTP \d|\/home\/|\/tmp\//.test(text)
  )
    return "服务没有返回可用结果，请检查连接或稍后重试。";
  return readableStep(text);
}
// 固定线性图标，不解析用户或模型输入的标记。
const symbols = {
  news: "M5 19V4h16v15a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2V8h2M9 8h8M9 12h8M9 16h3m3 0h2",
  conversations:
    "M5 4h14a2 2 0 0 1 2 2v10a2 2 0 0 1-2 2H9l-6 4V6a2 2 0 0 1 2-2ZM9 9h8M9 13h5",
  inbox:
    "M3 12l3-9h12l3 9v6a1 1 0 0 1-1 1H4a1 1 0 0 1-1-1zM3 12h5a4 4 0 0 0 8 0h5",
  ideas:
    "M9 17c0-3-4-4-4-8a7 7 0 1 1 14 0c0 4-4 5-4 8zM10 21h4M12 17v-5l-2-2m2 2 2-2",
  library:
    "M3 7V5a1 1 0 0 1 1-1h5l3 3h8a1 1 0 0 1 1 1v10a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2zM3 10h18",
  preferences:
    "M10 3l.5-1h3L15 5l2 .8 3-.3 1.5 3-2 2v3l2 2-1.5 3-3-.3-2 .8-1.5 3h-3L9 19l-2-.8-3 .3-1.5-3 2-2v-3l-2-2 1.5-3 3 .3L9 5zM15.5 12a3.5 3.5 0 1 1-7 0 3.5 3.5 0 0 1 7 0",
  new: "M12 5v14M5 12h14",
  menu: "M3 5h18M3 12h18M3 19h18",
  close: "M6 6l12 12M6 18 18 6",
  fold: "M8.5 5l7 7-7 7",
  chatLook: "M10 4l2.4 6.6L19 13l-6.6 2.4L10 22l-2.4-6.6L1 13l6.6-2.4zM19 3v6m-3-3h6",
  shortcuts: "M6 4.5l6 6-6 6m8 0h7",
  voice: "M9 5a3 3 0 0 1 6 0v6a3 3 0 0 1-6 0zM5 10v1a7 7 0 0 0 14 0v-1M12 18v4",
  play: "M6.6 4.5Q6.6 2.8 8 3.6L20 11q1.6 1 0 2L8 20.4q-1.4.8-1.4-.9Z",
  audio: "M4 10v4m4-8v12m4-15v18m4-15v12m4-8v4",
  export: "M12 2v11m-5-5 5 5 5-5M4 13v3q0 2 2 2h12q2 0 2-2v-3",
  save: "M6 3h12v18l-6-4-6 4z",
  search: "M17 10.5a6.5 6.5 0 1 1-13 0 6.5 6.5 0 0 1 13 0zm-2 4.5 5 5",
  send: "M5 13l7-7 7 7M12 6v16",
  stop: "M8 5.5h8a2.5 2.5 0 0 1 2.5 2.5v8a2.5 2.5 0 0 1-2.5 2.5H8A2.5 2.5 0 0 1 5.5 16V8A2.5 2.5 0 0 1 8 5.5Z",
  more: "M4.75 12h.5M11.75 12h.5M18.75 12h.5",
  back: "M14.5 5 7.5 12l7 7",
  appearance: "M12 3a9 9 0 1 0 0 18c1.2 0 2-.8 2-2 0-.7-.3-1.2-.7-1.7-.4-.5-.6-.9-.6-1.4 0-1 .8-1.9 1.9-1.9H17a4 4 0 0 0 4-4c0-4-4-7-9-7ZM7.5 12h.01M9.5 7.5h.01M15 7.5h.01",
  models: "M4 7h4m5 0h7M4 17h8m5 0h3M8 5h5v4H8zM12 15h5v4h-5z",
  connections:
    "M9 7H6a5 5 0 0 0 0 10h3M15 7h3a5 5 0 0 1 0 10h-3M8 12h8",
  memory:
    "M12 6Q8 3 2 5v14q6-2 10 1 4-3 10-1V5q-6-2-10 1v14",
  data: "M12 2 4 5v6q0 6 8 11 8-5 8-11V5zM9 12l2 2 4-5",
  automation:
    "M12 7a5 5 0 1 0 0 10 5 5 0 0 0 0-10zM12 2v3M12 19v3M2 12h3M19 12h3M4.9 4.9l2.1 2.1M17 17l2.1 2.1M19.1 4.9 17 7M7 17l-2.1 2.1",
  compass: "M12 3a9 9 0 1 0 0 18 9 9 0 0 0 0-18zM15.5 8.5l-2 5-5 2 2-5z",
  calendar:
    "M4 6a2 2 0 0 1 2-2h12a2 2 0 0 1 2 2v12a2 2 0 0 1-2 2H6a2 2 0 0 1-2-2zM4 10h16M8 3v4M16 3v4",
  book: "M4 5a2 2 0 0 1 2-2h13v16H6a2 2 0 0 0-2 2zM4 19a2 2 0 0 1 2-2h13M8 7h7",
  route:
    "M6 19a2 2 0 1 0 0-4 2 2 0 0 0 0 4zM18 9a2 2 0 1 0 0-4 2 2 0 0 0 0 4zM8 17h6a3 3 0 0 0 0-6h-4a3 3 0 0 1 0-6h6",
  mail: "M4 6h16a1 1 0 0 1 1 1v10a1 1 0 0 1-1 1H4a1 1 0 0 1-1-1V7a1 1 0 0 1 1-1zM3 7l9 6 9-6",
  leaf: "M20 4C10 4 4 9 4 16c0 2 1 4 2 4 1-6 5-9 10-10-4 2-7 5-8 10 3 1 12 0 12-16z",
  copy: "M9 9h9a1 1 0 0 1 1 1v9a1 1 0 0 1-1 1H9a1 1 0 0 1-1-1v-9a1 1 0 0 1 1-1zM5 15H4a1 1 0 0 1-1-1V4a1 1 0 0 1 1-1h10a1 1 0 0 1 1 1v1",
  thumbUp: "M7 10v10H3V10zM7 10l4-7a2 2 0 0 1 2.5 2L12 9h5a2 2 0 0 1 2 2.4l-1.2 6A2 2 0 0 1 15.8 19H7",
  thumbDown: "M7 14V4H3v10zM7 14l4 7a2 2 0 0 0 2.5-2L12 15h5a2 2 0 0 0 2-2.4l-1.2-6A2 2 0 0 0 15.8 5H7",
  paperclip: "M20 11l-8.5 8.5a5 5 0 0 1-7-7L13 4a3.5 3.5 0 0 1 5 5l-8.5 8.5a2 2 0 0 1-3-3L14 7",
  attach: "M20 11l-8.5 8.5a5 5 0 0 1-7-7L13 4a3.5 3.5 0 0 1 5 5l-8.5 8.5a2 2 0 0 1-3-3L14 7",
};
function lineIcon(name) {
  const svg = document.createElementNS("http://www.w3.org/2000/svg", "svg");
  svg.setAttribute("viewBox", "0 0 24 24");
  svg.setAttribute("aria-hidden", "true");
  svg.dataset.icon = name;
  svg.classList.add("lineIcon");
  const path = document.createElementNS(svg.namespaceURI, "path");
  path.setAttribute("d", symbols[name]);
  svg.append(path);
  return svg;
}
function iconLabel(button, icon, label) {
  if (button.hasAttribute("data-caption")) {
    button.dataset.caption = button.title = label;
    button.ariaLabel = label;
  }
  button.replaceChildren(lineIcon(icon), label);
}
for (const name of ["chatLook", "shortcuts", "voice", "conversations", "inbox", "news", "ideas", "library", "new", "attach"])
  document.getElementById(name).prepend(lineIcon(name));
for (const id of ["menu", "close", "hide", "fold", "send", "preferences"])
  document
    .getElementById(id)
    .replaceChildren(lineIcon(id === "hide" ? "close" : id));
for (const button of document.querySelectorAll("#settingsIndex button")) {
  if (button.classList.contains("settingsGroup")) {
    button.prepend(lineIcon(button.dataset.icon || "preferences"));
    button.append(lineIcon("fold"));
  } else if (button.classList.contains("settingsBack")) {
    button.prepend(lineIcon("back"));
  } else {
    button.append(lineIcon("fold"));
  }
}
for (const button of document.querySelectorAll("#settingsIndex .settingsGroup")) {
  button.onclick = () =>
    workspace.showSettingsGroup(button.dataset.settingsGroup, true);
}
for (const button of document.querySelectorAll("#settingsIndex .settingsBack")) {
  button.onclick = () => workspace.showSettingsGroup("", true);
}
$("#up").prepend(lineIcon("back"));

// 仅统计主动打开入口的结果，路由恢复、定时刷新和重绘不进入计数。
const navigationUsage = (() => {
  const key = "linger.navigation.v1";
  const week = 7 * 86400000;
  const names = ["news", "ideas", "library"];
  const pinKey = "linger.navigation.pins";
  const goals = $("#goalLink"), pinGoals = $("#pinGoals"), pinLibrary = $("#pinLibrary");
  $("#navChoices").hidden = !dailyLayout;
  goals.prepend(lineIcon("compass"));
  goals.onclick = () => desk("目标");
  if (dailyLayout) {
    const pins = localStorage.getItem(pinKey)?.split(",") || [];
    pinGoals.checked = pins.includes("goals");
    pinLibrary.checked = pins.includes("library");
    pinGoals.onchange = pinLibrary.onchange = () => {
      localStorage.setItem(pinKey, [pinGoals.checked && "goals", pinLibrary.checked && "library"].filter(Boolean).join(","));
      update();
    };
    $("#defaultNav").onclick = () => {
      pinGoals.checked = pinLibrary.checked = false;
      localStorage.removeItem(pinKey);
      update();
    };
  }
  $("#switchLayout").textContent = dailyLayout ? "切回旧布局" : "启用新版首页";
  $("#switchLayout").onclick = () => {
    if (controller || input.value || pendingFiles.length || uploading) {
      $("#warning").textContent = "切换会刷新页面，请先处理草稿、附件和当前任务。";
      return;
    }
    localStorage.setItem("linger.layout", dailyLayout ? "legacy" : "daily");
    const url = new URL(location.href);
    url.searchParams.delete("layout");
    url.hash = "chat";
    history.replaceState(null, "", url);
    location.reload();
  };
  const more = $("#moreDestinations");
  const group = $("#occasional");
  let expiry;
  more.prepend(lineIcon("more"));
  more.append(lineIcon("fold"));
  function expand(show) {
    group.hidden = !show;
    more.ariaExpanded = String(show);
  }
  more.onclick = () => expand(group.hidden);
  function update(name, ok) {
    const now = Date.now();
    let state;
    try {
      state = JSON.parse(localStorage.getItem(key));
    } catch {}
    if (!Number.isSafeInteger(state?.since) || state.since <= 0 || state.since > now)
      state = { since: now };
    const next = { since: state.since };
    let boundary = state.since + week > now ? state.since + week : Infinity;
    const primary = [], secondary = [];
    goals.hidden = !pinGoals.checked;
    for (const id of names) {
      const entries = Array.isArray(state[id]) ? state[id] : [];
      // 正数为成功，负数为失败。只留近七天的时间戳。
      const recent = entries.filter(
        (t) => Number.isSafeInteger(t) && Math.abs(t) > now - week && Math.abs(t) <= now,
      );
      if (id === name) recent.push(ok ? now : -now);
      next[id] = recent.slice(-512);
      for (const t of next[id]) boundary = Math.min(boundary, Math.abs(t) + week);
      const button = document.getElementById(id);
      const count = next[id].length;
      const errors = next[id].filter((t) => t < 0).length;
      const rates = count ? `，成功率 ${Math.round(100 * (count - errors) / count)}%` : "";
      button.title = `近 7 天打开 ${count} 次，成功 ${count - errors} 次，失败 ${errors} 次${rates}`;
      const low = !(id === "library" && pinLibrary.checked) && now - next.since >= week && count - errors < 3;
      (low ? secondary : primary).push(button);
    }
    // 只在分组改变时移动节点，保留键盘焦点和滚动位置。
    if (secondary.length !== group.childElementCount || secondary.some(b => b.parentElement !== group)) {
      const focused = document.activeElement;
      more.before(...primary);
      group.append(...secondary);
      if (secondary.includes(focused)) expand(true);
      if (primary.includes(focused) || secondary.includes(focused)) focused.focus();
      if (focused === more && !secondary.length) primary[0].focus();
    }
    more.hidden = !secondary.length;
    if (more.hidden) expand(false);
    clearTimeout(expiry);
    if (Number.isFinite(boundary)) expiry = setTimeout(update, boundary - now);
    try {
      localStorage.setItem(key, JSON.stringify(next));
    } catch {}
  }
  update();
  window.addEventListener("pageshow", (event) => {
    if (event.persisted) update();
  });
  document.addEventListener("visibilitychange", () => {
    if (!document.hidden) update();
  });
  return {
    async open(id, run) {
      const current = () => location.hash.split("?")[0] === "#" + id;
      const entering = !current();
      try {
        const result = await run();
        if (entering && result !== null && current()) update(id, result !== false);
      } catch (error) {
        if (current()) {
          if (entering) update(id, false);
          warn(error);
        }
      }
    },
  };
})();
const sizeHeader = () =>
  document.documentElement.style.setProperty(
    "--header-end",
    `${Math.ceil($("header").getBoundingClientRect().bottom)}px`,
  );
new ResizeObserver(sizeHeader).observe($("header"));
sizeHeader();
