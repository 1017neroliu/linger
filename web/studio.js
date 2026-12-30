const tabs = ["目标", "巡检", "关系"];
let currentTab = "目标";
const service = () => {
  const kind = providerKind();
  const option = provider.selectedOptions[0];
  if (kind === "offline") return "离线模式";
  if (provider.value.startsWith("profile:"))
    return option?.textContent.split(" · ")[0] || "自定义模型";
  return option?.textContent || "模型";
};
const card = (root, title, detail) => {
  const row = add(root, "div", "", "sheet taskCard");
  add(row, "strong", title);
  if (detail) add(row, "p", detail);
  return row;
};
function field(root, title, name, value = "", type = "text", required = true) {
  const label = add(root, "label", title),
    el = add(
      label,
      Array.isArray(type)
        ? "select"
        : type === "textarea"
          ? "textarea"
          : "input",
      "",
    );
  el.name = name;
  el.required = required;
  if (Array.isArray(type))
    for (const [id, label] of type) add(el, "option", label).value = id;
  else if (type !== "textarea") el.type = type;
  el.value = value;
  if (type === "file") {
    el.hidden = true;
    const choose = action(label, "选择文件", () => el.click());
    choose.className = "chooseFile";
    el.addEventListener("change", () => {
      choose.textContent = el.files.length
        ? "已选择文件 · 重新选择"
        : "选择文件";
    });
  }
  return el;
}
function submit(f, text, fn) {
  const b = add(f, "button", text, "primary");
  f.onsubmit = async (e) => {
    e.preventDefault();
    if (b.disabled) return;
    b.disabled = true;
    b.setAttribute("aria-busy", "true");
    try {
      await fn(Object.fromEntries(new FormData(f)));
    } finally {
      b.disabled = false;
      b.removeAttribute("aria-busy");
    }
  };
  return b;
}
function jump(box, id) {
  const b = action(box, "回到会话", () => {
    dialog.close();
    openSession(id);
  });
  b.disabled = !!controller;
}
async function update(path, body, tab = currentTab) {
  const view = panel.firstElementChild;
  const result = await api(path, body);
  await refresh();
  if (view?.isConnected && dialog.open) await desk(tab);
  return result;
}
function goalCard(box, g, limits) {
  box.dataset.goal = g.id;
  const ids = new Map();
  async function patch(data) {
    const key = JSON.stringify(data);
    if (!ids.has(key)) ids.set(key, crypto.randomUUID());
    try {
      await api(`goals/${g.id}`, {
        ...data,
        expected_revision: g.revision,
        request_id: ids.get(key),
      }, false, undefined, "PATCH");
    } catch (error) {
      if (error.status !== 409) throw error;
      $("#warning").textContent = "目标已在其他页面更新，已刷新，请重新核对。";
    }
    await refresh();
    if (box.isConnected && dialog.open) await desk(currentTab);
  }
  const button = (root, label, data, primary = false) => {
    const b = action(root, label, async () => {
      if (b.disabled) return;
      b.disabled = true;
      try {
        await patch(data);
      } finally {
        b.disabled = false;
      }
    }, primary);
  };
  add(box, "p", g.gap ? `缺少${g.gap} · ${g.step}` : g.step);
  add(box, "p", `依据 · ${g.evidence} · 目标修订 ${g.revision}`);
  if (g.due_at) add(box, "p", `验收日 · ${g.due_at}`);
  const plan = add(box, "details", "");
  add(plan, "summary", "计划、完成标准和费用");
  add(plan, "p", `原始要求 · ${g.plan}`);
  add(plan, "p", `花费上限 · ${g.limit}。材料缺口 · ${g.gap || "暂无已知缺口"}`);
  for (const step of g.steps)
    add(plan, "p", `${step.position}. ${step.title} · ${step.status} · ${step.owner} · ${step.acceptance}`);
  if (g.invalid) {
    if (!g.done) button(box, "取消目标", {action: "cancel"});
    return;
  }
  const stamp = t => new Date(t * 1000).toLocaleString();
  if (g.done || g.status === "暂停") {
    for (const j of g.reminders)
      add(box, "p", `独立提醒仍有效 · #${j.id} ${j.text} ${stamp(j.due)}，可在任务中心处置。`);
    button(box, g.done ? "重新打开" : "继续上次", {done: false});
    if (!g.done) button(box, "取消目标", {action: "cancel"});
    return;
  }
  const materials = g.steps.find(s => s.position === 2);
  if (materials && g.version && !g.gap && g.status !== "执行中")
    button(plan, materials.status === "已完成" ? "重新核对材料" : "确认已核对材料", {
      step_id: materials.id, done: materials.status !== "已完成",
    });
  if (g.pending || g.changes.length) {
    const approval = add(box, "div", "", "sheet");
    add(approval, "strong", g.pending
      ? `调整「${g.title}」验收日 ${g.due_at || "未定"} → ${g.pending}，保留初稿，提醒另行确认`
      : `调整「${g.title}」的 ${g.changes.length} 条独立提醒，原定时间将失效`);
    for (const item of g.changes)
      add(approval, "p", `#${item.id} ${item.text} · ${stamp(item.before)} → ${stamp(item.after)}`);
    const scope = add(approval, "details", "");
    add(scope, "summary", "依据、范围与撤销限制");
    add(scope, "p", "依据本次改期和原会话的一次性提醒。仅修改本机记录，0 元。改回需再次确认，已送达通知无法撤回。");
    button(approval, g.pending ? "确认改期" : "确认调整提醒", {
      action: g.pending ? "confirm_date" : "confirm_reminders",
    }, true);
    button(approval, "拒绝变更", {action: "reject"});
  } else {
    const form = add(box, "form", "");
    field(form, "新验收日", "due", "", "date");
    submit(form, "查看改期影响", v => patch({action: "propose", ...v}));
  }
  if (g.job?.error) add(box, "p", g.job.error);
  if (["失败", "中断"].includes(g.job?.status) && ["阻塞", "结果待核实"].includes(g.status)) {
    action(box, "核实后重试", async () => {
      if (!confirm(`请先在任务中心核实 #${g.job.id} 的结果和费用。确认没有成功交付，并同意再次发送原要求给 ${g.job.provider}，可能再次计费？`)) return;
      await update(`jobs/${g.job.id}/retry`, {runs: g.job.runs});
    });
  }
  if (!g.version && !["执行中", "结果待核实"].includes(g.status)) {
    if (g.status === "待澄清") {
      for (const focus of ["性能", "实施周期"])
        button(box, `${focus} · 本机生成`, {action: "generate", focus});
    } else {
      button(box, "本机生成计划和初稿", {action: "generate"}, true);
      if (providerKind() !== "offline" && g.status !== "结果待核实") {
        const name = service(), target = provider.value;
        action(box, "模型只读生成", () => {
          if (confirm(`仅发送标题和原始要求给 ${name}，生成并保存一份初稿，不调用工具。每次估算上限 ${limits.per_task || "未设置"}，可能计费。已发送的内容不能撤回。继续？`))
            return patch({action: "analyze", provider: target});
        });
      }
    }
  }
  if (g.version) {
    const form = add(box, "form", "");
    field(form, "补充材料", "material", "", "textarea").maxLength = 5000;
    submit(form, "补材料并保存新版", v => patch({action: "supply", ...v}));
  }
  button(box, "先放一下", {action: "pause"});
  button(box, "标为完成", {done: true});
  button(box, "取消目标", {action: "cancel"});
}
async function desk(tab = currentTab, technical = false) {
  currentTab = tab;
  modal(
    technical ? "高级设置 · " + tab : tab,
    technical
      ? tab === "巡检"
        ? "settings/watch"
        : "settings/review"
      : workspace.tabRoute(tab),
  );
  dialog.scrollTop = 0;
  const wrap = add(panel, "div", "", "studio"),
    bar = add(wrap, "div", "", "switches");
  bar.hidden = technical || !tabs.includes(tab);
  for (const name of tabs.includes(tab) ? tabs : [])
    action(bar, name, () => desk(name)).ariaPressed = String(name === tab);
  const root = add(wrap, "div", "", "studioBody");
  const state = await api("studio");
  if (!root.isConnected) return null;

  const left = add(root, "div", "", "controls"),
    right = add(root, "div", "", "results");
  function reload() {
    action(right, "刷新状态", () => desk(tab, technical));
  }
  if (tab === "产物" && state.drafts.length) root.classList.add("libraryView");
  if (tab === "目标" || tab === "产物") {
    const goal = tab === "目标";
    const f = add(left, "form", "");
    field(f, "标题", "title").maxLength = 140;
    field(
      f,
      goal ? "目标、限制与第一步" : providerKind() === "offline" ? "正文" : "要求或正文",
      "prompt",
      input.value,
      "textarea",
    ).maxLength = goal ? 2500 : 30000;
    field(f, "交付形式", "format", "md", [
      ["md", "Markdown 文档"],
      ["page", "网页"],
      ["check", "互动清单"],
    ]);
    if (!goal) {
      const method = field(f, "创建方式", "provider", "offline", [
        ["offline", "直接保存正文"],
        ...(providerKind() === "offline"
          ? []
          : [[provider.value, service() + " 生成"]]),
      ]);
      method.closest("label").hidden = method.options.length === 1;
      if (method.options.length > 1) {
        const notice = add(f, "p", "生成时会向模型发送标题和要求，可能计费。");
        method.onchange = () => { notice.hidden = method.value === "offline"; };
        method.onchange();
      }
    }
    add(
      f,
      "p",
      goal
        ? "仅在本机记录，随后可以选择生成计划和初稿。"
        : "关联当前会话，网页和清单使用固定模板。",
    );
    const requests = new Map();
    submit(f, goal ? "只记录目标" : "创建产物", async (v) => {
      if (!goal && v.provider !== "offline" &&
        !confirm(`将标题与要求发给 ${service()} 生成内容，可能计费。确认继续？`)) return;
      const key = JSON.stringify(v);
      if (!requests.has(key)) requests.set(key, crypto.randomUUID());
      await update("plans", {
        ...v, goal, sid, provider: goal ? "offline" : v.provider,
        request_id: requests.get(key),
      });
    });
    reload();
    for (const d of state.drafts) {
      if (goal && !d.goal) continue;
      const g = state.goals.find((x) => x.id === d.goal),
        jobs = state.progress.filter((x) => x.draft === d.id);
      const box = card(
        right,
        d.title,
        `${g ? (g.done ? "你已确认完成" : g.status) + " · " : ""}${d.revision ? "已存本机 · v" + d.revision : "尚未出稿"}`,
      );
      box.querySelector("p").classList.add("stateLabel");
      if (g && goal) goalCard(box, g, state.usage.limits);
      for (const j of jobs.slice(0, goal ? jobs.length : 1))
        add(box, "p", `生成进度 · ${j.status}`);
      const preview = action(box, d.revision ? "预览" : "查看或重试", () => showDraft(d.id));
      if (!goal) {
        box.classList.add("draftRow");
        box.onclick = (event) => {
          if (event.target.closest("button, a") || !window.getSelection()?.isCollapsed) return;
          preview.click();
        };
      }
      if (g && goal) add(box, "div", "计划 · " + g.plan);
      if (d.revision) {
        for (const label of ["编辑正文", "历史版本", "提交修改意见"])
          action(box, label, () => showDraft(d.id, label));
        action(box, "导出 v" + d.revision, () => exportDraft(d.id, d.revision));
      }
      jump(box, d.sid);
    }
    if (!right.querySelector(".sheet"))
      add(
        right,
        "p",
        goal
          ? "暂无目标"
          : "暂无产物",
        "emptyState",
      );
  } else if (tab === "巡检") {
    if (state.watches.some((w) => w.kind === "watch"))
      root.classList.add("libraryView", "watchView");
    add(left, "h3", "只在有变化时通知");
    const f = add(left, "form", "");
    field(f, "关注主题", "title");
    const source = field(f, "来源", "source", "web", [
      ["web", "公开网页"],
      ["weekend", "周末天气与活动"],
      ["calendar", "未来 24 小时的本机提醒"],
      ["host", "本机资源使用情况（CPU、内存、磁盘）"],
      ["jobs", "灵儿任务状态"],
    ]);
    const url = field(f, "公开 HTTPS 地址", "url", "", "url");
    const advanced = add(f, "details", "");
    add(advanced, "summary", technical ? "检查范围与时间" : "静默时间");
    advanced.open = technical;
    const selector = field(advanced, "页面区域 CSS 选择器", "selector", "body");
    const city = field(f, "目的地", "city", "", []);
    city.disabled = city.parentElement.hidden = true;
    add(city, "option", "请选择城市").value = "";
    api("weekend").then((cities) => {
      for (const c of cities) add(city, "option", c).value = c;
    });
    const thresholds = thresholdFields(f);
    const help = add(f, "p", "");
    source.onchange = () => {
      city.disabled = city.parentElement.hidden = source.value !== "weekend";
      if (
        f.elements.cron &&
        ["0 17 * * 5", "0 8,12,18 * * *"].includes(f.elements.cron.value)
      )
        f.elements.cron.value =
          source.value === "weekend" ? "0 17 * * 5" : "0 8,12,18 * * *";
      thresholds.disabled = thresholds.hidden = source.value !== "host";
      help.textContent = {
        weekend:
          "开启后首次即查，有变化再通知。默认每周五 17 点。向 Open-Meteo 查询城市天气，向 Bing 搜索周末活动，不发送聊天记录，不调用模型。",
        web: "首次非静默检查记录基线。保存即授权定时访问该网址，变化会显示在动态中。",
        jobs: "仅检查灵儿的提醒与后台分析任务状态。监控 CPU 请选择「本机资源使用情况」。",
        calendar: "检查未来 24 小时的本机提醒。",
        host: "仅在计划时间采样，不持续监控，不调用模型。",
      }[source.value];
      for (const el of [url, selector]) {
        el.disabled = source.value !== "web";
        el.parentElement.hidden =
          el.disabled || (!technical && el === selector);
      }
    };
    source.onchange();
    field(
      advanced,
      "五段 cron · 本机时间",
      "cron",
      "0 8,12,18 * * *",
    ).parentElement.hidden = !technical;
    if (!technical)
      add(
        f,
        "p",
        "常规巡检每天 8、12、18 点执行。自定义范围与时间请前往设置中的「高级」。",
      );
    const pair = add(advanced, "div", "", "pair");
    for (const [title, key, n] of [
      ["静默起始小时", "start", 22],
      ["结束小时", "end", 7],
    ]) {
      const el = field(pair, title, key, n, "number");
      el.min = 0;
      el.max = 23;
    }
    add(advanced, "p", "静默起止小时相同则全天检查。");
    action(left, "用自然语言安排", () => {
      dialog.close();
      daily.plan();
    });
    submit(f, "开启巡检", ({ source, cpu, memory, disk, ...v }) =>
      update("watches", {
        ...v,
        sid: source === "web" ? 0 : sid,
        calendar: source === "calendar",
        resources: source === "host" ? { cpu, memory, disk } : null,
      }),
    );
    reload();
    for (const w of state.watches.filter((x) => x.kind === "watch")) {
      if (w.url) {
        watchCard(right, w);
        continue;
      }
      if (w.selector.startsWith("@weekend:")) {
        const city = w.selector.split(":")[1];
        const box = card(
          right,
          w.text,
          `${city} · ${describeCron(w.cron)} · ${w.status} · ${w.checked ? "最近查询 " + new Date(w.checked).toLocaleString() : "等待首次查询"}`,
        );
        if (w.baseline) renderMarkdown(add(box, "div", ""), w.baseline);
        if (w.result?.startsWith("检查失败")) add(box, "p", w.result, "error");
        action(box, "检查一次", () => update(`watches/${w.id}/run`, {}));
        jump(box, w.sid);
        action(box, "停止巡检", () => update(`jobs/${w.id}/cancel`, {}));
        continue;
      }
      if (w.selector === "@host") {
        resourceCard(right, w);
        continue;
      }
      const box = card(
        right,
        w.text,
        `${w.url || (w.selector === "@calendar" ? "未来 24 小时提醒" : "本机任务")} · ${describeCron(w.cron)} · 静默 ${w.start}–${w.end} 时`,
      );
      if (w.selector !== "@calendar") {
        add(box, "p", "当前仅跟踪灵儿任务，不采集系统资源。");
        resourceConfig(box, w);
      }
      add(box, "div", w.baseline ?? "待建立基线");
      if (w.result?.startsWith("检查失败")) add(box, "p", w.result, "error");
      add(
        box,
        "p",
        w.status +
          (w.due ? " · 下次 " + new Date(w.due * 1000).toLocaleString() : ""),
      );
      action(box, "检查一次", () => update(`watches/${w.id}/run`, {}));
      jump(box, w.sid);
      action(box, "停止巡检", () => update(`jobs/${w.id}/cancel`, {}));
    }
  } else if (tab === "关系") {
    const f = add(left, "form", "");
    field(f, "人物或群体", "person");
    field(f, "关系，如「任职于」", "link");
    field(f, "关联人物或群体", "other");
    add(f, "p", "提到任一端的名称时，关系会随对话发给当前模型。");
    submit(f, "保存关系", (v) => update("relations", v));
    for (const r of state.relations) {
      const box = card(right, `${r.person}　→　${r.other}`, r.link);
      action(box, "移除", async () => {
        if (
          await confirmChange(
            "移除关系",
            `移除「${r.person}」与「${r.other}」的关系记录？移除后无法撤销，需要重新添加。`,
            "确认移除",
          )
        )
          return update(`relations/${r.id}/remove`, {});
      });
    }
  } else if (tab === "整理") {
    add(left, "h3", "整理长期记忆");
    const aiEnabled = data.model_roles?.mem && data.model_roles.mem !== "off";
    add(
      left,
      "p",
      aiEnabled
        ? `记忆模型 · ${modelDestination(data.model_roles.mem)}。先在本机选择来源，确认后才发送。`
        : "未启用记忆模型。当前仅能在本机整理标记行，不会自动总结聊天。",
    );
    add(
      left,
      "p",
      data.model_roles?.batch_extract
        ? data.model_roles.auto_save
          ? "后台总结已开启 · 跨日重复偏好可自动保存"
          : "后台总结已开启 · 保存前需确认"
        : data.model_roles?.auto_extract
          ? "沿用旧版单条提取授权，重新保存模型用途可切换到批量总结。"
          : "后台总结未开启。长对话精简不会写入记忆。",
    );
    const configureMemory = () => openModelRoles({ focusMemory: true });
    action(left, "模型用途与自动总结", configureMemory);
    const report = add(left, "div", "", "reviewReport");
    report.role = "status";
    const summaries = add(right, "div", "");
    const reload = () => renderSummaries(summaries);
    await reload();
    if (aiEnabled)
      action(left, "立即整理", () => reviewSources(report, reload), true);
    add(left, "h3", "本机标记行整理");
    add(
      left,
      "p",
      "手动整理会从用户档案和日记中提取以「记住：」「偏好：」「决定：」「长期：」「待办：」开头的独立行，追加至长期记忆，保留原文。",
    );
    const run = action(
      left,
      aiEnabled ? "仅整理标记行" : "立即整理",
      async () => {
        run.disabled = true;
        run.textContent = "正在整理…";
        status.textContent = "正在检查档案与日记";
        try {
          const result = await api("reviews", { detailed: true });
          if (!run.isConnected) return;
          await desk("整理");
          const target = $("#reviewStatus");
          if (!target) return;
          add(target, "strong", result.status);
          const skipped = [
            ["duplicate", "已存在"],
            ["retired", "已撤回或移除"],
            ["expired", "已过期"],
            ["private", "含敏感信息"],
          ]
            .filter(([k]) => result[k])
            .map(([k, label]) => `${label} ${result[k]} 条`);
          add(
            target,
            "p",
            result.matched
              ? `识别 ${result.matched} 条` +
                  (skipped.length ? " · " + skipped.join(" · ") : "")
              : "没有找到标记行。请在用户档案或日记中另起一行填写，例如「长期：学习人工智能 Agent 技术」。直接写入长期记忆 的内容无需整理。",
          );
          if (result.added.length) {
            const list = add(target, "ul", "");
            for (const line of result.added)
              add(
                list,
                "li",
                line
                  .slice(2)
                  .replace(/USER\.md/g, "用户档案")
                  .replace(/MEMORY\.md/g, "长期记忆"),
              );
          }
          target.scrollIntoView({ block: "nearest" });
        } catch (e) {
          if (status.isConnected) {
            status.textContent = friendlyError(e.message);
            status.classList.add("error");
          } else warn(e);
        } finally {
          run.disabled = false;
          run.textContent = aiEnabled ? "仅整理标记行" : "立即整理";
        }
      },
      true,
    );
    const status = add(left, "div", "", "reviewReport");
    status.id = "reviewStatus";
    status.setAttribute("role", "status");
    action(left, "查看长期记忆", () => openNotes("MEMORY.md"));
    add(left, "p", "定期整理只扫描日记中的标记行。要从日常聊天中提取记忆，请单独设置后台总结。");
    action(left, "设置聊天自动总结", configureMemory);
    const w = state.watches.find((x) => x.kind === "curate");
    if (w) {
      add(left, "p", "定期整理 · " + describeCron(w.cron));
      action(left, "停止定期整理", () => update(`jobs/${w.id}/cancel`, {}));
    } else {
      const f = add(left, "form", "");
      const extra = add(f, "details", "");
      extra.hidden = !technical;
      extra.open = technical;
      if (!technical) add(f, "p", "默认每天 23 点整理，可在高级设置中调整。");
      add(extra, "summary", "高级设置 · 默认每天 23 点");
      field(extra, "定期整理 · 五段 cron", "cron", "0 23 * * *");
      submit(f, "启用定期整理", (v) => update("reviews", v));
    }
    action(right, "查看记忆手册", () => $("#memory").onclick());
    for (const r of state.reviews) {
      const box = card(right, r.stamp, r.undone ? "已回滚" : "已整理");
      if (!r.undone)
        action(box, "回滚此次整理", async () => {
          if (
            await confirmChange(
              "回滚此次整理",
              "这次添加的长期记忆将被撤回，原始记录保留。",
              "确认回滚",
            )
          )
            return update(`reviews/${r.id}/undo`, {});
        });
    }
  } else {
    add(left, "h3", "请求前检查预算");
    const f = add(left, "form", "");
    const pricing = add(f, "details", "");
    add(pricing, "summary", "高级设置 · 用量与单价");
    for (const [k, label] of Object.entries({
      daily: "每日 tokens",
      task: "每轮对话或单次任务 tokens",
      rate: "云端每百万 tokens 单价（元）",
      money: "每日预估金额上限（元）",
      per_task: "每轮或单次任务金额上限（元）",
    })) {
      const el = field(
        ["daily", "task", "rate"].includes(k) ? pricing : f,
        label,
        k,
        state.usage.limits[k],
        "number",
      );
      el.min = 0;
      if (["rate", "money", "per_task"].includes(k)) el.step = "any";
    }
    add(
      f,
      "p",
      "0 表示不设限或未定价。请求按输入字节和最大输出预留，未收到用量时保留估算。金额仅供参考。",
    );
    const strict = field(f,"统一限制 Pi 用量","include_pi","1","checkbox",false);
    strict.checked=!!state.usage.limits.include_pi;
    add(f,"small","启用后，今日 Pi 已回传的 tokens 计入每日上限。设置任何上限时，不能逐次预留的 Pi 将暂停派发。今日 Pi 金额未知时，统一每日金额上限也会阻止普通请求。");
    submit(f, "保存预算", (v) => update("budget", {...v,include_pi:strict.checked}));
    const ledger=state.usage;
    const amount = r => {
      const valued=r.cost>0 ? `按已定价请求估算 ¥${Number(r.cost.toPrecision(6))}` : "";
      const unknown=r.unpriced || (!r.cost ? r.calls : 0);
      return [valued, unknown ? `${unknown} 次金额未计量（未定价，缺少适用的预算单价或历史定价来源）` : ""].filter(Boolean).join(" · ");
    };
    add(right,"h3","普通模型及检索服务 · 近 14 个有记录日期");
    if (ledger.days.some(d=>d.estimated)) add(right,"p","估算项的实际用量未计量。服务未回传有效用量或请求中断，合计暂按预留上限计算。");
    for(const d of ledger.days)card(right,d.day,`${d.calls} 次请求 · ${d.tokens} tokens · ${d.estimated} 次估算 · ${amount(d)}`);
    const usage=add(right,"details","");
    const sum=(rows,key)=>rows.reduce((n,r)=>n+(r[key]||0),0);
    add(usage,"summary",`高级 · 今日用量明细 · ${sum(ledger.tasks,"calls")} 次请求 · ${sum(ledger.tasks,"tokens")} tokens`);
    for(const t of ledger.tasks)card(usage,`${t.model} · ${t.role || "历史未记录"} · ${t.provider}`,`${t.scope} · ${t.calls||1} 次请求 · ${t.tokens} tokens · ${t.estimated||0} 次估算 · ${amount(t)}${t.rate>0 ? ` · 预算配置 ${t.rate} 元/百万 tokens` : ""}`);
    add(right,"h3","Pi 独立计量 · 不并入上方请求数");
    const todayPi=ledger.pi.find(d=>d.day===ledger.today);
    add(right,"p","本机一次性路径检查不调用 Pi，不产生模型用量。Pi 按推理轮次记录，独立于工具执行次数。旧版未记录的请求及用量未计量，无法追溯。");
    if(!todayPi)add(right,"p","今日暂无 Pi 调用记录。");
    for(const d of ledger.pi)card(right,d.day,`${d.calls} 条调用记录 · 已计 ${d.tokens} tokens · ${d.unmetered||0} 条未计量 · 金额未计量（Pi 无适用单价）`);
    for(const t of ledger.pi_tasks||[])card(right,`${t.model} · ${t.trace || "历史会话 #"+t.sid}`,`${t.calls} 条 · ${t.reason ? "未计量 · "+t.reason : t.tokens+" tokens"}`);

  }
}
async function exportDraft(id, revision) {
  const r = await fetch(`/api/drafts/${id}/export/${revision}`, {
    headers: { "X-Linger": "1" },
  });
  if (!r.ok) throw Error("导出失败，请重新打开该版本");
  const name = r.headers
    .get("Content-Disposition")
    ?.match(/filename="([^"]+)"/)?.[1];
  downloadFile(await r.blob(), name || `linger-${id}-v${revision}.md`);
}
async function showDraft(id, tab = "预览", rev) {
  const [state, versions] = await Promise.all([
    api("studio"),
    api("drafts/" + id),
  ]);
  const d = state.drafts.find((x) => x.id === id);
  if (!d) throw Error("找不到产物");
  const latest = versions[0];
  let selected = versions.find((v) => v.revision === rev) || latest;
  modal(d.title, `library/${id}`);
  dialog.scrollTop = 0;
  const root = add(panel, "div", "", "studio draftReader"),
    toolbar = add(root, "div", "", "draftBar"),
    pane = add(root, "div", "", "draftPane");
  const editForm = document.createElement("form"),
    body = field(
      editForm,
      "Markdown 源文 · 保存将创建新版本",
      "body",
      selected?.body || "",
      "textarea",
    );
  body.maxLength = 30000;
  submit(editForm, "另存为新版本", async (v) => {
    await api("drafts/" + id, {
      ...v,
      revision: latest.revision,
      feedback: `手动编辑 v${selected.revision}`,
    });
    await showDraft(id);
  });
  const feedbackForm = document.createElement("form");
  const note = field(feedbackForm, "修改意见", "feedback", "", "textarea");
  note.placeholder = "例如：保留原表格，把结论提前，并补充一个案例。";
  note.maxLength = 1000;
  const pending = state.progress.some(
    (j) => j.draft === id && ["等待中", "运行中"].includes(j.status),
  );
  const blocked = providerKind() === "offline" || pending;
  add(
    feedbackForm,
    "p",
    pending
      ? "已有任务在生成，请稍后刷新或到任务中心查看。"
      : blocked
        ? "请在对话页选择模型后再提交。"
        : `会把标题、${latest ? `最新版本 v${latest.revision} 的完整正文、` : ""}修改意见发给 ${service()}，可能产生费用。生成成功后保留旧版。`,
  );
  submit(feedbackForm, latest ? "提交修改意见" : "提交生成要求", async (v) => {
    if (selected && body.value !== selected.body) {
      throw Error(
        "有未保存的正文，请先在「编辑正文」中另存为新版本，再提交修改意见。",
      );
    }
    if (
      !confirm(`将最新正文和修改要求发送给 ${service()}，可能计费。确认继续？`)
    )
      return;
    await api("drafts/" + id, {
      ...v,
      revision: latest?.revision || 0,
      provider: provider.value,
    });
    await desk("产物");
    $("#warning").textContent = "已提交，可在动态中查看生成结果。";
  }).disabled = blocked;
  function display(name) {
    workspace.mark(
      `library/${id}/${draftTabs.indexOf(name)}/${selected?.revision || 0}`,
    );
    toolbar.replaceChildren();
    pane.replaceChildren();
    dialog.scrollTop = 0;
    const top = add(toolbar, "div", "", "readerTop");
    action(top, "返回产物", () => desk("产物"));
    jump(top, d.sid);
    if (selected) {
      add(
        top,
        "strong",
        `v${selected.revision} / ${latest.revision} · ${d.format === "md" ? "Markdown" : "HTML"}`,
      );
      action(top, "并排查看", () => sideBySide(d, body.value));
      action(top, "导出此版本", () => exportDraft(id, selected.revision), true);
      const row = add(toolbar, "div", "", "switches");
      for (const label of draftTabs)
        action(row, label, () => display(label)).ariaPressed = String(name === label);
    }
    if (!latest || name === "提交修改意见") {
      pane.append(feedbackForm);
      return;
    }
    if (name === "历史版本") {
      for (const v of versions) {
        const box = card(
          pane,
          `v${v.revision} ${v === latest ? "· 最新" : ""}　${v.stamp}`,
          v.feedback,
        );
        action(
          box,
          "预览此版",
          async () => {
            if (
              body.value !== selected.body &&
              !(await confirmChange(
                "切换版本",
                "切换版本将放弃未保存的正文。",
                "放弃并切换",
              ))
            )
              return;
            selected = v;
            body.value = v.body;
            display("预览");
          },
          true,
        );
        action(box, "导出 v" + v.revision, () => exportDraft(id, v.revision));
      }
    } else if (name === "编辑正文") pane.append(editForm);
    else {
      const preview = add(pane, "div", "", "preview");
      const dirty = body.value !== selected.body;
      if (!dirty && selected.feedback === "持续研究") {
        const sources = add(preview, "details", "", "reportSources");
        const inputs = selected.inputs || [];
        const changed = inputs.filter(r => r.changed).length;
        add(sources, "summary", `本版依据 · ${inputs.length} 项` + (changed ? ` · ${changed} 项摘录有变化` : ""));
        if (!inputs.length) add(sources, "p", "未记录来源或来源当前不可用。");
        for (const r of inputs) {
          const kind = r.observed == null ? "历史报告输入" : r.mentioned ? "正文列出链接" : "仅作为输入";
          add(sources, "p", `第 ${r.seq} 期 · ${kind}${r.changed ? " · 摘录已变化" : ""}`);
          add(sources, "div", r.source);
          add(sources, "small", (r.observed ? new Date(r.observed * 1000).toLocaleString() + " · " : "") + r.digest.slice(0, 12));
        }
      }
      if (dirty)
        add(
          preview,
          "p",
          "正在预览未保存的修改。导出仍使用已保存版本。",
          "error",
        );
      if (d.format === "check") {
        for (const line of body.value.split("\n").filter(Boolean)) {
          const label = add(preview, "label", "");
          add(label, "input", "").type = "checkbox";
          renderMarkdown(
            add(label, "span", ""),
            line.replace(/^\s*[-*] (?:\[ \] )?/, ""),
            true,
          );
        }
      } else renderArtifact(add(preview, "div", ""), body.value);
    }
  }
  display(tab);
}

