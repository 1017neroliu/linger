// 本地渲染。禁止原始 HTML 和自动加载远端图片。
const md = window
  .markdownit({ html: false, breaks: true, linkify: false })
  .disable("image");
md.validateLink = (url) => /^https?:\/\//i.test(url);
function renderMarkdown(el, source, inline = false) {
  el.classList.add("markdown");
  const wrapped = source.match(
    /^\s*```(?:markdown|md)\s*\n([\s\S]*?)\n```\s*$/i,
  );
  const body = wrapped ? wrapped[1] : source;
  try {
    el.innerHTML = inline ? md.renderInline(body) : md.render(body);
  } catch {
    el.textContent = source;
    return;
  }
  for (const a of el.querySelectorAll("a")) {
    a.target = "_blank";
    a.rel = "noopener noreferrer";
  }
  for (const table of el.querySelectorAll("table")) {
    const wrap = document.createElement("div");
    wrap.className = "table-wrap";
    wrap.tabIndex = 0;
    table.replaceWith(wrap);
    wrap.append(table);
  }
}
function downloadFile(blob, name) {
  const a = document.createElement("a");
  a.href = URL.createObjectURL(blob);
  a.download = name;
  a.click();
  setTimeout(() => URL.revokeObjectURL(a.href), 1000);
}
function copyText(text, button) {
  const label = button.textContent;
  const done = (ok) => {
    button.textContent = ok ? "已复制" : "复制失败";
    clearTimeout(button.copyTimer);
    button.copyTimer = setTimeout(() => (button.textContent = label), 1200);
  };
  const fallback = () => {
    const area = document.createElement("textarea");
    area.value = text;
    area.readOnly = true;
    area.style.position = "fixed";
    area.style.opacity = "0";
    document.body.append(area);
    area.select();
    let ok = false;
    try {
      ok = document.execCommand("copy");
    } catch {
      ok = false;
    }
    area.remove();
    done(ok);
  };
  if (navigator.clipboard?.writeText)
    navigator.clipboard.writeText(text).then(
      () => done(true),
      fallback,
    );
  else fallback();
}
function setFeedback(el, value) {
  if (!el) return;
  const bar = el.querySelector(".replyActions");
  if (!bar) return;
  const up = bar.querySelector('[data-feedback="1"]'),
    down = bar.querySelector('[data-feedback="-1"]'),
    reason = bar.parentElement?.querySelector(".feedbackReason");
  const rating = Number(value?.rating || 0);
  if (up) up.ariaPressed = String(rating === 1);
  if (down) down.ariaPressed = String(rating === -1);
  if (reason) {
    reason.hidden = !(rating === -1 && reason.dataset.open === "1");
    const area = reason.querySelector("textarea");
    if (area && reason.dataset.open === "1" && !area.value)
      area.value = value?.reason || "";
  }
}
function replyActions(el, text, session) {
  if (!text.trim()) return;
  const bar = add(el, "div", "", "replyActions");
  function replyButton(icon, label, handler) {
    const button = action(bar, label, handler);
    button.prepend(lineIcon(icon));
    return button;
  }
  replyButton("copy", "复制", (e) => copyText(text, e.currentTarget));
  replyButton("export", "导出 Markdown", () =>
    downloadFile(
      new Blob([text], { type: "text/markdown;charset=utf-8" }),
      "linger-reply.md",
    ),
  );
  replyButton("play", "朗读", (e) => readAloud(text, e.currentTarget));
  replyButton("audio", "本机朗读", (e) =>
    localReader.read(text, e.currentTarget),
  ).title = "本机普通话 · 根据播放音量同步口型";
  const mid = () => Number(el.dataset.mid || 0);
  async function send(rating, reason = "") {
    if (!mid()) return false;
    try {
      await api("feedback", { mid: mid(), rating, reason });
      return true;
    } catch (e) {
      warn(e);
      return false;
    }
  }
  const up = replyButton("thumbUp", "有帮助", async () => {
    if (!mid()) return;
    const previous = el._rating || 0;
    const next = previous === 1 ? 0 : 1;
    el._rating = next;
    setFeedback(el, { rating: next });
    if (!(await send(next))) {
      el._rating = previous;
      setFeedback(el, { rating: previous });
    }
  });
  up.dataset.feedback = "1";
  up.ariaPressed = "false";
  up.title = "回答有帮助";
  const down = replyButton("thumbDown", "没帮助", () => {
    if (!mid()) return;
    const box = bar.parentElement.querySelector(".feedbackReason");
    if (!box) return;
    const next = el._rating === -1 ? 0 : -1;
    box.dataset.open = next === -1 ? "1" : "0";
    if (next === -1) {
      box.hidden = false;
      box.querySelector("textarea")?.focus();
      return;
    }
    box.hidden = true;
    const previous = el._rating || 0;
    el._rating = 0;
    setFeedback(el, { rating: 0 });
    send(0).then((ok) => {
      if (!ok) {
        el._rating = previous;
        setFeedback(el, { rating: previous });
      }
    });
  });
  down.dataset.feedback = "-1";
  down.ariaPressed = "false";
  down.title = "回答没帮助";
  const reasonBox = add(bar.parentElement, "div", "", "feedbackReason");
  reasonBox.hidden = true;
  const area = add(reasonBox, "textarea", "");
  area.placeholder = "可选：哪里不对或希望怎么改（最多 100 字）";
  area.maxLength = 100;
  area.ariaLabel = "反馈原因";
  action(reasonBox, "保存反馈", async () => {
    const previous = el._rating || 0;
    const reason = area.value.trim();
    if (!(await send(-1, reason))) return;
    el._rating = -1;
    reasonBox.dataset.open = "0";
    reasonBox.hidden = true;
    setFeedback(el, { rating: -1, reason });
  });
  const steps = text
    .split("\n")
    .filter((line) => /^\s*(?:#{1,4} |[-*] |\d+[.、)] |第.{1,3}步)/.test(line));
  const multiple = steps.length >= 2;
  replyButton("chatLook", multiple ? "将这些步骤保存为技能" : "提炼为技能", () =>
    extensions("技能", "请检查并编辑提取的方法，确认后才会启用。", {
      body: (multiple ? steps.join("\n") : text).slice(0, 4000),
    }),
  ).title = multiple
    ? "将这些步骤填入技能编辑器。设置触发词并保存后，下次对话就能复用。"
    : "将这条回答填入技能编辑器。设置触发词并保存后，下次对话就能复用。";
  replyButton("save", "保存为产物并编辑", () => {
    modal("保存为 Markdown 产物");
    const form = add(panel, "form", "");
    const title = field(
      form,
      "标题",
      "title",
      text
        .split("\n")
        .find((s) => s.trim())
        ?.replace(/^[#*\s]+/, "")
        .slice(0, 48) || "对话摘录",
    );
    title.maxLength = 140;
    add(form, "p", "保存后可编辑正文、查看历史版本或提交模型修改意见。");
    submit(form, "保存并打开", async (values) => {
      const d = await api("plans", {
        ...values,
        sid: session,
        prompt: text,
        format: "md",
        provider: "offline",
      });
      await refresh();
      await showDraft(d.draft, "编辑正文");
    });
  }).title = "确认标题后，将这条回答保存为 Markdown 文档并打开编辑器。可随时查看历史版本。";
}
