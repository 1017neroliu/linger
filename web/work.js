const action = (parent, label, fn, primary = false) => {
  const b = add(parent, "button", label, primary ? "primary" : "");
  b.type = "button";
  if (/^(删除|移除|清除|断开|撤销|停止巡检|拒绝|回滚)/.test(label))
    b.classList.add("danger");
  b.onclick = fn;
  return b;
};
let polling = false,
  lastSync = 0;
async function updates() {
  if (!data || polling || controller) return;
  polling = true;
  try {
    const digest = await api("digest", {});
    if (digest) {
      portrait.delivery(digest);
      window.dispatchEvent(
        new CustomEvent("linger-state", { detail: "notifying" }),
      );
    }
    if (digest || Date.now() - lastSync > 15000) {
      lastSync = Date.now();
      await chatLook.monitor();
      await daily.sync();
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
  const legacy = (j) => j.kind === "reminder" && j.quiet && j.status === "等待中";
  const count = rows.filter(legacy).length;
  if (count) {
    add(target, "strong", `待核对 · ${count} 条旧静默提醒`);
    rows.sort((a, b) => Number(legacy(b)) - Number(legacy(a)));
  }
  for (const j of rows) {
    const box = add(target, "div", "", "row");
    box.dataset.job = j.id;
    add(
      box,
      "strong",
      `${{ reminder: "提醒", watch: "巡检", curate: "记忆整理" }[j.kind] || userTerms(j.provider)} · ${j.status}`,
    );
    if (j.kind === "agent" || j.text.length > 350) {
      const prompt = add(box, "details", "");
      add(prompt, "summary", "查看任务内容");
      renderMarkdown(add(prompt, "div", ""), j.text);
    } else add(box, "div", j.kind === "watch" ? userTerms(j.text) : j.text);
    add(
      box,
      "p",
      `已执行 ${j.runs} 次` +
        (j.cron ? " · " + describeCron(j.cron) : "") +
        (j.due && j.status === "等待中"
          ? " · 下次 " + new Date(j.due * 1000).toLocaleString()
          : ""),
    );
    if (legacy(j)) {
      add(box, "p", "旧选项曾阻止相同内容再次入箱。现在每次提醒都入箱，仍遵守全局静默。请核对是否继续。");
      action(box, "确认移除旧静默选项", async () => {
        if (!confirm(`保留提醒 #${j.id} 并移除结果去重？全局静默设置不变。`)) return;
        await api(`jobs/${j.id}/confirm-reminder`, { runs: j.runs });
        await loadJobs();
      });
    }
    if (j.kind === "agent" && j.cron && j.status === "等待中" && j.result?.startsWith("本轮分析失败"))
      add(box, "p", "本轮分析失败，不自动重试。下轮按计划执行，可取消任务。");
    if (j.kind === "reminder" && j.status === "完成" && !j.due && !j.scheduled_at)
      add(box, "p", "原定时间未知");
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
                `将原任务和断点正文发送至 ${userTerms(j.provider)} 续写，可能再次计费。确认继续？`,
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
              `重新向 ${userTerms(j.provider)} 提交原任务的内容，可能再次计费。确认重试？`,
            )
          )
            return;
          await api(`jobs/${j.id}/retry`, { runs: j.runs });
          await loadJobs();
        },
        true,
      );
    }
    if (["等待中", "运行中", "已暂停"].includes(j.status))
      action(box, "取消任务", async () => {
        await api(`jobs/${j.id}/cancel`, {});
        await loadJobs();
      });
  }
}
function tasks() {
  modal("任务中心");

  action(panel, "新任务", () => planner(), true);
  action(panel, "多步执行", executionDesk);
  action(panel, "执行记录", executionHistory);
  action(panel, "持续研究", researchDesk);
  action(panel, "项目时间线", () => timelineDesk());
  action(panel, "个人知识图谱", () => knowledgeDesk());
  action(panel, "接续与静默", attentionDesk);
  action(panel, "经验与近况", experienceDesk);
  action(panel, "改进与恢复", recoveryDesk);
  action(panel, "用自然语言安排", () => {
    dialog.close();
    daily.plan();
  });
  add(panel, "div", "").id = "taskRows";
  return loadJobs();
}

