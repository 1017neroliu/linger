// 首页、伙伴栏与收件箱共享同一份服务端快照。
const daily = (() => {
  let today,
    version = 0,
    latest = new Set(),
    showAll = false,
    startedAt,
    modelName,
    failed = false,
    loading = false,
    generation,
    ideaStatus = "",
    previous = "",
    drawer = $("#inboxView");
  const ideaGlyphs = ["compass", "calendar", "book", "route", "mail", "leaf"];
  function ideaGlyphFor(c) {
    const text = String(c.key || c.title || "");
    let hash = 0;
    for (let i = 0; i < text.length; i++)
      hash = (hash * 31 + text.charCodeAt(i)) % 997;
    return ideaGlyphs[hash % ideaGlyphs.length];
  }
  const stamp = (t) =>
    new Date(t * 1000).toLocaleString("zh-CN", {
      month: "short",
      day: "numeric",
      hour: "2-digit",
      minute: "2-digit",
    });
  async function sync() {
    const id = ++version;
    const value = await api("today");
    if (id !== version) return;
    const due = today?.next_later && today.next_later * 1000 <= Date.now();
    today = value;
    if (!drawer.hidden) drawer.querySelector(".inboxList")?.updateCounts?.(due);
    const signature = JSON.stringify([
      today,
      provider.value,
      new Date().toDateString(),
    ]);
    if (signature === previous) return discovery.load();
    previous = signature;
    render();
  }

  function elapsed() {
    const seconds = Math.floor((performance.now() - startedAt) / 1000);
    return `已等待 ${seconds} 秒`;
  }
  function ideas() {
    workspace.drawer("ideas");
    drawer.replaceChildren();
    const top = add(drawer, "div", "", "feedHead");
    add(top, "strong", "点子");
    action(top, "关闭", workspace.close);
    if (!today) return add(drawer, "p", "正在读取点子…", "allIdeas");
    const panel = add(drawer, "div", "", "ideaGeneration");
    const heading = add(panel, "div", "", "ideaGenerationHead");
    const title = loading ? "正在生成点子…" : failed ? "生成未完成" : "根据记忆生成点子";
    add(heading, "strong", title).prepend(lineIcon("ideas"));
    if (loading) {
      action(heading, "取消生成", () => generation.abort());
      const progress = add(panel, "progress", "");
      progress.ariaLabel = "正在生成点子";
      const info = add(panel, "div", "", "ideaGenerationInfo");
      add(info, "span", modelName);
      add(info, "span", elapsed(), "ideaElapsed");
      add(panel, "small", "可以先关闭面板，稍后回到点子查看。刷新网页会中断等待。");
    } else if (today.ideas.length) {
      action(heading, failed ? "重新生成" : "生成新点子", generate, true);
    }
    const status = add(panel, "p", "");
    status.role = "status";
    status.textContent = loading ? "正在等待模型返回行动建议。" : ideaStatus ||
      (today.ideas.length ? "从目标、偏好和未完成的对话里，挑出可以着手做的事。" : "先记录一个目标或偏好，作为生成点子的依据。");
    if (!loading && !today.ideas.length) {
      action(panel, "添加目标", () => desk("目标"));
      action(panel, "记录偏好", () => openNotes());
    }
    const content = add(drawer, "div", "", "allIdeas");
    const cards = today.ideas.filter(c => c.generated).sort(
      (a, b) => Number(latest.has(b.key)) - Number(latest.has(a.key)),
    );
    if (!cards.length && !loading)
      add(content, "p", "还没有保存的点子", "emptyState").prepend(lineIcon("ideas"));
    if (cards.length) {
      add(content, "strong", `${loading ? "已有点子" : "我的点子"} · ${cards.length}`, "ideaSectionTitle");
      for (const c of showAll ? cards : cards.slice(0, 3)) idea(content, c);
      if (cards.length > 3)
        action(content, showAll ? "收起更多点子" : `查看其余 ${cards.length - 3} 条点子`, () => {
          showAll = !showAll;
          ideas();
        });
    }
    discovery.render(add(drawer, "div", "", "discoveryHost"), "idea");
    const clues = today.ideas.filter(c => !c.generated);
    if (clues.length) {
      const sources = add(drawer, "details", "", "ideaClues");
      add(sources, "summary", `可用的记忆线索 · ${clues.length}`);
      for (const c of clues) {
        const row = card(sources, c.label, c.text);
        if (c.sid) action(row, "继续", () => openRelated(c.sid));
        action(row, "稍后", async () => {
          await api("ideas/feedback", { key: c.key, choice: "later" });
          await sync();
        });
      }
    }
  }
  function render() {
    if (!today) return;
    if (!drawer.hidden && drawer.querySelector(".allIdeas")) ideas();
    $("#inboxCount").textContent = today.unread || "";
    $("#dailyToggle").firstChild.textContent = today.unread
      ? `今日概览 · ${today.unread} 条待处理` : "今日概览";
    const area = $("#examples"),
      rail = $("#today");
    area.replaceChildren();
    rail.replaceChildren();
    const cards = today.ideas;
    const featured = cards.find(c => c.generated && latest.has(c.key)) || cards.find(c => c.generated);
    const goal = today.goals[0];
    const lead = cards.find(
      (c) => !c.generated && c.sid && c.sid !== goal?.sid,
    );
    const pending = today.reminders.filter((r) => r.status !== "完成");
    const date = new Date().toLocaleDateString("zh-CN", {
      month: "long",
      day: "numeric",
      weekday: "short",
    });
    discoveryHome();
    const summary = add(area, "div", "", "dailyText");
    add(summary, "strong", "今日摘要 · " + date);
    const welcome = $("#intro .welcome");
    welcome?.querySelector(".indexWarning")?.remove();
    if (today.index_error) {
      for (const host of [welcome, summary, rail].filter(Boolean)) {
        add(host, "p", today.index_error + " · 请在模型用途页核对索引状态", "indexWarning").role = "alert";
      }
    }
    if(today.memory_failed)add(summary,"p",`有 ${today.memory_failed} 条记忆提取失败，请在整理记忆或检索记忆中核对。`,"error");
    if(today.missing_tools?.length)add(summary,"p","核心工具缺失 · "+today.missing_tools.join("、"),"error").role="alert";
    action(summary, `${today.unread} 条待处理动态`, inbox);
    add(
      summary,
      "p",
      `${today.goals.length} 个进行中的目标 · ${pending.length} 个待提醒事项`,
    );
    add(rail, "strong", date);
    for (const target of [summary, rail]) {
      if (goal) {
        action(target, "进行中 · " + goal.title, () => openRelated(goal.sid));
        add(target, "p", "下一步 · " + goal.step);
      } else action(target, "添加目标", () => desk("目标"));
      if (!today.reminders.length) add(target, "p", "今天暂无提醒");
      for (const r of [
        ...pending,
        ...today.reminders.filter((r) => r.status === "完成"),
      ].slice(0, 2))
        add(
          target,
          "p",
          stamp(r.due) +
            " · " +
            r.text +
            (r.status === "完成" ? "（已提醒）" : ""),
        );
      if (today.goals.length > 1)
        action(target, "全部目标", () => desk("目标"));
      if (today.reminders.length > 2) action(target, "所有提醒", tasks);
    }
    action(
      rail,
      `${today.unread} 条待处理动态${today.unread > today.pending_items.length ? " · 显示最近两条" : ""}`,
      inbox,
    );
    for (const entry of today.pending_items)
      action(rail, "待处理 · " + entry.title, () => inbox(entry.id));
    if (today.focus) focusCard(area,today.focus,false);
    const head = add(area, "div", "", "feedHead");
    add(head, "strong", "今天的点子");
    if (cards.length)
      action(
        head,
        loading ? "取消生成" : featured ? "换一批" : "生成建议",
        loading ? () => generation.abort() : generate,
      );
    action(head, loading ? "查看生成进度" : "全部点子", ideas);
    if (loading) {
      const progress = add(area, "progress", "", "ideaHomeProgress");
      progress.ariaLabel = "正在生成点子";
    }
    for (const target of [area, rail]) {
      if (featured) idea(target, featured, target === rail);
      else {
        const box = add(target, "div", "", "idea compact");
        const source = cards[0];
        add(box, "small", source?.label || "从一件小事开始");
        add(box, "strong", source?.text || "把今天最重要的事记下来");
        if (source?.sid) action(box, "继续对话", () => openRelated(source.sid));
        else
          action(box, source ? "聊聊这件事" : "记录偏好", () => {
            if (!source) return openNotes();
            if (input.value.trim())
              return warn(Error("请先发送或清空输入框中的草稿"));
            portrait.uncover();
            input.value = source.text;
            input.focus();
          });
        if (target === rail && source) action(box, "生成建议", generate);
      }
    }
    const todo = add(area, "div", "", "sourceList");
    add(todo, "strong", "未完成事项");
    if (lead && (featured || lead !== cards[0]))
      action(todo, lead.text, () => openRelated(lead.sid));
    else if (today.pending_items.length)
      action(todo, today.pending_items[0].title, () => inbox(today.pending_items[0].id));
    else if (goal) action(todo, goal.step, () => openRelated(goal.sid));
    else if (pending.length) action(todo, pending[0].text, tasks);
    else if (lead) action(todo, "继续上次的对话", () => openRelated(lead.sid));
    else add(todo, "span", "暂时没有待办");
    action(todo, "提醒与巡检", plan);
  }
  function discoveryHome() {
    const host = $("#examples");
    if (!host) return;
    const box = add(host, "div", "", "discoveryHome");
    discovery.render(box, "home");
  }
  function idea(parent, c, compact = false) {
    const box = add(parent, "div", "", compact ? "idea compact" : "idea");
    add(box, "small", latest.has(c.key) && !loading ? "本次生成" : "为你推荐");
    add(box, "strong", c.title);
    add(box, "p", c.value);
    if (parent.classList.contains("allIdeas")) {
      const glyph = add(box, "span", "", "ideaGlyph");
      glyph.append(lineIcon(ideaGlyphFor(c)));
    }
    const why = add(box, "details", "");
    add(why, "summary", "为什么推荐给我");
    add(why, "p", c.label + " · " + c.text);
    add(
      box,
      "small",
      `约 ${c.minutes} 分钟 · ${providerKind() === "openai" ? "按模型用量计费，金额未知" : providerKind() === "offline" ? "需切换模型" : "本机模型，无云端费用"}`,
    );
    const bar = add(box, "div", "", "ideaActions");
    async function feedback(choice) {
      await api("ideas/feedback", { key: c.key, choice });
      await sync();
    }
    action(
      bar,
      "开始",
      async () => {
        if (controller || input.value.trim() || pendingFiles.length || uploading)
          return warn(Error("请先完成对话或处理输入框的草稿"));
        const selected = provider.value;
        if (providerKind(selected) === "offline") {
          workspace.close();
          $("#progress").textContent = "请先在顶部选择在线或本机模型";
          return;
        }
        if (
          !(await askPermission(
            "开始这件事",
            `${c.title} · ${c.value}\n${c.label} · ${c.text}\n新对话会将以上任务、依据和常规记忆发送给 ${service()}，可能产生费用。`,
          ))
        )
          return;
        await openSession(0);
        portrait.dismiss();
        provider.value = selected;
        mode();
        const text = `一起开始「${c.title}」。${c.value}\n依据：${c.text}`;
        const run = sendChat(text);
        await run;
        if (
          sid &&
          log.querySelector(".assistant:not(.partial),.decisionCard") &&
          !log.querySelector(".error")
        )
          await feedback("start");
      },
      true,
    );
    action(bar, "稍后再说", () => feedback("later")).title = "一小时后再显示";
    action(bar, "不感兴趣", () => feedback("reject")).title =
      "七天内不推荐同类点子";
    if (compact && !loading) action(bar, "换一批", generate);
  }
  async function generate() {
    if (loading || !today) return;
    if (!today.ideas.length) return ideas();
    if (providerKind() === "offline" || simulate) {
      failed = false;
      ideaStatus = simulate ? "请在模型设置中关闭模拟断网，再生成点子。" : "请先在顶部选择本机或云端模型，再生成点子。";
      ideas();
      drawer.scrollTop = 0;
      return;
    }
    const p = provider.value;
    $("#progress").textContent = "";
    if (
      !(await askPermission(
        "生成新点子",
        `将最多 40 条记忆、目标、关系、日记和未完成对话摘录、已有标题、日期及近期反馈主题发送给 ${service()}。预计 1 次生成请求，连接异常可能重试。${providerKind(p) === "openai" ? "按实际用量计费，预计金额未知。" : "本机模型，无云端费用。"}仅授权本次生成。`,
      ))
    )
      return;
    generation = new AbortController();
    startedAt = performance.now();
    modelName = serviceName(p);
    failed = false;
    ideaStatus = "";
    loading = true;
    render();
    if (drawer.hidden || !drawer.querySelector(".allIdeas")) ideas();
    drawer.scrollTop = 0;
    const timer = setInterval(() => {
      const clock = drawer.querySelector(".ideaElapsed");
      if (clock) clock.textContent = elapsed();
    }, 1000);
    try {
      const result = await api(
        "ideas/generate",
        {
          consent: true,
          provider: p,
        },
        false,
        generation.signal,
      );
      latest = new Set(result.keys);
      showAll = false;
      ideaStatus = result.count
        ? `已生成 ${result.count} 条点子，排在列表最前面。`
        : "这次没有新的建议。可以补充目标或偏好后再试。";
      try {
        await sync();
      } catch {
        ideaStatus = "生成已结束，暂时无法读取结果。请检查本机服务并刷新页面。";
      }
    } catch (e) {
      failed = e.name !== "AbortError";
      ideaStatus = failed ? friendlyError(e.message) : "已停止等待，已发出的请求仍可能计费。";
    } finally {
      clearInterval(timer);
      if (drawer.hidden) $("#hint").textContent = ideaStatus;
      loading = false;
      render();
    }
  }
  function plan() {
    if (controller) return;
    $("#hide").click();
    portrait.dismiss();
    input.placeholder = "告诉我何时提醒你，或定期检查哪个公开网页…";
    input.focus();
    $("#progress").textContent =
      providerKind() === "offline"
        ? "自由描述需要先选择模型，也可从任务中心手动创建。"
        : "直接描述安排，确认计划后才会创建。";
  }
  async function openRelated(id) {
    if (controller || input.value.trim() || pendingFiles.length || uploading)
      return warn(Error("请先处理当前输入或等待任务结束"));
    workspace.close();
    $("#hide").click();
    await openSession(id);
  }
  async function inbox(target) {
    $("#hide").click();
    $("#inboxHint").hidden = true;
    $("#orb").classList.remove("unread");
    workspace.drawer("activity");
    drawer.replaceChildren();
    const top = add(drawer, "div", "", "feedHead");
    add(top, "strong", "动态 · 收件箱");
    action(top, "通知节奏", rhythm);
    action(top, "关闭", workspace.close);
    const links = add(drawer, "div", "", "switches");
    for (const tab of tabs) action(links, tab, () => desk(tab));
    action(links, "任务中心", tasks);
    const reviewBox = add(drawer, "div", "", "sourceReviews");
    if (data?.features?.includes("source_reviews")) showReviews(reviewBox).catch(warn);
    const disc = add(drawer, "div", "", "discoveryHost");
    discovery.render(disc, "dynamic");
    const filters = add(drawer, "div", "", "inboxFilters");
    const notice = add(drawer, "div", "", "inboxNotice");
    notice.role = "status";
    const list = add(drawer, "div", "", "inboxList");
    const labels = { unread: "未读", read: "已读", later: "稍后" };
    const buttons = {};
    let folder, revision = 0;
    for (const [key, label] of Object.entries(labels)) {
      buttons[key] = action(filters, label, () => {
        notice.textContent = "";
        show(key);
      });
    }
    function counts(due) {
      if (!today) return;
      const values = { unread: today.unread, read: today.read_count, later: today.later_count };
      for (const [key, label] of Object.entries(labels)) {
        buttons[key].textContent = `${label} ${values[key]}`;
        buttons[key].ariaPressed = String(key === folder);
      }
      if (due && folder !== "read") {
        notice.textContent = "稍后处理的动态已到时间，已移回未读。";
        show(folder);
      }
    }
    function empty() {
      if (!list.childElementCount)
        add(list, "p", {
          unread: "没有未读动态。已处理的消息可在「已读」中查看。",
          read: "暂无已读动态。",
          later: "暂无稍后事项。选择「稍后处理」后，动态会在一小时后回到未读。",
        }[folder], "emptyState").prepend(lineIcon("inbox"));
    }
    async function show(key, before = 0) {
      const id = ++revision;
      folder = key;
      counts(false);
      if (!before) list.replaceChildren();
      const wait = add(list, "p", "正在读取动态…", "emptyState loading");
      const rows = await api(`activity?folder=${key}&before=${before}`).finally(() => wait.remove());
      if (id !== revision || !list.isConnected) return;
      for (const row of rows) entry(row, key);
      if (rows.length === 50) {
        const more = action(list, "加载更早动态", () => {
          more.remove();
          show(key, rows.at(-1).id);
        });
      }
      empty();
    }
    function entry(r, key) {
      const box = add(list, "div", "", "entry");
      const meta = add(box, "small", "");
      const main = action(box, r.title || r.kind || "查看动态", toggleDetails);
      main.className = "entryTitle";
      const details = add(box, "div", "", "entryDetails");
      details.hidden = true;
      details.id = `activity-detail-${r.id}`;
      const bar = add(box, "div", "", "ideaActions");
      const view = action(bar, "查看详情", toggleDetails);
      for (const button of [main, view]) button.setAttribute("aria-controls", details.id);
      const toggle = action(bar, "", () => move(r.seen ? "unread" : "read"));
      const defer = action(bar, key === "later" ? "移回未读" : "稍后处理", () =>
        move(key === "later" ? "unread" : "later"));
      if (key !== "later") defer.title = "移到稍后，一小时后自动回到未读";
      box.onclick = (e) => {
        if (!e.target.closest("button, a, .entryDetails") && !window.getSelection()?.toString())
          toggleDetails();
      };
      function paint() {
        const status = key === "later" ? `稍后 · ${stamp(r.later)} 回到未读` : r.seen ? "已读" : "未读";
        box.classList.toggle("unread", !r.seen && key !== "later");
        meta.textContent = `${status} · ${r.kind} · ${new Date(r.stamp).toLocaleString()}`;
        toggle.textContent = r.seen ? "标为未读" : "标为已读";
        view.textContent = details.hidden ? "查看详情" : "收起详情";
        main.ariaExpanded = view.ariaExpanded = String(!details.hidden);
      }
      function remove() {
        box.remove();
        empty();
      }
      async function request(op) {
        if (box.inert) return;
        box.inert = true;
        try {
          const path = `activity/${r.id}`;
          return op ? await api(`${path}/${op}`, {}) : await api(path);
        } catch (error) {
          notice.textContent = friendlyError(error.message);
        } finally {
          box.inert = false;
        }
      }
      async function move(op) {
        const item = await request(op);
        if (!item) return;
        if (box.isConnected) {
          notice.textContent = op === "later" ? `已移到「稍后」，${stamp(item.later)} 自动回到未读。` :
            op === "read" ? "已移到「已读」，可随时查看详情。" : "已移回「未读」。";
          if (op === key) { details.hidden = true; paint(); }
          else remove();
        }
        await sync();
      }
      async function toggleDetails() {
        if (!details.hidden) {
          details.hidden = true;
          if (key === "unread" && r.seen) remove();
          else paint();
          return;
        }
        if (!details.childElementCount) {
          const item = await request(key === "unread" ? "open" : null);
          if (!item) return;
          if (!box.isConnected) return sync();
          r.seen = item.seen;
          renderDetail(details, item);
        }
        details.hidden = false;
        paint();
        if (key === "unread") {
          notice.textContent = "已自动标为已读，收起后可在「已读」中查看。";
          await sync();
        }
      }
      paint();
      if (r.id === target) {
        target = null;
        box.scrollIntoView({ block: "nearest" });
        toggleDetails();
      }
    }
    await sync();
    if (!list.isConnected) return;
    list.updateCounts = counts;
    await show(today?.unread ? "unread" : today?.later_count ? "later" : today?.read_count ? "read" : "unread");
  }
  function renderDetail(details, item) {
    const body = add(details, "div", "", "entryBody");
    const content = item.content?.trim() || "这条动态没有附加正文。";
    if (!watchMessage(body, content)) renderMarkdown(body, content);
    if (item.draft)
      action(details, "查看产物", () => {
        workspace.close();
        showDraft(item.draft);
      });
    if (item.design)
      action(details, "查看候选或重试", () => {
        if (controller) return;
        workspace.close();
        chatLook.begin(false, item.design);
      });
    if (
      item.design &&
      item.image_task &&
      /^形象设计(失败|超时|已取消)/.test(item.title)
    ) {
      const status = add(
        details,
        "small",
        "按原任务重新调用 Cloudflare，点击即同意发送原描述或参考主图，可能计费。",
      );
      status.role = "status";
      action(details, "重试生成", (e) =>
        chatLook.retryTask(item.design, e.currentTarget, status),
      );
    }
    if (!item.design && item.sid)
      action(details, "关联对话", () => openRelated(item.sid));
    else if (item.kind === "点子生成失败")
      action(details, "重试生成", () => {
        workspace.close();
        generate();
      });
    else if (!item.design) action(details, "查看点子", ideas);
    if (item.job)
      action(details, "重新执行", async () => {
        const j = (await api("jobs")).find((j) => j.id === item.job);
        if (!j || j.runs !== item.runs)
          return alert("任务已有后续执行，请查看任务中心最新状态");
        if (
          !confirm(
            `重新执行「${j.text}」？${j.kind === "agent" ? "将再次发送任务内容给模型，可能计费。" : j.kind === "watch" ? "可能重新访问原网页。" : ""}`,
          )
        )
          return;
        await api(`jobs/${j.id}/again`, { runs: j.runs });
        workspace.close();
        tasks();
      });
  }
  function rhythm() {
    if (!today) return;
    const r = today.rhythm;
    modal("通知节奏");
    if (r.summary) add(panel, "p", r.summary);
    if (r.reducedUntil) {
      add(panel, "p", `临时调整至 ${r.reducedUntil}（服务当地时间）。主动摘要每天最多一次，工作日 09:00–18:00 只提示定时提醒。下方为基础设置，关闭和静默始终优先。说“恢复通知节奏”可提前结束。`);
    }
    const f = add(panel, "form", "");
    for (const [key, label] of [
      ["start", "静默开始（小时）"],
      ["end", "静默结束（小时）"],
      ["cap", "每日摘要上限"],
    ]) {
      const el = field(f, label, key, r[key], "number");
      el.min = 0;
      el.max = key === "cap" ? 30 : 23;
    }
    add(
      f,
      "p",
      "起止相同表示不静默。上限为 0 时只保留收件箱。五分钟内的更新合并提醒。",
    );
    submit(f, "保存", async (values) => {
      await api("rhythm", values);
      dialog.close();
      await sync();
    });
  }
  $("#ideas").onclick = ideas;
  $("#inbox").onclick = inbox;
  $("#inboxHint").onclick = inbox;
  return {
    sync,
    render,
    inbox,
    ideas,
    rhythm,
    plan,
    close: () => {
      if (!drawer.hidden) workspace.close();
    },
  };
})();
function askPermission(title, detail) {
  return new Promise((resolve) => {
    modal(title);
    add(panel, "p", detail, "impact");
    add(panel, "small", "60 秒内未批准将取消");
    let accepted = false;
    const timer = setTimeout(() => dialog.close(), 60000);
    dialog.addEventListener(
      "close",
      () => {
        clearTimeout(timer);
        resolve(accepted);
      },
      { once: true },
    );
    action(panel, "取消", () => dialog.close());
    action(
      panel,
      "批准一次",
      () => {
        accepted = true;
        dialog.close();
      },
      true,
    );
  });
}
function decisionCard(c, enabled = true) {
  const box = add(log, "div", "", "assistant decisionCard");
  box.dataset.name = $("#brandName").textContent;
  add(box, "strong", c.question);
  const items = add(box, "div", "", "ideaActions");
  function reply(text) {
    if (controller || !enabled || items.inert) return;
    if (input.value.trim()) return warn(Error("请先处理输入框的草稿"));
    items.inert = true;
    for (const el of items.querySelectorAll("button,input")) {
      el.disabled = true;
      el.title = "这轮选择已结束";
    }
    portrait.dismiss();
    return sendChat(text);
  }
  if (c.kind === "range") {
    const output = add(items, "output", "");
    const range = add(items, "input", "");
    range.type = "range";
    range.min = c.low;
    range.max = c.high;
    range.step = c.step;
    range.value = c.value;
    range.ariaLabel = c.question;
    range.oninput = () => (output.textContent = range.value + c.unit);
    range.oninput();
    action(items, "发送选择", () => reply(output.textContent), true);
  } else if (c.kind === "multiple") {
    for (const text of c.options) {
      const l = add(items, "label", "");
      const i = add(l, "input", "");
      i.type = "checkbox";
      i.value = text;
      l.append(text);
    }
    action(
      items,
      "发送选择",
      () => {
        const values = [...items.querySelectorAll(":checked")].map(
          (el) => el.value,
        );
        if (values.length) reply(values.join("、"));
        else if (!items.querySelector("small"))
          add(items, "small", "请至少选择一项").role = "status";
      },
      true,
    );
  } else
    for (const text of c.kind === "confirm" ? ["确认", "取消"] : c.options)
      action(items, text, () => reply(text));
  if (!enabled) {
    add(box, "small", "这轮选择已结束");
    items.inert = true;
    for (const el of items.querySelectorAll("button,input")) {
      el.disabled = true;
      el.title = "这轮选择已结束";
    }
  } else add(box, "small", "也可以直接输入你的回答");
  return box;
}
let archiveMode = false;
async function manageSessions(ids, action, title) {
  if (controller) throw Error("请等待当前回答结束");
  await api("sessions/manage", { ids, action, title });
  await refresh();
  if (
    ids.includes(sid) &&
    ["archive", "clear-tests", "restore"].includes(action)
  )
    await openSession(0);
}
let foundSessions = new Set(),
  searchTimer;
