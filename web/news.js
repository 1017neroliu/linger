// 只展示服务器核验过域名的公开链接，标题当纯文本处理。
const newsDesk = (() => {
  let revision = 0,
    toastTimer;
  const drawer = $("#inboxView");
  const stamp = (time, full = false) =>
    new Date(time * 1000).toLocaleString("zh-CN", {
      month: "2-digit",
      day: "2-digit",
      ...(full ? { hour: "2-digit", minute: "2-digit" } : {}),
    });
  const tabs = [
    "为你推荐",
    "最新",
    "实时热点",
    "平台热榜",
    "本地",
    "社会",
    "科技",
    "财经",
    "国际",
    "已关注",
    "已忽略",
  ];
  const select = (event, filter) => {
    if (event.mode === "mute") return filter === "已忽略";
    if (filter === "已关注") return event.mode === "follow";
    if (filter === "实时热点") return event.hot || event.eligible;
    if (filter === "本地") return event.local;
    return ["为你推荐", "最新", event.category].includes(filter);
  };
  function link(host, url, title) {
    if (!url.startsWith("https://")) return;
    const a = add(host, "a", title);
    a.href = url;
    a.target = "_blank";
    a.rel = "noopener noreferrer";
  }
  async function open(initialFilter) {
    const params = workspace.filters("news");
    const requested = initialFilter || params.get("tab");
    let filter = tabs.includes(requested) ? requested : tabs[0];
    let platform = params.get("platform") || "微博热搜";
    let limit = Number(params.get("limit"));
    if (!Number.isSafeInteger(limit) || limit < 10 || limit % 10) limit = 10;
    const id = ++revision;
    workspace.drawer("news");
    drawer.replaceChildren();
    const head = add(drawer, "div", "", "feedHead");
    add(head, "strong", "新闻");
    const refresh = action(head, "立即刷新", () => reload("news/refresh", {}));
    workspace.closeButton(head);
    const root = add(drawer, "div", "", "newsDesk");
    const status = add(root, "small", "正在读取新闻…");
    status.role = "status";
    const prefs = add(root, "details", "");
    add(prefs, "summary", "提醒设置");
    const form = add(prefs, "form", "", "profileForm");
    const switches = add(form, "div", "", "newsSwitches");
    function flag(key, text, hint) {
      const label = add(switches, "label", "");
      const copy = add(label, "span", "");
      const title = add(copy, "span", text);
      title.id = `news-${key}-label`;
      const input = add(label, "input", "");
      input.type = "checkbox";
      input.setAttribute("role", "switch");
      input.setAttribute("aria-labelledby", title.id);
      if (hint) {
        const detail = add(copy, "small", hint);
        detail.id = `news-${key}-hint`;
        input.setAttribute("aria-describedby", detail.id);
      }
      return input;
    }
    const enabled = flag("enabled", "持续采集公开新闻"),
      alerts = flag("alerts", "突发新闻提醒", "只提醒已核实、影响重大的事件"),
      desktop = flag("desktop", "桌面通知", "关闭网页后仍可收到提醒");
    const city = add(form, "label", "额外关注城市（最多 8 个）");
    const cities = add(city, "input", "");
    cities.placeholder = "例如 杭州、苏州";
    add(
      form,
      "small",
      "重大事件不限城市。提醒遵守摘要上限、静默时段和临时减少通知设置。",
    );
    const schedule = add(form, "details", "");
    add(schedule, "summary", "多久更新一次？");
    add(schedule, "p", "核心来源每 5 分钟更新，多数榜单每 10 分钟检查，B 站每小时检查。");
    const save = add(form, "button", "保存提醒设置", "primary");
    action(form, "通知节奏", daily.rhythm);
    action(form, "联网推荐设置", discovery.settings);
    const checks = add(root, "details", "");
    add(checks, "summary", "查看来源状态");
    const sources = add(checks, "div", "");
    const filters = add(root, "div", "", "newsTabs");
    const list = add(root, "div", "");
    filters.hidden = true;
    list.onclick = (event) => {
      if (event.target.closest("a, button, details, .ideaActions") || !window.getSelection()?.isCollapsed) return;
      event.target.closest(".newsRow")?.querySelector(":scope > a")?.click();
    };
    let state;
    function choose(tab, name) {
      filter = tab;
      if (name) platform = name;
      limit = 10;
      draw();
      if (name) list.querySelector('[aria-pressed="true"]')?.focus({ preventScroll: true });
    }
    for (const tab of tabs) action(filters, tab, () => choose(tab));
    function draw() {
      if (!state) return;
      filters.hidden = false;
      if (!state.platforms.includes(platform)) platform = "微博热搜";
      const params = {};
      if (filter !== tabs[0]) params.tab = filter;
      if (filter === "平台热榜") params.platform = platform;
      if (limit > 10) params.limit = limit;
      workspace.setFilters("news", params);
      for (const button of filters.children)
        button.ariaPressed = String(button.textContent === filter);
      list.replaceChildren();
      if (filter === "平台热榜") {
        const choices = add(list, "div", "", "newsTabs");
        for (const name of state.platforms)
          action(choices, name, () => choose(filter, name)).ariaPressed = String(platform === name);
        const history =
          platform === "微博热搜" && !state.boards[platform]?.length;
        const rows =
            (history ? state.weibo_history : state.boards[platform]) || [],
          top = rows[0];
        if (!top) {
          add(
            list,
            "p",
            history
              ? "暂时没有近 24 小时的微博榜单，后台会自动重试。"
              : state.checks[platform]?.error || "暂无有效榜单，等待下次采集。",
            "emptyState",
          );
          if (history)
            link(
              list,
              "https://s.weibo.com/top/summary?cate=realtimehot",
              "打开微博官方热搜",
            );
          return;
        }
        const how = top.day
          ? `${top.day} 日榜归档 · 仅供浏览`
          : `${top.via} · ${stamp(top.asof || top.seen, true)}${top.asof ? " 更新" : " 采集"}`;
        add(list, "p", `${how} · 榜单仅作热度参考，不代表事件已核实。`);
        if (history) {
          add(
            list,
            "small",
            "历史榜单，仅供回看，不参与实时推荐。后台会自动重试。",
          );
          link(
            list,
            "https://s.weibo.com/top/summary?cate=realtimehot",
            "打开微博官方热搜",
          );
        } else if (state.checks[platform]?.error)
          add(list, "small", "本次采集失败，显示上次有效数据。");
        for (const item of rows.slice(0, limit)) {
          const box = add(list, "div", "", "newsRow");
          link(box, item.url, `${item.rank}. ${item.title}`);
          const meta = [];
          if (Number.isInteger(item.replies)) meta.push(`${item.replies} 回复`);
          if (Number.isInteger(item.views)) meta.push(`${item.views} 浏览`);
          if (item.posted) meta.push(`频道收录于 ${stamp(item.posted, true)}`);
          if (meta.length) add(box, "small", meta.join(" · "));
          if (!history && item.rise > 0)
            add(box, "small", `较上次上升 ${item.rise} 位`);
        }
        if (rows.length > limit)
          action(list, "再看 10 条", () => {
            limit += 10;
            draw();
          });
        return;
      }
      const items = state.events.filter(event => select(event, filter));
      if (filter === "最新") items.sort((a, b) => b.stamp - a.stamp);
      if (!items.length)
        add(
          list,
          "p",
          state.running
            ? "这个栏目暂时没有新报道。"
            : "在「提醒设置」开启监测，并在联网推荐中选用含公开资讯的模式。",
          "emptyState",
        );
      for (const item of items.slice(0, limit)) {
        const row = add(list, "div", "", "newsRow");
        const lead = item.reports.find((r) => r.url === item.url);
        add(
          row,
          "small",
          [
            item.eligible ? "重要事件" : item.category,
            lead.source,
            stamp(item.stamp, lead.timed),
            item.sent ? "已提醒" : "",
          ]
            .filter(Boolean)
            .join(" · "),
        );
        link(row, item.url, item.title);
        const details = add(row, "details", "");
        add(
          details,
          "summary",
          `${item.reports.length} 篇报道 · 查看来源与依据`,
        );
        if (item.reason) add(details, "p", item.reason);
        for (const trend of item.signals || [])
          link(
            details,
            trend.url,
            `${trend.platform} · 第 ${trend.rank} 位 · ${trend.via} · ${trend.title}`,
          );
        for (const r of item.reports)
          link(
            details,
            r.url,
            `${r.source} · ${stamp(r.stamp, r.timed)} · ${r.title}`,
          );
        const actions = add(row, "div", "", "ideaActions");
        const update = async (mode) => {
          actions.inert = true;
          try { await reload(`news/${item.id}/${mode}`, {}); }
          finally { actions.inert = false; }
        };
        if (item.mode !== "mute")
          action(
            actions,
            item.mode === "follow" ? "取消关注" : "持续关注",
            () => update(item.mode === "follow" ? "normal" : "follow"),
          );
        action(actions, item.mode === "mute" ? "恢复" : "忽略", () =>
          update(item.mode === "mute" ? "normal" : "mute"),
        );
        action(actions, "和灵儿聊聊", () => {
          if (controller || input.value.trim() || pendingFiles.length) {
            status.textContent = "请先处理输入框中的草稿或附件。";
            return;
          }
          workspace.close();
          input.value = `请帮我解读这条新闻，并区分已确认事实和待核实信息。\n${item.title}\n${item.url}`;
          input.focus();
        });
      }
      if (items.length > limit)
        action(list, "再看 10 条", () => {
          limit += 10;
          draw();
        });
    }
    async function reload(path = "news", body) {
      if (refresh.disabled) return;
      refresh.disabled = save.disabled = true;
      if (!state) status.textContent = "正在读取新闻…";
      root.setAttribute("aria-busy", "true");
      form.inert = !state || path === "news/settings";
      try {
        const result = await api(path, body);
        if (id !== revision || !root.isConnected) return null;
        if (!state || path === "news/settings") {
          enabled.checked = result.settings.enabled;
          alerts.checked = result.settings.alerts;
          desktop.checked = result.settings.desktop;
          cities.value = result.settings.cities.join("、");
        }
        state = result;
        discovery.updateStream(result);
        const time = Math.max(
          0,
          ...Object.values(state.checks).map((c) => c.time),
        );
        status.textContent = [
          state.running
            ? state.checking
              ? "正在更新"
              : "监测中"
            : "监测已暂停",
          time ? `最近检查 ${stamp(time, true)}` : "尚未采集",
          state.cities.join("、"),
        ]
          .filter(Boolean)
          .join(" · ");
        sources.replaceChildren();
        for (const [name, info] of Object.entries(state.checks))
          add(
            sources,
            "p",
            `${name} · ${info.error || info.count + " 条"}${info.via ? " · " + info.via : ""} · ${stamp(info.time, true)}`,
          );
        draw();
        if (path === "news/settings") status.prepend("已保存提醒设置。 ");
        return true;
      } catch (e) {
        if (id !== revision || !root.isConnected) return null;
        status.textContent = friendlyError(e.message);
        return false;
      } finally {
        refresh.disabled = save.disabled = false;
        form.inert = !state;
        root.removeAttribute("aria-busy");
      }
    }
    form.onsubmit = async (e) => {
      e.preventDefault();
      await reload("news/settings", {
        enabled: enabled.checked,
        alerts: alerts.checked,
        desktop: desktop.checked,
        cities: cities.value.split(/[，,、\s]+/).filter(Boolean),
      });
    };
    const loaded = await reload();
    const timer = setInterval(() => {
      if (id !== revision || !root.isConnected || drawer.hidden) {
        clearInterval(timer);
        return;
      }
      if (
        !refresh.disabled &&
        !prefs.open &&
        !list.querySelector("details[open]") &&
        !list.contains(document.activeElement)
      )
        reload();
    }, 30000);
    return loaded;
  }
  function notify(event) {
    portrait.delivery(event);
    window.dispatchEvent(
      new CustomEvent("linger-state", { detail: "notifying" }),
    );
    $("#news").classList.add("newsAlert");
    $("#newsToast")?.remove();
    clearTimeout(toastTimer);
    const toast = action(document.body, "重要新闻 · " + event.content, () => {
      toast.remove();
      open("实时热点");
    });
    toast.id = "newsToast";
    toast.role = "status";
    toastTimer = setTimeout(() => toast.remove(), 10000);
    daily.sync().catch(() => {});
  }
  $("#news").onclick = () => {
    $("#news").classList.remove("newsAlert");
    return navigationUsage.open("news", open);
  };
  return { open, notify };
})();