$("#library").onclick = () => navigationUsage.open("library", () => desk("产物"));

function summaryFile(file) {
  return file === "USER.md"
    ? "用户档案"
    : file === "MEMORY.md"
      ? "长期记忆"
      : "日记 · " + file.slice(0, 10);
}

async function renderSummaries(host, filter = "", initial = null, onChange = null) {
  const rows = initial || (await api("memory/summaries"));
  if (!host.isConnected) return;
  host.replaceChildren();
  const visible = rows.filter(
    (r) =>
      !filter ||
      (filter === "pending" ? r.state === "待确认" : r.file === filter),
  );
  if (!visible.length && filter) return;
  const pending = visible.filter((r) => r.state === "待确认").length;
  add(
    host,
    "h3",
    `记忆总结 · 待确认 ${pending} 条 · 已保存 ${visible.length - pending} 条`,
  );
  if (!filter) {
    const queue = await api("memory/review-status");
    add(
      host,
      "p",
      `后台排队 ${queue.waiting} 条 · 已处理 ${queue.done} 条 · 失败 ${queue.failed} 条`,
    );
    if (queue.failed)
      action(host, "重试失败的总结", async () => {
        if (
          !(await confirmChange(
            "重新发送失败的发言？",
            "仅使用已授权的记忆模型，可能产生费用。",
            "重试",
          ))
        )
          return;
        await api("memory/review-retry", {});
        await renderSummaries(host);
      });
    action(host, "刷新总结", () => renderSummaries(host));
    if (!visible.length)
      add(
        host,
        "p",
        data.model_roles?.mem === "off"
          ? "还没有总结，配置记忆模型后可以整理历史资料。"
          : "还没有总结。点击立即整理可从历史发言和笔记生成草稿。",
      );
  }
  for (const r of visible.sort(
    (a, b) => (filter && filter !== "pending" ? -1 : 1) * (Number(b.state === "待确认") - Number(a.state === "待确认")),
  )) {
    const box = card(
      host,
      `${r.state} · ${summaryFile(r.file)} · ${r.topic}`,
      r.summary,
    );
    add(box, "small", `${r.origin} · ${r.stamp.slice(0, 10)}`);
    if (r.prior)
      add(box, "p", `已有同主题记录，保存将替代「${r.prior}」`, "error");
    const evidence = add(box, "details", "");
    add(evidence, "summary", `查看 ${r.sources.length} 条原文依据`);
    for (const d of r.sources) {
      add(evidence, "strong", d.label + " · " + d.day);
      add(evidence, "p", d.text);
    }
    const apply = async (op, summary = "") => {
      await api(`memory/summaries/${r.id}`, {
        version: r.version,
        action: op,
        summary,
        previous: r.previous,
      });
      if (initial) {
        const next = await api("memory/summaries");
        initial.splice(0, initial.length, ...next);
      }
      if (onChange) return onChange();
      await renderSummaries(host, filter, initial);
    };
    if (r.state === "待确认") {
      const form = add(box, "form", "");
      const edit = field(form, "核对总结", "summary", r.summary, "textarea");
      edit.maxLength = 240;
      submit(form, "确认保存到" + summaryFile(r.file), async (values) => {
        if (
          r.previous &&
          !(await confirmChange(
            "确认替代同主题记忆？",
            `${r.prior}\n→ ${values.summary}`,
            "保存新版本",
          ))
        )
          return;
        await apply("accept", values.summary);
      });
      action(box, "拒绝此条", () => apply("reject"));
    } else
      action(box, "撤回总结", async () => {
        if (
          await confirmChange(
            "撤回这条总结？",
            "停止在后续对话中引用，保留原始资料。",
            "撤回",
          )
        )
          await apply("revoke");
      });
  }
}