$("#searchSessions").oninput = () => {
  const q = $("#searchSessions").value.trim();
  foundSessions.clear();
  list();
  clearTimeout(searchTimer);
  if (q)
    searchTimer = setTimeout(async () => {
      const ids = await api("sessions/search?q=" + encodeURIComponent(q));
      if (q === $("#searchSessions").value.trim()) {
        foundSessions = new Set(ids);
        list();
      }
    }, 180);
};
$("#archives").onclick = () => {
  archiveMode = !archiveMode;
  $("#archives").textContent = archiveMode ? "返回最近" : "已归档";
  list();
};
$("#cleanTests").onclick = () => {
  if (controller) return alert("请等待当前回答结束");
  const items = data.sessions.filter((s) => !s.archived);
  if (!items.length) return alert("没有可归档的对话");
  modal("批量归档对话");
  add(panel, "p", "勾选要移入已归档的对话，原文保留，可随时恢复。");
  const choices = add(panel, "div", "", "archiveChoices");
  for (const item of items) {
    const label = add(choices, "label", "");
    const check = add(label, "input", "");
    check.type = "checkbox";
    check.value = item.id;
    label.append(sessionLabel(item));
  }
  const tests = items.filter((item) =>
    /^\[(?:acceptance-test|test)\]/i.test(item.title),
  );
  let filterTests;
  if (tests.length)
    choices.before(
      (filterTests = action(
        panel,
        `仅选测试对话（${tests.length}）`,
        () => {
          for (const box of choices.querySelectorAll("input"))
            box.checked = tests.some((s) => s.id === Number(box.value));
          updateSelection();
        },
        false,
      )),
    );
  const note = add(panel, "p", "", "archiveStatus");
  note.role = "status";
  const confirmRow = add(panel, "div", "");
  confirmRow.hidden = true;
  let ids = [];
  const button = action(
    panel,
    "归档所选",
    () => {
      ids = Array.from(choices.querySelectorAll("input:checked"), (el) =>
        Number(el.value),
      );
      if (!ids.length) {
        note.textContent = "请先勾选对话";
        return;
      }
      choices.inert = true;
      if (filterTests) filterTests.hidden = true;
      button.hidden = true;
      confirmRow.hidden = false;
      note.textContent = `确认归档 ${ids.length} 条对话？原文保留，可从已归档恢复。`;
    },
    true,
  );
  function updateSelection() {
    button.disabled = !choices.querySelector("input:checked");
    button.title = button.disabled ? "请先勾选对话" : "";
    note.textContent = button.title;
  }
  choices.onchange = updateSelection;
  updateSelection();
  const cancel = action(confirmRow, "取消", () => {
    choices.inert = false;
    if (filterTests) filterTests.hidden = false;
    button.hidden = false;
    confirmRow.hidden = true;
    note.textContent = "已取消，没有归档任何对话。";
  });
  const approve = action(
    confirmRow,
    "确认归档",
    async () => {
      if (approve.disabled) return;
      approve.disabled = cancel.disabled = true;
      note.textContent = "正在归档…";
      try {
        await manageSessions(ids, "archive");
        confirmRow.hidden = choices.hidden = true;
        note.textContent = `已归档 ${ids.length} 条对话，可从已归档恢复。`;
        action(panel, "完成", () => dialog.close());
      } catch (e) {
        note.textContent = friendlyError(e.message);
        approve.disabled = cancel.disabled = false;
      }
    },
    true,
  );
};
function optionsFor(s) {
  modal("管理对话");
  const f = add(panel, "form", "");
  field(f, "对话名称", "title", sessionLabel(s)).maxLength = 80;
  submit(f, "重命名", async (v) => {
    await manageSessions([s.id], "rename", v.title);
    dialog.close();
  });
  for (const [label, op] of [
    [s.pinned ? "取消置顶" : "置顶", s.pinned ? "unpin" : "pin"],
    [s.archived ? "恢复" : "归档", s.archived ? "restore" : "archive"],
  ])
    action(panel, label, async () => {
      await manageSessions([s.id], op);
      dialog.close();
    });
}
function describeCron(expr = "") {
  const [minute, hour, day, month, week] = expr.split(" ");
  if (
    day === "*" &&
    month === "*" &&
    /^\d+$/.test(minute) &&
    /^[\d,]+$/.test(hour) &&
    /^(\*|1-5|[0-7])$/.test(week)
  )
    return (
      (week === "*"
        ? "每天"
        : week === "1-5"
          ? "工作日"
          : "每周" + "日一二三四五六日"[week]) +
      " " +
      hour
        .split(",")
        .map((h) => h.padStart(2, "0") + ":" + minute.padStart(2, "0"))
        .join("、")
    );
  return "自定义重复计划";
}
function sideBySide(d, body) {
  dialog.close();
  const pane = $("#sideDraft");
  pane.hidden = false;
  pane.replaceChildren();
  const top = add(pane, "div", "", "feedHead");
  add(top, "strong", d.title);
  action(top, "关闭", () => (pane.hidden = true));
  const preview = add(pane, "div", "", "preview");
  renderArtifact(preview, body);
}
window.addEventListener("message", (e) => {
  if (e.data?.kind !== "diagram-height" || !Number.isFinite(e.data.height))
    return;
  for (const f of document.querySelectorAll("iframe.diagram"))
    if (f.contentWindow === e.source)
      f.style.height =
        Math.max(48, Math.min(650, Math.ceil(e.data.height) + 8)) + "px";
});
function openDiagramViewer(source) {
  let viewer = document.querySelector("#diagramViewer");
  if (!viewer) {
    viewer = document.createElement("dialog");
    viewer.id = "diagramViewer";
    viewer.className = "diagramViewer";
    viewer.innerHTML = `
      <div class="diagramViewerHead">
        <strong>流程图</strong>
        <div class="diagramViewerActions">
          <button type="button" data-diagram-action="zoom-out" aria-label="缩小">−</button>
          <output data-diagram-zoom>100%</output>
          <button type="button" data-diagram-action="zoom-in" aria-label="放大">＋</button>
          <button type="button" data-diagram-action="fit">适应窗口</button>
          <button type="button" data-diagram-action="close">关闭</button>
        </div>
      </div>
      <div class="diagramViewerStage" tabindex="0" aria-label="流程图查看区域">
        <iframe class="diagramViewerFrame" title="放大的流程图" sandbox="allow-scripts"></iframe>
      </div>`;
    document.body.append(viewer);
    const stage = viewer.querySelector(".diagramViewerStage");
    const frame = viewer.querySelector(".diagramViewerFrame");
    let scale = 1;
    let x = 0;
    let y = 0;
    let pointer;
    const paint = () => {
      frame.style.transform = `translate(${x}px, ${y}px) scale(${scale})`;
      viewer.querySelector("[data-diagram-zoom]").value = `${Math.round(scale * 100)}%`;
      viewer.querySelector("[data-diagram-zoom]").textContent = `${Math.round(scale * 100)}%`;
    };
    const reset = () => {
      scale = 1;
      x = 0;
      y = 0;
      paint();
    };
    const zoom = (amount) => {
      scale = Math.min(4, Math.max(0.5, scale + amount));
      paint();
    };
    viewer.addEventListener("click", (event) => {
      const actionName = event.target.closest("[data-diagram-action]")?.dataset.diagramAction;
      if (actionName === "close") viewer.close();
      if (actionName === "fit") reset();
      if (actionName === "zoom-in") zoom(0.25);
      if (actionName === "zoom-out") zoom(-0.25);
    });
    stage.addEventListener("pointerdown", (event) => {
      pointer = { id: event.pointerId, x: event.clientX, y: event.clientY };
      stage.setPointerCapture(event.pointerId);
      stage.classList.add("dragging");
    });
    stage.addEventListener("pointermove", (event) => {
      if (!pointer || pointer.id !== event.pointerId) return;
      x += event.clientX - pointer.x;
      y += event.clientY - pointer.y;
      pointer.x = event.clientX;
      pointer.y = event.clientY;
      paint();
    });
    const release = (event) => {
      if (pointer?.id === event.pointerId) pointer = null;
      stage.classList.remove("dragging");
    };
    stage.addEventListener("pointerup", release);
    stage.addEventListener("pointercancel", release);
    stage.addEventListener("wheel", (event) => {
      event.preventDefault();
      zoom(event.deltaY < 0 ? 0.15 : -0.15);
    }, { passive: false });
    viewer.addEventListener("close", () => {
      frame.src = "about:blank";
      reset();
    });
    viewer._diagramOpen = (text) => {
      frame.src = "/diagram.html";
      frame.onload = () => frame.contentWindow?.postMessage(text, "*");
      reset();
      if (!viewer.open) viewer.showModal();
    };
  }
  viewer._diagramOpen(source);
}

