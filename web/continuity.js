// 图谱仅从已授权来源构建，切换项目时销毁旧视图。
function projectChooser(root, selected, callback, personal = false) {
  const choices = Object.entries(data.projects || {}).map(([key, path]) => [
    key,
    path,
  ]);
  if (personal) choices.unshift(["", "个人知识"]);
  if (!choices.length) {
    add(root, "p", "尚未授权项目目录。");
    return;
  }
  if (!personal && !Object.hasOwn(data.projects || {}, selected)) {
    choices.unshift(["", "请选择项目"]);
    selected = "";
  }
  const select = field(root, "查看范围", "area", selected, choices);
  select.onchange = () => callback(select.value);
  return select;
}
function linkEditor(row, r) {
  if (row.querySelector(".knowledgeForm")) return;
  const f = add(row, "form", "", "knowledgeForm");
  const kinds = ["人物", "项目", "技术", "事件", "决定", "待办"].map((n) => [
    n,
    n,
  ]);
  field(f, "起点类型", "subject_kind", "项目", kinds);
  field(f, "起点名称", "subject").maxLength = 60;
  field(f, "关系（例如使用、负责、依赖）", "relation").maxLength = 30;
  field(f, "终点类型", "object_kind", "技术", kinds);
  field(f, "终点名称", "object").maxLength = 60;
  add(
    f,
    "small",
    "关联以本条记忆为依据。提到任一端时可供本地模型引用，云端另行确认。",
  );
  action(f, "取消", () => f.remove());
  submit(f, "确认关联", async (values) => {
    await api("knowledge", { ...values, source: r.digest });
    await knowledgeDesk("", values.subject);
  });
  for (const [key, value] of Object.entries(r.proposal || {}))
    f.elements[key].value = value;
  f.elements.subject.focus();
}
async function knowledgeDesk(key = "", focus = "") {
  modal("个人知识图谱");
  const host = add(panel, "div", "", "knowledgeDesk");
  projectChooser(host, key, (k) => knowledgeDesk(k), true);
  if (!key) {
    action(host, "从记忆建立关联", () => $("#lookup").click());
    const suggestions = add(host, "details", "");
    const label = add(suggestions, "summary", "查看候选关联");
    suggestions.ontoggle = async () => {
      if (!suggestions.open || suggestions.dataset.loaded) return;
      suggestions.dataset.loaded = "1";
      const rows = await api("knowledge/suggestions");
      label.textContent = `候选关联 · ${rows.length} 条，确认前不参与回答`;
      if (!rows.length) add(suggestions, "p", "最近的记忆中没有新的明确关系。");
      for (const row of rows) {
        const s = row.proposal;
        const box = card(
          suggestions,
          `${s.subject} → ${s.relation} → ${s.object}`,
          row.text,
        );
        add(box, "small", row.source);
        action(box, "核对关联", () => linkEditor(box, row));
      }
    };
  } else action(host, "项目时间线", () => timelineDesk(key));
  const q = field(
    host,
    "查找名称、关系或来源",
    "filter",
    focus,
    "search",
    false,
  );
  const body = add(host, "div", "正在核对来源…");
  const edges = await api("knowledge?project=" + encodeURIComponent(key));
  if (!host.isConnected) return;
  let center = null;
  function draw() {
    body.replaceChildren();
    const term = q.value.trim().toLowerCase();
    const nodes = new Map();
    for (const e of edges) {
      for (const [type, name] of [
        [e.a, e.left],
        [e.b, e.right],
      ]) {
        const id = JSON.stringify([type, name]);
        if (!nodes.has(id)) nodes.set(id, { type, name, id, links: [] });
        nodes.get(id).links.push(e);
      }
    }
    const results = [...nodes.values()]
      .filter(
        (n) =>
          !term ||
          [
            n.name,
            n.type,
            ...n.links.flatMap((e) => [e.relation, e.source]),
          ].some((t) => t.toLowerCase().includes(term)),
      )
      .sort((a, b) => b.links.length - a.links.length);
    if (!results.length) {
      add(
        body,
        "p",
        term
          ? "没有匹配的关联。"
          : "没有可展示的关联，可以先登记事实或从记忆建立关联。",
      );
      return;
    }
    const current = nodes.get(center) || results[0];
    add(
      body,
      "small",
      `${nodes.size} 个节点 · ${edges.length} 条关联 · 选择节点继续探索`,
    );
    const choices = add(body, "div", "", "graphChoices");
    for (const node of results.slice(0, 40)) {
      const btn = action(
        choices,
        `${node.name.slice(0, 22)} · ${node.links.length}`,
        () => {
          center = node.id;
          draw();
        },
      );
      btn.setAttribute("aria-pressed", String(current.id === node.id));
    }
    const hub = add(body, "div", "", "graphHub");
    add(hub, "small", current.type);
    add(hub, "strong", current.name);
    const list = add(body, "div", "", "graphBranches");
    for (const e of current.links) {
      const forward = e.a === current.type && e.left === current.name;
      const other = forward ? [e.b, e.right] : [e.a, e.left];
      const branch = add(list, "div", "", "graphBranch");
      add(
        branch,
        "small",
        forward
          ? `${e.relation} → ${other[0]}`
          : `← ${e.relation} · ${other[0]}`,
      );
      action(branch, other[1], () => {
        q.value = "";
        center = JSON.stringify(other);
        draw();
      });
      const detail = add(branch, "details", "");
      add(detail, "summary", "依据 · " + e.source);
      if (e.excerpt) add(detail, "p", e.excerpt);
      if (e.sid) jump(detail, e.sid);
      if (e.id)
        action(detail, "删除关联", async () => {
          if (
            !(await confirmChange(
              "解除关联",
              "只删除这条关联，保留记忆原文。",
              "确认删除",
            ))
          )
            return;
          await api(`knowledge/${e.id}/remove`, {});
          await knowledgeDesk(key);
        });
    }
  }
  q.oninput = () => {
    center = null;
    draw();
  };
  draw();
}
async function timelineDesk(
  key = currentProject() && data.projects[currentProject()] ? currentProject() :
    data.self_project || "",
) {
  modal("项目时间线");
  const host = add(panel, "div", "", "knowledgeDesk");
  if (!projectChooser(host, key, timelineDesk)) return;
  if (!key || !Object.hasOwn(data.projects, key)) {
    add(host, "p", "请选择要查看的项目。");
    return;
  }
  action(host, "项目图谱", () => knowledgeDesk(key));
  const turns = await api(`projects/${key}/timeline`);
  if (!host.isConnected) return;
  if (!turns.length) add(host, "p", "暂无项目进展。直接在聊天中告诉灵儿要查看的项目路径。");
  for (const t of turns) {
    const box = card(
      host,
      t.goal,
      `${t.created ? new Date(t.created).toLocaleString() : "早期记录"} · ${t.state}`,
    );
    add(
      box,
      "p",
      t.files.length ? "实际写回 · " + t.files.join("、") : "未记录文件写回",
    );
    add(
      box,
      "small",
      t.checks
        ? `副本命令 ${t.checks} 次，失败 ${t.failed} 次。命令成功不代表全部测试通过。`
        : "暂无命令回执",
    );
    for (const check of t.checks_detail) {
      add(
        box,
        "p",
        `${check.kind} · ${check.failed ? "失败" : "完成"} ${check.summary || ""}`,
      );
    }
    if (t.summary) {
      const detail = add(box, "details", "");
      add(detail, "summary", "模型回答摘录");
      add(detail, "p", t.summary);
    }
    if (t.decision) add(box, "p", "已确认决定 · " + t.decision);
    if (t.next_step) add(box, "p", "下一步 · " + t.next_step);
    else if (!t.revision && t.suggestion)
      add(box, "p", "待核对的建议 · " + t.suggestion);
    jump(box, t.sid);
    if (t.state === "运行中") continue;
    action(box, "更新进度", () => {
      if (box.querySelector("form")) return;
      const f = add(box, "form", "");
      field(
        f,
        "已作决定",
        "decision",
        t.decision || "",
        "text",
        false,
      ).maxLength = 400;
      field(
        f,
        "下一步（清空表示不再跟进）",
        "next_step",
        t.next_step ?? t.suggestion,
        "text",
        false,
      ).maxLength = 400;
      submit(f, "保存进度", async (values) => {
        await api(`projects/${key}/timeline/${t.mid}`, {
          ...values,
          revision: t.revision,
        });
        await daily.sync();
        await timelineDesk(key);
      });
    });
    if (t.next_step)
      action(box, "接着做", async () => {
        if (controller || pendingFiles.length)
          return warn(Error("请先处理当前任务和附件"));
        if (input.value.trim() && !confirm("用已确认的下一步替换当前草稿？"))
          return;
        dialog.close();
        await openSession(t.sid);
        if (sid === t.sid) {
          input.value = `继续${data.projects[key].split("/").pop()}项目的代码任务：${t.next_step}`;
          input.focus();
        }
      });
  }
}
function focusCard(root, item, refresh) {
  const box = card(root, item.title, item.reason);
  box.classList.add("focusCard");
  action(
    box,
    "查看" + item.kind,
    () =>
      item.project
        ? timelineDesk(item.project)
        : item.kind === "研究"
          ? researchDesk()
          : executionHistory(),
    true,
  );
  for (const name of [
    "稍后",
    "忽略",
    "完成",
    ...(item.project ? ["暂停项目"] : []),
  ]) {
    const labels = {
      稍后: "一小时后",
      忽略: "七天内不提示",
      完成: "不再提示这条",
      暂停项目: "暂停项目提示一天",
    };
    action(box, labels[name], async () => {
      await api("attention", { key: item.key, action: name });
      box.remove();
      await daily.sync();
      if (refresh) await attentionDesk();
    });
  }
}
async function attentionDesk() {
  modal("接续与静默");
  const host = add(panel, "div", "");
  action(host, "返回任务中心", tasks);
  const state = await api("attention");
  if (!host.isConnected) return;
  add(
    host,
    "p",
    state.quiet
      ? "目前处于静默时段、冷却期或已达通知上限。"
      : "首页最多显示一条建议，是否继续由你决定。",
  );
  for (const [kind, until] of Object.entries(state.cooling))
    add(
      host,
      "p",
      `近期两次忽略了${kind}建议，首页已自动降频至 ${new Date(until * 1000).toLocaleString()}。可在下方恢复。`,
    );
  if (!state.items.length) add(host, "p", "暂时没有待接续的事项。");
  for (const item of state.items) focusCard(host, item, true);
  for (const muted of state.muted) {
    const box = card(
      host,
      muted.choice,
      `${muted.key} · ${new Date(muted.until * 1000).toLocaleString()} 前隐藏`,
    );
    action(box, "恢复提示", async () => {
      await api("attention", { key: muted.key, action: "恢复" });
      await daily.sync();
      await attentionDesk();
    });
  }
}
