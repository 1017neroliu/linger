const action = (parent, label, fn, primary = false) => {
  const b = add(parent, "button", label, primary ? "primary" : "");
  b.type = "button";
  b.onclick = fn;
  return b;
};
let polling = false;
async function updates() {
  if (!data || polling || controller) return;
  polling = true;
  try {
    lastDelivery ??= data.latest;
    const rows = await api("deliveries?after=" + lastDelivery);
    if (controller) return;
    if (rows.length) {
      portrait.delivery(rows.at(-1));
      window.dispatchEvent(
        new CustomEvent("linger-state", { detail: "notifying" }),
      );
    }
    for (const r of rows) {
      if (r.sid === sid) {
        if (!log.querySelector(`[data-mid="${r.id}"]`))
          message("delivery", r.content).dataset.mid = r.id;
      } else $("#jobs").textContent = "任务中心 · 有新结果";
      lastDelivery = r.id;
    }
    if (dialog.open && $("#taskRows")) await loadJobs();
  } catch {
    if (dialog.open && $("#taskRows"))
      $("#warning").textContent = "暂时无法更新任务状态";
  } finally {
    polling = false;
  }
}
setInterval(updates, 2000);
async function loadJobs() {
  const target = $("#taskRows");
  const rows = await api("jobs");
  if (!target?.isConnected) return;
  const version = JSON.stringify(rows);
  if (
    target.dataset.version === version &&
    target.dataset.busy === String(!!controller)
  )
    return;
  target.dataset.busy = String(!!controller);
  target.dataset.version = version;
  target.replaceChildren();
  if (!rows.length)
    add(target, "p", "暂无任务。可以设置提醒，或把分析交给后台模型。");
  for (const j of rows) {
    const box = add(target, "div", "", "row");
    add(
      box,
      "strong",
      `#${j.id}　${{ reminder: "提醒", watch: "巡检", curate: "记忆整理" }[j.kind] || j.provider} · ${j.status}`,
    );
    if (j.text.length > 350) {
      const prompt = add(box, "details", "");
      add(prompt, "summary", "查看任务内容");
      renderMarkdown(add(prompt, "div", ""), j.text);
    } else add(box, "div", j.text);
    add(
      box,
      "p",
      `已执行 ${j.runs} 次` +
        (j.cron ? " · " + j.cron : "") +
        (j.due && j.status === "等待中"
          ? " · 下次 " + new Date(j.due * 1000).toLocaleString()
          : ""),
    );
    if (j.received !== undefined)
      add(
        box,
        "p",
        j.received ? `已收到 ${j.received} 字符` : "正在等待模型正文",
      );
    if (j.result) {
      const details = add(box, "details", "");
      add(details, "summary", "最近结果");
      if (j.kind === "watch") watchBody(details, j.result);
      else renderMarkdown(add(details, "div", ""), j.result);
      if (j.kind === "agent") replyActions(details, j.result, j.sid);
    }
    const go = action(box, "查看会话", () => {
      dialog.close();
      openSession(j.sid);
    });
    go.disabled = !!controller;
    if (j.kind === "agent" && !j.cron && ["失败", "中断"].includes(j.status)) {
      if (j.saved)
        action(
          box,
          `继续生成 · 已保存 ${j.saved} 字`,
          async () => {
            if (
              !confirm(
                `将原任务和断点正文发送至 ${j.provider} 续写，可能再次计费。确认继续？`,
              )
            )
              return;
            await api(`jobs/${j.id}/retry`, { runs: j.runs, resume: true });
            await loadJobs();
          },
          true,
        );
      action(
        box,
        "重试原任务",
        async () => {
          if (
            !window.confirm(
              `重新向 ${j.provider} 提交任务 #${j.id} 的原始内容，可能再次计费。确认重试？`,
            )
          )
            return;
          await api(`jobs/${j.id}/retry`, { runs: j.runs });
          await loadJobs();
        },
        true,
      );
    }
    if (["等待中", "运行中"].includes(j.status))
      action(box, "取消任务", async () => {
        await api(`jobs/${j.id}/cancel`, {});
        await loadJobs();
      });
  }
}
function tasks() {
  modal("任务中心");
  $("#jobs").textContent = "任务中心";
  action(panel, "＋ 新任务", planner, true);
  add(panel, "div", "").id = "taskRows";
  loadJobs();
}
$("#jobs").onclick = tasks;
function planner() {
  modal("新任务");
  panel.append($("#planner").content.cloneNode(true));
  const f = $("#schedule"),
    e = f.elements;
  e.text.value = input.value;
  const d = new Date(Date.now() + 120000);
  e.due.value = new Date(d - d.getTimezoneOffset() * 60000)
    .toISOString()
    .slice(0, 19);
  function change() {
    $("#once").hidden = e.plan.value !== "once";
    $("#repeat").hidden = e.plan.value !== "cron";
    e.due.required = !$("#once").hidden;
    e.cron.required = !$("#repeat").hidden;
    e.cron.pattern = ".*\\S.*";
    e.cron.disabled = $("#repeat").hidden;
    e.due.disabled = $("#once").hidden;
    const ai = e.kind.value === "agent";
    const blocked = ai && provider.value === "offline";
    $("#scope").textContent =
      (sid ? "结果回到当前会话。" : "将新建结果会话。") +
      (blocked
        ? "请先在主页面切换至模型。"
        : ai
          ? `仅向 ${provider.selectedOptions[0].textContent} 发送上方内容，不带历史或工具。每次执行可能计费。`
          : "服务需保持运行。");
    $("#schedule button").disabled = blocked;
  }
  e.kind.onchange = () => {
    e.plan.value = e.kind.value === "agent" ? "now" : "once";
    change();
  };
  e.plan.onchange = change;
  change();
  f.onsubmit = async (event) => {
    event.preventDefault();
    const btn = $("#schedule button");
    btn.disabled = true;
    try {
      const created = await api("jobs", {
        sid,
        kind: e.kind.value,
        text: e.text.value,
        provider: provider.value,
        due:
          e.plan.value === "once"
            ? new Date(e.due.value).getTime() / 1000
            : null,
        cron: e.plan.value === "cron" ? e.cron.value.trim() : "",
        quiet: e.plan.value === "cron" && e.quiet.checked,
      });
      await refresh();
      if (!sid && !controller) await openSession(created.sid);
      tasks();
    } finally {
      btn.disabled = false;
    }
  };
}
$("#lookup").onclick = () => {
  modal("检索记忆");
  const form = add(panel, "form", ""),
    q = add(form, "input", "");
  q.placeholder = "搜索历史发言和 Markdown 记忆";
  q.maxLength = 200;
  q.required = true;
  add(form, "button", "检索", "primary");
  const out = add(panel, "div", "");
  q.focus();
  form.onsubmit = async (e) => {
    e.preventDefault();
    const rows = await api("recall", { query: q.value });
    out.replaceChildren();
    if (!rows.length) add(out, "p", "没有匹配的记忆");
    for (const r of rows) {
      const row = add(out, "div", "", "row");
      add(row, "strong", r.source + " · " + r.date);
      add(row, "pre", r.text);
      if (r.source.startsWith("会话"))
        action(row, "从检索中排除（保留原聊天）", async () => {
          await api("exclude", { digest: r.digest });
          row.remove();
        });
      else
        action(row, "编辑原文", async () => {
          await $("#memory").onclick();
          const select = $("article select");
          select.value = r.source.split(":")[0];
          select.onchange();
        });
    }
  };
};
function prepare(text) {
  if (controller) throw Error("请等当前对话结束");
  dialog.close();
  provider.value = "offline";
  mode();
  input.value = text;
  input.focus();
}
$("#tools").onclick = async () => {
  modal("浏览器与 MCP");
  add(panel, "strong", "独立 Chrome · 公开静态网页");
  add(
    panel,
    "p",
    "下面的示例会填入离线指令，可编辑后发送。仅允许同站 GET，最多六步，不支持登录和脚本。",
  );
  action(panel, "提取网页示例", () =>
    prepare('/浏览 https://example.com/ [{"action":"extract","selector":"p"}]'),
  );
  add(panel, "h3", "MCP 服务");
  add(
    panel,
    "p",
    "仅注册可信的本机服务。检测时连接并发现工具，调用前逐次确认。",
  );
  const endpoint = add(panel, "input", "");
  endpoint.placeholder = "http://127.0.0.1:3001/mcp";
  endpoint.ariaLabel = "MCP 地址";
  const controls = add(panel, "div", ""),
    result = add(panel, "div", "");
  async function check(address, remove = false) {
    result.textContent = "正在更新…";
    try {
      render(await api("servers", { endpoint: address, remove }));
    } catch (e) {
      result.textContent = "";
      throw e;
    }
  }
  action(controls, "注册 HTTP", () => check(endpoint.value.trim()), true);
  action(controls, "接入时间服务", () => check("stdio:time"));
  function render(rows) {
    result.replaceChildren();
    for (const r of rows) {
      const row = add(result, "div", "", "row");
      add(
        row,
        "strong",
        r.endpoint + (r.ok ? " · 上次检测正常" : " · 不可用"),
        r.ok ? "" : "error",
      );
      add(row, "br", "");
      action(row, "重新检测", () => check(r.endpoint));
      action(row, "移除", () => check(r.endpoint, true));
      for (const [name, schema] of Object.entries(r.tools)) {
        const detail = add(row, "details", "");
        add(detail, "summary", name);
        add(detail, "pre", JSON.stringify(schema, null, 2));
        action(detail, "填入调用指令", () =>
          prepare(`/MCP ${r.endpoint} ${name} {}`),
        );
      }
    }
  }
  render(await api("servers"));
};
