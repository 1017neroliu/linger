const $ = (s) => document.querySelector(s);
// 查询参数仅覆盖本次预览，用户选择的布局另行保存。
const layoutOverride = new URLSearchParams(location.search).get("layout");
const dailyLayout = (layoutOverride || localStorage.getItem("linger.layout")) !== "legacy";
if (dailyLayout) document.documentElement.dataset.layout = "daily";
const provider = $("#provider"),
  input = $("#chat textarea"),
  log = $("#log"),
  dialog = $("dialog"),
  panel = $("article");
let simulate = false,
  sid = 0,
  data,
  controller;
// 旧页面缺少控件时不报告该偏好，服务端按保守默认值执行。
const quickReads = $("#quickReads") || {};
const askExtraMemory = $("#askExtraMemory") || {};
const pendingFiles = [];
let uploadSession = 0, uploading = false;
const attachmentUrls = new Map();
function providerKind(value = provider.value) {
  if (value === "offline") return "offline";
  if (value === "ollama") return "ollama";
  if (value === "openai") return "openai";
  const name = value.startsWith("profile:") ? value.slice(8) : "";
  const row =
    (data?.profiles || []).find((p) => String(p.id) === name) ||
    [...provider.options].find((o) => o.value === value)?.dataset;
  return row?.kind || "offline";
}
function serviceName(value = provider.value) {
  if (value === "offline") return "离线模式";
  const option = provider.querySelector(
    `option[value="${CSS.escape(value)}"]`,
  );
  return option?.textContent || "模型";
}
function providerSource(value = provider.value) {
  return value === "offline" ? "离线回答" : serviceName(value);
}
function switchNotice(value) {
  if (value === "offline" && usesEmbedding(data?.model_roles?.embed))
    return "已切换至离线指令 · 已授权的向量索引和检索服务仍会运行";
  if (value === "offline")
    return data?.model_roles?.rerank && data.model_roles.rerank !== "off"
      ? "已切换至离线指令 · 使用 /回忆 时仍会请求已授权的 Rerank 服务"
      : "离线指令不调用模型，历史与记忆保留在本机。";
  return `已切换至 ${serviceName(value)} · 上下文与记忆继续保留，下一轮将发送给新模型`;
}
const LOST_SOURCE = "原模型配置已删除或失效，已切换为离线指令 · 历史与记忆保留在本机";
function markSources() {
  const items = [...log.querySelectorAll(".assistant[data-source]")];
  const sources = new Set(items.map((el) => el.dataset.source).filter(Boolean));
  for (const el of items) {
    const old = el.querySelector(":scope > .modelSource");
    if (sources.size < 2) {
      old?.remove();
      continue;
    }
    const text = `由 ${el.dataset.source} 生成`;
    if (old) {
      old.textContent = text;
      continue;
    }
    const small = add(el, "small", text, "modelSource");
    if (el.firstElementChild) el.insertBefore(small, el.firstElementChild);
  }
}
function userMessage(text, attachments = [], feedback = null) {
  const wrap = add(log, "div", "", "userRow");
  wrap.dataset.name = $("#brandName").textContent;
  const row = add(wrap, "div", "", "user");
  const bubble = add(row, "span", text, "userText");
  const actions = add(wrap, "div", "", "userActions");
  action(actions, "复制", (e) => copyText(text, e.currentTarget));
  const copy = actions.firstChild;
  copy.title = "复制消息";
  copy.prepend(lineIcon("copy"));
  if (attachments.length) renderAttachments(wrap, attachments, true);
  if (feedback) {
    const box = add(wrap, "div", "", "feedbackResult");
    box.textContent =
      feedback.rating === 1
        ? "已反馈：有帮助"
        : feedback.reason
          ? `已反馈：没帮助 · ${feedback.reason}`
          : "已反馈：没帮助";
  }
  return wrap;
}
function renderAttachments(host, rows, beforeActions = false) {
  if (!rows?.length) return;
  const tray = add(host, "div", "", "attachments");
  if (beforeActions) host.insertBefore(tray, host.querySelector(".userActions"));
  for (const a of rows) {
    const item = add(tray, "div", "", "attachment " + a.kind);
    if (a.kind === "image") {
      const img = add(item, "img", "");
      img.alt = a.name;
      const src = attachmentUrls.get(a.id);
      if (src) img.src = src;
      else
        fetch("/api/attachments/" + a.id, { headers: { "X-Linger": "1" } })
          .then((r) => (r.ok ? r.blob() : Promise.reject()))
          .then((blob) => {
            const url = URL.createObjectURL(blob);
            attachmentUrls.set(a.id, url);
            img.src = url;
          })
          .catch(() => {
            item.replaceChildren(lineIcon("paperclip"), a.name);
          });
    } else if (a.kind === "video") {
      const video = add(item, "video", "");
      video.controls = true;
      video.preload = "metadata";
      fetch("/api/attachments/" + a.id, { headers: { "X-Linger": "1" } })
        .then((r) => (r.ok ? r.blob() : Promise.reject()))
        .then((blob) => {
          const url = URL.createObjectURL(blob);
          attachmentUrls.set(a.id, url);
          video.src = url;
        })
        .catch(() => {});
    } else {
      item.prepend(lineIcon("paperclip"));
    }
    const label = add(item, "span", a.name);
    label.title = a.name;
    const size = a.size >= 1048576
      ? (a.size / 1048576).toFixed(1) + " MB"
      : a.size >= 1024
        ? Math.ceil(a.size / 1024) + " KB"
        : a.size + " B";
    add(item, "small", size);
    if (/\.(?:jsonl|ndjson)$/i.test(a.name)) {
      const preview = action(item, "预览", async () => {
        const session = sid;
        preview.disabled = true;
        try {
          const result = await api(`attachments/${a.id}/preview?sid=${session || 0}`);
          if (!item.isConnected || session !== sid) return;
          modal("JSONL 预览");
          add(panel, "strong", a.name);
          renderMarkdown(add(panel, "div", ""), result.content);
        } finally { preview.disabled = false; }
      });
      preview.title = "在本机查看 JSONL 内容和行数";
    }
    if (!beforeActions) {
      const remove = add(item, "button", "", "attachmentRemove");
      remove.type = "button";
      remove.ariaLabel = "移除附件 " + a.name;
      remove.append(lineIcon("close"));
      remove.onclick = async () => {
        const index = pendingFiles.findIndex((x) => x.id === a.id);
        if (index >= 0) pendingFiles.splice(index, 1);
        if (host.id === "attachmentTray") renderTray();
        else item.remove();
        syncRequired();
        if (index >= 0) {
          try {
            await api("attachments/" + a.id + "/delete", {});
          } catch (err) {
            warn(err);
          }
        }
      };
    }
  }
}
function syncRequired() {
  input.required = !controller && !pendingFiles.length;
}
function renderTray() {
  const tray = $("#attachmentTray");
  tray.replaceChildren();
  tray.hidden = !pendingFiles.length;
  if (pendingFiles.length) renderAttachments(tray, pendingFiles);
  if (pendingFiles.length === 3 && pendingFiles.every(f => f.kind === 'text'))
    add(tray, 'small', '输入 /资料对照 属性名 核对三份文本中的“属性：值”。每份最多 2000 字，确认后分享给所选模型。');
}