function renderArtifact(el, source) {
  const formulas = [];
  const plain = source.replace(
    /```[\s\S]*?```|`[^`\n]+`|\$\$[\s\S]*?\$\$|\\\[[\s\S]*?\\\]|\\\(.+?\\\)|\$[^$\n]+\$/g,
    (m) => (m.startsWith("`") ? m : `LINGERMATH${formulas.push(m) - 1}END`),
  );
  const restore = value => value.replace(/LINGERMATH(\d+)END/g, (m, i) => formulas[i] ?? m);
  renderMarkdown(el, plain, false, source, restore);
  const walker = document.createTreeWalker(el, NodeFilter.SHOW_TEXT);
  let text;
  while ((text = walker.nextNode()))
    text.nodeValue = restore(text.nodeValue);
  renderMathInElement(el, {
    throwOnError: false,
    trust: false,
    maxExpand: 500,
    delimiters: [
      { left: "$$", right: "$$", display: true },
      { left: "\\[", right: "\\]", display: true },
      { left: "\\(", right: "\\)", display: false },
      { left: "$", right: "$", display: false },
    ],
  });
  for (const code of el.querySelectorAll("pre code.language-mermaid")) {
    const frame = document.createElement("iframe");
    frame.title = "流程图";
    frame.setAttribute("sandbox", "allow-scripts");
    frame.className = "diagram";
    frame.src = "/diagram.html";
    const sourceText = code.textContent;
    frame.onload = () => frame.contentWindow?.postMessage(sourceText, "*");
    const shell = document.createElement("div");
    shell.className = "diagramShell";
    shell.append(frame);
    const expand = document.createElement("button");
    expand.type = "button";
    expand.className = "diagramExpand";
    expand.textContent = "全屏查看";
    expand.setAttribute("aria-label", "全屏查看流程图");
    expand.onclick = () => openDiagramViewer(sourceText);
    shell.append(expand);
    const pre = code.parentNode,
      raw = document.createElement("details");
    add(raw, "summary", "流程图源文");
    pre.replaceWith(shell, raw);
    raw.append(pre);
  }
}

