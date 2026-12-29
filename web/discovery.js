// 每日联网推荐：动态与点子抽屉里的来源卡片，以及兴趣画像设置。
const discovery = (() => {
  let state = null,
    version = 0,
    loadError = "",
    running = false,
    polling,
    runError = "";
  const modes = {
    mixed: "兴趣与热点",
    personal: "仅个人兴趣",
    news: "仅公开资讯",
  };
  function watchProgress() {
    clearTimeout(polling);
    if (!state?.progress?.running && !running) return;
    polling = setTimeout(async () => {
      try {
        const progress = await api("discovery/progress");
        if (!progress.running && !running) return await load();
        if (state) {
          state.progress = progress;
          redraw();
        }
      } catch {
        runError = "暂时无法更新进度，任务可能仍在运行。";
        redraw();
      }
      watchProgress();
    }, 1000);
  }
  function progressLine(host, progress) {
    const box = add(host, "div", "", "researchProgress");
    const heading = add(
      box,
      "strong",
      [progress.phase || "准备推荐", progress.source]
        .filter(Boolean)
        .join(" · "),
    );
    heading.role = "status";
    add(box, "progress", "").ariaLabel = "正在收集推荐";
    const elapsed = Math.max(
      0,
      Math.floor(Date.now() / 1000 - (progress.started || Date.now() / 1000)),
    );
    add(
      box,
      "small",
      [
        progress.round ? `第 ${progress.round} 轮` : "",
        `检索 ${progress.searches || 0} 次`,
        `已读取 ${progress.pages || 0}/${progress.attempted || 0} 页`,
        `${elapsed} 秒`,
      ]
        .filter(Boolean)
        .join(" · "),
    );
    action(box, "停止生成", async (e) => {
      const button = e.currentTarget;
      button.disabled = true;
      try {
        await api("discovery/stop", {});
        await load();
      } finally {
        button.disabled = false;
      }
    }).disabled = !progress.running || !!progress.stopping;
    add(box, "small", "关闭面板后继续运行，回到动态或点子可查看进度。");
  }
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
    let value,
      error = "";
    try {
      value = await api("discovery");
    } catch (e) {
      // 推荐是附加内容，读取失败时不能向会话或收件箱追加错误消息。
      error =
        e.status === 404
          ? "当前后台缺少联网推荐接口，请重启灵儿服务后刷新页面。"
          : "暂时无法读取联网推荐，请稍后重试。";
    }
    if (id === version) {
      state = value;
      loadError = error;
      redraw();
      watchProgress();
    }
    return value;
  }
  function unavailable(host, message, retry) {
    add(host, "p", message, "discoveryHint").role = "status";
    action(host, "重试加载", retry);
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
      (state.enabled
        ? modes[state.content_mode] || "仅个人兴趣"
        : "联网推荐已暂停") +
      (state.last_run_at
        ? ` · 上次 ${stamp(state.last_run_at)}`
        : " · 尚未生成") +
      (state.next_run_at ? ` · 下次 ${stamp(state.next_run_at)}` : "");
    add(
      host,
      "small",
      `今日检索 ${state.usage.searches}/${state.daily_searches} 次 · ${state.usage.cost == null ? "费用以服务商账单为准" : `预估搜索费 ${state.usage.cost} 元`} · 每日上限 ${state.daily_cards} 张卡片`,
      "discoveryHint",
    );
    if (runError) add(host, "p", runError, "discoveryHint");
    if (running || state.progress?.running) {
      progressLine(host, state.progress || {});
      return;
    }
    if (state.last_status && state.last_status !== "完成")
      add(host, "small", state.last_status, "discoveryHint");
    if (controls && state.enabled) {
      async function refreshRecommendations(rescan = false) {
        if (
          running ||
          ((rescan || state.content_mode !== "news" || !quickReads.checked) && !(await askPermission(
            rescan ? "重新分析近期对话" : "刷新联网推荐",
            rescan
              ? "将重新向所选推荐模型发送最多 80 条经过筛选的近期发言，新主题经确认后才用于搜索。云端模型和第三方搜索可能计费。不会重读清空画像之前的发言。"
              : state.content_mode === "news"
                ? "仅访问公开订阅和原文，不读取聊天或调用模型。"
                : `使用${state.provider_label}。将经过筛选的近期发言和记忆（含已保存的近期总结）交给推荐模型处理，搜索只发送主题词和本地活动的确认城市。${state.content_mode === "mixed" ? "同时读取公开订阅。" : ""}云端模型与第三方搜索可能计费。`,
          )))
        )
          return;
        running = true;
        runError = "";
        state.progress = {};
        redraw();
        watchProgress();
        try {
          await api(rescan ? "discovery/run?rescan=true" : "discovery/run", {});
        } catch (err) {
          runError = friendlyError(err.message);
        } finally {
          running = false;
          await load();
        }
      }
      action(host, "立即刷新", () => refreshRecommendations());
      if (
        state.content_mode !== "news" &&
        !state.interests.length &&
        state.last_run_at
      )
        action(host, "重新分析近期对话", () => refreshRecommendations(true));
      action(host, "推荐设置", () => settings());
    } else action(host, "推荐设置", settings);
  }
  async function showCover(host, id) {
    try {
      const response = await fetch(`/api/discovery/cards/${id}/cover`, {
        headers: { "X-Linger": "1" },
      });
      if (!response.ok || !host.isConnected) return;
      const blob = await response.blob();
      if (!host.isConnected || blob.type !== "image/jpeg") return;
      const url = URL.createObjectURL(blob);
      const img = new Image();
      img.alt = "";
      img.className = "storyCover";
      img.src = url;
      try {
        await img.decode();
        if (host.isConnected) host.append(img);
      } finally {
        URL.revokeObjectURL(url);
      }
    } catch {
      /* 缺图或解码失败时保留纯文字排版。 */
    }
  }
  function card(parent, c) {
    const box = add(parent, "div", "", "discoveryCard");
    const head = add(box, "div", "", "storyByline");
    add(head, "strong", c.topic || (c.kind === "idea" ? "点子" : "动态"));
    const site = new URL(c.url).hostname.replace(/^www\./, "");
    add(head, "span", c.public_news ? c.provider : site);
    if (c.official) add(head, "span", "官方");
    if (c.published) add(head, "time", c.published).dateTime = c.published;
    const story = add(box, "div", "", "storyBody");
    const copy = add(story, "div", "", "storyCopy");
    const link = add(copy, "a", c.title, "storyTitle");
    link.href = c.url;
    link.target = "_blank";
    link.rel = "noopener noreferrer";
    link.title = "打开原文 · " + site;
    link.onclick = () =>
      api(`discovery/cards/${c.id}/open`, {}).catch(() => {});
    if (c.has_image) void showCover(story, c.id);
    if (c.topic === "实时热搜") {
      const ranking = add(copy, "div", "", "storyRanking");
      for (const row of c.summary.split(/\s+·\s+(?=第\d+名)/)) {
        const line = add(ranking, "div", "");
        const match = row.match(/^第(\d+)名\s+(.+)/);
        if (match) add(line, "b", match[1]);
        add(line, "span", match ? match[2] : row);
      }
    } else if (c.summary && c.summary !== c.title) {
      add(copy, "p", c.summary, "storySummary");
    }
    const meta = [];
    if (c.location) meta.push("地点：" + c.location);
    if (c.ticket_date) meta.push("开票日期：" + c.ticket_date);
    if (c.topic === "节气出行" && c.ends_at)
      meta.push("节气日期：" + c.ends_at);
    else if (c.starts_at || c.ends_at)
      meta.push(
        "活动时间：" + [c.starts_at, c.ends_at].filter(Boolean).join(" 至 "),
      );
    if (c.free) meta.push("价格：免费");
    else if (c.price) meta.push("价格：" + c.price);

    if (meta.length) add(box, "p", meta.join(" · "), "discoveryMeta");
    const foot = add(box, "div", "", "storyFoot");
    const src = add(foot, "details", "", "discoverySource");
    add(
      src,
      "summary",
      "推荐依据" +
        (c.sources?.length > 1 ? ` · ${c.sources.length} 个来源` : ""),
    );
    add(src, "p", c.reason, "discoveryReason");
    if (c.reason_quote && c.reason_quote !== c.topic)
      add(src, "blockquote", c.reason_quote);
    const extraLinks = c.sources?.length
      ? c.sources
      : [{ title: c.source_title, url: c.url }];
    for (const extra of extraLinks) {
      const a = add(src, "a", extra.title || extra.url);
      a.href = extra.url;
      a.target = "_blank";
      a.rel = "noopener noreferrer";
      a.onclick = link.onclick;
    }
    const source = add(foot, "a", "阅读原文 ↗", "storyOriginal");
    source.href = link.href;
    source.target = "_blank";
    source.rel = link.rel;
    source.onclick = link.onclick;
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
    if (c.public_news) {
      action(bar, "忽略这条", () => act("ignore"));
      return box;
    }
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
    if (!host.isConnected) return;
    if (loadError) {
      if (host._signature === loadError) return;
      host._signature = loadError;
      host.replaceChildren();
      unavailable(host, loadError, load);
      return;
    }
    if (!state) return;
    const kind = host.dataset.discovery;
    const signature = JSON.stringify([
      running,
      runError,
      state.progress,
      state.content_mode,
      state.interests.map((i) => [i.topic, i.status, i.manual]),
      state.provider,
      running || state.progress?.running ? Math.floor(Date.now() / 1000) : 0,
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
    const oldList = host.querySelector(".recommendationList");
    const expanded = oldList?.classList.contains("expanded");
    const scrollTop = oldList?.scrollTop || 0;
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
    if (
      !state.configured ||
      !state.enabled ||
      running ||
      state.progress?.running
    )
      return;
    if (state.content_mode === "news" && kind === "idea") {
      add(
        block,
        "p",
        "当前只收集公开资讯，请在动态查看。切换到兴趣与热点可生成联网点子。",
        "discoveryHint",
      );
      return;
    }
    if (!home) {
      const tags = add(block, "div", "", "interestTags");
      action(tags, "＋ 兴趣标签", () => editTags());
      for (const it of state.interests
        .filter(
          (i) =>
            i.status === "active" &&
            (state.content_mode !== "news" || i.manual),
        )
        .slice(0, 6))
        add(tags, "span", it.topic).title = it.manual
          ? `手动补充至 ${it.manual_until}`
          : "从日常对话或记忆提取";
    }
    const cards = home
      ? state.cards
      : state.cards.filter((c) => c.kind === kind);
    if (!cards.length) {
      if (state.content_mode === "personal" && !state.interests.length) {
        add(
          block,
          "p",
          "还没有可用于检索的个人兴趣。可直接关注一个主题，或在推荐设置中选择「兴趣与热点」。",
          "emptyState",
        );
        action(block, "关注主题", followTopic);
      } else if (!state.cards.length) {
        add(block, "p", "暂无符合条件的联网推荐。", "emptyState");
      } else {
        action(
          block,
          kind === "idea" ? "去动态查看推荐" : "去点子查看推荐",
          kind === "idea" ? daily.inbox : daily.ideas,
        );
      }
    }
    if (!cards.length) return;
    const toolbar = add(block, "div", "", "recommendationToolbar");
    add(toolbar, "strong", `共 ${cards.length} 条`);
    const list = add(block, "div", "", "recommendationList");
    list.setAttribute("role", "region");
    list.setAttribute("aria-label", "联网推荐列表");
    for (const c of cards) card(list, c);
    if (home && cards.length > 1) {
      list.tabIndex = 0;
      const toggle = action(toolbar, "展开全部", () => {
        const expanded = list.classList.toggle("expanded");
        toggle.ariaExpanded = String(expanded);
        toggle.textContent = expanded ? "收起列表" : "展开全部";
        if (!expanded) list.scrollTop = 0;
      });
      toggle.ariaExpanded = "false";
      if (expanded) toggle.click();
      list.scrollTop = scrollTop;
    }
  }
  function redraw() {
    for (const host of document.querySelectorAll("[data-discovery]"))
      draw(host);
  }
  function render(host, kind) {
    host.dataset.discovery = kind;
    draw(host);
    void load();
  }
  async function editTags() {
    modal("兴趣标签");
    const root = add(panel, "div", "", "tagEditor");
    const snapshot = await load();
    if (!snapshot || !root.isConnected) return;
    const form = add(root, "form", "");
    add(
      form,
      "p",
      "标签可选。优先推荐近期对话中的兴趣。手动标签补充关注 30 天，再次添加可续期，多个标签用逗号、顿号或换行分隔。每个标签 2 至 20 字。",
    );
    const input = field(form, "添加关注", "tags", "", "textarea");
    input.placeholder = "例如：观鸟、爵士乐、木工入门";
    input.rows = 2;
    add(
      form,
      "small",
      snapshot.content_mode === "news"
        ? "仅公开资讯模式只在本机匹配标签，不搜索关键词。"
        : "保存时不联网。下次刷新时，标签可用于检索，日常对话中提取的兴趣也会参与推荐。",
    );
    const report = add(form, "p", "");
    report.role = "status";
    submit(form, "保存标签", async ({ tags }) => {
      const values = [
        ...new Set(
          tags
            .split(/[,，、;；\n]+/)
            .map((v) => v.trim())
            .filter(Boolean),
        ),
      ];
      if (!values.length || values.length > 12) {
        report.textContent = "每次请填写 1 至 12 个标签。";
        return;
      }
      const data = await api("discovery/tags", { tags: values });
      input.value = "";
      report.textContent = "标签已保存，下次检索时生效。";
      paint(data);
      await load();
    });
    const local = add(root, "div", "");
    function paintLocal(items) {
      local.replaceChildren();
      if (!items.length) return;
      add(local, "h3", "近期对话 · 仅在本机使用");
      add(local, "small", "展开查看准备好的建议。移除会清理这个主题已有的本机候选，保留原话和联网设置。");
      for (const item of items) {
        const details = add(local, "details", "");
        add(details, "summary", `${item.topic} · 提到 ${item.mentions} 次`);
        add(details, "small", `会话 ${item.sid} · 消息 ${item.mid}${item.due ? " · " + item.due : ""}`);
        for (const choice of item.choices) add(details, "p", `${choice.kind} · ${choice.text}`);
        action(details, "移除本机候选", async () => {
          if (await confirmChange("移除本机候选", `清理「${item.topic}」已有的候选？`, "确认移除"))
            paintLocal(await api(`discovery/local-topics/${item.mid}/dismiss`, { topic: item.topic }));
        });
      }
    }
    paintLocal(await api("discovery/local-topics"));
    const list = add(root, "div", "");
    function paint(data) {
      list.replaceChildren();
      for (const [manual, label] of [
        [false, "从对话与记忆提取"],
        [true, "手动补充 · 30 天"],
      ]) {
        add(list, "h3", label);
        const group = add(list, "div", "", "interestTags");
        for (const it of data.interests.filter(
          (i) => Boolean(i.manual) === manual,
        )) {
          const chip = add(group, "span", it.topic);
          if (it.manual_until) chip.append(manual ? ` · ${it.manual_until} 到期` : " · 手动关注已到期");
          if (it.status !== "active")
            chip.append(
              ` · ${{ pending: "待确认", paused: "已暂停", inactive: "不活跃" }[it.status]}`,
            );
          if (manual)
            action(chip, "×", async () => {
              if (
                !(await confirmChange(
                  "删除兴趣标签",
                  `移除「${it.topic}」及关联推荐卡片，保留原始对话。`,
                  "确认移除",
                ))
              )
                return;
              paint(
                await api(`discovery/interests/${it.id}`, { action: "delete" }),
              );
              await load();
            }).ariaLabel = `移除 ${it.topic}`;
        }
        if (!group.childElementCount)
          add(
            group,
            "small",
            manual ? "尚未添加标签" : "暂时没有自动提取的兴趣",
          );
      }
    }
    paint(snapshot);
    action(root, "管理依据与暂停状态", settings);
    input.focus();
  }
  function followTopic() {
    modal("关注主题");
    const form = add(panel, "form", "");
    const topic = field(form, "公开主题词", "topic");
    topic.placeholder = "例如 Python、摄影、天文观测";
    topic.maxLength = 20;
    topic.minLength = 2;
    field(form, "主题类型", "kind", "domain", [
      ["domain", "兴趣领域"],
      ["entity", "产品或公开实体"],
      ["activity", "本地活动"],
      ["place", "本地地点"],
    ]);
    add(
      form,
      "p",
      "这里只保存关注主题，不会立即联网。下次检索会将主题词发给搜索服务，本地活动还需要在推荐设置中确认城市。",
    );
    submit(form, "确认关注", async (values) => {
      await api("discovery/interests", values);
      if (form.isConnected) dialog.close();
      await load();
    });
    topic.focus();
  }
  async function settings() {
    modal("联网推荐与兴趣画像", "settings/discovery");
    const wait = add(panel, "p", "正在读取推荐设置…");
    const state = await load();
    if (!wait.isConnected || !dialog.open) return;
    wait.remove();
    if (!state)
      return unavailable(panel, loadError || "联网推荐加载失败。", settings);
    add(panel, "h3", "搜索服务与定时");
    if (!state.configured) add(panel, "p", state.message, "discoveryOff");
    const f = add(panel, "form", "");
    const enabled = add(add(f, "label", "开启每日联网推荐"), "input");
    enabled.type = "checkbox";
    enabled.name = "enabled";
    enabled.checked = state.enabled;
    const mode = field(
      f,
      "推荐内容",
      "content_mode",
      state.content_mode,
      Object.entries(modes),
    );
    const provider = field(
      f,
      "兴趣搜索方式",
      "provider",
      state.provider || "auto",
      [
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
    cardsCap.max = 3;
    const searchCap = field(
      f,
      "每日检索上限（含订阅请求）",
      "daily_searches",
      state.daily_searches,
      "number",
    );
    searchCap.min = 0;
    searchCap.max = 100;
    const city = field(
      f,
      "确认城市（用于本地新闻和活动）",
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
    const model = field(
      f,
      "生成用模型",
      "model_provider",
      state.model_provider || "ollama",
      models,
    );
    const scope = add(f, "p", "", "discoveryHint");
    function explain() {
      const news = mode.value === "news";
      const selected = state.providers[provider.value];
      for (const el of [model, provider]) el.closest("label").hidden = news;
      model.required = !news;
      key.disabled = !selected?.needs_key;
      key.closest("label").hidden = news || key.disabled;
      key.placeholder =
        provider.value === state.provider && state.has_key
          ? "已保存，留空保留"
          : "请填写该服务的密钥";
      base.disabled = !selected?.needs_base;
      base.closest("label").hidden = news || base.disabled;
      const summary = [];
      if (mode.value !== "personal")
        summary.push(
          "按关注标签、近期热度、时效与确认城市筛选公开资讯。文章配图会从原文或其图片站点读取并缓存到本机。",
        );
      if (news)
        summary.push(
          "不读取聊天和记忆，不调用模型或搜索 API。保留原有兴趣搜索设置。",
        );
      else {
        summary.push(
          provider.value === "auto"
            ? "自动模式用 DuckDuckGo 网页搜索和 Bing 浏览器检索，最多三轮，无需搜索密钥。"
            : "兴趣检索只使用指定服务，每个主题一次。第三方服务可能收费。",
        );
        summary.push(
          "从最近七天发言和记忆（含已保存的近期总结）提取候选，确认后才检索。每天最多三张，服务可能计费。",
        );
      }
      summary.push(
        "每次检索或读取一个订阅源计一次，失败也计入每日上限。原文阅读单独统计。",
      );
      scope.textContent = summary.join("");
    }
    provider.onchange = () => {
      key.value = "";
      explain();
    };
    mode.onchange = () => {
      if (mode.value === "news") {
        provider.value = state.provider || "auto";
        base.value = state.searxng_url || "";
        key.value = "";
      }
      explain();
    };
    explain();
    submit(f, "保存设置", async (v) => {
      const body = {
        enabled: f.elements.enabled.checked,
        provider: v.provider,
        content_mode: v.content_mode,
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
      runError = "";
      if (f.isConnected) dialog.close();
      await load();
    });

    if (state.quality) {
      const feedback = add(panel, "section", "", "discoveryQuality");
      add(feedback, "h3", "近七天推荐反馈");
      for (const [key, label] of [["personal", "个人推荐"], ["news", "公开资讯"]]) {
        const q = state.quality[key];
        const row = add(feedback, "div", "", "row");
        add(row, "strong", `${label} · ${q.published} 张`);
        if (!q.published) {
          add(row, "small", "这七天没有发布卡片，暂无比率。");
          continue;
        }
        add(row, "p", `打开 ${q.opened} · 收藏 ${q.saved} · 设过提醒 ${q.reminded}`);
        add(row, "p", `采纳 ${q.adopted} 张（${q.adoption_rate}%） · 忽略 ${q.ignored} 张`);
        if (key === "personal") {
          add(row, "p", `不感兴趣 ${q.rejected} 张（${q.rejection_rate}%） · 暂停主题 ${q.paused} 次`);
        }
      }
      add(feedback, "small", "按近七天发布的卡片统计。收藏或设过提醒计为采纳，同一张只计一次，直接负反馈优先。打开含展开聊聊，未打开不算负反馈。", "discoveryHint");
    }
    add(panel, "h3", "兴趣画像（仅存本地）");
    action(panel, "管理兴趣标签", editTags);
    action(panel, "关注主题", followTopic);
    add(
      panel,
      "p",
      `今日检索 ${state.usage.searches}/${state.daily_searches} 次 · 今日卡片上限 ${state.daily_cards}`,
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
      if (it.feedback) {
        add(row, "small", `近七天反馈对排序的影响 ${it.feedback > 0 ? "+" : ""}${it.feedback} 分，随时间减弱。`);
      }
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