async function reviewSources(host, reload, page = 0) {
  host.textContent = "正在本机筛选可用来源…";
  const plan = await api(`memory/review?page=${page}`);
  if (!host.isConnected) return;
  host.replaceChildren();
  if (plan.revision !== data.model_roles.revision) {
    host.textContent = "模型用途已变化，请重新打开设置。";
    return;
  }
  add(
    host,
    "strong",
    `第 ${page + 1} 批 · 检查 ${plan.scanned} 条 · 可选 ${plan.rows.length} 条`,
  );
  add(
    host,
    "p",
    "每批最多 24 条普通发言、6 条档案或长期笔记、6 条日记。排除私聊、归档、项目、附件及识别出的敏感片段。请核对下方实际发送内容。",
  );
  const list = add(host, "div", "");
  list.style.maxHeight = "38vh";
  list.style.overflowY = "auto";
  const checks = plan.rows.map((d) => {
    const label = add(list, "label", "", "sheet");
    label.style.display = "block";
    const input = add(label, "input", "");
    input.type = "checkbox";
    input.checked = true;
    add(label, "strong", d.label + " · " + d.day);
    add(label, "p", d.text);
    return input;
  });
  if (!checks.length)
    add(
      host,
      "p",
      "没有可发送的资料，未调用模型。可换一批，或检查是否有可检索的普通对话及笔记。",
    );
  if (page) action(host, "上一批", () => reviewSources(host, reload, page - 1));
  if (plan.more)
    action(host, "下一批", () => reviewSources(host, reload, page + 1));
  if (!checks.length) return;
  action(host, "全选或清空", () => {
    const next = checks.some((c) => !c.checked);
    checks.forEach((c) => (c.checked = next));
  });
  const status = add(host, "p", "");
  host.scrollIntoView({ block: "nearest" });
  action(
    host,
    "总结选中资料",
    async () => {
      const sources = plan.rows
        .filter((d, i) => checks[i].checked)
        .map((d) => d.key);
      if (!sources.length) {
        status.textContent = "请至少选择一条资料。";
        return;
      }
      if (
        !(await confirmChange(
          "将选中的原文发送给记忆模型？",
          `${modelDestination(plan.provider)}\n本次发送 ${sources.length} 条，每条最多 550 字，可能产生费用。只生成待确认草稿，不改动手写内容。`,
          "发送并总结",
        ))
      )
        return;
      const controls = host.querySelectorAll("button,input");
      for (const el of controls) el.disabled = true;
      status.textContent = "模型正在整理，请稍候…";
      try {
        const r = await api("memory/review", {
          revision: plan.revision,
          sources,
          consent: true,
        });
        if (!host.isConnected) return;
        host.replaceChildren();
        add(host, "strong", `已整理 ${r.scanned} 条 · 待确认 ${r.pending} 条`);
        add(
          host,
          "p",
          `模型建议 ${r.proposed} 条 · 重复或已撤回 ${r.duplicate} 条 · 冲突 ${r.conflict} 条 · 不合适 ${r.skipped} 条`,
        );
        if (!r.proposed)
          add(
            host,
            "p",
            "模型未提炼出适合保存的内容。原文保留，可换一批资料。",
          );
        if (plan.more)
          action(host, "下一批", () => reviewSources(host, reload, page + 1));
        await reload();
        host.scrollIntoView({ block: "nearest" });
      } catch (e) {
        status.textContent = e.message;
        status.className = "error";
        for (const el of controls) el.disabled = false;
      }
    },
    true,
  );
}
