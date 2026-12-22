window.addEventListener(
  "message",
  async ({ source, data }) => {
    if (source !== parent || typeof data !== "string") return;
    const plot = document.querySelector("#plot");
    function reportHeight() {
      parent.postMessage(
        { kind: "diagram-height", height: plot.getBoundingClientRect().height },
        "*",
      );
    }
    new ResizeObserver(reportHeight).observe(plot);
    const lines = data.trim().split(/\r?\n/);
    function fallback(note, at) {
      plot.replaceChildren();
      const title = document.createElement("strong");
      title.textContent = note + (at ? ` · 请检查第 ${at} 行` : "");
      plot.append(title);
      const list = document.createElement("ol");
      for (const [i, line] of lines.slice(0, 100).entries()) {
        if (!line.trim() || /^\s*(graph|flowchart)\s+\w+\s*$/.test(line))
          continue;
        const row = document.createElement("li");
        row.value = i + 1;
        row.textContent = line
          .replace(/-+>|==>|-\.->/g, " → ")
          .replace(/\b[\w-]+\["?([^\]"]+)"?\]/g, "$1");
        if (i + 1 === at) row.style.color = "#97351a";
        list.append(row);
      }
      plot.append(list);
      reportHeight();
    }
    if (
      data.length > 16000 ||
      !/^\s*(flowchart|graph)\s/.test(data) ||
      /%%\{|^\s*---|\bclick\b|<|https?:/im.test(data)
    )
      return fallback("当前只绘制基础流程图，以下为步骤摘录");
    mermaid.initialize({
      startOnLoad: false,
      securityLevel: "strict",
      suppressErrorRendering: true,
      flowchart: { htmlLabels: false },
      maxEdges: 250,
    });
    async function draw(text) {
      await mermaid.parse(text);
      const { svg } = await mermaid.render("flow", text);
      plot.innerHTML = svg;
      const graphic = plot.querySelector("svg");
      graphic.removeAttribute("height");
      graphic.setAttribute("preserveAspectRatio", "xMidYMid meet");
      reportHeight();
    }
    try {
      await draw(data.trim());
    } catch (err) {
      const at =
        Number(
          String(err).match(/line (\d+)/i)?.[1] || err.hash?.loc?.first_line,
        ) ||
        lines.findIndex(
          (l) =>
            (l.match(/\[/g) || []).length !== (l.match(/\]/g) || []).length,
        ) + 1;
      const fixed = data.replace(/([\w-]+)\[([^\[\]"\n]+)\]/g, '$1["$2"]');
      if (fixed !== data)
        try {
          await draw(fixed.trim());
          return;
        } catch {}
      fallback("流程步骤（节点文字或连线语法不完整）", at);
    }
  },
  { once: true },
);