async function showReviews(root, receipt = "") {
  const cards = await api("source-reviews");
  if (!root.isConnected) return;
  root.replaceChildren();
  if (receipt) add(root, "p", receipt).role = "status";
  if (!cards.length) return;
  const group = add(root, "details", "");
  const pending = cards.filter(c => c.state === "待核对");
  add(group, "summary", `研究来源变化 · ${pending.length} 项待核对`);
  group.open = !!pending.length;
  const historyBox = document.createElement("details");
  add(historyBox, "summary", "已处理和稍后核对");
  for (const c of cards) {
    const box = add(c.state === "待核对" ? group : historyBox, "section", "", "sheet");
    add(box, "strong", `${c.state} · ${c.affected.length} 个历史版本的来源摘录与最近采集不同`);
    add(box, "p", c.source);
    add(box, "small", `最近采集 ${new Date(c.observed*1000).toLocaleString()} · 核对不会改写报告`);
    const links = add(box, "div", "", "ideaActions");
    for (const r of c.affected) action(links, `${r.title} v${r.revision} · ${r.mentioned ? "列出链接" : "仅输入"}`, () => {
      workspace.close();
      showDraft(r.draft, "预览", r.revision);
    });
    const bar = add(box, "div", "", "ideaActions");
    for (const choice of c.actions) action(bar, choice === "稍后" ? "稍后 1 小时" : choice, async () => {
      try {
        const result = await api("source-reviews", {key:c.key, snapshot:c.snapshot, action:choice});
        await showReviews(root,result.receipt);
      } catch (err) { await showReviews(root,err.message); }
    });
  }
  if (cards.length > pending.length) group.append(historyBox);
}
