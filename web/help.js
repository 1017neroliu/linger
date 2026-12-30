// 目录只提供显示文案和动作名。路由、选择器和可编辑指令均由客户端定义。
const helpUI = (() => {
  const groups = new Map([
    ["quickReads", "data"], ["askExtraMemory", "memory"], ["localFiles", "data"],
    ["selfProject", "data"], ["modelRoles", "models"],
  ]);
  const search = $("#helpSearch"), results = $("#helpResults");
  const fallbackPath = "设置 → 数据与安全 → 公开网页与查询免确认";
  const positive = n => (typeof n === "number" || (typeof n === "string" && /^[1-9]\d*$/.test(n)))
    && Number.isSafeInteger(+n) && +n > 0;
  const identifier = n => positive(n) || (typeof n === "string" && /^[a-zA-Z0-9_-]{1,128}$/.test(n));
  const selfProject = () => data?.self_project && Object.hasOwn(data.projects || {}, data.self_project)
    ? data.self_project : "";

  function preference(control, defaultValue) {
    if (!control.id) return;
    const key = `linger.${control.id}`;
    const status = add(control.nextElementSibling, "small", "");
    status.role = "status";
    let saved;
    function read(note) {
      try {
        const raw = localStorage.getItem(key);
        control.checked = saved = raw === null ? defaultValue : raw === "1";
        status.textContent = note ? `${note} · 当前浏览器${saved ? "已开启" : "已关闭"}，下一次请求生效。` : "";
      } catch {
        control.checked = saved = false;
        status.textContent = "无法读取浏览器偏好，暂按关闭处理。";
      }
    }
    read();
    control.onchange = () => {
      const value = control.checked ? "1" : "0";
      try {
        localStorage.setItem(key, value);
        if (localStorage.getItem(key) !== value) throw Error();
        saved = control.checked;
        status.textContent = `已保存 · 仅当前浏览器${saved ? "开启" : "关闭"}，下一次请求生效。`;
      } catch {
        control.checked = saved;
        status.textContent = "未保存，保留原值。请检查浏览器存储权限。";
      }
    };
    window.addEventListener("storage", e => {
      if (e.storageArea === localStorage && (e.key === key || e.key === null)) read("其他标签页已更新");
    });
  }
  preference(quickReads, true);
  preference(askExtraMemory, false);

  const history = $("#eventSettings"), enabled = $("#eventEnabled"), clear = $("#clearEvents");
  let saving = false;
  async function eventSettings(change) {
    if (saving) return;
    saving = enabled.disabled = clear.disabled = true;
    const status = history.querySelector("small");
    status.textContent = "正在核对…";
    try {
      if (change) await api("decision-events/settings", change);
      const state = await api("decision-events/settings");
      if (typeof state.enabled !== "boolean") throw Error();
      enabled.checked = state.enabled;
      status.textContent = !change ? "" : change.enabled !== state.enabled ? "保存后状态不符，请重新核对。"
        : change.clear ? "已清理审批原因。" : "已保存。";
      enabled.disabled = clear.disabled = false;
    } catch {
      if (change && !change.clear) enabled.checked = !change.enabled;
      status.textContent = "无法核对审批原因设置，请重新展开或检查服务版本。";
    } finally { saving = false; }
  }
  history.ontoggle = () => { if (history.open) eventSettings(); };
  enabled.onchange = () => eventSettings({enabled: enabled.checked, clear: false});
  clear.onclick = async () => {
    if (await confirmChange("清理审批原因", "清理后无法再查询这些审批记录。已显示的聊天文字和执行回执仍会保留。", "确认清理"))
      eventSettings({enabled: enabled.checked, clear: true});
  };

  function focus(el) {
    if (!el || !el.getClientRects().length || el.disabled || getComputedStyle(el).visibility !== "visible") return false;
    if (el.tabIndex < 0) el.tabIndex = -1;
    el.focus({preventScroll: true});
    el.scrollIntoView({block: "center"});
    return document.activeElement === el;
  }
  function feedback(help_id, outcome) {
    if (help_id) api("help/feedback", {help_id, outcome}).catch(() => {});
  }
  function expired(unexecuted = true) {
    const note = message("notice", unexecuted ? "已过期，尚未执行。请重新预览。" : "确认已失效，请核对操作记录。");
    note.role = "status";
    if (dialog.open) {
      $("#warning").textContent = note.textContent;
      dialog.addEventListener("close", () => focus(note), {once: true});
    } else focus(note);
  }
  function compose(text) {
    if (controller || uploading || pendingFiles.length) return false;
    if (input.value && input.value !== text && !confirm("替换当前输入框中的草稿？")) return false;
    if (dialog.open) dialog.close();
    input.value = text;
    input.dispatchEvent(new Event("input", {bubbles: true}));
    syncRequired();
    return focus(input);
  }
  function product(host, v) {
    if (typeof v?.query !== "string" || !v.query.trim()) return;
    action(host, "查最新价格 · 编辑后搜索", () => {
      if (!compose("/搜索 " + v.query)) add(host, "small", "保留原输入，请在当前任务结束后重试。");
    });
  }
  function valid(a) {
    if (!a || typeof a.label !== "string") return false;
    if (["draft", "session", "job"].includes(a.id)) return positive(a.ref);
    if (a.id === "event") return identifier(a.ref);
    if (a.id === "goals") return a.ref == null || positive(a.ref);
    if (a.id === "editSearch") return a.ref == null || typeof a.ref === "string";
    return groups.has(a.id) || ["rhythm", "proactive", "audit", "sourceCheck"].includes(a.id);
  }
  async function inspect(id, ref, mid) {
    return api("help/inspect", {help_id: id, sid, help_mid: mid, quick_reads: quickReads.checked,
      ask_extra_memory: askExtraMemory.checked, provider: provider.value,
      help_event_id: ref == null ? undefined : String(ref)});
  }
  async function navigate({id, ref}) {
    if (groups.has(id)) {
      $("#preferences").click();
      workspace.showSettingsGroup(groups.get(id));
      return document.getElementById(id);
    }
    switch (id) {
      case "rhythm":
        daily.rhythm();
        return panel.querySelector('input[name="start"]');
      case "proactive":
        await daily.openProactive();
        return panel.firstElementChild;
      case "goals":
        await desk("目标");
        return panel.querySelector(ref ? `[data-goal="${ref}"]` : 'input[name="title"]');
      case "draft":
        await showDraft(+ref);
        return panel.querySelector(".draftReader");
      case "job":
        await tasks();
        return panel.querySelector(`[data-job="${ref}"]`);
      case "audit":
        await $("#audit").onclick();
        return panel;
      case "session":
        if (+ref !== sid) {
          if (input.value || controller || uploading || pendingFiles.length || !data.sessions.some(s => s.id === +ref)) return;
          await openSession(+ref);
        }
        return sid === +ref && input;
      case "editSearch": return compose("/搜索 " + (ref || "")) && input;
      case "sourceCheck":
        return selfProject() && compose("/项目 只读核对本版本实现，对照运行版本、前端资源与工作树差异，不修改文件") && input;
    }
  }
  async function open(origin, item, a, update) {
    const fromChat = !dialog.open;
    try {
      if (item.id === "product.resume" && a.id === "editSearch") {
        const original = sid;
        const fresh = await inspect(item.id, null, item.mid);
        if (sid !== original || !origin.isConnected) return;
        if (!fresh.actions.some(x => x.id === a.id && x.label === a.label && x.ref === a.ref)) throw Error();
      }
      if (!focus(await navigate(a))) throw Error();
      feedback(item.id, "opened");
      if (dialog.open && fromChat) dialog.addEventListener("close", () => {
        if (!dialog.open && focus(origin)) {
          feedback(item.id, "returned");
          update?.();
        }
      }, {once: true});
    } catch {
      feedback(item.id, "failed");
      const reason = item.id === "product.resume" ? "无法恢复这条推荐，已保留当前草稿。请核对原消息。" : a.id === "sourceCheck" && !selfProject() ? "尚未配置自身项目。"
        : a.id === "session" && input.value ? "请先处理当前草稿。" : "暂时无法直达，未执行操作。";
      if (!origin.isConnected && !dialog.open) return;
      const hint = dialog.open ? $("#warning") : add(origin.parentElement, "small", "");
      hint.textContent = reason + (item.path || item.title || "");
    }
  }
  function render(host, item, historical = false) {
    const root = add(host, "section", "", "helpCard");
    const original = sid;
    if (historical) add(root, "small", item.id === "product.resume" ? "历史推荐 · 选择时重新核对来源" : "当时的状态 · 可刷新查看现在");
    add(root, "strong", item.summary, "helpSummary");
    const actions = (item.actions || []).filter(valid);
    const details = add(root, "details", "");
    add(details, "summary", "查看依据与更多操作");
    add(details, "small", item.path);
    if (item.observed_at) add(details, "small", "记录于 " + new Date(item.observed_at * 1000).toLocaleString());
    for (const f of item.facts || []) add(details, "div", `${f.label} · ${f.value}`);
    const current = add(root, "div", "");
    current.role = "status";
    let generation = 0;
    async function update(ref) {
      const sequence = ++generation;
      current.textContent = "正在核对…";
      try {
        const next = await inspect(item.id, ref, item.mid);
        if (sequence !== generation || sid !== original || !root.isConnected) return;
        current.replaceChildren();
        if (ref != null) render(current, next);
        else {
          const now = add(current, "details", "");
          add(now, "summary", "现在 · " + next.summary);
          for (const f of next.facts || []) add(now, "small", `${f.label} · ${f.value}`);
        }
      } catch {
        if (sequence === generation) current.textContent = "无法核对当前状态，请按路径查看。" + item.path;
      }
    }
    actions.forEach((a, i) => {
      const visible = !i || item.id === "product.resume" || a.id === "event";
      const button = action(visible ? root : details, a.label,
        () => a.id === "event" ? update(a.ref) : open(button, item, a, () => update()), !i);
      if (visible) details.before(button);
    });
    if (item.id !== "product.resume") action(details, "刷新当前状态", () => update());
    if (!actions.length) details.open = true;
  }
  $("#selfProject")?.addEventListener("click", async () => {
    modal("自身项目");
    const root = add(panel, "div", "正在核对…");
    try {
      const item = await inspect("project.self");
      root.replaceChildren();
      render(root, item);
    } catch { root.textContent = selfProject() ? "已配置自身项目，当前可用性未知。" : "尚未配置自身项目。"; }
  });

  let catalog;
  search.oninput = async () => {
    results.replaceChildren();
    const term = search.value.trim().toLowerCase();
    if (!term) return;
    try {
      catalog ??= api("help/catalog");
      const entries = await catalog;
      if (search.value.trim().toLowerCase() !== term) return;
      results.replaceChildren();
      for (const item of entries) {
        if (![item.title, item.path, ...item.aliases].some(s => s.toLowerCase().includes(term))) continue;
        const a = {id: item.target, label: item.title};
        if (!groups.has(a.id) && !["rhythm", "proactive", "goals"].includes(a.id)) {
          add(results, "p", item.path);
          continue;
        }
        const button = action(results, item.path || item.title, () => open(button, item, a));
      }
      if (!results.childElementCount) results.textContent = "未找到匹配功能，可浏览下方分类。";
    } catch {
      catalog = null;
      results.textContent = "当前服务未提供功能目录，请浏览下方设置分类。";
    }
  };
  return {
    selfProject, render, expired, product,
    hideDuplicate(host, text) {
      const summary = host.querySelector(":scope > .helpCard > .helpSummary");
      const content = host.querySelector(":scope > .markdown");
      if (summary && content && summary.textContent.trim() === text.trim()) content.hidden = true;
    },
    openReads: origin => open(origin, {path: fallbackPath}, {id: "quickReads"}),
    approvalSettings(box, tool) {
      const id = tool.startsWith("pi_") ? "selfProject" : ["facts", "recall"].includes(tool) ? "askExtraMemory"
        : ["reminder", "repeat", "schedule", "cancel_reminder", "reschedule"].includes(tool) ? "rhythm"
        : ["root", "path_check", "read", "write", "share_result"].includes(tool) ? "localFiles" : "audit";
      const button = action(box, "查看设置", () => open(button, {}, {id}));
    },
  };
})();
