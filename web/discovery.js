// 每日联网推荐：动态与点子抽屉里的来源卡片，以及兴趣画像设置。
const discovery = (() => {
  let state = null;
  const stamp = (t) => {
    if (!t) return "";
    const d = new Date(t.length <= 16 ? t : t);
    return isNaN(d) ? t : d.toLocaleString("zh-CN", { month: "short", day: "numeric", hour: "2-digit", minute: "2-digit" });
  };
  async function load() {
    state = await api("discovery");
    return state;
  }
  function statusLine(host, controls = true) {
    if (!state) return;
    if (!state.configured) {
      add(host, "p", state.message || "未开启联网推荐", "discoveryOff").role = "status";
      add(host, "small", state.how_to).className = "discoveryHint";
      action(host, "去设置", () => settings());
      return;
    }
    const info = add(host, "p", "", "discoveryStatus");
    info.textContent =
      (state.enabled ? "联网推荐已开启" : "联网推荐已暂停") +
      (state.last_run_at ? ` · 上次 ${stamp(state.last_run_at)}` : " · 尚未生成") +
      (state.next_run_at ? ` · 下次 ${stamp(state.next_run_at)}` : "");
    add(
      host,
      "small",
      `今日搜索 ${state.usage.searches}/${state.daily_searches} 次 · 预估费用 ${state.usage.cost} 元 · 每日上限 ${state.daily_cards} 张卡片`,
      "discoveryHint",
    );
    if (state.last_status && state.last_status !== "完成") add(host, "small", state.last_status, "discoveryHint");
    if (controls) {
      const run = action(host, "立即刷新", async (e) => {
        e.currentTarget.disabled = true;
        try {
          await api("discovery/run", {});
        } catch (err) {
          warn(err);
        } finally {
          await load();
          redraw();
        }
      });
      action(host, "推荐设置", () => settings());
      return run;
    }
  }
  function card(parent, c, opts = {}) {
    const box = add(parent, "div", "", "discoveryCard");
    add(box, "small", (c.kind === "dynamic" ? "动态" : "点子") + " · " + (opts.reasonLabel || "推荐理由"), "discoveryMeta");
    add(box, "strong", c.title);
    add(box, "p", c.summary);
    add(box, "p", "为什么推荐：" + c.reason + (c.reason_quote ? `（依据：「${c.reason_quote}」）` : ""), "discoveryReason");
    const meta = [];
    if (c.location) meta.push("地点：" + c.location);
    if (c.starts_at || c.ends_at) meta.push("活动时间：" + [c.starts_at, c.ends_at].filter(Boolean).join(" 至 "));
    if (c.free) meta.push("价格：免费");
    else if (c.price) meta.push("价格：" + c.price);
    if (c.published) meta.push("来源日期：" + c.published);
    if (meta.length) add(box, "p", meta.join(" · "), "discoveryMeta");
    const src = add(box, "p", "", "discoverySource");
    const link = add(src, "a", c.source_title || c.url);
    link.href = c.url;
    link.target = "_blank";
    link.rel = "noopener noreferrer";
    link.onclick = () => api(`discovery/cards/${c.id}/open`, {}).catch(() => {});
    if (c.official) add(src, "small", "官方来源");
    add(src, "small", " · " + (c.sources?.length > 1 ? `合并 ${c.sources.length} 个来源` : state?.provider_label || c.provider));
    const bar = add(box, "div", "", "ideaActions");
    async function act(name) {
      await api(`discovery/cards/${c.id}/${name}`, {});
      await load();
      redraw();
    }
    if (c.kind === "idea") {
      action(
        bar,
        "展开聊聊",
        async () => {
          if (controller || input.value.trim()) return warn(Error("请先完成对话或处理输入框的草稿"));
          await api(`discovery/cards/${c.id}/open`, {}).catch(() => {});
          workspace.close();
          portrait.dismiss();
          await openSession(0);
          const prompt = c.chat_prompt || `聊聊「${c.title}」：${c.summary}\n参考：${c.url}`;
          if (providerKind() === "offline") {
            input.value = prompt;
            input.focus();
            return;
          }
          input.value = prompt;
          sendChat(prompt);
        },
        true,
      );
      action(bar, "设提醒", () => remind(c));
    }
    action(bar, c.saved ? "取消收藏" : "收藏", () => act("save"));
    action(bar, "忽略", () => act("ignore")).title = "七天内不再推荐同类主题";
    action(bar, "不感兴趣", () => act("not_interested")).title = "降权该主题并暂停同类推荐";
    if (c.topic) {
      const p = action(bar, "暂停主题：" + c.topic, () => act("ignore_topic"));
      p.title = "三十天内不再推荐这个主题";
    }
    return box;
  }
  function remind(c) {
    modal("设为提醒");
    const f = add(panel, "form", "");
    const when = field(f, "提醒时间", "due", "", "datetime-local");
    when.step = "60";
    const d = new Date(Date.now() + 86400000);
    when.value = new Date(d - d.getTimezoneOffset() * 60000).toISOString().slice(0, 16);
    add(f, "p", "确认后会出现在任务中心与今日提醒里，到点由本机通知。");
    submit(f, "创建提醒", async (v) => {
      await api(`discovery/cards/${c.id}/remind`, { due: new Date(v.due).getTime() / 1000 });
      dialog.close();
    });
  }
  let redraw = () => {};
  async function renderIdeas(host) {
    const block = add(host, "div", "", "discoveryBlock");
    redraw = () => {
      if (!host.isConnected) return;
      daily.ideas();
    };
    try {
      await load();
    } catch {
      return;
    }
    if (!host.isConnected) return;
    add(block, "strong", "联网推荐 · 点子");
    statusLine(block);
    if (!state.configured) return;
    const cards = state.cards.filter((c) => c.kind === "idea");
    if (!cards.length) {
      add(block, "p", "今天暂无网络点子，宁缺毋滥；可以手动刷新。", "emptyState");
      return;
    }
    for (const c of cards) card(block, c);
  }
  async function renderDynamics(host) {
    const block = add(host, "div", "", "discoveryBlock");
    redraw = () => {
      if (host.isConnected) daily.inbox();
      else daily.ideas();
    };
    try {
      await load();
    } catch {
      return;
    }
    if (!host.isConnected) return;
    add(block, "strong", "联网推荐 · 动态");
    statusLine(block);
    if (!state.configured) return;
    const cards = state.cards.filter((c) => c.kind === "dynamic");
    if (!cards.length) {
      add(block, "p", "今天暂无时效动态，宁缺毋滥；可以手动刷新。", "emptyState");
      return;
    }
    for (const c of cards) card(block, c);
  }
  async function renderHome(host) {
    try {
      await load();
    } catch {
      return;
    }
    if (!host.isConnected) return;
    add(host, "strong", "联网推荐");
    if (!state.configured) {
      add(host, "p", state.message || "未开启联网推荐", "discoveryOff");
      add(host, "small", state.how_to, "discoveryHint");
      action(host, "去设置", () => settings());
      return;
    }
    add(
      host,
      "small",
      (state.next_run_at ? `下次 ${stamp(state.next_run_at)}` : "") +
        (state.last_run_at ? ` · 上次 ${stamp(state.last_run_at)}` : "") +
        ` · 今日搜索 ${state.usage.searches}/${state.daily_searches}`,
      "discoveryHint",
    );
    const list = state.cards.slice(0, 3);
    if (!list.length) add(host, "p", "今天暂无网络推荐。", "emptyState");
    for (const c of list) card(host, c);
  }
  async function settings() {
    modal("联网推荐与兴趣画像", "settings/discovery");
    await load();
    const refresh = () => {
      settings();
    };
    redraw = refresh;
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
        ...Object.entries(state.providers).map(([k, v]) => [k, `${v.label} · ${v.free}`]),
      ],
    );
    const key = field(f, "API Key（仅本地加密保存，非密钥服务留空）", "key", "", "password", false);
    key.placeholder = state.has_key ? "已保存，留空保持不变" : "";
    const base = field(f, "SearXNG 实例地址", "searxng_url", state.searxng_url || "", "text", false);
    base.placeholder = "https://你的实例.example";
    const hour = field(f, "每日定时 · 小时", "schedule_hour", state.schedule.hour, "number");
    hour.min = 0;
    hour.max = 23;
    const minute = field(f, "定时 · 分钟", "schedule_minute", state.schedule.minute, "number");
    minute.min = 0;
    minute.max = 59;
    const cardsCap = field(f, "每日卡片上限", "daily_cards", state.daily_cards, "number");
    cardsCap.min = 0;
    cardsCap.max = 30;
    const searchCap = field(f, "每日搜索次数上限", "daily_searches", state.daily_searches, "number");
    searchCap.min = 0;
    searchCap.max = 100;
    const city = field(f, "常住城市（仅在你确认后填写，本地活动用）", "city", state.city || "", "text", false);
    const options = [...provider.options].map((o) => o.value);
    const modelSelect = field(
      f,
      "生成用模型",
      "model_provider",
      state.model_provider || "",
      [["", "自动（使用已配置的云端或本机模型）"]],
      false,
    );
    for (const opt of [...(document.querySelector("#provider")?.options || [])]) {
      if (opt.value !== "offline") add(modelSelect, "option", opt.textContent).value = opt.value;
    }
    add(
      f,
      "p",
      "搜索只发送从兴趣提炼出的短主题词，不发送聊天原文。免费方案（DuckDuckGo、自建 SearXNG）可能受访问限制或质量较低；Tavily/Brave 提供免费额度但超出后按服务商官网计费。费用显示为预估，不代表实际账单。",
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
      state = await api("discovery/config", body);
      dialog.close();
      daily.sync();
    });

    add(panel, "h3", "兴趣画像（仅存本地）");
    add(
      panel,
      "p",
      `今日搜索 ${state.usage.searches}/${state.daily_searches} 次 · 今日卡片上限 ${state.daily_cards}`,
      "discoveryHint",
    );
    if (state.queries.length) add(panel, "small", "最近搜索词：" + state.queries.join("；"), "discoveryHint");
    if (!state.interests.length) add(panel, "p", "还没有兴趣条目。开启后会在每天定时或手动刷新时从历史对话与长期记忆中增量提取。");
    for (const it of state.interests) {
      const row = add(panel, "div", "", "row discoveryInterest");
      add(
        row,
        "strong",
        `${it.topic} · ${
          { active: "生效中", pending: "待确认", paused: "已暂停" }[it.status] || it.status
        } · ${it.level === "high" ? "强信号" : it.level === "medium" ? "重复提及" : "弱信号"}`,
      );
      if (it.evidence?.length) {
        const det = add(row, "details", "");
        add(det, "summary", "查看依据");
        for (const e of it.evidence) add(det, "p", `${e.source}：「${e.quote}」`);
      }
      const act = async (action) => {
        state = await api(`discovery/interests/${it.id}`, { action });
        refresh();
      };
      if (it.status === "pending") action(row, "确认加入画像", () => act("confirm"), true);
      else if (it.status === "paused") action(row, "恢复", () => act("resume"));
      else action(row, "暂停", () => act("pause"));
      action(row, "删除", () => act("delete"));
    }
    if (state.muted.length)
      add(panel, "p", "已暂停或忽略的主题：" + state.muted.map((m) => m.topic).join("、"), "discoveryHint");
    action(panel, "清空本地画像与推荐缓存", async () => {
      if (
        !(await confirmChange(
          "清空联网推荐数据",
          "将删除本地兴趣画像、待确认条目、卡片与缓存，不会删除聊天记录或长期记忆。",
          "确认清空",
        ))
      )
        return;
      state = await api("discovery/clear", {});
      refresh();
    });
  }
  return { load, renderIdeas, renderDynamics, renderHome, settings };
})();
