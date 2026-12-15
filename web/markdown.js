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
function replyActions(el, text, session) {
  if (!text.trim()) return;
  const bar = add(el, "div", "", "replyActions");
  action(bar, "导出 Markdown", () =>
    downloadFile(
      new Blob([text], { type: "text/markdown;charset=utf-8" }),
      "linger-reply.md",
    ),
  );
  action(bar, "朗读", (e) => readAloud(text, e.currentTarget));
  action(bar, "本机朗读", (e) =>
    localReader.read(text, e.currentTarget),
  ).title = "本机普通话 · 根据播放音量同步口型";
  const steps = text
    .split("\n")
    .filter((line) => /^\s*(?:#{1,4} |[-*] |\d+[.、)] |第.{1,3}步)/.test(line));
  const multiple = steps.length >= 2;
  action(bar, multiple ? "将这些步骤保存为技能" : "提炼为技能", () =>
    extensions("技能", "请检查并编辑提取的方法，确认后才会启用。", {
      body: (multiple ? steps.join("\n") : text).slice(0, 4000),
    }),
  );
  action(bar, "保存为产物并编辑", () => {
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
  });
}