function planner(advanced = false) {
  modal(
    advanced ? "高级设置 · 重复任务" : "新任务",
    advanced ? "settings/schedule" : "activity/plan",
  );
  panel.append($("#planner").content.cloneNode(true));
  const f = $("#schedule"),
    e = f.elements;
  e.text.value = input.value;
  $("#repeat details").hidden = !advanced;
  $("#repeat details").open = advanced;
  $("#repeat p").hidden = advanced;
  if (advanced) e.plan.value = "cron";
  const d = new Date(Date.now() + 120000);
  e.due.value = new Date(d - d.getTimezoneOffset() * 60000)
    .toISOString()
    .slice(0, 19);
  const clock = add($("#once"), "p", "");
  function previewClock() {
    const local = new Date(e.due.value);
    e.due.setCustomValidity("");
    clock.textContent = "";
    if (!Number.isFinite(local.getTime())) return;
    const wallTime = (date) => new Date(date - date.getTimezoneOffset() * 60000).toISOString().slice(0, 19);
    const tomorrow = new Date(local.getTime() + 86400000);
    const delta = tomorrow.getTimezoneOffset() - local.getTimezoneOffset();
    if (!wallTime(local).startsWith(e.due.value) ||
        (delta > 0 && wallTime(new Date(local.getTime() + delta * 60000)) === wallTime(local))) {
      e.due.setCustomValidity("此时间因时区切换缺失或重复，请另选时间");
      clock.textContent = e.due.validationMessage;
      return;
    }
    clock.textContent = local.toLocaleString("zh-CN", {
      dateStyle: "full", timeStyle: "long", hour12: false,
    }) + " · " + Intl.DateTimeFormat().resolvedOptions().timeZone;
  }
  e.due.oninput = previewClock;
  previewClock();
  function change() {
    $("#once").hidden = e.plan.value !== "once";
    $("#repeat").hidden = e.plan.value !== "cron";
    e.due.required = !$("#once").hidden;
    e.cron.required = !$("#repeat").hidden;
    e.cron.pattern = ".*\\S.*";
    e.cron.disabled = $("#repeat").hidden;
    e.due.disabled = $("#once").hidden;
    const ai = e.kind.value === "agent";
    e.quiet.disabled = !ai || e.plan.value !== "cron";
    e.quiet.closest("label").hidden = e.quiet.disabled;
    if (e.quiet.disabled) e.quiet.checked = false;
    const blocked = ai && providerKind() === "offline";
    $("#scope").textContent =
      "结果可在动态中查看。" +
      (blocked
        ? "请先在主页面切换至模型。"
        : ai
          ? `仅向 ${provider.selectedOptions[0].textContent} 发送上方内容，不带历史或工具。每次执行可能计费。`
          : "请保持服务运行。离线期间错过的提醒只补发一次，静默时段不通知。");
    const submitButton = f.querySelector("button");
    submitButton.textContent = ai ? "安排分析" : "设置提醒";
    submitButton.disabled = blocked || f.getAttribute("aria-busy") === "true";
  }
  e.kind.onchange = () => {
    e.plan.value = e.kind.value === "agent" ? "now" : "once";
    change();
  };
  e.plan.onchange = change;
  change();
  f.onsubmit = async (event) => {
    event.preventDefault();
    if (f.querySelector("button").disabled) return;
    if (e.kind.value === "agent") {
      const when =
        e.plan.value === "cron"
          ? describeCron(e.cron.value)
          : e.plan.value === "once"
            ? e.due.value
            : "立即";
      if (
        !confirm(
          `将以下内容交给 ${service()} 处理，每次执行可能计费。\n${when}\n${e.text.value}\n确认安排？`,
        )
      )
        return;
    }
    f.setAttribute("aria-busy", "true");
    change();
    try {
      await api("jobs", {
        sid,
        kind: e.kind.value,
        text: e.text.value,
        provider: provider.value,
        due:
          e.plan.value === "once"
            ? new Date(e.due.value).getTime() / 1000
            : null,
        cron: e.plan.value === "cron" ? e.cron.value.trim() : "",
        quiet: e.kind.value === "agent" && e.plan.value === "cron" && e.quiet.checked,
      });
      await refresh();
      daily.sync();
      if (f.isConnected) tasks();
    } finally {
      f.removeAttribute("aria-busy");
      if (f.isConnected) change();
    }
  };
}
$("#lookup").onclick = () => {
  modal("检索记忆");
  action(panel,"个人知识图谱",()=>knowledgeDesk());
  const facts = add(panel, "details", "");
  add(facts, "summary", "已确认的事实 · 按日期查看");
  const asOf = add(facts, "input", "");
  asOf.type = "date";
  asOf.ariaLabel = "查询日期";
  const factList = add(facts, "div", "");
  async function loadFacts() {
    const rows = await api("facts" + (asOf.value ? "?when=" + asOf.value : ""));
    factList.replaceChildren();
    if (!rows.length) add(factList, "p", "暂无记录。在检索结果中登记事实。");
    for (const f of rows) {
      const entry = add(factList, "div", "", "row");
      add(entry, "strong", `${f.scope} · ${f.subject} · ${f.attribute}`);
      add(entry, "p", f.内容);
      add(entry, "small", `${f.start} 起 · 重要度 ${f.importance}/5 · ${f.来源 || "来源待核"}`);
      action(entry, "移除全部版本", async () => {
        if (!confirm("移除这一事实的所有版本？原文将保留。")) return;
        await api(`facts/${f.id}/remove`, {});
        await loadFacts();
      });
    }
  }
  asOf.onchange = loadFacts;
  facts.ontoggle = () => { if (facts.open) loadFacts(); };
  const generated=add(panel,"div","");
  renderSummaries(generated,"pending");
  const candidates=add(panel,"div","");
  if(data.model_roles?.auto_extract!==undefined)api("memory/candidates").then(rows=>{
    if(!rows.length||!candidates.isConnected)return;
    add(candidates,"strong",`待核记忆 · ${rows.length}`);
    for(const r of rows){
      const box=card(candidates,`${r.state} · 消息 #${r.mid} · ${new Date(r.created*1000).toLocaleString()}`,r.text);
      if(r.state==="失败")action(box,"重新提取",async()=>{await api(`memory/candidates/${r.mid}/retry`,{});box.remove()});
      else {
        add(box,"p",r.confidence+" · "+r.proposal.summary);
        const edit=add(box,"form","","factForm");
        for(const [k,label] of [["subject","主体"],["attribute","属性"],["scope","范围"]])field(edit,label,k,r.proposal[k]).maxLength=60;
        submit(edit,"确认登记原文",async values=>{
          const start=new Date().toLocaleDateString('sv-SE');
          const old=(await api("facts?when="+start)).find(f=>["subject","attribute","scope"].every(k=>f[k]===values[k].trim()));
          if(!confirm(old?`确认替代「${old.内容}」（来源 ${old.来源 || "待核对"}）？同日版本将被覆盖。`:"按以上字段登记原文，作为已确认事实？"))return;
          await api("facts",{...values,source:r.source,candidate:r.mid,start,previous:old?.id||0});
          box.remove();await loadFacts();
        });
      }
      action(box,"拒绝",async()=>{await api(`memory/candidates/${r.mid}/reject`,{});box.remove()});
    }
  });
  const status = add(panel, "small", "");
  let lookupRound=0;
  api("recall/status").then((s) => { if (!lookupRound)status.textContent=s.mode; });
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
    const round=++lookupRound;
    out.replaceChildren();
    const rows = await api("recall", { query: q.value });
    const health = await api("recall/status");
    if(round!==lookupRound)return;
    status.textContent=health.mode;
    if (!rows.length) add(out, "p", health.empty || "没有匹配的记忆");
    for (const r of rows) {
      const row = add(out, "div", "", "row");
      if (r.profile) {add(row,"strong","用户设置 · 已确认");add(row,"p",r.text);continue;}
      add(
        row,
        "strong",
        (r.source.startsWith("会话")
          ? "历史对话"
          : r.source.startsWith("USER")
            ? "用户档案"
            : r.source.startsWith("MEMORY")
              ? "长期记忆"
              : "日记") +
          " · " +
          r.date,
      );
      add(row, "small", `来源 ${r.source}`);
      add(row, "pre", r.text);
      if (r.summary_id) {
        action(row,"查看已保存总结及依据",()=>openNotes(r.file));
        continue;
      }
      action(row, "建立关联", () => linkEditor(row,r));
      const register = (draft) => {
        if (row.querySelector("form")) return;
        const edit = add(row, "form", "", "factForm");
        for (const [key, label] of [["subject", "主体"], ["attribute", "属性"], ["scope", "适用范围"]]) {
          field(edit, label, key).maxLength = 60;
        }
        if (draft) for (const key of ["subject", "attribute", "scope"])
          edit.elements[key].value = draft[key];
        field(edit, "生效日期", "start", new Date().toLocaleDateString("sv-SE"), "date");
        const weight = field(edit, "重要度（1 至 5）", "importance", 3, "number");
        weight.min = 1;
        weight.max = 5;
        add(edit, "small", "提及适用范围和主体或属性时，灵儿可引用这条事实。填“全局”适用于所有普通对话。云端引用另行确认。");
        action(edit, "取消", () => edit.remove());
        submit(edit, "确认登记", async (values) => {
          const { subject, attribute, scope, start } = values;
          const old = (await api("facts?when=" + start)).find(f => f.subject === subject.trim() && f.attribute === attribute.trim() && f.scope === scope.trim());
          if (old && !confirm(`替代已有记录「${old.内容}」（来源 ${old.来源 || "待核对"}）？同日版本会覆盖。`)) return;
          await api("facts", { ...values, source: r.digest, previous: old?.id || 0 });
          edit.remove();
          asOf.value = start;
          facts.open = true;
          await loadFacts();
          facts.scrollIntoView({ block: "nearest" });
        });
        edit.elements.subject.focus();
      };
      action(row, "登记事实", () => register());
      if (data.model_roles?.mem && data.model_roles.mem !== "off")
        memoryDraft(row, r, register);
      if (r.source.startsWith("会话")) {
        action(row, "删除这条发言", async () => {
          const impact = await api("memory/preview", { digest: r.digest });
          if (!(await confirmChange("删除这条历史发言？",
            `原文将从对话中移除，并解除 ${impact.facts} 条事实、${impact.links} 条关联和 ${impact.interests} 个兴趣的直接引用。保留回复、附件、独立记忆、任务和旧备份。无法撤回已外发内容。\n${r.text.slice(0, 300)}`, "确认删除"))) return;
          await api("memory/forget", {token: impact.token});
          dialog.close();
          await refresh();
          if (sid === impact.sid) await openSession(sid);
        });
        action(row, "从检索中排除（保留原聊天）", async () => {
          if (
            !(await confirmChange(
              "排除检索记录",
              "整条发言将从聊天上下文、检索、关联总结和推荐中排除。保留原聊天、独立笔记、已设提醒和旧备份。无法撤回已外发内容。",
              "确认排除",
            ))
          )
            return;
          await api("exclude", { digest: r.digest });
          row.remove();
        });
      } else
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
  const advanced = add(panel, "details", "");
  add(advanced, "summary", "高级设置 · 注册本机服务");
  const endpoint = add(advanced, "input", "");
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
  action(advanced, "注册 HTTP", () => check(endpoint.value.trim()), true);
  action(controls, "接入时间服务", () => check("stdio:time"));
  function render(rows) {
    result.replaceChildren();
    for (const r of rows) {
      const row = add(result, "div", "", "row");
      add(
        row,
        "strong",
        (r.endpoint === "stdio:time" ? "时间服务" : "本机 MCP") +
          (r.ok
            ? " · 在线模型可经审批调用，执行时复核连接"
            : " · 检测失败，请重新检测"),
        r.ok ? "" : "error",
      );
      add(row, "br", "");
      action(row, "重新检测", () => check(r.endpoint));
      action(row, "移除", async () => {
        if (
          await confirmChange(
            "移除服务",
            "相关工具将无法调用，需要重新注册后才能使用。",
            "确认移除",
          )
        )
          return check(r.endpoint, true);
      });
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