function add(parent, tag, text, cls = "") {
  const el = document.createElement(tag);
  el.textContent = text;
  el.className = cls;
  parent.append(el);
  return el;
}
async function api(path, body, stream = false, signal, method) {
  const res = await fetch("/api/" + path, {
    method: method || (body ? "POST" : "GET"),
    headers: { "X-Linger": "1", "Content-Type": "application/json" },
    body: JSON.stringify(body),
    signal: stream ? controller.signal : signal,
  });
  if (!res.ok) throw await requestError(res);
  return stream ? res : res.json();
}
async function requestError(res) {
  const error = Error(friendlyError((await res.json().catch(() => ({})))?.detail));
  error.status = res.status;
  error.request = res.headers.get("X-Linger-Request");
  return error;
}
// 路径重发只属于当前草稿。历史诊断保留文字，撤销所有可操作控件。
function expireFailure(card) {
  for (const button of card.querySelectorAll("button")) {
    button.disabled = true;
    button.onclick = null;
    button.remove();
  }
  if (card.hasAttribute("data-retry-path")) card.remove();
}
function expireChatFailures() {
  log.querySelectorAll(".failureCard").forEach(expireFailure);
}
input.addEventListener("input", () => {
  log.querySelectorAll(".failureCard[data-retry-path]").forEach(expireFailure);
});
function failureCard(reason,id,detail={},fallbackModel="未调用",host=null) {
  const el=host ? add(host,"div",reason,"error") : message("error",reason);
  el.setAttribute("role","alert");
  el.classList.add("failureCard", "taskCard");
  const path=/路径|目录|授权|项目/.test(reason);
  const run=detail.id || id || `客户端-${crypto.randomUUID()}`;
  const key = `linger.failure.closed.${run}`;
  function closeFailure() {
    el.replaceChildren(document.createTextNode("错误详情已关闭"));
    el.className = "notice closedFailure";
    el.removeAttribute("role");
    el.removeAttribute("data-retry-path");
    if (detail.id || id) localStorage.setItem(key, "1");
  }
  if (localStorage.getItem(key)) {
    closeFailure();
    return el;
  }
  // 收起入口独立于会过期的重试、复制和审计动作。
  const dismiss = add(el, "span", "关闭错误详情", "dismissFailure");
  dismiss.setAttribute("role", "button");
  dismiss.tabIndex = 0;
  dismiss.onclick = closeFailure;
  dismiss.onkeydown = event => {
    if (event.key === "Enter" || event.key === " ") {
      event.preventDefault();
      closeFailure();
    }
  };
  add(el, "div", "下一步 · " + (detail.next || (path ? "核对路径及授权范围，或按普通文本发送" : "检查连接及操作记录后再试")), "nextStep");
  const fields=[
    ["阶段",detail.stage || (path?"路径授权":"请求处理")],
    ["模型 / 工具",`${detail.model || fallbackModel} / ${detail.tool || (path?"路径解析":"无")}`],
    ["错误类别",detail.category || (path?"路径或权限":/超时|网络|中断/.test(reason)?"连接异常":"请求失败")],
    ["副作用",detail.effects || (id?"未执行任务操作":"未确认，请先查看操作记录")],
    ["已完成",detail.completed || "无已确认步骤"],
    ["未完成",detail.pending || (path?"访问指定目标":"取得完整回答")],
    ["运行标识",run],
  ];
  for (const [label,value] of fields) add(el,"div",`${label} · ${value}`);
  action(el,"复制运行标识",e=>copyText(run,e.currentTarget));
  if (/^[0-9a-f]{12}$/.test(run)) {
    const records = add(el, "div", "", "requestRecords");
    records.setAttribute("aria-live", "polite");
    const button = action(el, "查看本次请求记录", async () => {
      button.disabled = true;
      records.textContent = "正在查询…";
      try {
        const events = await api(`audit/${run}`);
        records.textContent = events.length ? "本次请求 · 脱敏记录" : "暂无本次请求记录，可稍后刷新。";
        for (const event of events) {
          add(records, "div", `${new Date(event.time).toLocaleString()} · ${event.summary}`);
        }
      } catch {
        records.textContent = "请求记录暂时不可用，请稍后重试。";
      } finally {
        button.disabled = false;
        button.textContent = "刷新本次请求记录";
      }
    });
  }
  if(id||detail.id)action(el,"查看操作记录",()=>$("#audit").click());
  return el;
}
function warn(e) {
  const notice = friendlyError(e?.message);
  const host = dialog.open ? $("#warning") : !$("#inboxView").hidden ? $("#inboxView") : null;
  if (dialog.open) host.replaceChildren();
  if (!host) $("#intro").hidden = true;
  const advice = {
    403: "核对当前访问权限后再试",
    404: "刷新页面并核对目标是否仍存在",
    409: "刷新当前状态，确认没有重复操作后再试",
    422: "修正输入后再提交",
    429: "检查用量与额度，稍后再试",
  };
  failureCard(notice, e?.request, {
    stage: dialog.open ? "面板操作" : "请求处理",
    category: e?.status ? `HTTP ${e.status}` : undefined,
    effects: "操作结果未确认，请先核对当前状态",
    pending: "完成当前操作",
    next: advice[e?.status] || (e?.status >= 500 ? "先查本次请求记录，确认操作未生效后再试" : undefined),
  }, "未确认", host);
}
window.onunhandledrejection = (e) => warn(e.reason);
const conversation = $("#conversation");
const latestMessage = $("#latestMessage");
let followLatest = true;
function scroll() {
  followLatest = true;
  latestMessage.hidden = true;
  conversation.scrollTop = $("#intro").hidden || $("#dresser").classList.contains("chat-fitting")
    ? conversation.scrollHeight : 0;
}
latestMessage.onclick = scroll;
conversation.addEventListener("scroll", () => {
  if (!log.childElementCount) return;
  const gap = conversation.scrollHeight - conversation.scrollTop - conversation.clientHeight;
  followLatest = gap < 24;
  latestMessage.hidden = followLatest;
}, { passive: true });
// 流式输出、图表和审批卡改变高度时，只跟随原本正在阅读末尾的用户。
const chatResize = new ResizeObserver(() => {
  if (followLatest && log.childElementCount && $("#intro").hidden) scroll();
});
chatResize.observe(log);
chatResize.observe(conversation);
function message(role, text) {
  const el = add(log, "div", "", role);
  el.dataset.name = $("#brandName").textContent;
  if (role === "delivery")
    add(
      el,
      "small",
      /定时巡检发现/.test(text) ? "后台投递 · 定时巡检" : "后台投递 · 任务中心",
      "deliverySource",
    );
  if (role === "delivery" && watchMessage(el, text)) return el;
  if (role === "partial") {
    el.classList.add("assistant");
    renderArtifact(add(el, "div", ""), text);
    replyActions(el, text, sid);
  } else if (role === "assistant" || role === "delivery") {
    const artifact =
      role === "delivery" && /^产物 #(\d+) · .* · v(\d+)\n/.exec(text);
    if (artifact) {
      const id = Number(artifact[1]),
        rev = Number(artifact[2]);
      el.classList.add("artifactCard");
      add(el, "strong", artifact[0].trim().replace(/^产物 #\d+/, "产物"));
      const bar = add(el, "div", "", "replyActions");
      action(bar, "预览", () => showDraft(id, "预览", rev), true);
      action(bar, "编辑正文", () => showDraft(id, "编辑正文", rev));
      action(bar, "历史版本", () => showDraft(id, "历史版本", rev));
      action(bar, "提交修改意见", () => showDraft(id, "提交修改意见"));
      action(bar, "导出此版本", () => exportDraft(id, rev));
      text = text.slice(artifact[0].length);
    }
    const content = add(el, "div", "", "markdown");
    renderArtifact(content, text);
    if (!artifact && text) replyActions(el, text, sid);
  } else {
    if (role === "tool" && /^项目交接 · 会话 #\d+/.test(text)) {
      add(el, "span", text);
      action(el, "查看项目对话", () => openSession(Number(text.match(/#(\d+)/)[1])));
    } else if (role === "tool" && /^(执行计划|执行回执|研究计划|模型路由) · /.test(text)) {
      el.textContent = text;
    } else if (role === "tool" && text.startsWith("Pi · ")) {
      el.textContent = text.replace(/project_(read|write|edit|ls|find|grep) · /, (_, tool) =>
        ({read: "读取", write: "写入副本", edit: "编辑副本", ls: "浏览", find: "查找", grep: "搜索"})[tool] + " · "
      );
    } else if (role === "tool" && !/已压缩/.test(text)) {
      const detail = add(el, "details", "");
      const state = text.match(/已拦截|失败|拒绝|超时|禁止/)?.[0];
      const topic = /网页|浏览|搜索/.test(text)
        ? "网页查询"
        : /记忆|召回/.test(text)
          ? "记忆处理"
          : /文件|写入/.test(text)
            ? "文件操作"
            : /巡检|提醒/.test(text)
              ? "任务安排"
              : "辅助操作";
      add(
        detail,
        "summary",
        topic +
          (state
            ? " · " + state
            : /完成|成功/.test(text)
              ? "已完成"
              : " · 查看进展"),
      );
      add(detail, "div", readableStep(text));
    } else el.textContent = role === "error" ? friendlyError(text) : text;
    if (dailyLayout && role === "notice" && /拒绝|已取消|确认超时/.test(text)) {
      const draft = Array.from(log.querySelectorAll(".userText")).at(-1)?.textContent;
      if (draft) action(el, "恢复草稿", () => {
        if (controller || input.value || pendingFiles.length) {
          $("#progress").textContent = "请先处理当前草稿、附件或任务。";
          return;
        }
        input.value = draft;
        syncRequired();
        input.focus();
      });
    }
    if (
      ["error", "notice"].includes(role) &&
      /超时|执行时限|提前断开|未收到模型服务数据|网络|鉴权|限流|HTTP|记忆未保存|未知记忆文件/.test(
        text,
      )
    ) {
      const original = log.querySelectorAll(".user");
      const question = original[original.length - 1]?.querySelector(".userText")?.textContent ??
        original[original.length - 1]?.textContent;
      if (question && /确认超时/.test(text))
        action(el, "继续生成（重新请求确认）", () => {
          if (controller) return warn(Error("请等待当前对话结束"));
          if (input.value.trim())
            return warn(Error("请先发送或清空输入框中的草稿"));
          if (
            !confirm(
              `将重新发送原问题给${service()}。模型请求可能计费，写入等操作需重新确认。继续吗？`,
            )
          ) {
            $("#progress").textContent = "已取消重试";
            return;
          }
          return sendChat(question);
        });
      else if (question)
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
  return el;
}
function streamReply(source = "") {
  const el = message("assistant", ""),
    content = el.firstChild,
    session = sid;
  if (source) el.dataset.source = source;
  let text = "",
    timer;
  function paint() {
    timer = null;
    renderMarkdown(content, text);
  }
  return {
    el,
    setMid(value) {
      if (value) el.dataset.mid = value;
    },
    append(value) {
      text += value;
      if (!timer) timer = setTimeout(paint, 90);
    },
    preamble() {
      clearTimeout(timer);
      el.className = "tool";
      el.replaceChildren();
      const details = add(el, "details", "");
      add(details, "summary", "正在准备下一步");
      add(details, "div", readableStep(text));
    },
    finish(incomplete = false) {
      if (incomplete) el.classList.add("partial");
      clearTimeout(timer);
      renderArtifact(content, text);
      helpUI.hideDuplicate(el, text);
      replyActions(el, text, session);
      markSources();
    },
  };
}
function currentProject() {
  return data?.sessions.find(s => s.id === sid)?.project || "";
}
let automatic = false;
function syncRouting(enabled) {
  const roles = data?.model_roles;
  automatic = !!(enabled && roles?.routing && provider.value === roles.main);
  $("#autoModel").hidden = !roles?.routing;
  $("#autoModel").setAttribute("aria-pressed", String(automatic));
}
$("#autoModel").onclick = () => {
  if (controller || !data.model_roles.routing) return;
  if (!automatic) provider.value = data.model_roles.main;
  syncRouting(!automatic);
  mode(false);
};
let checks = [], checkVersion = 0;
function showAvailability() {
  if (!dailyLayout || !data) return;
  const id = provider.value;
  const check = kind => checks.find(c => c.provider === id && c.capability === kind);
  const chat = check("chat"), tools = check("tools");
  const cloud = data.settings.find(c => c.provider === "openai");
  const configured = cloud?.fingerprint || data.profiles?.length || checks.some(c => c.passed);
  const label = id === "offline" ? configured ? "自由对话未启用" : "自由对话待连接"
    : id === "openai" && !cloud?.fingerprint && !chat ? "模型未配置"
    : simulate ? "模型不可达（模拟断开）"
    : !chat ? "聊天未验证"
    : !chat.passed ? "模型不可达或响应异常"
    : "聊天可用";
  const status = $("#modelAvailability");
  status.textContent = "本机指令可用 · " + label + (id === "offline" ? "" :
    !tools ? " · 工具调用未验证" : tools.passed ? " · 工具格式已验证" : " · 工具测试失败");
  status.title = chat ? "上次测试 " + new Date(chat.stamp * 1000).toLocaleString() : "未自动请求模型";
  $("#connectModel").textContent = id === "offline" ? "连接模型" : "模型设置";
}
async function readAvailability() {
  if (!dailyLayout) return;
  const version = ++checkVersion;
  const records = data?.features?.includes("capability_checks")
    ? await api("model-capabilities").catch(() => []) : [];
  if (version !== checkVersion) return;
  checks = records;
  showAvailability();
}
function mode(announce = true) {
  showAvailability();
  syncRouting(automatic && !announce);
  if (sid) localStorage.setItem(`linger.auto.${sid}`, String(automatic));
  const savedKey = `linger.provider.${sid}`;
  const previous = localStorage.getItem(savedKey);
  const kind = providerKind();
  const simple = kind === "offline";
  $("#hint").textContent = dailyLayout ? "" : simple
    ? "直接告诉我想做什么"
    : "今天，想一起完成什么？";
  $("#privacy").textContent = {
    offline: dailyLayout && !sid ? "支持本机提醒、偏好设置和项目路径。" : "本机可设置提醒和偏好、处理项目路径。自由聊天需选择模型。",
    openai: "历史、记忆与工具结果将发往所选云端模型",
    ollama: "Ollama · 使用本机模型服务",
  }[kind];
  if (automatic) {
    const roles = data.model_roles;
    const cloud = [roles.router, roles.main, roles.fast, roles.expert].some(id => providerKind(id) === "openai");
    $("#privacy").textContent = cloud ? "智能路由 · 本轮问题或对话上下文可能发送到所选云端模型" : "智能路由 · 按任务难度选择本机模型";
  }
  if (usesEmbedding(data?.model_roles?.embed)) $("#privacy").textContent += " · 向量服务会收到可检索记忆和查询";
  if (data?.model_roles?.rerank && data.model_roles.rerank !== "off")
    $("#privacy").textContent += " · 回忆时向 Rerank 服务发送候选片段";
  if (!simple && data?.model_roles?.auto_extract) $("#privacy").textContent += " · 自动提取候选已授权";
  if (!simple && data?.model_roles?.compress) {
    const mem = data.model_roles.mem;
    $("#privacy").textContent += ` · 长对话摘录和问题片段发给${providerKind(mem) === "openai" ? "云端" : "本机"}记忆模型 ${serviceName(mem)}`;
  }
  daily.render();
  if (simulate && !simple)
    $("#privacy").textContent = "模拟网络断开中 · 在模型设置关闭模拟后重试";
  const current = provider.value;
  localStorage.setItem(savedKey, current);
  if (
    announce &&
    previous &&
    previous !== current &&
    log.childElementCount &&
    !controller
  ) {
    const invalid = ![...provider.options].some((o) => o.value === previous);
    message("notice", invalid ? LOST_SOURCE : switchNotice(current));
  }
}
provider.onchange = mode;
async function showContext() {
  const id = sid;
  const info = await api("context/" + id);
  if (sid !== id) return;
  $("#contextUsage").textContent =
    `上下文 ${info.used} / ${info.limit} 字 · ${info.summary ? "已压缩，查看摘要" : "未压缩"}`;
}
$("#contextUsage").onclick = async () => {
  const id = sid,
    info = await api("context/" + id);
  if (sid !== id) return;
  modal("上下文与压缩摘要");
  add(
    panel,
    "p",
    `会话共 ${info.total} 字，摘要和近期正文保留 ${info.used} 字。上限 ${info.limit} 字。按用户和助手正文计，不含系统提示、记忆和工具。`,
  );
  add(panel, "p", "优先保留决定和待办。这里只展示简短摘录，原文仍在会话中。");
  add(panel, "div", info.summary || "尚未触发压缩", "contextSummary");
};
function list() {
  const active = data.sessions.find(session => session.id === sid);
  const heading = active ? sessionLabel(active) : $("#brandName").textContent;
  $("#chatHeading").textContent = heading;
  $(".chatTitle").ariaLabel = `${heading}，查看形象与运行状态`;
  $(".chatTitle").title = active ? `${active.title}，查看形象与运行状态` : "查看形象与运行状态";
  $("nav").replaceChildren();
  for (const s of data.sessions) {
    if (
      !!s.archived !== archiveMode ||
      (!foundSessions.has(s.id) &&
        !sessionLabel(s)
          .toLowerCase()
          .includes($("#searchSessions").value.trim().toLowerCase()) &&
        !s.title
          .toLowerCase()
          .includes($("#searchSessions").value.trim().toLowerCase()))
    )
      continue;
    const wrap = add($("nav"), "div", "", "sessionItem");
    const btn = add(
      wrap,
      "button",
      (s.pinned ? "置顶 · " : "") + sessionLabel(s),
      s.id === sid ? "current" : "",
    );
    if (s.id === sid) btn.setAttribute("aria-current", "true");
    const more = action(wrap, "", () => optionsFor(s));
    more.append(lineIcon("more"));
    more.ariaLabel = "管理 " + sessionLabel(s);
    more.disabled = !!controller;
    btn.disabled = !!controller;
    btn.onclick = () => openSession(s.id);
    if (controller) more.title = btn.title = "请等待当前回答结束";
  }
  if (!$("nav").childElementCount) {
    add(
      $("nav"),
      "p",
      $("#searchSessions").value.trim()
        ? "没有匹配的对话，换个关键词试试"
        : archiveMode
          ? "还没有归档对话"
          : "暂无对话",
      "emptyState",
    );
  }
  if (!sid || data.sessions[0]?.id === sid) $("nav").scrollTop = 0;
  else $("nav .current")?.scrollIntoView({ block: "nearest" });
}
async function refresh() {
  data = await api("home");
  readAvailability();
  $("#cleanTests").hidden = !data.sessions.some((s) => !s.archived);
  daily.sync();
  list();
  const current = provider.value || "offline";
  const entries = [
    ["offline", "离线指令", "offline"],
    ["ollama", `Ollama · ${data.settings.find((c) => c.provider === "ollama")?.model || ""}`.trim(), "ollama"],
    ["openai", `OpenAI · ${data.settings.find((c) => c.provider === "openai")?.model || ""}`.trim(), "openai"],
    ...(data.profiles || []).filter(p=>{
      const id=`profile:${p.id}`, roles=data.model_roles||{};
      const dedicated=[roles.mem,roles.embed,roles.rerank].includes(id);
      return !dedicated || [roles.main,roles.fast,roles.expert].includes(id);
    }).map((p) => [
      `profile:${p.id}`,
      `${p.name} · ${p.model}`,
      p.kind,
    ]),
  ];
  provider.replaceChildren();
  for (const [value, label, kind] of entries) {
    const option = add(provider, "option", label);
    option.value = value;
    option.dataset.kind = kind;
  }
  const fallback = entries.some(([v]) => v === current) ? current : "offline";
  provider.value = fallback;
  if (fallback !== current) mode();
  else syncRouting(automatic);
}
async function openSession(id) {
  if (controller) return;
  daily.close();
  if (id || sid) portrait.dismiss();
  if (!id) {
    archiveMode = false;
    $("#archives").textContent = "已归档";
    $("#searchSessions").value = "";
    foundSessions.clear();
  }
  liveActor.reset();
  localReader.stop();
  if (reading) readAloud("", reading);
  sid = id;
  localStorage.setItem("linger.last", String(id));
  const main = data.model_roles?.main ?? "session";
  const saved = !id && main !== "session" ? main :
    localStorage.getItem(`linger.provider.${id}`) ?? localStorage.provider;
  const validSaved = !!saved && [...provider.options].some((o) => o.value === saved);
  const dropped = !!saved && !validSaved;
  provider.value = validSaved ? saved : "offline";
  syncRouting(!id || localStorage.getItem(`linger.auto.${id}`) === "true");
  mode(false);
  showContext();
  $("#hide").click();
  log.replaceChildren();
  scroll();
  input.value = "";
  uploadSession++;
  for (const file of pendingFiles.splice(0))
    void api(`attachments/${file.id}/delete`, {}).catch(warn);
  renderTray();
  for (const url of attachmentUrls.values()) URL.revokeObjectURL(url);
  attachmentUrls.clear();
  syncRequired();
  $("#intro").hidden = !!sid;
  list();
  if (id) {
    const rows = await api("history/" + id);
    if (id === sid && !controller) {
      $("#intro").hidden = rows.length > 0;
      const last = rows
        .filter((m) => ["user", "assistant", "partial"].includes(m.role))
        .at(-1);
      for (const m of rows) {
        const legacy =
          m.role === "error" &&
          /^(未知记忆文件|已拒绝或确认超时，未执行|已拦截命令.*)。已保留/.test(
            m.content,
          );
        const el = m.failure ? failureCard(m.content,m.failure.id,m.failure)
          : !legacy && m.role === "error" ? failureCard(m.content,null,{id:`历史消息-${m.id}`,model:m.model || "历史未记录",tool:"历史未记录",effects:"历史未记录，请核对操作记录",pending:"历史未记录"}) : m.decision
          ? decisionCard(m.decision, m === last)
          : legacy
            ? message(
                "notice",
                m.content.split("。已保留")[0] +
                  " · 旧版操作未执行，可重新发送原问题",
              )
            : m.role === "user"
              ? userMessage(m.content, m.attachments || [], m.feedback || null)
              : message(m.role, m.content);
        if (el.classList.contains("failureCard") && m !== rows.at(-1)) expireFailure(el);
        el.dataset.mid = m.id;
        const src =
          m.role === "assistant" || m.role === "partial"
            ? m.provider === "offline"
              ? "离线回答"
              : m.model || ""
            : "";
        if (src) el.dataset.source = src;
        if (m.rule_sources) showRuleSources(el, m.rule_sources);
        if (m.help_card) {
          helpUI.render(el, m.help_card, true);
          helpUI.hideDuplicate(el, m.content);
        }
        else if (m.open_read_settings) action(el, "查看联网确认设置", openReadSettings);
        if (m.role !== "user" && !m.decision && m.feedback)
          setFeedback(el, m.feedback);
        if (m.provider !== "pi" && m === last && m.role === "partial") attachResume(el, m);
      }
      markSources();
      scroll();
    }
  }
  if (dropped) {
    $("#intro").hidden = true;
    message("notice", LOST_SOURCE);
  }
}
$("#menu").onclick = () => $("aside").classList.add("open");
$("#hide").onclick = () => $("aside").classList.remove("open");
$("#new").onclick = () => {
  if (!controller && archiveMode) workspace.setFilters("chat", {});
  return openSession(0);
};
function refreshStyle(name) {
  for (const link of document.querySelectorAll('link[rel=stylesheet]')) {
    if (new URL(link.href).pathname === "/" + name) link.href = `/${name}?v=${Date.now()}`;
  }
}
function openReadSettings(event) {
  helpUI.openReads(event.currentTarget);
}
function approval(v, result) {
  const box = $("#approval");
  if (result?.expired && !box.hidden) helpUI.expired();
  box.parentElement.scrollTop = 0;
  box.replaceChildren();
  box.hidden = !v;
  if (!v) return;
  localReader.stop();
  if (reading) readAloud("",reading);
  const verb = {
    read: "将核对过的工作区输入发送给云端模型",
    facts: "向模型补充已确认事实（拒绝后仍按普通对话发送）",
    detach: "解除当前项目关联",
    reschedule: "更改一次提醒的时间",
    cancel_reminder: "取消这条提醒",
    disable_rule: "停用这条偏好",
    path_check: "本次只读路径检查",
    subtask_network: "授权子任务读取公开网页",
    subtask_plan: "确认分析计划",
    save_pipeline: "保存并启用文本处理技能",
    run_transform: "在隔离沙箱中处理本次文本",
    root: "授权当前工作目录",
    share_result:"核对发给模型的授权目录内容",
    address: "更新称呼", undo_address: "恢复上次称呼",
    reduce_notifications: "要不要暂时少收些通知？",
    restore_notifications: "提前恢复通知节奏",
    cap: "调整每天主动通知次数",
    quiet: "更新每天的静默时段",
    preference: "保存这条偏好",
    reminder: "创建一次提醒",
    repeat: "创建重复提醒",
    compare_sources: "只读对照三份资料，确认后向所选模型分享全文，可能计费",
    pi_start: "允许灵儿读取以下范围并使用项目模型",
    pi_command: "运行项目检查命令，请核对命令",
    pi_verify: "隔离运行原版与候选固定测试",
    pi_edit: "写入项目文件，请核对差异",
    pi_create_batch: "批量新建项目文件，请逐项核对差异",
    write: v.overwrite ? "覆盖已有文件（旧内容将丢失）" : "创建文件",
    remember: "追加记忆",
    correct_memory: "核对并更新个人资料",
    forget_memory: "移除所列记忆并排除关联历史（保留原始聊天）",
    artifact: "保存到本次对话和产物库",
    shell: "运行命令",
    fetch: "访问网页",
    search: "向 Bing 发送查询",
    mcp: "调用外部工具 · 请核对服务、操作及参数",
    browse: /^https:\/\/www\.bing\.com\//i.test(v.args.url)
      ? "打开 Bing（可能跳转 cn.bing.com）并执行同站 GET 操作"
      : "打开网页并执行同站 GET 操作",
    recall: "向云端发送额外的历史或归档检索结果",
    watch: "开启网页巡检 · 将定期访问以下地址，有变化时进入收件箱",
    schedule:
      v.args.kind === "agent"
        ? "后台分析 · 每次运行均向当前模型发送任务内容，可能计费"
        : "创建提醒 · 请核对时间与重复计划",
  }[v.tool];
  const object = [
    "核对属性", "提醒内容", "偏好", "称呼", "目标文件", "title", "name", "path", "url", "query",
    "command", "text", "主题", "目标", "内容", "时间", "目录", "项目", "服务", "endpoint",
  ]
    .map(key => v.args[key]).find(value => typeof value === "string" && value.trim());
  const impact = ["reminder", "repeat", "cancel_reminder", "schedule"].includes(v.tool) ? "更改日程"
    : ["write", "artifact", "pi_edit", "pi_create_batch", "remember", "preference"].includes(v.tool) ? "写入本机"
    : ["read", "recall", "facts", "share_result", "subtask_network", "search", "browse", "fetch"].includes(v.tool) ? "数据将离开本机"
    : "仅授权本次操作";
  box.classList.add("taskCard");
  add(box, "strong", [verb || v.tool, object && object.slice(0, 70) + (object.length > 70 ? "…" : ""), impact].filter(Boolean).join(" · "));
  if (v.reason) {
    const why = add(box, "details", "");
    add(why, "summary", "为什么问我");
    add(why, "p", v.reason);
  }
  const when = v.args["提醒时间"] || v.args.when;
  if (when) add(box, "div", "计划时间 · " + when);
  add(box, "div", v.tool === "compare_sources" ? "本次任务含确认限时 45 秒" : "60 秒内未确认将拒绝", "stateLabel");
  const details = add(box, "details", "");
  add(details, "summary", "核对依据、范围、费用与撤销限制");
  const localSchedule = ["reminder", "repeat", "cancel_reminder"].includes(v.tool) ||
    (v.tool === "schedule" && v.args.kind === "reminder");
  add(details, "p", localSchedule
    ? "依据为本次请求与下方时间。只更改本机提醒，无额外模型费用。任务中心可取消后续提醒，已触发的提醒无法撤回。"
    : "依据为本次请求及下方参数。仅批准所列范围，外部调用可能计费，已发送的数据和已执行的操作无法自动撤回。");
  details.open = !dailyLayout || !object || !localSchedule || !when;
  const shown = { ...v.args };
  if (v.operation) shown["操作号"] = v.operation;
  if(v.model) shown["执行模型"] = v.model;
  if(v.sources) shown["本次分享的摘录"] = v.sources;
  for (const k of ["arguments", "steps"])
    if (shown[k]) shown[k] = JSON.parse(shown[k]);
  for (const [k, value] of Object.entries(shown)) {
    if(k==="界面预览" && Array.isArray(value)){
      value.forEach((src,i)=>{
        if(typeof src!=="string"||!/^data:image\/(jpeg|png);base64,/.test(src))return;
        const half = value.length / 2;
        const view = half === 8 ? Math.floor((i % half) / 2) : i % half;
        const caption = [i < half ? "原版" : "候选", half >= 4 && (view < 2 ? "浅色" : "深色"), view % 2 ? "手机" : "桌面", half === 8 && (i % 2 ? "审批" : "首页")].filter(Boolean).join(" · ");
        add(details,"strong",caption);
        const img=add(details,"img","");img.src=src;img.alt=caption;img.style.maxWidth="100%";
      });
      continue;
    }
    const label =
      {
        text: "内容",
        name: "名称",
        title: "主题",
        content: "写入内容",
        body: "正文",
        url: "网页",
        command: "命令",
        query: "查询",
        endpoint: "目标服务",
        arguments: "参数",
        steps: "操作",
        when: "执行时间",
        format: "格式",
        kind: "类型",
      }[k] || k;
    if (k === "when" && typeof value === "string" && value.split(" ").length === 5) {
      const schedule = describeCron(value);
      add(details, "p", "重复执行 · " + schedule);
      if (schedule === "自定义重复计划") add(details, "pre", value);
      continue;
    }
    const field = add(details, "div", "", "approvalDetail");
    add(field, "small", { selector: "检查区域", path: "目标文件" }[k] || label);
    if (["selector", "steps", "arguments", "path"].includes(k)) {
      const extra = add(field, "details", "");
      add(
        extra,
        "summary",
        k === "selector"
          ? value === "body"
            ? "整个页面"
            : "指定区域"
          : "核对完整内容",
      );
      add(
        extra,
        "pre",
        typeof value === "object" ? JSON.stringify(value, null, 2) : value,
      );
      continue;
    }
    add(
      field,
      "pre",
      typeof value === "object"
        ? JSON.stringify(value, null, 2)
        : k === "name" && v.tool === "remember"
          ? { "USER.md": "用户档案", "MEMORY.md": "长期记忆" }[value] || value
          : value,
    );
  }
  let unattended;
  if (["subtask_network", "subtask_plan"].includes(v.tool)) {
    const label = add(box, "label", "");
    unattended = add(label, "input", "");
    unattended.type = "checkbox";
    unattended.name = "unattended";
    label.append("作为新任务在后台运行，断线或重启后自动恢复。30 分钟内最多恢复两次，共用原预算，可能计费。结果回到原对话，不自动保存报告。可在任务中心的执行记录中取消。");
  }
  async function decide(accept, offline = false) {
    const buttons = box.querySelectorAll("button");
    for (const b of buttons) b.disabled = true;
    try {
      await api("decision", { accept, token: v.token, unattended: !!unattended?.checked,
        ...(offline ? {offline: true} : {}) });
    } catch (error) {
      if (!buttons[0]?.isConnected) return;
      if (error.status === 409 && !unattended?.checked) {
        approval(null);
        helpUI.expired(false);
      } else {
        if (error.status === 409 && unattended?.checked) {
          unattended.checked = false;
          for (const b of buttons) b.disabled = false;
        }
        add(box, "p", "确认结果未知，请核对操作记录。" + friendlyError(error.message), "error").role = "alert";
      }
    }
  }
  action(box, "拒绝", () => decide(false));
  action(box, "确认一次", () => decide(true), true);
  if (["search", "browse", "fetch"].includes(v.tool)) {
    action(box, "查看联网确认设置", openReadSettings);
    if (v.reason_code || v.event_id) action(box, "拒绝并继续离线回答", () => decide(false, true));
  } else if (v.reason) helpUI.approvalSettings(box, v.tool);
}
$("#foldProgress").onclick = () => {
  const collapsed = $("#progress").hidden = !$("#progress").hidden;
  $("#foldProgress").ariaExpanded = String(!collapsed);
  $("#foldProgress").textContent = collapsed ? "展开执行状态" : "收起执行状态";
};
function busy(on) {
  if (!on && $("#progress").hidden) $("#foldProgress").click();
  $("#foldProgress").hidden = $("#railStop").hidden = !on || !dailyLayout;
  $("#chatLook").disabled =
    $("#new").disabled =
    $("#autoModel").disabled =
    provider.disabled =
    $("#config").disabled =
      on;
  for (const el of [$("#chatLook"), $("#new"), provider, $("#config")])
    el.title = on ? "请等待当前回答结束，或停止生成" : "";
  $("#send").replaceChildren(lineIcon(on ? "stop" : "send"));
  $("#send").ariaLabel = on ? "停止生成" : "发送";
  input.required = !on && !pendingFiles.length;
  $("#attach").disabled = on;
  $("#attach").title = on ? "请等待当前回答结束" : "添加图片、文件或视频";
  list();
}
input.onkeydown = (e) => {
  if (e.key === "Enter" && !e.shiftKey && !e.isComposing) {
    e.preventDefault();
    if (!controller && (input.value.trim() || pendingFiles.length))
      $("#chat").requestSubmit();
  }
};
input.oninput = syncRequired;
$("#attach").onclick = () => $("#attachInput").click();
$("#attachInput").onchange = async (e) => {
  const files = [...e.target.files];
  e.target.value = "";
  if (!files.length || uploading || controller) return;
  if (pendingFiles.length + files.length > 8) {
    return warn(Error("每条消息最多添加 8 个附件"));
  }
  const session = uploadSession;
  uploading = true;
  const button = $("#attach");
  button.disabled = true;
  button.ariaBusy = "true";
  try {
    for (const file of files) {
      if (pendingFiles.length >= 8) break;
      const form = new FormData();
      form.append("file", file);
      form.append("sid", String(sid || 0));
      const res = await fetch("/api/attachments", {
        method: "POST",
        headers: { "X-Linger": "1" },
        body: form,
      });
      if (!res.ok) throw await requestError(res);
      const attachment = await res.json();
      if (session !== uploadSession) {
        await api(`attachments/${attachment.id}/delete`, {});
        break;
      }
      pendingFiles.push(attachment);
    }
  } catch (err) {
    warn(err);
  } finally {
    uploading = false;
    button.disabled = !!controller;
    button.ariaBusy = "false";
    renderTray();
    syncRequired();
  }
};
$("#chat").onsubmit = async (e) => {
  e.preventDefault();
  if (controller) {
    controller.abort();
    return;
  }
  if (!confirmTranscript()) return;
  if (portrait.command(input.value.trim())) {
    expireChatFailures();
    input.value = "";
    return;
  }
  const text = input.value.trim();
  return sendChat(text, null, "", false, true);
};
function attachResume(el, m) {
  action(
    el,
    "继续生成",
    () => {
      if (controller) return warn(Error("正在生成，请等待当前回复结束"));
      if (providerKind() === "offline") {
        warn(Error("请先选择用于续写的模型"));
        return;
      }
      if (
        confirm(
          `将原问题、历史、记忆和 ${Array.from(m.content).length} 字断点正文交给 ${service()} 续写。会产生新的请求，可能计费。继续吗？`,
        )
      )
        return sendChat("续写", m);
      $("#progress").textContent = "已取消续写";
    },
    true,
  );
}
async function sendChat(text, resume = null, continuation = "", plain = false, typed = false, review = null, handoff = null, literal = false) {
  if (uploading) return warn(Error("请等待附件上传完成"));
  if ((!text && !pendingFiles.length) || controller) return;
  if (resume && !text) return;
  expireChatFailures();
  // 这里只跳过可能抢先处理路径的计划建议，目标判定统一由聊天服务完成。
  const pathRequest = typed && (text.includes("/") || /下载目录|下载文件夹|当前目录|目录树|第[一二三四五六\d]+个文件/.test(text));
  if (!plain && !handoff && !resume && !pendingFiles.length && !text.startsWith("/") && !pathRequest) {
    if (typed && /^(昨天|上次|之前|刚才)?.{0,10}(做到哪|项目进度)/.test(text) && currentProject() && data.projects[currentProject()]) return timelineDesk();
    if (providerKind() !== "offline" && !/^(?:以后|今天|明天|后天|每天|每周)/.test(text) && localPlanCandidate(text)) {
      const originalSid = sid, originalInput = input.value;
      const plan = await api("executions/plan", {goal:text});
      if (controller || originalSid !== sid || originalInput !== input.value) return;
      if (plan.operations.length >= 2 && !plan.warnings.length) {
        return executionDesk(plan);
      }
    }
    if (!text.includes("提醒我") && /持续研究|每周.{0,12}(进展|报告|研究)/.test(text) && confirm("打开持续研究计划，核对来源、周期和模型？")) {
      await researchDesk();
      const goal = panel.querySelector('[name=goal]');
      if (goal) goal.value = text.slice(0,240);
      return;
    }
    if (!quickReads.checked && providerKind() !== "offline" && /研究|查资料|搜索|调研/.test(text) && /比较|对比|多个来源|报告/.test(text) && confirm("开启多步研究？联网与保存操作逐次确认。取消则普通回答。")) text = "/研究 " + text;
  }
  if (!literal && !handoff && !resume && !pendingFiles.length && /^\/(项目|改进) /.test(text) && !/~?\/[^\s/]+\//.test(text)) {
    const key = helpUI.selfProject();
    if (!key) return warn(Error("请在问题中指定服务器项目路径"));
    return projectHandoff(text,key);
  }
  portrait.dismiss();
  let declined = false,
    failed = false,
    accepted = false;
  for (const item of log.querySelectorAll(".decisionCard .ideaActions")) {
    item.inert = true;
    for (const el of item.querySelectorAll("button,input")) {
      el.disabled = true;
      el.title = "这轮选择已结束";
    }
    if (item.nextElementSibling)
      item.nextElementSibling.textContent = "这轮选择已结束";
  }
  if (!resume) liveActor.message(text);
  const sentAttachments = resume ? [] : [...pendingFiles];
  controller = new AbortController();
  busy(true);
  window.dispatchEvent(new CustomEvent("linger-state", { detail: "warming" }));
  $("#intro").hidden = true;
  if (!resume) { input.value = ""; syncRequired(); }
  const started = performance.now();
  let received = 0,
    phase = "连接中";
  function progress() {
    const seconds = Math.floor((performance.now() - started) / 1000);
    const progressBox = $("#progress");
    progressBox.replaceChildren();
    add(
      progressBox,
      "span",
      phase === "思考中" || phase === "连接中"
        ? `${received ? "已接收 " + received + " 字" : "等待回复"} · ${seconds} 秒`
        : phase,
    );
    add(progressBox, "progress", "").ariaLabel = "任务进行中";
    action(progressBox, "取消任务", () => controller?.abort());
  }
  progress();
  const timer = setInterval(progress, 1000);
  let reply,
    buf = "",
    finished = false;
  let fileChoices;
  let answerSource = providerSource(provider.value), requestId;
  // 仅本轮使用本机指令，下一条消息仍沿用用户选择的模型。
  const viewMemory = text === "/记忆" && !plain && !literal && !handoff && !resume && !continuation && !review && !sentAttachments.length;
  if (viewMemory) answerSource = providerSource("offline");
  const useRouter = automatic && typed && !plain && !handoff && !resume && !continuation && !review && !sentAttachments.length && !text.startsWith("/");
  try {
    const res = await api(
      "chat",
      {
        sid,
        text,
        provider: viewMemory ? "offline" : useRouter ? "auto" : provider.value,
        routing_revision: useRouter ? data.model_roles.revision : undefined,
        unified: true,
        ask_extra_memory: askExtraMemory.checked,
        quick_reads: quickReads.checked,
        auto_route: !!typed, literal,
        project: handoff?.key || "",
        continuation,
        review,
        answer_only: plain,
        receipts: handoff?.receipts || [],
        evidence: handoff?.evidence || [],
        simulate,
        resume: resume?.id,
        length: resume ? Array.from(resume.content).length : 0,
        attachments: sentAttachments.map((a) => a.id),
      },
      true,
    );
    requestId=res.headers.get("X-Linger-Request");
    const reader = res.body.pipeThrough(new TextDecoderStream()).getReader();
    while (true) {
      const { done, value } = await reader.read();
      if (done) break;
      const lines = (buf + value).split("\n");
      buf = lines.pop();
      for (const line of lines) {
        const { kind, value: v, failure } = JSON.parse(line);
        if (kind === "sid") {
          sid = v;
          localStorage.setItem("linger.last", String(sid));
          localStorage.setItem(`linger.provider.${sid}`, provider.value);
          localStorage.setItem(`linger.auto.${sid}`, String(automatic));
          if (!data.sessions.some((s) => s.id === sid)) {
            data.sessions.unshift({
              id: sid,
              title: Array.from(text).slice(0, 28).join(""),
              automatic: true,
            });
            list();
          }
          accepted = true;
          if (!resume) {
            log
              .querySelectorAll(".partial .primary")
              .forEach((b) => b.remove());
            userMessage(text, sentAttachments);
            scroll();
            pendingFiles.length = 0;
            renderTray();
            syncRequired();
          }
        } else if (kind === "clear_file_choices") {
          log.querySelectorAll(".filePicker").forEach(picker => picker.remove());
          fileChoices = null;
        } else if (kind === "file_choices") {
          fileChoices = v;
        } else if (kind === "refresh_style") {
          refreshStyle(v);
        } else if (kind === "identity") {
          applyIdentity(await api("profile"));
        } else if (kind === "route") {
          answerSource = v.source;
        } else if (kind === "local") {
          answerSource = "离线回答";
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
        } else if (kind === "preamble") {
          reply?.preamble();
          reply = null;
        } else if (kind === "weekend") {
          reply?.finish();
          reply = null;
          weekendActions(log, v, sid);
        } else if (kind === "decision") {
          reply?.finish();
          reply = null;
          decisionCard(v);
        } else if (kind === "help_card") {
          reply ??= streamReply("离线回答");
          reply.el.querySelector(".legacyReadSettings")?.remove();
          helpUI.render(reply.el, v);
        } else if (kind === "product_actions") {
          helpUI.product(reply?.el || log, v);
        } else if (kind === "open_read_settings") {
          if (reply && !reply.el.querySelector(".helpCard, .legacyReadSettings"))
            action(reply.el, "查看联网确认设置", openReadSettings).classList.add("legacyReadSettings");
        } else if (kind === "edit_intent" && reply) {
          if (v === "changes") action(reply.el, "编辑定期分析", () => {
            planner(true);
            const fields = $("#schedule").elements;
            fields.kind.value = "agent";
            fields.kind.onchange();
            fields.plan.value = "cron";
            fields.plan.onchange();
            fields.quiet.checked = true;
            fields.text.value = text;
            fields.text.focus();
          });
          action(reply.el, "修改这条请求", () => {
            if (controller || (input.value.trim() && !confirm("替换当前输入框内容？"))) return;
            input.value = text;
            syncRequired();
            input.focus();
          });
        } else if (kind === "rule_sources") {
          if (reply) showRuleSources(reply.el, v);
        } else if (kind === "mid") {
          reply?.setMid(v);
        } else if (kind === "approval") {
          if (v.tool === "pi_start") answerSource = v.args.模型;
          approval(v);
        } else if (kind === "close") approval(null, v);
        else if (kind === "text") {
          if (!reply && failed) expireChatFailures();
          received += v.length;
          portrait.pulse(v.length);
          reply ??= streamReply(answerSource);
          reply.append(v);
        } else {
          if (kind === "error" || failure) failed = true;
          if (kind === "notice") declined = true;
          reply?.finish(kind === "error");
          reply = null;
          if(kind==="error" || failure) failureCard(v,requestId,failure,answerSource); else message(kind, v);
        }
      }
    }
    if (!finished) throw Error("连接中断，请查看操作记录");
    return !failed && !declined && accepted;
  } catch (err) {
    failed = true;
    if(err.name==="AbortError")failureCard("已停止生成",requestId,{stage:phase,category:"用户中止",model:answerSource,effects:"已完成动作不会自动撤销，请检查操作记录",completed:`已接收 ${received} 字`,pending:"剩余步骤",next:"核对回执后决定是否继续"});
    else {
      const card=failureCard(err.message,err.request||requestId,accepted || err.status >= 500 ? {effects:"结果未确认，请检查操作记录",completed:`已收到 ${received} 字`,model:answerSource}:{model:"未调用（已选 "+answerSource+"）"});
      if(!accepted && !literal && !resume && !sentAttachments.length && /路径|目录|项目|授权/.test(err.message)){
        action(card,"按普通文本发送",async()=>{
          if(providerKind()==="offline")return hint.textContent="请先选择聊天模型";
          if(input.value.trim()||pendingFiles.length)return hint.textContent="输入已变化，请重新发送";
          return sendChat(text,null,"",true,false,null,null,true);
        });
        card.dataset.retryPath="";
        const hint=add(card,"small","仅把文本和普通对话上下文交给当前模型，不读取路径或执行工具。");
      }
    }
  } finally {
    clearInterval(timer);
    reply?.finish(!finished);
    if (finished && reply && fileChoices) showFileChoices(reply.el, fileChoices);
    controller = null;
    approval(null);
    busy(false);
    $("#progress").textContent = "";
    window.dispatchEvent(
      new CustomEvent("linger-state", {
        detail: declined ? "idle" : failed ? "error" : "done",
      }),
    );
    const session = sid;
    await Promise.all([refresh(), showContext()]);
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
function modal(title, page) {
  workspace.prepare(title, page);
  $("#hide").click();
  $("dialog .title h2").textContent = title;
  panel.replaceChildren();
  $("#warning").textContent = "";
  dialog.showModal();
}
$("#close").onclick = () => {
  dialog.close();
  workspace.closed();
};
dialog.onclose = () => {
  if (!dialog.open) {
    panel.replaceChildren();
    workspace.closed();
  }
};
$("#audit").onclick = async () => {
  modal("操作记录");
  const marker = add(panel, "p", "正在读取操作记录…");
  const [rows, receipts] = await Promise.all([api("audit"), data?.features?.includes("action_receipts") ? api("action-receipts") : []]);
  if (!marker.isConnected) return;
  marker.remove();
  if (receipts.length) {
    const history = add(panel, "details", "");
    add(history,"summary",`本地操作回执 · 最近 ${receipts.length} 条`);
    history.open = receipts.some(r => r.state === "待核");
    for (const r of receipts) {
      const box = add(history,"div","","sheet");
      add(box,"strong",`${r.state} · ${r.receipt || r.filename}`);
      add(box,"small",`${new Date(r.stamp * 1000).toLocaleString()} · ${r.id}`);
      if (r.kind === "write") {
        const status = add(box,"p","");
        action(box,"只读核对文件",async () => {
          status.textContent = (await api(`action-receipts/${r.id}/check`)).message;
        });
      }
    }
  }
  if (!rows.length) add(panel, "p", "暂无操作记录");
  for (const r of rows) {
    const el = add(panel, "div", "", "row auditRow");
    add(el, "strong", readableStep(r.action));
    add(el, "span", readableStep(r.result));
    add(
      el,
      "small",
      r.time +
        (r.sid
          ? " · " +
            (data.sessions.find((s) => s.id === r.sid)?.title || "关联对话")
          : ""),
    );
  }
};
$("#memory").onclick = () => openNotes();
async function openNotes(name = "USER.md") {
  modal("记忆手册");
  const select = add(panel, "select", "");
  const [notes, identity, saved] = await Promise.all([
    api("notes"),
    api("profile"),
    api("memory/summaries"),
  ]);
  if (!select.isConnected) return;
  select.ariaLabel = "记忆文件";
  const address = add(panel, "p", identity.address_info || "");
  const generated = add(panel, "div", "");
  const editor = add(panel, "details", "");
  const caption = add(editor, "summary", "");
  const field = add(editor, "textarea", "");
  field.maxLength = 12000;
  field.ariaLabel = "记忆内容";
  const saveNote = add(editor, "button", "保存修改", "primary");
  const drafts = new Map();
  field.oninput = () => drafts.set(select.value, field.value);

  function listNotes() {
    const current = select.value || name;
    const files = new Set([...Object.keys(notes), ...saved.map(r => r.file)]);
    const days = [...files].filter(key => /^\d{4}-\d{2}-\d{2}\.md$/.test(key)).sort().reverse();
    select.replaceChildren();
    for (const key of ["USER.md", "MEMORY.md", ...days]) {
      const rows = saved.filter(r => r.file === key);
      const count = rows.filter(r => r.state === "已保存").length;
      const labels = [summaryFile(key)];
      if (count) labels.push(`已保存 ${count} 条`);
      if (rows.length > count) labels.push(`待确认 ${rows.length - count} 条`);
      if (notes[key]?.trim()) labels.push("有手写笔记");
      add(select, "option", labels.join(" · ")).value = key;
    }
    select.value = files.has(current) ? current : "USER.md";
  }
  function showNotes() {
    const key = select.value;
    address.textContent = key === "USER.md" && identity.address_info
      ? identity.address_info + " · 可在称呼设置修改，或说“撤销称呼修改”。" : "";
    const hasText = !!notes[key]?.trim();
    const hasSummaries = saved.some(r => r.file === key);
    renderSummaries(generated, key, saved, () => {
      if (!select.isConnected) return;
      listNotes();
      showNotes();
    });
    if (!hasText && !hasSummaries) {
      add(generated, "p", `${summaryFile(key)}还没有记录。可从「整理记忆」核对历史资料，或在下方手写。`);
    }
    editor.hidden = !Object.hasOwn(notes, key);
    editor.open = hasText || drafts.has(key) || !hasSummaries;
    caption.textContent = hasText ? "手写笔记 · 仅修改下方内容" : "添加手写笔记";
    field.value = drafts.get(key) ?? notes[key] ?? "";
  }
  select.onchange = showNotes;
  listNotes();
  showNotes();
  saveNote.onclick = async () => {
    await api("note", {
      name: select.value,
      content: field.value,
      original: notes[select.value],
    });
    dialog.close();
    daily.sync();
  };
}
$("#config").onclick = () => openModels(false);
function openModels(advanced) {
  modal(
    advanced ? "服务地址与连接测试" : "模型与密钥",
    advanced ? "settings/technical" : "settings/models",
  );
  panel.append($("#settings").content.cloneNode(true));
  action(panel, "生图设置 · Cloudflare / Muse", () =>
    chatLook.settings(advanced ? "technical" : "models"),
  );
  const f = $("article form"),
    p = f.elements.provider;
  p.value = provider.value === "openai" ? "openai" : "ollama";
  const probe = $("#probe"),
    report = $("#probeResult"),
    toggle = $("#simulate");
  toggle.parentElement.hidden = !advanced && !simulate;
  const forget = f.elements.forget;
  const warning = add(
    f,
    "p",
    "删除后，所有使用此服务的对话都需要重新填写密钥才能调用。保存前还会再次确认。",
    "keyWarning",
  );
  warning.role = "alert";
  warning.hidden = true;
  forget.parentElement.after(warning);
  forget.onchange = () => {
    warning.hidden = !forget.checked;
  };
  toggle.checked = simulate;
  toggle.onchange = () => {
    simulate = toggle.checked;
    mode();
    report.textContent = simulate
      ? "已模拟断开，未修改配置"
      : "已关闭模拟，可测试连接或重试对话";
  };
  probe.onclick = async () => {
    probe.disabled = p.disabled = toggle.disabled = true;
    report.textContent = "正在测试已保存的配置…";
    try {
      report.textContent = (
        await api("probe", { provider: p.value, simulate })
      ).message;
    } catch (e) {
      report.textContent = friendlyError(e.message);
    } finally {
      readAvailability();
      probe.disabled = p.disabled = toggle.disabled = false;
    }
  };
  p.onchange = () => {
    report.textContent = "";
    const c = data.settings.find((x) => x.provider === p.value);
    f.elements.model.value = c.model;
    f.elements.base_url.value = c.base_url || "";
    f.elements.base_url.required = p.value === "openai";
    const address = f.elements.base_url.closest("details");
    address.hidden = !advanced;
    address.open = advanced;
    if (!advanced && !c.base_url && p.value === "openai") {
      address.hidden = false;
      address.open = true;
    }
    f.elements.key.value = "";
    f.elements.forget.checked = false;
    warning.hidden = true;
    $("#cloud").hidden = p.value !== "openai";
    $("#fingerprint").textContent = c.fingerprint
      ? "已保存 ••••　SHA-256 " + c.fingerprint
      : "尚未保存密钥";
    $("#address").textContent =
      p.value === "ollama"
        ? "本机需运行 Ollama，模型须支持工具调用。"
        : "可在高级设置更改服务地址。切换地址需重新输入密钥。";
  };
  p.onchange();
  f.onsubmit = async (e) => {
    e.preventDefault();
    if (
      f.elements.forget.checked &&
      !(await confirmChange(
        "删除已保存的模型密钥",
        "删除已保存的模型密钥？所有使用此服务的对话将无法继续调用，需重新填写密钥。此操作无法撤销。",
        "确认删除",
      ))
    ) {
      f.elements.forget.checked = false;
      warning.hidden = true;
      return;
    }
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
  action(panel, "其他模型 · 按用途分配", openModelRoles);
  profileManager(panel);
}
function profileManager(panel) {
  const section = add(panel, "section", "", "modelManager");
  add(section, "h3", "多模型配置");
  add(
    section,
    "p",
    "可添加 OpenAI 兼容接口、本机 Ollama、Embedding 或 Rerank 模型。聊天模型可在对话顶部切换，向量与重排模型在「按用途分配」中启用。密钥仅在本机加密保存。",
  );
  const form = add(section, "form", "", "profileForm");
  const name = field(form, "配置名称", "profileName", "", "text");
  name.maxLength = 40;
  field(form, "服务类型", "profileKind", "openai", [
    ["openai", "OpenAI 兼容"],
    ["ollama", "本机 Ollama"],
    ["embedding", "Embedding · 向量检索"],
    ["rerank", "Rerank · 独立重排"],
  ]);
  const model = field(form, "模型名称", "profileModel", "", "text");
  model.maxLength = 100;
  const base = field(
    form,
    "Base URL",
    "profileBase",
    "https://api.openai.com/v1",
    "url",
    false,
  );
  const key = field(form, "服务密钥", "profileKey", "", "password", false);
  key.autocomplete = "new-password";
  key.placeholder = "留空保留原密钥";
  const rankHint = add(form,"small","可填 https://服务地址/v1 或完整 /rerank 地址。本机支持 http://127.0.0.1:端口/v1。保存后请到「按用途分配」选择并测试。");
  const clearKey=field(form,"删除已保存的服务密钥","clearRankKey","","checkbox",false);
  const report = add(form, "p", "", "profileReport");
  report.role = "status";
  let editing = null, editingKind = null;
  const actions = add(form, "div", "", "profileActions");
  const submitBtn = add(actions, "button", "添加模型");
  submitBtn.type = "submit";
  const reset = action(actions, "重置", () => fill(null));
  reset.hidden = true;
  function fill(profile) {
    editing = profile ? profile.id : null;
    editingKind=profile?.kind;
    clearKey.checked=false;
    form.elements.profileName.value = profile?.name || "";
    form.elements.profileKind.value = profile?.kind || "openai";
    form.elements.profileModel.value = profile?.model || "";
    form.elements.profileBase.value =
      profile?.kind === "ollama"
        ? ""
        : profile?.base_url || "https://api.openai.com/v1";
    form.elements.profileKey.value = "";
    form.elements.profileKey.placeholder = profile?.kind === "ollama"
      ? "本机模型无需密钥"
      : profile?.has_key
        ? "留空保留原密钥"
        : "请输入服务密钥";
    syncKind();
    submitBtn.textContent = editing ? "保存修改" : "添加模型";
    reset.hidden = !editing;
    report.textContent = "";
  }
  function syncKind() {
    const kind = form.elements.profileKind.value;
    base.required = kind !== "ollama";
    base.closest("label").hidden = kind === "ollama";
    key.closest("label").hidden = kind === "ollama";
    const retrieval = ["embedding", "rerank"].includes(kind);
    rankHint.hidden = !retrieval;
    rankHint.textContent = `可填 https://服务地址/v1 或完整 /${kind === "embedding" ? "embeddings" : "rerank"} 地址。本机支持 http://127.0.0.1:端口/v1。`;
    clearKey.closest("label").hidden = !retrieval || !editing;
    base.placeholder=retrieval?"https://your-service.example/v1":"https://api.openai.com/v1";
    if (retrieval) key.placeholder="可选，10 至 512 位，留空保留原密钥";
    for (const option of form.elements.profileKind.options)
      option.disabled=!!editing && option.value!==editingKind && (retrieval || ["embedding","rerank"].includes(option.value));
  }
  form.elements.profileKind.onchange = () => {
    if (!editing) {
      base.value=form.elements.profileKind.value==="openai"?"https://api.openai.com/v1":"";
      key.value="";
      key.placeholder="请输入服务密钥";
    }
    syncKind();
  };
  form.onsubmit = async (e) => {
    e.preventDefault();
    const kind = form.elements.profileKind.value;
    const body = {
      id: editing || undefined,
      name: form.elements.profileName.value.trim(),
      kind,
      model: form.elements.profileModel.value.trim(),
      base_url:
        kind !== "ollama" ? form.elements.profileBase.value.trim() : undefined,
      key:
        kind === "openai" && form.elements.profileKey.value
          ? form.elements.profileKey.value
          : kind === "openai"
            ? null
            : "",
    };
    submitBtn.disabled = true;
    try {
      if (kind==="rerank" || kind==="embedding") {
        body.key=clearKey.checked?"":key.value||null;
        delete body.kind;
        const saved=await api(`${kind}/models`,body);
        await refresh();
        if(!section.isConnected)return;
        openModelRoles();
        const select=panel.querySelector(kind === "embedding" ? "[name=embed]" : "[name=rerank]");
        select.value=`${kind}:${saved.id}`;
        select.dispatchEvent(new Event("change"));
        select.focus();
        select.scrollIntoView({block:"center"});
        panel.querySelector('.roleForm .profileReport').textContent="档案已保存。可先测试连接，再点击「保存用途」启用。";
        return;
      }
      const result = await api("models", body);
      data.profiles = result.profiles;
      await refresh();
      fill(null);
      draw();
      report.textContent = "已保存";
    } catch (err) {
      report.textContent = friendlyError(err.message);
    } finally {
      submitBtn.disabled = false;
    }
  };
  const list = add(section, "div", "", "profileList");
  function draw() {
    list.replaceChildren();
    const services=[...(data.embedding_profiles||[]).map(p=>({...p,kind:"embedding"})),...(data.rerank_profiles||[]).map(p=>({...p,kind:"rerank"}))];
    for (const profile of services) {
      const card=add(list,"div","","profileCard");
      add(card,"strong",profile.name);
      add(card,"small",` ${profile.kind==="embedding"?"Embedding":"Rerank"} · ${profile.model} · ${profile.base_url} · ${profile.has_key?"已保存密钥":"无密钥"}`);
      const bar=add(card,"div","","ideaActions");
      action(bar,"编辑",()=>{fill(profile);name.focus();});
      action(bar,"删除",async()=>{
        if(!confirm(`删除检索档案「${profile.name}」？关联的用途将停用。`)) return;
        await api(`${profile.kind}/models/${profile.id}/delete`,{});
        await refresh(); fill(null);draw();mode(false);
      });
    }
    if (!data.profiles?.length && !services.length) {
      add(list, "p", "尚未添加自定义模型", "emptyState");
      return;
    }
    for (const profile of data.profiles) {
      const card = add(list, "div", "", "profileCard");
      const head = add(card, "div", "", "profileHead");
      add(head, "strong", profile.name);
      add(card, "small", `${profile.kind === "openai" ? "OpenAI 兼容" : "本机 Ollama"} · ${profile.model}`);
      if (profile.kind === "openai")
        add(
          card,
          "small",
          profile.base_url +
            (profile.fingerprint ? ` · 密钥 SHA-256 ${profile.fingerprint}` : " · 未保存密钥"),
        );
      const bar = add(card, "div", "", "ideaActions");
      const inUse = provider.value === `profile:${profile.id}`;
      const selectable=Array.from(provider.options).some(o=>o.value===`profile:${profile.id}`);
      action(bar, inUse ? "正在使用" : "切换使用", () => {
        provider.value = `profile:${profile.id}`;
        mode();
        dialog.close();
      }).disabled = inUse || !selectable;
      action(bar, "编辑", () => {
        fill(profile);
        form.elements.profileName.focus();
      });
      const remove = action(bar, "删除", async () => {
        if (!confirm(`删除模型配置「${profile.name}」？正在使用该配置的对话将需要重新选择模型。`))
          return;
        const inUse = provider.value === `profile:${profile.id}`;
      const selectable=Array.from(provider.options).some(o=>o.value===`profile:${profile.id}`);
        try {
          data.profiles = await api(`models/${profile.id}/delete`, {});
          await refresh();
          if (editing === profile.id) fill(null);
          draw();
          if (inUse)
            report.textContent =
              "该配置正在使用，已切换为离线模式，请重新选择模型";
        } catch (err) {
          report.textContent = friendlyError(err.message);
        }
      });
      remove.classList.add("danger");
    }
  }
  fill(null);
  draw();
}
window.addEventListener("DOMContentLoaded", async () => {
  await refresh();
  const id = Number(localStorage.getItem("linger.last"));
  await openSession(
    data.sessions.some((s) => s.id === id && !s.archived) ? id : 0,
  );
  workspace.start();
});
