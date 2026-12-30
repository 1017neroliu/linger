// 本地渲染。禁止原始 HTML 和自动加载远端图片。
const md = window
  .markdownit({ html: false, breaks: true, linkify: false })
  .disable("image");
md.validateLink = (url) => /^https?:\/\//i.test(url);
// 复制使用原始片段，不从包含工具栏、公式或流程图的页面反推 Markdown。
function blockTools(label, actions) {
  const bar = document.createElement("div");
  bar.className = "blockTools";
  add(bar, "span", label, "blockLabel");
  for (const [caption, title, read] of actions) {
    const button = action(bar, caption, () => copyText(read(), button));
    button.prepend(lineIcon("copy"));
    button.title = title;
    button.setAttribute("aria-label", title);
    button.setAttribute("aria-live", "polite");
  }
  return bar;
}

function renderMarkdown(
  el,
  source,
  inline = false,
  original = source,
  restore = (text) => text,
) {
  el.classList.add("markdown");
  const fence = /^\s*```(?:markdown|md)[ \t]*\r?\n([\s\S]*?)\r?\n```\s*$/i;
  const match = source.match(fence);
  const wrapped = match && !/^ {0,3}```[ \t]*$/m.test(match[1]) ? match : null;
  const body = wrapped ? wrapped[1] : source;
  const raw = wrapped ? (original.match(fence)?.[1] ?? original) : original;
  let tokens;
  try {
    if (inline) el.innerHTML = md.renderInline(body);
    else {
      const env = {};
      tokens = md.parse(body, env);
      el.innerHTML = md.renderer.render(tokens, md.options, env);
    }
  } catch {
    el.textContent = source;
    return;
  }
  for (const a of el.querySelectorAll("a")) {
    a.target = "_blank";
    a.rel = "noopener noreferrer";
  }
  if (inline) return;
  const lines = raw.split(/\r?\n/);
  const tables = tokens.filter((t) => t.type === "table_open");
  el.querySelectorAll("table").forEach((table, i) => {
    const wrap = document.createElement("div");
    wrap.className = "table-wrap";
    wrap.tabIndex = 0;
    const range = tables[i]?.map;
    const actions = [];
    // 在 KaTeX 替换内容之前取单元格，避免同一公式被复制两次。
    const tsv = Array.from(table.rows, (row) =>
      Array.from(row.cells, (cell) => {
        const copy = cell.cloneNode(true);
        copy.querySelectorAll("br").forEach((br) => br.replaceWith(" "));
        return copy.textContent.replace(/[\t\r\n]+/g, " ").trim();
      }).join("\t"),
    ).join("\n");
    actions.push(["复制表格", "复制表格，可粘贴到 Excel", () => restore(tsv)]);
    if (range)
      actions.push([
        "Markdown",
        "复制表格 Markdown 源码",
        () => lines.slice(...range).join("\n"),
      ]);
    const box = document.createElement("div");
    box.className = "copyBlock";
    table.replaceWith(box);
    box.append(blockTools("表格", actions), wrap);
    wrap.append(table);
  });
  for (const code of el.querySelectorAll("pre > code")) {
    const pre = code.parentElement;
    const box = document.createElement("div");
    box.className = "copyBlock";
    const lang = code.className.match(/(?:^|\s)language-(\S+)/)?.[1] || "";
    const label = /^(md|markdown)$/i.test(lang) ? "Markdown" : lang || "文本";
    pre.replaceWith(box);
    box.append(
      blockTools(label, [
        [
          "复制",
          `复制${label}块内容`,
          () => code.textContent.replace(/\n$/, ""),
        ],
      ]),
      pre,
    );
  }
  if (
    wrapped ||
    tokens.some((t) =>
      [
        "heading_open",
        "bullet_list_open",
        "ordered_list_open",
        "blockquote_open",
      ].includes(t.type),
    )
  ) {
    const bar = blockTools("Markdown", [
      ["复制 Markdown", "复制 Markdown 源码", () => raw],
    ]);
    bar.classList.add("documentTools");
    el.prepend(bar);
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
  // 只替换文字节点，连续点击也保留原图标和初始文案。
  const caption = button.lastChild;
  const label = (button.dataset.copyLabel ??= caption.textContent);
  const done = (ok) => {
    caption.textContent = ok ? "已复制" : "复制失败";
    button.dataset.copyState = ok ? "done" : "error";
    clearTimeout(button.copyTimer);
    button.copyTimer = setTimeout(() => {
      caption.textContent = label;
      delete button.dataset.copyState;
    }, 1500);
  };
  const fallback = () => {
    const area = document.createElement("textarea");
    area.value = text;
    area.readOnly = true;
    area.style.position = "fixed";
    area.style.opacity = "0";
    const active = document.activeElement;
    (button.closest("dialog[open]") || document.body).append(area);
    area.select();
    let ok = false;
    try {
      ok = document.execCommand("copy");
    } catch {
      ok = false;
    }
    area.remove();
    active?.focus({ preventScroll: true });
    done(ok);
  };
  if (navigator.clipboard?.writeText)
    navigator.clipboard.writeText(text).then(() => done(true), fallback);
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
  bar.classList.add("replyTools");
  bar.setAttribute("role", "group");
  bar.ariaLabel = "回复操作";
  function replyButton(icon, label, handler) {
    const button = action(bar, label, handler);
    button.dataset.caption = button.title = label;
    button.ariaLabel = label;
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
