// 每日联网推荐：动态与点子抽屉里的来源卡片，以及兴趣画像设置。
const discovery = (() => {
  let state = null,
    version = 0,
    running = false;
  const stamp = (t) => {
    if (!t) return "";
    const d = new Date(t);
    return isNaN(d)
      ? t
      : d.toLocaleString("zh-CN", {
          month: "short",
          day: "numeric",
          hour: "2-digit",
          minute: "2-digit",
        });
  };
  async function load() {
    const id = ++version;
    const value = await api("discovery");
    if (id === version) {
      state = value;
      redraw();
    }
    return value;
  }
  function statusLine(host, controls = true) {
    if (!state) return;
    if (!state.configured) {
      add(host, "p", state.message || "未开启联网推荐", "discoveryOff").role =
        "status";
      add(host, "small", state.how_to).className = "discoveryHint";
      action(host, "去设置", () => settings());
      return;
    }
    const info = add(host, "p", "", "discoveryStatus");
    info.textContent =
      (state.enabled ? "联网推荐已开启" : "联网推荐已暂停") +
      (state.last_run_at
        ? ` · 上次 ${stamp(state.last_run_at)}`
        : " · 尚未生成") +
      (state.next_run_at ? ` · 下次 ${stamp(state.next_run_at)}` : "");
    add(
      host,
      "small",
      `今日搜索 ${state.usage.searches}/${state.daily_searches} 次 · ${state.usage.cost == null ? "费用以服务商账单为准" : `预估搜索费 ${state.usage.cost} 元`} · 每日上限 ${state.daily_cards} 张卡片`,
      "discoveryHint",
    );
    if (state.last_status && state.last_status !== "完成")
      add(host, "small", state.last_status, "discoveryHint");
    if (controls && state.enabled) {
      const run = action(host, running ? "正在刷新…" : "立即刷新", async () => {
        if (
          running ||
          !(await askPermission(
            "刷新联网推荐",
            "会将新增的历史发言与记忆交给推荐设置中的模型处理，向搜索服务发送主题词，本地活动还会带上确认城市。云端模型与搜索可能计费。",
          ))
        )
          return;
        running = true;
        redraw();
        try {
          await api("discovery/run", {});
        } catch (err) {
          warn(err);
        } finally {
          running = false;
          await load();
        }
      });
      action(host, "推荐设置", () => settings());
      run.disabled = running;
    } else action(host, "推荐设置", settings);
  }
  function card(parent, c, opts = {}) {
    const box = add(parent, "div", "", "discoveryCard");
    add(
      box,
      "small",
      (c.kind === "dynamic" ? "动态" : "点子") +
        " · " +
        (opts.reasonLabel || "推荐理由"),
      "discoveryMeta",
    );
    add(box, "strong", c.title);
    add(box, "p", c.summary);
    add(
      box,
      "p",
      "为什么推荐：" +
        c.reason +
        (c.reason_quote ? `（依据：「${c.reason_quote}」）` : ""),
      "discoveryReason",
    );
    const meta = [];
    if (c.location) meta.push("地点：" + c.location);
    if (c.ticket_date) meta.push("开票日期：" + c.ticket_date);
    if (c.starts_at || c.ends_at)
      meta.push(
        "活动时间：" + [c.starts_at, c.ends_at].filter(Boolean).join(" 至 "),
      );
    if (c.free) meta.push("价格：免费");
    else if (c.price) meta.push("价格：" + c.price);
    if (c.published) meta.push("发布日期：" + c.published);
    if (meta.length) add(box, "p", meta.join(" · "), "discoveryMeta");
    const src = add(box, "p", "", "discoverySource");
    const link = add(src, "a", c.source_title || c.url);
    link.href = c.url;
    link.target = "_blank";
    link.rel = "noopener noreferrer";
    link.onclick = () =>
      api(`discovery/cards/${c.id}/open`, {}).catch(() => {});
    if (c.official) add(src, "small", "官方来源");
    add(
      src,
      "small",
      " · " +
        (c.sources?.length > 1
          ? `合并 ${c.sources.length} 个来源`
          : state?.provider_label || c.provider),
    );
    for (const extra of c.sources || []) {
      if (extra.url === c.url) continue;
      const a = add(box, "a", extra.title || extra.url);
      a.href = extra.url;
      a.target = "_blank";
      a.rel = "noopener noreferrer";
      a.onclick = link.onclick;
    }
    const bar = add(box, "div", "", "ideaActions");
    async function act(name) {
      await api(`discovery/cards/${c.id}/${name}`, {});
      await load();
    }
    if (c.kind === "idea") {
      action(
        bar,
        "展开聊聊",
        async () => {
          if (
            controller ||
            input.value.trim() ||
            pendingFiles.length ||
            uploading
          )
            return warn(Error("请先处理当前对话、草稿或附件"));
          void api(`discovery/cards/${c.id}/open`, {}).catch(warn);
          workspace.close();
          portrait.dismiss();
          const selected = provider.value;
          await openSession(0);
          provider.value = selected;
          mode(false);
          input.value = `聊聊「${c.title}」：${c.summary}\n参考：${c.url}`;
          input.focus();
        },
        true,
      );
      action(bar, "设提醒", () => remind(c));
    }
    action(bar, c.saved ? "取消收藏" : "收藏", () => act("save"));
    action(bar, "忽略", () => act("ignore")).title = "七天内不再推荐同类主题";
    action(bar, "不感兴趣", () => act("not_interested")).title =
      "降权该主题并暂停同类推荐";
    if (c.topic) {
      const p = action(bar, "暂停主题：" + c.topic, () => act("ignore_topic"));
      p.title = "可在兴趣画像中恢复推荐";
    }
    return box;
  }
  function remind(c) {
    modal("设为提醒");
    const f = add(panel, "form", "");
    const when = field(f, "提醒时间", "due", "", "datetime-local");
    when.step = "60";
    const d = new Date(Date.now() + 86400000);
    when.value = new Date(d - d.getTimezoneOffset() * 60000)
      .toISOString()
      .slice(0, 16);
    add(f, "p", "确认后会出现在任务中心与今日提醒里，到点由本机通知。");
    submit(f, "创建提醒", async (v) => {
      await api(`discovery/cards/${c.id}/remind`, {
        due: new Date(v.due).getTime() / 1000,
      });
      dialog.close();
    });
  }
  function draw(host) {
    if (!state || !host.isConnected) return;
    const kind = host.dataset.discovery;
    const signature = JSON.stringify([
      running,
      state.cards,
      state.usage,
      state.last_status,
      state.last_run_at,
      state.next_run_at,
      state.enabled,
      state.configured,
      state.daily_cards,
      state.daily_searches,
    ]);
    if (host._signature === signature) return;
    host._signature = signature;
    host.replaceChildren();
    const home = kind === "home";
    const block = home ? host : add(host, "div", "", "discoveryBlock");
    add(
      block,
      "strong",
      home
        ? "联网推荐"
        : kind === "idea"
          ? "联网推荐 · 点子"
          : "联网推荐 · 动态",
    );
    statusLine(block, !home);
    if (!state.configured || !state.enabled) return;
    const cards = home
      ? state.cards.slice(0, 3)
      : state.cards.filter((c) => c.kind === kind);
    if (!cards.length)
      add(block, "p", "暂无符合条件的联网推荐。", "emptyState");
    for (const c of cards) card(block, c);
  }
  function redraw() {
    for (const host of document.querySelectorAll("[data-discovery]"))
      draw(host);
  }
  function render(host, kind) {
    host.dataset.discovery = kind;
    draw(host);
    load().catch(warn);
  }
  async function settings() {
    modal("联网推荐与兴趣画像", "settings/discovery");
    const wait = add(panel, "p", "正在读取推荐设置…");
    const state = await load();
    if (!wait.isConnected || !dialog.open) return;
    wait.remove();
    add(panel, "h3", "搜索服务与定时");
    if (!state.configured) add(panel, "p", state.message, "discoveryOff");
    const f = add(panel, "form", "");
    const enabled = add(add(f, "label", "开启每日联网推荐"), "input");
    enabled.type = "checkbox";
    enabled.name = "enabled";
    enabled.checked = state.enabled;
    const provider = field(
      f,
      "搜索服务",
      "provider",
      state.provider,
      [
        ["", "未选择（未开启联网推荐）"],
        ...Object.entries(state.providers).map(([k, v]) => [
          k,
          `${v.label} · ${v.free}`,
        ]),
      ],
      false,
    );
    const key = field(
      f,
      "API Key（仅本地加密保存，非密钥服务留空）",
      "key",
      "",
      "password",
      false,
    );
    key.placeholder = state.has_key ? "已保存，留空保持不变" : "";
    const base = field(
      f,
      "SearXNG 实例地址",
      "searxng_url",
      state.searxng_url || "",
      "text",
      false,
    );
    base.placeholder = "https://你的实例.example";
    const hour = field(
      f,
      "每日定时 · 小时",
      "schedule_hour",
      state.schedule.hour,
      "number",
    );
    hour.min = 0;
    hour.max = 23;
    const minute = field(
      f,
      "定时 · 分钟",
      "schedule_minute",
      state.schedule.minute,
      "number",
    );
    minute.min = 0;
    minute.max = 59;
    const cardsCap = field(
      f,
      "每日卡片上限",
      "daily_cards",
      state.daily_cards,
      "number",
    );
    cardsCap.min = 0;
    cardsCap.max = 30;
    const searchCap = field(
      f,
      "每日搜索次数上限",
      "daily_searches",
      state.daily_searches,
      "number",
    );
    searchCap.min = 0;
    searchCap.max = 100;
    const city = field(
      f,
      "常住城市（仅在你确认后填写，本地活动用）",
      "city",
      state.city || "",
      "text",
      false,
    );
    const models = [...$("#provider").options]
      .filter((o) => o.value !== "offline")
      .map((o) => [o.value, o.textContent]);
    if (
      state.model_provider &&
      !models.some(([id]) => id === state.model_provider)
    )
      models.unshift(["", "原模型已删除，请重新选择"]);
    field(
      f,
      "生成用模型",
      "model_provider",
      state.model_provider || "ollama",
      models,
    );
    provider.onchange = () => {
      key.value = "";
      key.disabled = !state.providers[provider.value]?.needs_key;
      key.placeholder =
        provider.value === state.provider && state.has_key
          ? "已保存，留空保留"
          : "请填写该服务的密钥";
      base.disabled = provider.value !== "searxng";
    };
    provider.onchange();
    add(
      f,
      "p",
      "开启后每天自动将新增历史发言和记忆交给所选模型处理，云端模型可能计费。搜索只发送主题词和本地活动所需的确认城市。免费方案（DuckDuckGo、自建 SearXNG）可能受访问限制或质量较低；Tavily/Brave 提供免费额度但超出后按服务商官网计费。费用显示为预估，不代表实际账单。",
      "discoveryHint",
    );
    submit(f, "保存设置", async (v) => {
      const body = {
        enabled: f.elements.enabled.checked,
        provider: v.provider,
        key: v.key || "",
        searxng_url: v.searxng_url || "",
        schedule_hour: Number(v.schedule_hour),
        schedule_minute: Number(v.schedule_minute),
        daily_cards: Number(v.daily_cards),
        daily_searches: Number(v.daily_searches),
        city: v.city || "",
        model_provider: v.model_provider || "",
      };
      await api("discovery/config", body);
      if (f.isConnected) dialog.close();
      await load();
    });

    add(panel, "h3", "兴趣画像（仅存本地）");
    add(
      panel,
      "p",
      `今日搜索 ${state.usage.searches}/${state.daily_searches} 次 · 今日卡片上限 ${state.daily_cards}`,
      "discoveryHint",
    );
    if (state.queries.length)
      add(
        panel,
        "small",
        "最近搜索词：" + state.queries.join("；"),
        "discoveryHint",
      );
    if (!state.interests.length)
      add(
        panel,
        "p",
        "还没有兴趣条目。开启后会在每天定时或手动刷新时从历史对话与长期记忆中增量提取。",
      );
    for (const it of state.interests) {
      const row = add(panel, "div", "", "row discoveryInterest");
      add(
        row,
        "strong",
        `${it.topic} · ${
          {
            active: "生效中",
            pending: "待确认",
            paused: "已暂停",
            inactive: "不活跃",
          }[it.status] || it.status
        } · ${it.level === "high" ? "强信号" : it.level === "medium" ? "重复提及" : "弱信号"}`,
      );
      if (it.evidence?.length) {
        const det = add(row, "details", "");
        add(det, "summary", "查看依据");
        for (const e of it.evidence)
          add(det, "p", `${e.source}：「${e.quote}」`);
      }
      const act = async (action) => {
        if (
          action === "delete" &&
          !(await confirmChange(
            "删除兴趣",
            "该主题和关联卡片将从本机移除。",
            "确认删除",
          ))
        )
          return;
        await api(`discovery/interests/${it.id}`, { action });
        if (row.isConnected) await settings();
      };
      if (it.status === "pending")
        action(row, "确认加入画像", () => act("confirm"), true);
      else if (it.status === "paused") action(row, "恢复", () => act("resume"));
      else action(row, "暂停", () => act("pause"));
      action(row, "删除", () => act("delete"));
    }
    if (state.muted.length)
      add(
        panel,
        "p",
        "已暂停或忽略的主题：" + state.muted.map((m) => m.topic).join("、"),
        "discoveryHint",
      );
    action(panel, "清空本地画像与推荐缓存", async () => {
      if (
        !(await confirmChange(
          "清空联网推荐数据",
          "将删除本地兴趣画像、待确认条目、卡片、确认城市与搜索词，不会删除聊天记录或长期记忆。",
          "确认清空",
        ))
      )
        return;
      await api("discovery/clear", {});
      if (f.isConnected) await settings();
    });
  }
  return { load, render, settings };
})();
