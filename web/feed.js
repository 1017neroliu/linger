// 首页、伙伴栏与收件箱共享同一份服务端快照。
const daily = (() => {
  let today,
    version = 0,
    offset = 0,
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
    today = value;
    const signature = JSON.stringify([
      today,
      provider.value,
      new Date().toDateString(),
    ]);
    if (signature === previous) return discovery.load();
    previous = signature;
    render();
  }

  function ideas() {
    workspace.drawer("ideas");
    drawer.replaceChildren();
    const top = add(drawer, "div", "", "feedHead");
    add(top, "strong", "点子");
    action(top, "关闭", workspace.close);
    discovery.render(add(drawer, "div", "", "discoveryHost"), "idea");
    const content = add(drawer, "div", "", "allIdeas");
    if (!today) return add(content, "p", "正在整理点子…");
    if (ideaStatus) add(content, "p", ideaStatus).role = "status";
    if (today.ideas.length) {
      if (loading) action(content, "取消生成", () => generation.abort());
      else action(content, "生成新点子", generate, true);
    } else {
      add(content, "p", "记录一个目标或偏好，方便我为你准备点子。");
      action(content, "添加目标", () => desk("目标"));
      action(content, "记录偏好", () => openNotes());
    }
    const ordered = today.ideas
      .slice(offset)
      .concat(today.ideas.slice(0, offset));
    for (const c of [
      ...ordered.filter((c) => c.generated).slice(0, 3),
      ...ordered.filter((c) => !c.generated),
    ]) {
      if (c.generated) idea(content, c);
      else {
        const row = card(content, c.label, c.text);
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
    const area = $("#examples"),
      rail = $("#today");
    area.replaceChildren();
    rail.replaceChildren();
    const cards = today.ideas
      .slice(offset)
      .concat(today.ideas.slice(0, offset));
    const featured = cards.find((c) => c.generated);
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
      action(rail, "待处理 · " + entry.title, inbox);
    const head = add(area, "div", "", "feedHead");
    add(head, "strong", "今天的点子");
    if (cards.length)
      action(
        head,
        loading ? "取消生成" : featured ? "换一批" : "生成建议",
        loading ? () => generation.abort() : generate,
      );
    action(head, "全部点子", ideas);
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
      action(todo, today.pending_items[0].title, inbox);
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
    add(box, "small", c.generated ? "为你推荐" : "记忆线索");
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
    if (compact || parent !== $("#examples")) action(bar, "换一批", generate);
  }
  async function generate() {
    if (loading || !today) return;
    if (today.ideas.length && (providerKind() === "offline" || simulate)) {
      offset = (offset + 1) % today.ideas.length;
      render();
    }
    if (!today.ideas.length) {
      await sync();
      return;
    }
    if (providerKind() === "offline" || simulate) {
      $("#progress").textContent = "生成建议需要选择可用模型。";
      const host = drawer.querySelector(".allIdeas");
      if (host && !drawer.hidden)
        add(host, "p", "请先在对话顶部选择可用模型。");
      $("#hint").textContent =
        "正在浏览本地记录。切换模型后可生成新的行动建议。";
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
    ideaStatus = "";
    loading = true;
    render();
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
      offset = 0;
      previous = "";
      await sync();
      $("#hint").textContent = result.count
        ? `已更新 ${result.count} 条点子`
        : "暂时没有新的建议。";
    } catch (e) {
      $("#hint").textContent =
        e.name === "AbortError"
          ? "已停止等待，已发出的请求仍可能计费。"
          : friendlyError(e.message);
    } finally {
      ideaStatus = $("#hint").textContent;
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
  async function inbox() {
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
    const disc = add(drawer, "div", "", "discoveryHost");
    discovery.render(disc, "dynamic");
    const list = add(drawer, "div", "", "inboxList");
    const wait = add(list, "p", "正在读取动态…", "emptyState loading");
    async function more(before = 0) {
      const rows = await api("activity?before=" + before).finally(() =>
        wait.remove(),
      );
      if (!before && !rows.length)
        add(list, "p", "没有新动态。提醒、目标进展和巡检变化会显示在这里。", "emptyState").prepend(lineIcon("inbox"));
      for (const r of rows) {
        const box = add(list, "div", "", "entry");
        const later = r.later * 1000 > Date.now();
        box.classList.toggle("unread", !r.seen && !later);
        add(
          box,
          "small",
          `${later ? "稍后 · " + stamp(r.later) : r.seen ? "已读" : "未读"} · ${r.kind} · ${new Date(r.stamp).toLocaleString()}`,
        );
        const update = async (a) => {
          const item = await api(`activity/${r.id}/${a}`, {});
          await sync();
          return item;
        };
        const main = action(box, r.title, async () => {
          const item = await update("open");
          box.classList.remove("unread");
          box.querySelector("small").textContent = "已读 · " + r.kind;
          main.disabled = true;
          const body = add(box, "div", "", "entryBody");
          if (!watchMessage(body, item.content))
            renderMarkdown(body, item.content);
          if (item.draft)
            action(box, "查看产物", () => {
              workspace.close();
              showDraft(item.draft);
            });
          if (item.design)
            action(box, "查看候选或重试", () => {
              if (controller) return;
              workspace.close();
              chatLook.begin(false, item.design);
            });
          if (
            item.design &&
            item.image_task &&
            /^形象设计(失败|超时|已取消)/.test(r.title)
          ) {
            const status = add(
              box,
              "small",
              "按原任务重新调用 Cloudflare，点击即同意发送原描述或参考主图，可能计费。",
            );
            status.role = "status";
            action(box, "重试生成", (e) =>
              chatLook.retryTask(item.design, e.currentTarget, status),
            );
          }
          if (!item.design && item.sid)
            action(box, "关联对话", () => openRelated(item.sid));
          else if (item.kind === "点子生成失败")
            action(box, "重试生成", () => {
              workspace.close();
              generate();
            });
          else if (!item.design) action(box, "查看点子", ideas);
          if (item.job)
            action(box, "重新执行", async () => {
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
          toggle.textContent = "标为未读";
          r.seen = 1;
        });
        main.className = "entryTitle";
        const toggle = action(
          box,
          r.seen ? "标为未读" : "标为已读",
          async () => {
            await update(r.seen ? "unread" : "read");
            inbox();
          },
        );
        action(box, later ? "移回未读" : "稍后处理", async () => {
          await update(later ? "unread" : "later");
          inbox();
        });
      }
      if (rows.length === 50) {
        const b = action(list, "加载更早动态", () => {
          b.remove();
          more(rows.at(-1).id);
        });
      }
    }
    await more();
  }
  function rhythm() {
    if (!today) return;
    const r = today.rhythm;
    modal("通知节奏");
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
  scroll();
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
function renderArtifact(el, source) {
  const formulas = [];
  const plain = source.replace(
    /```[\s\S]*?```|`[^`\n]+`|\$\$[\s\S]*?\$\$|\\\[[\s\S]*?\\\]|\\\(.+?\\\)|\$[^$\n]+\$/g,
    (m) => (m.startsWith("`") ? m : `LINGERMATH${formulas.push(m) - 1}END`),
  );
  renderMarkdown(el, plain);
  const walker = document.createTreeWalker(el, NodeFilter.SHOW_TEXT);
  let text;
  while ((text = walker.nextNode()))
    text.nodeValue = text.nodeValue.replace(
      /LINGERMATH(\d+)END/g,
      (m, i) => formulas[i] ?? m,
    );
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
    frame.onload = () =>
      frame.contentWindow?.postMessage(code.textContent, "*");
    const pre = code.parentNode,
      raw = document.createElement("details");
    add(raw, "summary", "流程图源文");
    pre.replaceWith(frame, raw);
    raw.append(pre);
  }
}
