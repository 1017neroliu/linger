// 旧版只保存了单行文本。仅恢复有明确分隔标记的热榜，保留其余原文。
function watchText(value) {
  if (value.includes("\n")) return value;
  const old = value.match(/今日热榜 (.+?) 查看完整榜单(.*)$/);
  if (!old) return value;
  const ranks = old[1].replace(/ (\d{1,2}) (?=\S)/g, "\n$1. ");
  return `### 今日热榜\n\n**置顶**　${ranks.replace("\n", "\n\n")}\n\n### 旧版网页摘录\n\n${old[2].trim().replace(/(\d+小时前|\d+分钟前|万热搜指数) /g, "$1\n\n")}`;
}
function watchBody(parent, value) {
  const container = add(parent, "div", "", "watchBody");
  renderMarkdown(container, watchText(value));
  return container;
}
function changes(parent, previous, current) {
  function lines(value) {
    let section = "";
    const out = [];
    for (const line of watchText(value).split("\n")) {
      const x = line.trim();
      if (!x || /^\|[\s|:-]+\|$/.test(x)) continue;
      if (/^#{1,5} /.test(x)) {
        section = x.replace(/^#+ /, "");
        continue;
      }
      out.push(section ? section + " · " + x.replace(/^[-*] /, "") : x);
    }
    return out;
  }
  function difference(a, b) {
    const known = new Set(b);
    return a.filter((x) => !known.has(x));
  }
  const old = lines(previous),
    latest = lines(current);
  const added = difference(latest, old),
    removed = difference(old, latest);
  const group = add(parent, "div", "", "changes");
  if (!added.length && !removed.length)
    add(group, "p", "栏目或排列顺序发生变化，请展开对比。");
  for (const [label, rows, cls] of [
    ["新内容", added, "added"],
    ["原内容", removed, "removed"],
  ]) {
    if (!rows.length) continue;
    const box = add(group, "div", "", cls);
    add(box, "strong", `${label} · ${rows.length} 项`);
    const list = add(box, "ul", "");
    for (const item of rows.slice(0, 5)) {
      const line = item
        .replace(/^[-*] /, "")
        .replace(/^\|\s*|\s*\|$/g, "")
        .replace(/\s+\|\s+/g, " · ");
      renderMarkdown(
        add(list, "li", ""),
        line.length > 180 ? line.slice(0, 180) + "…" : line,
        true,
      );
    }
    if (rows.length > 5)
      add(box, "small", `另有 ${rows.length - 5} 项，展开快照查看`);
  }
}
function watchDetails(parent, title, value) {
  const d = add(parent, "details", "", "watchDetails");
  add(d, "summary", title);
  watchBody(d, value);
}
function watchMessage(el, text) {
  const match = text.match(
    /^([^\n]+) · 定时巡检发现「([^\n]*)」有变化\n原值：([\s\S]*?)\n新值：([\s\S]*)\n来源：(https:\/\/[^\n]+)$/,
  );
  if (!match) return false;
  const [, stamp, topic, previous, current, url] = match;
  el.classList.add("watchNotice");
  add(el, "strong", topic + " · 网页有变化");
  add(el, "p", new Date(stamp).toLocaleString() + " · " + url, "watchSource");
  changes(el, previous, current);
  watchDetails(el, "当前网页快照", current);
  watchDetails(el, "上一次快照", previous);
  return true;
}
function watchCard(parent, w) {
  const box = add(parent, "div", "", "sheet watchCard");
  add(box, "strong", w.text);
  add(box, "p", w.url, "watchSource");
  const info = add(box, "details", "", "watchDetails");
  add(info, "summary", `巡检计划 · ${w.status}`);
  add(
    info,
    "p",
    `${w.selector === "body" ? "检查整个页面" : "检查指定区域"}　计划 ${describeCron(w.cron)}　${w.start === w.end ? "全天" : `静默 ${w.start}–${w.end} 时`}`,
  );
  add(
    box,
    "p",
    `${w.checked ? "上次成功 " + new Date(w.checked).toLocaleString() : "尚无新版快照"}${w.due ? " · 下次 " + new Date(w.due * 1000).toLocaleString() : ""}`,
  );
  const controls = add(box, "div", "", "watchControls");
  const run = action(
    controls,
    "检查一次",
    async () => {
      run.disabled = true;
      run.textContent = "检查中…";
      try {
        await api(`watches/${w.id}/run`, {});
        for (let n = 0; n < 45 && box.isConnected; n++) {
          await new Promise((resolve) => setTimeout(resolve, 500));
          const state = await api("studio");
          if (!box.isConnected) return;
          const fresh = state.watches.find((x) => x.id === w.id);
          if (!fresh) return;
          if (fresh.runs > w.runs) {
            const temp = document.createElement("div");
            watchCard(temp, fresh);
            box.replaceWith(temp.firstChild);
            return;
          }
        }
        if (box.isConnected) throw Error("检查仍在排队，请稍后刷新状态");
      } finally {
        run.disabled = false;
        run.textContent = "检查一次";
      }
    },
    true,
  );
  jump(controls, w.sid);
  action(controls, "停止巡检", () => update(`jobs/${w.id}/cancel`, {}));
  if (w.result?.startsWith("检查失败")) add(box, "p", w.result, "error");
  if (w.runs && w.result === null)
    add(box, "p", "静默时段内暂停访问，保留上次快照。");
  if (!w.baseline) {
    add(box, "p", "待建立基线");
    return;
  }
  if (w.previous) {
    const compare = add(box, "details", "", "watchDetails");
    add(compare, "summary", "最近一次变化");
    changes(compare, w.previous, w.baseline);
    watchDetails(compare, "上一次快照", w.previous);
  }
  if (!w.checked) add(box, "p", "当前是旧版摘录。检查一次即可获取分栏快照。");
  const body = watchBody(box, w.baseline);
  const headings = [...body.querySelectorAll("h2,h3,h4")];
  if (headings.length > 1) {
    const index = add(box, "div", "", "watchIndex");
    body.before(index);
    for (const h of headings.slice(0, 16))
      action(index, h.textContent, () => {
        body.scrollTop =
          h.getBoundingClientRect().top -
          body.getBoundingClientRect().top +
          body.scrollTop -
          8;
      });
  }
}

const resourceNames = { cpu: "处理器", memory: "内存", disk: "磁盘 /" };
function thresholdFields(root, values = { cpu: 85, memory: 85, disk: 90 }) {
  const fields = add(root, "fieldset", "", "thresholds");
  add(fields, "legend", "使用率告警阈值（%）");
  for (const [key, name] of Object.entries(resourceNames)) {
    const el = field(fields, name, key, values[key], "number");
    el.min = 1;
    el.max = 100;
  }
  add(
    fields,
    "p",
    "采集灵儿服务所在 Linux 主机的全核 CPU、内存和根分区。首次超限、跨过阈值或恢复时通知。",
  );
  return fields;
}
function resourceConfig(box, w) {
  const active = w.selector === "@host";
  const details = add(box, "details", "", "watchDetails");
  add(details, "summary", active ? "调整告警阈值" : "切换为本机资源");
  const form = add(details, "form", "");
  thresholdFields(form, active ? w : undefined);
  add(form, "p", "保留原会话与巡检计划，保存后重新采样。");
  submit(form, active ? "保存阈值" : "确认切换", async (v) => {
    await api(`watches/${w.id}/resources`, v);
    await desk("巡检");
  });
}
function resourceCard(parent, w) {
  const box = card(
    parent,
    w.text,
    `本机资源 · ${describeCron(w.cron)} · ${w.start === w.end ? "全天" : `静默 ${w.start}–${w.end} 时`}`,
  );
  box.classList.add("hostCard");
  const metrics = w.metrics ? JSON.parse(w.metrics) : null;
  if (metrics) {
    add(box, "p", "采样于 " + new Date(w.sampled).toLocaleString());
    for (const [key, name] of Object.entries(resourceNames)) {
      const [n, detail] = metrics[key],
        high = n >= w[key];
      const row = add(box, "div", "", high ? "metric high" : "metric");
      const heading = add(row, "div", "", "metricTitle");
      add(heading, "strong", name + "　" + n.toFixed(1) + "%");
      add(
        heading,
        "span",
        (high ? "告警" : "正常") + " · 阈值 " + w[key] + "%",
      );
      const meter = add(row, "progress", "");
      meter.max = 100;
      meter.value = n;
      meter.setAttribute("aria-label", name + "使用率");
      add(row, "small", detail);
    }
  }
  if (w.result?.startsWith("检查失败")) add(box, "p", w.result, "error");
  if (w.result === null && w.runs) add(box, "p", "静默时段暂停采样。");
  add(
    box,
    "p",
    w.status +
      (w.due ? " · 下次 " + new Date(w.due * 1000).toLocaleString() : ""),
  );
  const run = action(
    box,
    "检查一次",
    async () => {
      run.disabled = true;
      try {
        await api(`watches/${w.id}/run`, {});
        await waitForSample();
      } finally {
        run.disabled = false;
      }
    },
    true,
  );
  jump(box, w.sid);
  action(box, "停止巡检", () => update(`jobs/${w.id}/cancel`, {}));
  resourceConfig(box, w);
  async function waitForSample() {
    run.textContent = "采样中…";
    run.disabled = true;
    try {
      for (let i = 0; i < 24 && box.isConnected; i++) {
        await new Promise((resolve) => setTimeout(resolve, 500));
        if (!box.isConnected) return;
        const fresh = (await api("studio")).watches.find((x) => x.id === w.id);
        if (!fresh || !box.isConnected) return;
        if (fresh.runs > w.runs || fresh.sampled !== w.sampled) {
          const temp = document.createElement("div");
          resourceCard(temp, fresh);
          box.replaceWith(...temp.children);
          return;
        }
      }
    } finally {
      run.disabled = false;
      run.textContent = "检查一次";
    }
  }
  if (
    w.status === "运行中" ||
    (w.status === "等待中" && w.due * 1000 <= Date.now() && w.due !== null)
  )
    waitForSample().catch(warn);
}

function weekendActions(parent, city, session) {
  const box = add(parent, "div", "", "weekendOffer"),
    bar = add(box, "div", "", "replyActions");
  const consent = `向 Open-Meteo 查询${city}天气，向 Bing 搜索${city}的周末活动。只发送城市坐标、城市名、日期与活动关键词。`;
  const output = add(box, "div", "");
  action(bar, `看看${city}这周末有什么`, async (e) => {
    if (!confirm(consent + "确认查询一次？")) return;
    const b = e.currentTarget;
    b.disabled = true;
    output.textContent = "正在查询天气和活动…";
    try {
      const result = await api(`weekend/${encodeURIComponent(city)}`, {});
      renderMarkdown(output, result);
      scroll();
    } catch (err) {
      output.textContent = friendlyError(err.message);
    } finally {
      b.disabled = false;
    }
  });
  action(bar, "每周五提醒我", async (e) => {
    if (
      !confirm(
        `立即查询一次，之后每周五 17 点检查，有变化时在本会话提醒。${consent}可在「动态 → 巡检」停止。确认开启？`,
      )
    )
      return;
    const b = e.currentTarget;
    b.disabled = true;
    try {
      await api("watches", {
        sid: session,
        title: city + "周末天气与活动",
        city,
        cron: "0 17 * * 5",
      });
      b.textContent = "已开启周五提醒";
    } catch (err) {
      b.disabled = false;
      warn(err);
    }
  });
}
