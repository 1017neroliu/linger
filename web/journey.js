// 复用任务中心的视图与确认组件，所有写入均在用户操作后发起。
async function researchDesk() {
  modal("持续研究");
  const container = add(panel, "div", "");
  action(container, "返回任务中心", tasks);
  add(
    container,
    "p",
    "只做一次研究时，在普通模型对话输入「/研究 主题，比较来源并保存报告」。下面的计划每周核对指定页面，末期合并为终稿。",
  );
  const f = add(container, "form", "", "sheet");
  field(f, "研究目标", "goal").maxLength = 240;
  field(
    f,
    "公开 HTTPS 来源 · 每行一个，2 至 5 个站点",
    "urls",
    "",
    "textarea",
  ).rows = 4;
  const days = field(f, "持续天数 · 0 表示一个自然月", "days", 0, "number");
  days.min = 0;
  days.max = 90;
  const choices = [...provider.options]
    .filter((o) => o.value !== "offline")
    .map((o) => [o.value, o.textContent]);
  choices.unshift(["auto", "自动选择 · 仅本机模型"]);
  field(
    f,
    "执行模型",
    "provider",
    provider.value === "offline" ? "ollama" : provider.value,
    choices,
  );
  let outline = null;
  const preview = add(f, "div", "");
  f.oninput = () => {
    outline = null;
    preview.replaceChildren();
  };
  action(f, "让模型拆解步骤（可选）", async (e) => {
    if (!f.reportValidity()) return;
    const button = e.currentTarget;
    const fields = Object.fromEntries(new FormData(f));
    const model = await api(`research/model/${fields.provider}`);
    if (!confirm(`将研究目标交给 ${model.name} 生成步骤，可能计费。确认吗？`))
      return;
    button.disabled = true;
    try {
      const result = await api("research/outline", {
        ...fields,
        provider: model.provider,
        urls: fields.urls
          .split(/\n/)
          .map((x) => x.trim())
          .filter(Boolean),
        target: model.version,
      });
      if (
        JSON.stringify(fields) !==
        JSON.stringify(Object.fromEntries(new FormData(f)))
      )
        return;
      outline = result;
      preview.replaceChildren();
      for (const step of outline.steps)
        add(
          preview,
          "p",
          `${step.name} · 前置 ${step.requires.join("、") || "无"} · ${step.check}`,
        );
      action(preview, "移除拆解", () => {
        outline = null;
        preview.replaceChildren();
      });
    } finally {
      button.disabled = false;
    }
  });
  submit(f, "核对计划", async (v) => {
    const model = await api(`research/model/${v.provider}`);
    const urls = v.urls
      .split(/\n/)
      .map((x) => x.trim())
      .filter(Boolean);
    const n = Number(v.days);
    if (
      !confirm(
        `确认持续研究「${v.goal}」？\n${n ? n + " 天" : "一个自然月"}，每七天一次，最后一期合并。每期向 ${model.name} 发送目标、网页内容和历史报告，可能产生费用。每页最多尝试三次。每期最多 ${1 + 2 * (outline?.steps.length || 0)} 次分析与汇总，服务商重试另计。\n${urls.join("\n")}`,
      )
    )
      return;
    await api("research", {
      ...v,
      provider: model.provider,
      urls,
      outline,
      target: model.version,
    });
    await refresh();
    await researchDesk();
  });
  const rows = await api("research");
  if (!container.isConnected) return;
  for (const w of rows) {
    const box = card(
      container,
      w.goal,
      `${w.state} · ${w.tokens} tokens · ${w.cost ? "约 ¥" + w.cost.toFixed(4) : "暂无费用估算"}`,
    );
    for (const s of w.steps)
      add(
        box,
        "p",
        `第 ${s.seq} 期 · ${new Date(s.due * 1000).toLocaleString()} · ${s.state} ${s.detail}`,
      );
    const log = add(box, "details", "");
    add(log, "summary", "查看执行记录");
    for (const item of w.events)
      add(
        log,
        "p",
        `${new Date(item.stamp * 1000).toLocaleString()} · ${item.detail}`,
      );
    jump(box, w.sid);
    if (w.steps.some((s) => s.state === "完成"))
      action(box, "查看版本", () => showDraft(w.draft));
    for (const name of {
      等待: ["暂停", "取消"],
      暂停: ["继续", "取消"],
      运行中: ["取消"],
      待核: ["重试", "取消"],
      待验收: ["验收", "取消"],
    }[w.state] || []) {
      action(box, name, async () => {
        if (
          !confirm(
            `${name}「${w.goal}」？已产生的费用无法撤销。重试可能再次计费。`,
          )
        )
          return;
        await api(`research/${w.id}`, { action: name, revision: w.revision });
        await researchDesk();
      });
    }
  }
  action(container, "刷新研究进度", researchDesk);
}
function skipPreference(id) {
  if (controller) return warn(Error("请等待当前回复结束"));
  if (dialog.open) dialog.close();
  input.value = `本次例外 #${id}，` + input.value.replace(/^本次例外 #\d+，/, "");
  syncRequired();
  input.focus();
}
function showRuleSources(el, rows) {
  if (!rows.length) return;
  const box = add(el, "details", "");
  add(box, "summary", "根据什么 · 本轮参考偏好");
  for (const r of rows) {
    add(box, "p", `${r.origin} · ${r.scene} · ${r.rule}`);
    action(box, "本次例外", () => skipPreference(r.id));
  }
  add(box, "small", "例外只跳过下一次发送时写明的规则，回复结束后失效。原聊天仍保留。");
  action(box, "更新或忘记偏好", experienceDesk);
}
async function experienceDesk() {
  modal("经验与近况");
  const container = add(panel, "div", "");
  action(container, "返回任务中心", tasks);
  const info = await api("experience");
  if (!container.isConnected) return;
  for (const item of info.skill_candidates || []) {
    const box = card(container, "建议保存为技能", `近 30 天在 ${item.sessions} 个会话成功 ${item.successes}/${item.runs} 次，平均耗时 ${item.ms} 毫秒。`);
    add(box,"pre",item.body);
    const name=field(box,"技能名称","recipeName","","text",false);
    name.maxLength=40;
    async function decide(save) {
      const value=name.value.trim();
      if (save && !value) return name.focus();
      if (save && !await confirmChange("保存并启用技能",`运行方式：/运行技能 ${value}。仅保存方法与合成示例。`,"确认保存")) return;
      await api(`skill-candidates/${item.recipe}`,{name:save?value:"",latest:item.latest,version:item.version});
      await experienceDesk();
    }
    action(box,"保存并启用",()=>decide(true));
    action(box,"暂不保存",()=>decide(false));
  }
  function edit(box, item = {}) {
    if (box.querySelector("form")) return;
    const f = add(box, "form", "");
    field(f, "偏好内容", "rule", item.rule || "").maxLength = 240;
    field(
      f,
      "适用场景",
      "scene",
      item.scene || "技术分析",
      ["技术分析", "写作", "推荐", "编程", "总结", "全局"].map((s) => [s, s]),
    );
    add(
      f,
      "small",
      "匹配后发送给所选模型。编程偏好还会在 Pi 启动卡中展示，并使用独立会话。",
    );
    if (item.id && item.source?.startsWith("m"))
      add(f, "p", "修改内容或场景后，来源改为手动设置。原发言整条退出聊天上下文、检索、总结和推荐，依赖该发言的其他规则会停用。原聊天和旧备份保留。");
    submit(f, "确认启用", async (v) => {
      await api("experience", { ...item, ...v, enabled: true });
      await experienceDesk();
    });
  }
  const basics = card(
    container,
    "偏好规则",
    "候选仅供参考，启用后才会作为场景规则使用。应用次数表示送入上下文，不能证明模型实际遵循。",
  );
  action(basics, "新建偏好", () => edit(basics));
  for (const r of info.saved) {
    const box = card(
      container,
      `${r.scene} · ${r.enabled ? "启用" : "停用"}`,
      r.rule,
    );
    add(
      box,
      "p",
      `版本 ${r.revision} · 应用 ${r.uses} 次 · 正向反馈 ${r.likes}/${r.reviews}`,
    );
    add(box, "p", r.origin);
    if (r.enabled) action(box, "本次例外", () => skipPreference(r.id));
    action(box, "编辑并更新", () => edit(box, r));
    action(box, "忘记偏好", async () => {
      const effect = r.source?.startsWith("m")
        ? "关联的整条发言将从聊天上下文、检索、总结和推荐中排除。其他依赖该来源的偏好也会停用。"
        : "反馈记录仍保留，当前候选不再推荐。";
      if (!(await confirmChange("忘记这条偏好？",
        `清除规则和版本。${r.source ? effect : ""}保留原聊天、独立笔记、已设提醒和旧备份，无法撤回已外发内容。`, "确认忘记"))) return;
      await api(`experience/${r.id}/forget?revision=${r.revision}`, {});
      await experienceDesk();
    });
    const versions = info.history.filter((v) => v.rule_id === r.id);
    if (versions.length) {
      const history = add(box, "details", "");
      add(history, "summary", "查看旧版本");
      for (const v of versions) {
        add(history, "p", `v${v.revision} · ${v.scene} · ${v.rule}`);
        action(history, `恢复 v${v.revision}`, async () => {
          if (
            !confirm(
              `将规则恢复为「${v.rule}」并${v.enabled ? "启用" : "停用"}？${r.source?.startsWith("m") ? "修改内容或场景后，原发言将退出上下文、检索、总结和推荐，保留原聊天和旧备份。" : ""}`,
            )
          )
            return;
          await api("experience", {
            ...r,
            scene: v.scene,
            rule: v.rule,
            enabled: !!v.enabled,
          });
          await experienceDesk();
        });
      }
    }
    action(box, "删除规则", async () => {
      if (
        !(await confirmChange(
          "删除规则",
          "删除此规则和版本历史。原发言或反馈保留，仍可能作为候选。",
          "确认删除",
        ))
      )
        return;
      await api(`experience/${r.id}/remove?revision=${r.revision}`, {});
      await experienceDesk();
    });
    action(box, r.enabled ? "停用" : "重新启用", async () => {
      await api("experience", { ...r, enabled: !r.enabled });
      await experienceDesk();
    });
  }
  for (const c of info.candidates) {
    const box = card(container, "候选 · " + c.basis, c.rule);
    action(box, "核对规则", () => edit(box, c));
  }
  if (info.skills.length) {
    add(container, "h3", "技能使用情况");
    for (const s of info.skills)
      card(
        container,
        `${s.name} · v${s.revision}`,
        `使用 ${s.uses} 次 · 正向反馈 ${s.likes}/${s.reviews}`,
      );
  }
  add(container, "h3", "可复用的方法");
  for (const item of info.methods) {
    const box = card(container, item.goal, `已验收 · ${item.periods} 期`);
    action(box, "提炼为技能", () =>
      extensions("技能", "请核对适用范围和触发词后保存。", {
        body: `研究目标：${item.goal}\n1. 明确比较标准。\n2. 每周读取两个不同站点的原文，记录时间和完整网址。\n3. 对比上一期的变化、反例与证据空缺。\n4. 合并历次报告，形成建议、备选与迁移步骤。`,
      }),
    );
  }
  for (const item of info.failures)
    card(container, "待核 · " + item.goal, item.detail);
  add(container, "h3", "近期提醒");
  for (const item of info.schedule)
    card(container, new Date(item.due * 1000).toLocaleString(), item.text);
  add(container, "h3", "最近进展");
  for (const s of info.progress) {
    const box = card(
      container,
      s.title,
      s.receipt || s.last_goal || "暂无文件写回记录",
    );
    add(
      box,
      "small",
      s.tokens ? `Pi 累计回传 ${s.tokens} tokens · 费用另计` : "未收到 Pi 用量",
    );
    jump(box, s.id);
    if (s.until > Date.now() / 1000)
      action(box, "恢复主动提示", async () => {
        await api(`experience/${s.id}/resume`, {});
        await experienceDesk();
      });
  }
}
function qualityPanel(container, q) {
  const root = card(container, q.enabled ? "正在记录使用情况" : "使用记录已关闭");
  if (q.count) {
    const stats = add(root, "details", "");
    add(stats, "summary", `查看 ${q.count} 条记录的统计`);
    if (q.success[1] || q.cancelled)
      add(stats, "p", `已核实成功 ${q.success[0]} 项，共 ${q.success[1]} 项委托，另有 ${q.cancelled} 项已撤销。`);
    if (q.inbox[1] || q.missed || q.quiet || q.confirmed || q.read) {
      if (q.inbox[0] != null)
        add(stats, "p", `${q.inbox[1]} 次提醒中，95% 在 ${Math.round(q.inbox[0])} 毫秒内进入动态。`);
      add(stats, "p", `停机错过 ${q.missed} 次，静默 ${q.quiet} 次，确认收到系统通知 ${q.confirmed} 次，已读 ${q.read} 次。`);
    }
    if (q.helpful[1]) {
      add(stats, "p", `共 ${q.helpful[1]} 条建议，${q.helpful[0]} 条有用或已采纳，${q.pending} 条未反馈。`);
      add(stats, "p", q.sufficient ? "可以开始复盘。" : "未满 14 天或 20 条，暂不增加推送。");
    }
  }
  for (const issue of q.disturbed) {
    const label = `复查打扰反馈 · ${new Date(issue.stamp*1000).toLocaleString()}`;
    if (issue.item) action(root, label, () => daily.inbox(issue.item));
    else add(root, "small", label + " · 原动态已删除");
  }
  const detail = add(root, "details", "");
  add(detail, "summary", "使用成本与试用日记");
  add(detail, "p", "用量以本机计费表为准，审批单列。日记只记分类，不采集正文、路径或音频。");
  const raw = add(detail, "details", "");
  add(raw, "summary", `查看版本 ${q.build} 的原始数据`);
  add(raw, "pre", JSON.stringify({结果:q.outcomes, 中位数:q.medians, 近期日记:q.diary}, null, 2));
  const comparison = add(raw, "pre", "");
  for (const build of q.builds.filter(b => b !== q.build)) action(raw, `对照 ${build}`, async () => {
    const other = await api(`quality?build=${encodeURIComponent(build)}`);
    comparison.textContent = JSON.stringify({构建:build, 成功:other.success, 中位数:other.medians}, null, 2);
  });
  if (q.enabled) {
    const diary = add(detail, "form", "");
    const types = ["无","提醒","续办","记忆","建议","附件","模型","恢复","界面"].map(x=>[x,x]);
    field(diary, "今天省心的事", "helpful", "无", types);
    field(diary, "今天需要补救的事", "rework", "无", types);
    submit(diary, "记录今天", async values => { await api("quality/diary", values); await recoveryDesk(); });
    for (const task of q.pending_burden) {
      const form = add(detail, "form", "");
      add(form, "p", `委托 #${task.id} · ${new Date(task.stamp*1000).toLocaleString()}`);
      for (const [key,label] of Object.entries({questions:"补充轮数",repeats:"重复说明次数",actions:"主动操作次数（不含审批）"})) {
        const count = field(form, label, key, "", "number");
        count.min = 0; count.max = 1000;
      }
      submit(form, "记录本次负担", async values => {
        await api(`quality/burden/${task.id}`, Object.fromEntries(Object.entries(values).map(([k,v])=>[k,Number(v)])));
        await recoveryDesk();
      });
    }
  }
  action(root, q.enabled ? "关闭质量记录" : "启用质量记录", async () => {
    await api("quality/settings", {enabled:!q.enabled}); await recoveryDesk();
  });
  action(root, "清除质量记录", async () => {
    if (!await confirmChange("清除本机指标？", "清除所有构建的事件、日记及本周选择。保留任务、发布恢复点、撤回记录和审批。", "确认清除")) return;
    await api("quality/settings", {enabled:q.enabled,clear:true}); await recoveryDesk();
  });
}
async function recoveryDesk() {
  modal("改进与恢复");
  const container = add(panel, "div", "");
  action(container, "返回任务中心", tasks);
  const [info, points, q] = await Promise.all([api("experience"), api("recovery"), api("quality")]);
  if (!container.isConnected) return;
  qualityPanel(container, q);
  add(container,"p","每周聚焦一项重复问题。先调整交互、偏好或技能，再考虑代码。试用仅限本人这台设备，先验收临时实例并人工批准。");
  if (q.week) {
    const issue = q.week;
    const box = card(container, `本周 · ${issue.kind} · ${issue.hits} 次`, issue.expected);
    add(box, "p", "失败样本时间 · " + issue.samples.map(t=>new Date(t*1000).toLocaleString()).join("、"));
    add(box, "p", issue.risk + issue.undo);
    action(box, "核对偏好", experienceDesk);
    action(box, "管理技能", () => extensions());
    action(box, "核对改进任务", () => {
      if (controller || input.value.trim() || pendingFiles.length) return warn(Error("请先处理当前草稿或附件"));
      dialog.close();
      input.value=`/改进 ${issue.kind}：${issue.expected} ${issue.risk} ${issue.undo}`;
      input.dispatchEvent(new Event("input")); input.focus();
    });
  }
  for (const issue of info.proposals || []) {
    const box=card(container,`${issue.priority} · ${issue.kind} · 七天内 ${issue.hits} 次`,issue.proposal);
    if (!q.week && q.enabled && issue.hits>=2) action(box,"选为本周问题", async () => {
      await api("quality/week", {kind:issue.kind,latest:issue.latest}); await recoveryDesk();
    });
    action(box,"忽略本批",async()=>{
      await api(`improvements/${encodeURIComponent(issue.kind)}/dismiss`,{latest:issue.latest});
      await recoveryDesk();
    });
  }
  for (const issue of info.issues) card(container, `重复反馈 · ${issue.n} 次`, issue.reason);
  if (!points.length) add(container, "p", "暂无恢复点");
  for (const point of points) {
    const box = card(
      container,
      point.file + (point.reason ? " · " + point.reason : ""),
      new Date(point.stamp * 1000).toLocaleString() + " · " + point.candidate,
    );
    if (point.status) {
      add(box, "small", `${point.status} · ${point.quality.状态}`);
      const details = add(box, "details", "");
      add(details, "summary", "查看评估记录与版本");
      add(details, "pre", JSON.stringify({原版: point.baseline, 评估: point.quality, 原版指纹: point.before, 候选指纹: point.version}, null, 2));
    }
    for (const round of point.rounds || []) add(box, "p", `第 ${round.number} 轮 · ${round.reason || (round.benefit ? "有收益" : "无收益")}`);
    if (point.available && point.quality?.可试用 && !point.rounds.some(r=>r.reason)) {
      const number = point.rounds.length + 1;
      action(box, `核对第 ${number} 轮试用结果`, async () => {
        if (!await confirmChange("导入独立试用报告？", "请先核对本轮费用与收益。退化或连续两轮无收益会撤回该版本。托管服务将在空闲时恢复，其余服务需手动重启。", "确认核对并按结果处理")) return;
        await api("recovery/round", {key:point.key,version:point.version,number}); await recoveryDesk();
      });
    }
    if (point.canary) action(box, "灰度启动并观察", async () => {
      if (!await confirmChange("切换本机服务？", `版本 ${point.version}。先运行独立实例验收，空闲时短暂中断连接并切换。观察 60 秒，健康检查失败会回退文件并重启。`, "确认灰度")) return;
      await api("recovery/canary",{key:point.key,version:point.version});
      await recoveryDesk();
    });
    if (!point.available) {
      if (point.canary || ["已回退", "灰度观察中", "等待灰度预检", "等待服务回退"].includes(point.status)) continue;
      add(box, "p", point.status === "待恢复" ? "发布中断，等待启动核验。" : "文件版本已变化，无法直接恢复。");
      continue;
    }
    action(box, "回滚文件", async () => {
      if (
        !(await confirmChange(
          "恢复文件",
          `将 ${point.file} 恢复到本次修改前。${point.managed ? "空闲核对通过后将重启服务，连接会短暂中断。" : "不会自动重启。"}`,
          "确认回滚",
        ))
      )
        return;
      await api("recovery", point);
      for (const file of point.files || [point.file]) {
        if (file.endsWith(".css")) refreshStyle(file.slice(4));
      }
      await recoveryDesk();
    });
  }
}

function localPlanCandidate(text) {
  return (
    text.length <= 3000 &&
    !/不要|不用|不必|先别|无需|禁止|暂不|源码|项目代码|调研|联网|搜索|研究|每周|每天|https?:/i.test(
      text,
    ) &&
    /写入|写到|另存|保存|报告|提醒|回忆|回顾/.test(text)
  );
}
async function executionDesk(suggestion) {
  const plan = suggestion?.operations ? suggestion : null;
  const startingSid = sid,
    originalInput = input.value;
  modal(plan?.scope ? "接续未完成步骤" : plan ? "核对执行计划" : "多步执行");
  action(panel, "返回任务中心", tasks);
  if ( controller || pendingFiles.length) {
    add(panel, "p", "请先切换到没有待发附件的普通对话，并等待当前任务结束。");
    return;
  }
  const form = add(panel, "form", "", "sheet");
  const goal = field(
    form,
    "要完成的事",
    "goal",
    plan ? plan.goal.replaceAll("「", "“").replaceAll("」", "”") : input.value,
    "textarea",
  );
  if (plan) {
    add(
      form,
      "small",
      plan.scope
        ? "仅补做尚未完成的操作，输入资料会重新读取。"
        : "按你的描述在本机拟定，可取消不需要的步骤。",
    );
    for (const row of plan.receipts) add(form, "p", "已完成 · " + row);
    for (const row of plan.warnings) add(form, "p", row, "error");
  }
  goal.rows = 3;
  goal.maxLength = 3000;
  goal.placeholder =
    "例如：对比两份周报，总结本周新增风险，明天上午九点提醒我复查。";
  add(
    form,
    "p",
    plan
      ? "仅执行下方选中的步骤。写入、保存和提醒仍需单独确认。"
      : "可直接输入目标后点「让模型规划步骤」，也可自己勾选。访问文件须手动指定。",
  );
  const checks = {};
  for (const label of ["时间", "回忆", "报告", "写入", "提醒"])
    checks[label] = field(
      form,
      label === "报告"
        ? "保存到我的产物"
        : label === "写入"
          ? "写入工作区文件"
          : label === "提醒"
            ? "创建一次提醒"
            : label === "时间"
              ? "查看当前时间"
              : "检索历史记忆",
      label,
      "yes",
      "checkbox",
      false,
    );
  const output = field(form, "目标文件名", "destination", "", "text", false);
  output.maxLength = 120;
  const files = add(form, "fieldset", "");
  add(files, "legend", "读取普通工作区文件 · 最多 6 个");
  const preview = add(form, "p", "");
  preview.role = "status";
  function compose() {
    const selected = [...files.querySelectorAll("input:checked")].map(
      (el) => el.value,
    );
    const ops = Object.keys(checks).filter((key) => checks[key].checked);
    if (selected.length) ops.unshift("读取");
    output.parentElement.hidden = !checks["写入"].checked;
    output.required = checks["写入"].checked;
    preview.textContent = ops.length
      ? ops.join(" → ")
      : "请至少选择一个步骤或输入文件。";
    return { selected, ops };
  }
  form.onchange = compose;
  compose();
  const names = plan ? plan.files : await api("workspace/files");
  if (!form.isConnected) return;
  if (!names.length)
    add(files, "small", plan ? "此计划没有指定输入文件。" : "工作区暂无可读文本。可用离线指令 /写入 创建。");
  for (const name of names) {
    if (plan?.scope && !plan.files.includes(name)) continue;
    const choice = field(files, name, "file", name, "checkbox", false);
    choice.checked = !!plan?.files.includes(name);
  }
  if (plan) {
    for (const [key, check] of Object.entries(checks)) {
      check.checked = plan.operations.includes(key);
      check.disabled = !!plan.scope && !check.checked;
    }
    output.value = plan.output;
    output.readOnly = !!plan.scope;
    compose();
    if (!plan.scope)
      action(form, "仅普通回答", () => {
        if (startingSid !== sid || controller || input.value !== originalInput)
          return;
        dialog.close();
        sendChat(plan.goal, null, "", true);
      });
  }
  function composeCommand() {
    const { selected, ops } = compose();
    if (!ops.length || selected.length > 6)
      return warn(Error("请选择步骤，输入文件不超过六个。"));
    if (/[「」]/.test(goal.value))
      return warn(Error("请移除目标中的「」，从文件列表选择输入。"));
    const target = output.value.trim();
    if (
      output.required &&
      !/^[\p{L}\p{N}_-][\p{L}\p{N}_ .-]{0,119}$/u.test(target)
    )
      return warn(Error("请填写有效的工作区文件名"));
    const command = [
      `/执行 ${ops.join(",")}`,
      goal.value.trim(),
      ...selected.map((n) => `读取「${n}」`),
      output.required ? `写入「${target}」` : "",
    ]
      .join(" ")
      .trim();
    if (command.length > 8000) return warn(Error("任务内容过长，请精简后重试"));
    return command;
  }
  const outline = add(form, "div", "", "outlineReview");
  let review = null;
  function clearPlan() {
    review = null;
    outline.replaceChildren();
    run.textContent = plan ? "确认并执行" : "填入普通对话";
  }
  form.addEventListener("input", clearPlan);
  const generate = action(form, "让模型规划步骤", async () => {
    if (!form.reportValidity()) return;
    const discover = !plan && !compose().ops.length;
    const draftCommand = () =>
      discover ? goal.value.trim() : composeCommand();
    const command = draftCommand();
    if (!command) return;
    if (providerKind() === "offline" || simulate)
      return warn(Error("请先选择可用的模型"));
    const engine = provider.value;
    const model = await api(`research/model/${engine}`);
    if (
      !form.isConnected ||
      controller ||
      engine !== provider.value ||
      command !== draftCommand() ||
      (discover && compose().ops.length)
    )
      return;
    if (
      !confirm(
        `将下列目标、步骤和文件名发给 ${model.name} 规划，可能计费。规划时不会发送文件内容或历史对话。确认计划后，每次生成报告、写入或提醒前会用同一模型复核草稿和本轮资料，最多补正两次，另计费用。\n${command}`,
      )
    )
      return;
    generate.disabled = run.disabled = true;
    clearPlan();
    add(outline, "p", "正在规划，尚未执行…");
    try {
      const result = await api("executions/outline", {
        text: command,
        discover,
        provider: engine,
        target: model.version,
      });
      if (
        !form.isConnected ||
        controller ||
        engine !== provider.value ||
        command !== draftCommand() ||
        (discover && compose().ops.length)
      )
        return;
      if (discover) {
        for (const step of result.outline.steps)
          checks[step.name].checked = true;
        compose();
      }
      review = result;
      outline.replaceChildren();
      add(outline, "strong", "模型建议 · 核对后才执行，草稿复核另计费用");
      for (const step of result.outline.steps) {
        const box = card(outline, step.name, step.check);
        add(box, "small", "前置步骤 · " + (step.requires.join("、") || "无"));
      }
      action(outline, "移除模型规划", clearPlan);
      run.textContent = "确认并执行";
    } finally {
      generate.disabled = run.disabled = false;
      if (!review) outline.replaceChildren();
    }
  });
  const run = submit(form, plan ? "确认并执行" : "填入普通对话", async () => {
    const command = composeCommand();
    if (!command) return;
    if (review && command !== review.command) {
      clearPlan();
      return warn(Error("内容变化，请重新核对步骤"));
    }
    if (plan || review) {
      if (
        startingSid !== sid ||
        controller ||
        input.value !== originalInput ||

        pendingFiles.length
      )
        return warn(Error("对话或草稿已变化，请重新核对"));
      if (providerKind() === "offline")
        return warn(Error("请先选择支持工具的模型"));
      dialog.close();
      return sendChat(command, null, plan?.scope || "", false, 0, review);
    }
    if (
      input.value &&
      input.value !== goal.value &&
      !confirm("用任务指令替换输入框草稿？")
    )
      return;
    dialog.close();
    input.value = command;
    input.focus();
    if (providerKind() === "offline")
      $("#privacy").textContent = "请选择支持工具调用的模型后发送。";
  });
}

async function executionHistory() {
  modal("执行记录");
  action(panel, "返回任务中心", tasks);
  action(panel, "刷新记录", executionHistory);
  const container = add(panel, "div", "");
  const rows = await api("executions");
  if (!container.isConnected) return;
  if (!rows.length)
    add(
      container,
      "p",
      "还没有执行记录。通过「多步执行」或 /研究 发起任务后，可在此查看最近 40 次记录。",
    );
  const labels = {
    read: "读取文件",
    time: "查询时间",
    recall: "检索记忆",
    artifact: "保存报告",
    write: "写入文件",
    schedule: "安排提醒",
    search: "联网搜索",
    fetch: "读取网页",
  };
  for (const row of rows) {
    const box = card(
      container,
      `${row.mode} · ${row.state}`,
      row.goal || "原问题不可用",
    );
    const u = row.usage;
    add(
      box,
      "small",
      `${new Date(row.created).toLocaleString()} · ${u.calls} 次请求 · ${u.tokens || 0} tokens · ${u.cost ? "约 ¥" + u.cost.toFixed(5) : "暂无费用估算"}`,
    );
    const list = add(box, "ol", "");
    for (const item of row.actions)
      add(
        list,
        "li",
        `${labels[item.tool] || item.tool} · ${item.state} ${item.receipt}`,
      );
    if (row.steps) add(box, "p", "待核对 · " + row.steps);
    if (row.recovery) {
      add(box, "small", `任务 ${row.recovery.trace} · 已尝试 ${row.recovery.attempts}/3 次`);
    }
    if (row.recovery && ["排队中", "分析中", "等待恢复"].includes(row.state)) {
      action(box, "取消后台分析", async () => {
        await api(`recovery-tasks/${encodeURIComponent(row.recovery.trace)}/cancel`, {});
        await executionHistory();
      });
    }
    if (row.linked) add(box, "small", "已接续，请查看后续记录");
    else if (
      row.mode === "本地执行" &&
      !["已完成", "进行中"].includes(row.state)
    ) {
      action(box, "接续未完成步骤", async () => {
        if (controller || pendingFiles.length || input.value.trim())
          return warn(Error("请先结束当前任务并清空草稿与附件"));
        const plan = await api("executions/plan", { scope: row.scope });
        if (
          !box.isConnected ||
          controller ||
          pendingFiles.length ||
          input.value.trim()
        )
          return;
        dialog.close();
        await openSession(plan.sid);
        if (sid === plan.sid) await executionDesk(plan);
      });
    }
    jump(box, row.sid);
  }
}

async function projectHandoff(text, key) {
  const sourceSid = sid,
    draft = input.value;
  const goal = text.replace(/^\/\S+\s+/, "").trim();
  if (!goal) return warn(Error("请说明想交给 Pi 的任务"));
  modal("核对项目交接");
  const root = add(panel, "div", "", "handoffReview");
  const about = card(root, data.projects[key], goal);
  add(
    about,
    "small",
    "在本对话中处理。下方资料默认不选，最多附上四条。启动时另行确认模型和项目范围。",
  );
  const loading = add(root, "p", "正在查找相关记忆和本项目写入回执…");
  const [hits, receipts] = await Promise.all([
    api("recall", { query: goal.slice(0, 200), local_only: true }),
    api(`projects/${key}/receipts`),
  ]);
  if (
    !root.isConnected ||
    controller ||
    sid !== sourceSid ||

    input.value !== draft
  )
    return;
  loading.remove();
  const chosen = new Map();
  const status = add(root, "p", "已选 0 / 4 条");
  status.role = "status";
  function group(title, items) {
    if (!items.length) return;
    add(root, "h3", title);
    for (const item of items) {
      const label = add(root, "label", "", "handoffEntry");
      const check = add(label, "input", "");
      check.type = "checkbox";
      const copy = add(label, "span", "");
      add(copy, "small", item.name);
      add(copy, "span", item.body);
      check.onchange = () => {
        if (check.checked && chosen.size >= 4) {
          check.checked = false;
          status.textContent = "已选 4 / 4 条，请先取消一条。";
          return;
        }
        if (check.checked) chosen.set(item.key, item.kind);
        else chosen.delete(item.key);
        status.textContent = `已选 ${chosen.size} / 4 条`;
      };
    }
  }
  group(
    "项目决定、待办和回执",
    receipts.slice(0, 5).map((r) => ({
      kind: "receipt",
      key: r.key,
      name: `会话 ${r.sid} · ${new Date(r.stamp).toLocaleString()}`,
      body: r.receipt,
    })),
  );
  group(
    "相关记忆",
    hits.slice(0, 4).map((r) => ({
      kind: "memory",
      key: r.digest,
      name: r.source,
      body: r.text.slice(0, 550),
    })),
  );
  const actions = add(root, "div", "", "handoffActions");
  action(actions, "返回编辑", () => dialog.close());
  action(
    actions,
    "继续到 Pi 审批",
    async (e) => {
      if (
        controller ||
        uploading ||
        sid !== sourceSid ||

        pendingFiles.length ||
        input.value !== draft
      )
        return warn(Error("对话或输入已变化，请重新核对"));
      e.currentTarget.disabled = true;
      dialog.close();
      await sendChat(text,null,"",false,false,null,{
        key,
        evidence:[...chosen.keys()].filter(k=>chosen.get(k)==="memory"),
        receipts:[...chosen.keys()].filter(k=>chosen.get(k)==="receipt"),
      });
    },
    true,
  );
}
