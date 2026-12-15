const $ = (s) => document.querySelector(s);
const provider = $("#provider"),
  input = $("#chat textarea"),
  log = $("#log"),
  dialog = $("dialog"),
  panel = $("article");
let lastDelivery,
  sid = 0,
  data,
  controller,
  draft;
function add(parent, tag, text, cls = "") {
  const el = document.createElement(tag);
  el.textContent = text;
  el.className = cls;
  parent.append(el);
  return el;
}
async function api(path, body, stream = false) {
  const res = await fetch("/api/" + path, {
    method: body ? "POST" : "GET",
    headers: { "X-Linger": "1", "Content-Type": "application/json" },
    body: JSON.stringify(body),
    signal: stream ? controller.signal : undefined,
  });
  if (!res.ok)
    throw Error(
      (await res.json().catch(() => ({}))).detail ||
        "请求失败，请检查输入与服务",
    );
  return stream ? res : res.json();
}
function warn(e) {
  if (dialog.open) $("#warning").textContent = e.message;
  else {
    $("#intro").hidden = true;
    message("error", e.message);
  }
}
window.onunhandledrejection = (e) => warn(e.reason);
function scroll() {
  $("section").scrollTop = $("section").scrollHeight;
}
function message(role, text) {
  const el = add(log, "div", "", role);
  el.dataset.name = $("#brandName").textContent;
  if (role === "delivery" && watchMessage(el, text)) {
    scroll();
    return el;
  }
  if (role === "partial") {
    el.classList.add("assistant");
    renderMarkdown(add(el, "div", ""), text);
    replyActions(el, text, sid);
  } else if (role === "assistant" || role === "delivery") {
    const artifact =
      role === "delivery" && /^产物 #(\d+) · .* · v(\d+)\n/.exec(text);
    if (artifact) {
      const id = Number(artifact[1]),
        rev = Number(artifact[2]);
      add(el, "strong", artifact[0].trim());
      const bar = add(el, "div", "", "replyActions");
      action(bar, "预览", () => showDraft(id, "预览", rev), true);
      action(bar, "编辑正文", () => showDraft(id, "编辑正文", rev));
      action(bar, "历史版本", () => showDraft(id, "历史版本", rev));
      action(bar, "提交修改意见", () => showDraft(id, "提交修改意见"));
      action(bar, "导出此版本", () => exportDraft(id, rev));
      text = text.slice(artifact[0].length);
    }
    const content = add(el, "div", "", "markdown");
    renderMarkdown(content, text);
    if (!artifact && text) replyActions(el, text, sid);
  } else {
    el.textContent = text;
    if (
      role === "error" &&
      /超时|执行时限|提前断开|未收到模型服务数据/.test(text)
    ) {
      const original = log.querySelectorAll(".user");
      const question = original[original.length - 1]?.textContent;
      if (question)
        action(el, "将原问题填回输入框", () => {
          if (
            controller ||
            (input.value.trim() && !confirm("替换当前输入框内容？"))
          )
            return;
          input.value = question;
          input.focus();
        });
    }
  }
  scroll();
  return el;
}
function streamReply() {
  const el = message("assistant", ""),
    content = el.firstChild,
    session = sid;
  let text = "",
    timer;
  function paint() {
    timer = null;
    const section = $("section"),
      bottom =
        section.scrollHeight - section.scrollTop - section.clientHeight < 100;
    renderMarkdown(content, text);
    if (bottom) scroll();
  }
  return {
    append(value) {
      text += value;
      if (!timer) timer = setTimeout(paint, 90);
    },
    finish(incomplete = false) {
      if (incomplete) el.classList.add("partial");
      clearTimeout(timer);
      paint();
      replyActions(el, text, session);
    },
  };
}
function mode() {
  const simple = provider.value === "offline";
  $("#hint").textContent = simple
    ? "离线模式 · 选择快捷操作，或切换模型开始对话"
    : "今天，想一起完成什么？";
  $("#privacy").textContent = {
    offline: "离线指令 · 输入 /帮助 查看用法，联网工具另行确认",
    openai: `历史、记忆、跟进线索与工具结果将发往 ${data?.settings.find((x) => x.provider === "openai")?.base_url || "云端"}`,
    ollama: "Ollama · 使用本机 11434 端口的模型服务",
  }[provider.value];
  $("#examples").replaceChildren();
  for (const [label, a, b] of [
    ["查看时间", "/时间", "现在几点了？"],
    ["记住偏好", "/记住 推荐餐厅先报价格", "请记住，以后推荐餐厅先报价格。"],
    [
      "写一份清单",
      "/写入 清单.md 散步、阅读、整理桌面",
      "帮我写一份周末清单，保存为 清单.md",
    ],
  ]) {
    add($("#examples"), "button", label).onclick = () => {
      input.value = simple ? a : b;
      input.focus();
    };
  }
  localStorage.provider = provider.value;
}
provider.onchange = mode;
function list() {
  $("nav").replaceChildren();
  for (const s of data.sessions) {
    const btn = add($("nav"), "button", s.title, s.id === sid ? "current" : "");
    btn.disabled = !!controller;
    btn.onclick = () => openSession(s.id);
  }
}
async function refresh() {
  data = await api("home");
  lastDelivery ??= data.latest;
  list();
  for (const c of data.settings)
    provider.querySelector(`[value=${c.provider}]`).textContent =
      (c.provider === "openai" ? "OpenAI" : "Ollama") + " · " + c.model;
}
async function openSession(id) {
  if (controller) return;
  portrait.dismiss();
  liveActor.reset();
  localReader.stop();
  if (reading) readAloud("", reading);
  sid = id;
  $("#hide").click();
  log.replaceChildren();
  input.value = "";
  $("#intro").hidden = !!sid;
  list();
  if (id) {
    const rows = await api("history/" + id);
    if (id === sid && !controller) {
      const last = rows
        .filter((m) => ["user", "assistant", "partial"].includes(m.role))
        .at(-1);
      for (const m of rows) {
        const el = message(m.role, m.content);
        el.dataset.mid = m.id;
        if (m === last && m.role === "partial") attachResume(el, m);
      }
    }
  }
}
$("#menu").onclick = () => $("aside").classList.add("open");
$("#hide").onclick = () => $("aside").classList.remove("open");
$("#new").onclick = () => openSession(0);
function approval(v) {
  const box = $("#approval");
  box.replaceChildren();
  box.hidden = !v;
  if (!v) return;
  const verb = {
    write: v.overwrite ? "覆盖已有文件（旧内容将丢失）" : "创建文件",
    remember: "追加记忆",
    artifact: "保存产物到本次会话与工作台",
    shell: "运行命令",
    fetch: "访问网页",
    search: "向 Bing 发送查询",
    mcp: "调用外部工具 · 请核对服务、操作及参数",
    browse: /^https:\/\/www\.bing\.com\//i.test(v.args.url)
      ? "打开 Bing（可能跳转 cn.bing.com）并执行同站 GET 操作"
      : "打开网页并执行同站 GET 操作",
    recall: "读取历史及记忆 · 模型模式会发送检索结果",
    schedule:
      v.args.kind === "agent"
        ? "后台分析 · 每次运行均向当前模型发送任务内容，可能计费"
        : "创建提醒 · 请核对时间与重复计划",
  }[v.tool];
  add(box, "strong", verb + " · 60 秒内未确认将拒绝");
  const shown = { ...v.args };
  for (const k of ["arguments", "steps"])
    if (shown[k]) shown[k] = JSON.parse(shown[k]);
  add(box, "pre", JSON.stringify(shown, null, 2));
  for (const accept of [false, true])
    add(
      box,
      "button",
      accept ? "确认一次" : "拒绝",
      accept ? "primary" : "",
    ).onclick = async () => {
      await api("decision", { accept, token: v.token });
      approval(null);
    };
}
function busy(on) {
  $("#chatLook").disabled =
    $("#new").disabled =
    provider.disabled =
    $("#config").disabled =
      on;
  $("#send").textContent = on ? "■" : "↑";
  $("#send").ariaLabel = on ? "停止生成" : "发送";
  input.required = !on;
  list();
}
input.onkeydown = (e) => {
  if (e.key === "Enter" && !e.shiftKey && !e.isComposing) {
    e.preventDefault();
    if (!controller) $("#chat").requestSubmit();
  }
};
$("#chat").onsubmit = async (e) => {
  e.preventDefault();
  if (controller) {
    controller.abort();
    return;
  }
  if (portrait.command(input.value.trim())) {
    input.value = "";
    return;
  }
  return sendChat(input.value.trim());
};
function attachResume(el, m) {
  action(
    el,
    "继续生成",
    () => {
      if (controller) return;
      if (provider.value === "offline") {
        warn(Error("请先选择用于续写的模型"));
        return;
      }
      if (
        confirm(
          `将原问题、历史、记忆和 ${Array.from(m.content).length} 字断点正文交给 ${service()} 续写。会产生新的请求，可能计费。继续吗？`,
        )
      )
        return sendChat("续写", m);
    },
    true,
  );
}
async function sendChat(text, resume = null) {
  if (!text || controller) return;
  portrait.dismiss();
  let failed = false,
    accepted = false;
  if (!resume) liveActor.message(text);
  controller = new AbortController();
  busy(true);
  window.dispatchEvent(new CustomEvent("linger-state", { detail: "warming" }));
  $("#intro").hidden = true;
  if (!resume) input.value = "";
  const started = performance.now();
  let received = 0,
    phase = "连接中";
  function progress() {
    const seconds = Math.floor((performance.now() - started) / 1000);
    $("#status").textContent =
      phase === "思考中" || phase === "连接中"
        ? `${received ? "已接收 " + received + " 字" : "等待回复"} · ${seconds} 秒`
        : phase;
  }
  progress();
  const timer = setInterval(progress, 1000);
  let reply,
    buf = "",
    finished = false;
  try {
    const res = await api(
      "chat",
      {
        sid,
        text,
        provider: provider.value,
        resume: resume?.id,
        length: resume ? Array.from(resume.content).length : 0,
      },
      true,
    );
    const reader = res.body.pipeThrough(new TextDecoderStream()).getReader();
    while (true) {
      const { done, value } = await reader.read();
      if (done) break;
      const lines = (buf + value).split("\n");
      buf = lines.pop();
      for (const line of lines) {
        const { kind, value: v } = JSON.parse(line);
        if (kind === "sid") {
          sid = v;
          accepted = true;
          if (!resume) {
            log
              .querySelectorAll(".partial .primary")
              .forEach((b) => b.remove());
            message("user", text);
          }
        } else if (kind === "state") {
          phase = v;
          const mood = {
            思考中: "thinking",
            工作中: "working",
            等待确认: "waiting",
            "连接异常，重试中": "warming",
          }[v];
          if (mood)
            window.dispatchEvent(
              new CustomEvent("linger-state", { detail: mood }),
            );
          progress();
          finished = v === "空闲";
        } else if (kind === "weekend") {
          reply?.finish();
          reply = null;
          weekendActions(log, v, sid);
          scroll();
        } else if (kind === "approval") approval(v);
        else if (kind === "close") approval(null);
        else if (kind === "text") {
          received += v.length;
          portrait.pulse(v.length);
          reply ??= streamReply();
          reply.append(v);
        } else {
          if (kind === "error") failed = true;
          reply?.finish(kind === "error");
          reply = null;
          message(kind, v);
        }
      }
    }
    if (!finished) throw Error("连接中断，请查看操作记录");
  } catch (err) {
    failed = true;
    message("error", err.name === "AbortError" ? "已停止生成" : err.message);
  } finally {
    clearInterval(timer);
    reply?.finish(!finished);
    controller = null;
    approval(null);
    busy(false);
    $("#status").textContent = "空闲";
    window.dispatchEvent(
      new CustomEvent("linger-state", { detail: failed ? "error" : "done" }),
    );
    const session = sid;
    await refresh();
    if (accepted && (resume || failed) && sid === session && !controller) {
      const rows = await api("history/" + sid);
      if (sid !== session || controller) return;
      const last = rows
        .filter((m) => ["user", "assistant", "partial"].includes(m.role))
        .at(-1);
      if (resume || last?.role === "partial") {
        const unsent = input.value;
        await openSession(sid);
        if (sid === session && !input.value) input.value = unsent;
      }
    }
  }
}
function modal(title) {
  $("#hide").click();
  $("dialog .title h2").textContent = title;
  panel.replaceChildren();
  $("#warning").textContent = "";
  dialog.showModal();
}
$("#close").onclick = () => dialog.close();
dialog.onclose = () => panel.replaceChildren();
$("#audit").onclick = async () => {
  modal("操作记录");
  const rows = await api("audit");
  if (!rows.length) add(panel, "p", "暂无操作记录");
  for (const r of rows) {
    const el = add(panel, "div", r.action + " · " + r.result, "row");
    add(el, "small", r.time + (r.sid ? "　会话 #" + r.sid : ""));
  }
};
$("#memory").onclick = () => openNotes();
async function openNotes(name = "USER.md") {
  const notes = await api("notes");
  modal("记忆手册");
  const select = add(panel, "select", "");
  select.ariaLabel = "记忆文件";
  for (const key of Object.keys(notes)) {
    const label =
      { "USER.md": "用户档案", "MEMORY.md": "长期记忆" }[key] || "日记";
    add(select, "option", label + " · " + key).value = key;
  }
  select.value = name;
  const hint = add(panel, "p", "");
  const field = add(panel, "textarea", "");
  field.maxLength = 12000;
  field.ariaLabel = "记忆内容";
  select.onchange = () => {
    hint.textContent =
      select.value === "MEMORY.md"
        ? "这里已是长期记忆，直接保存即可，无需再次整理。"
        : (select.value === "USER.md"
            ? "点击工作台的「立即整理」可提取本档案中的标记行。"
            : "手动或定期整理会提取本日记中的标记行。") +
          "每条单独一行，例如「长期：学习人工智能 Agent 技术」。";
    draft = notes[select.value];
    field.value = draft;
  };
  select.onchange();
  add(panel, "button", "保存修改", "primary").onclick = async () => {
    await api("note", {
      name: select.value,
      content: field.value,
      original: draft,
    });
    dialog.close();
  };
}
$("#config").onclick = () => {
  modal("模型设置");
  panel.append($("#settings").content.cloneNode(true));
  const f = $("article form"),
    p = f.elements.provider;
  p.value = provider.value === "openai" ? "openai" : "ollama";
  p.onchange = () => {
    const c = data.settings.find((x) => x.provider === p.value);
    f.elements.model.value = c.model;
    f.elements.base_url.value = c.base_url || "";
    f.elements.base_url.required = p.value === "openai";
    f.elements.key.value = "";
    f.elements.forget.checked = false;
    $("#cloud").hidden = p.value !== "openai";
    $("#fingerprint").textContent = c.fingerprint
      ? "已保存 ••••　SHA-256 " + c.fingerprint
      : "尚未保存密钥";
    $("#address").textContent =
      p.value === "ollama"
        ? "本机需运行 Ollama，模型须支持工具调用。"
        : "请填写可信服务商提供的地址（通常含 /v1）。切换地址需重新输入密钥。";
  };
  p.onchange();
  f.onsubmit = async (e) => {
    e.preventDefault();
    const key = f.elements.forget.checked ? "" : f.elements.key.value || null;
    data.settings = await api("config", {
      provider: p.value,
      base_url:
        p.value === "openai" ? f.elements.base_url.value.trim() : undefined,
      model: f.elements.model.value,
      key,
    });
    provider.value = p.value;
    mode();
    dialog.close();
    await refresh();
  };
};
refresh().then(() => {
  provider.value = ["ollama", "openai"].includes(localStorage.provider)
    ? localStorage.provider
    : "offline";
  mode();
});
