// 只使用服务端返回的公开模型信息，不复制密钥。
function usesEmbedding(id) {
  return !!id && (id.startsWith("embedding:") || providerKind(id) === "openai");
}
function embeddingAddress(id) {
  if (!usesEmbedding(id)) return modelDestination(id);
  const profile = data.embedding_profiles?.find(
    (p) => `embedding:${p.id}` === id,
  );
  const base = (
    profile ? `${profile.model} · ${profile.base_url}` : modelDestination(id)
  ).replace(/\/+$/, "");
  return base.endsWith("/embeddings") ? base : base + "/embeddings";
}
function rerankAddress(id) {
  const item = id.startsWith("rerank:")
    ? data.rerank_profiles.find((p) => `rerank:${p.id}` === id)
    : id.startsWith("profile:")
      ? data.profiles.find((p) => `profile:${p.id}` === id)
      : data.settings.find((p) => p.provider === id);
  if (!item?.base_url) return "";
  const base = item.base_url.replace(/\/+$/, "");
  return `${item.model} · ${base.endsWith("/rerank") ? base : base + "/rerank"}`;
}
function modelDestination(id) {
  const item = id.startsWith("profile:")
    ? data.profiles.find((p) => `profile:${p.id}` === id)
    : data.settings.find((p) => p.provider === id);
  if (!item) return "";
  return `${item.model} · ${item.base_url || "本机 Ollama"}`;
}

function openModelRoles({ focusMemory = false } = {}) {
  modal(focusMemory ? "模型用途与自动总结" : "其他模型 · 按用途分配", "settings/model-roles");
  const roles = data.model_roles;
  if (!roles)
    return add(
      panel,
      "p",
      "当前服务尚未加载模型用途设置，请在服务更新后刷新页面。",
    );
  let previousMain = roles.main;
  const options = Array.from(provider.options, (opt) => [
    opt.value,
    opt.textContent,
  ]);
  for(const p of data.profiles||[])if(!options.some(([id])=>id===`profile:${p.id}`))options.push([`profile:${p.id}`,`${p.name} · ${p.model}`]);
  const models = options.filter(([id]) => id !== "offline");

  const intro = add(panel, "div", "", "profileActions");
  action(intro, "添加或编辑模型", () => {
    openModels(false);
    panel.querySelector(".profileForm input").focus();
  });
  action(intro, "检索记忆", () => $("#lookup").click());
  const form = add(panel, "form", "", "roleForm");
  const names = {
    router: "任务分级",
    fast: "快速模型",
    expert: "旗舰模型",
    main: "主力模型",
    mem: "记忆模型",
    embed: "向量检索 · Embedding",
    rerank: "独立重排 · Rerank",
  };
  if (roles.invalid.length)
    add(
      form,
      "p",
      `${roles.invalid.map((k) => names[k]).join("、")}的原配置已变更，已停用旧绑定。请重新选择并保存。`,
      "error",
    );
  function role(key, hint, choices) {
    const box = add(form, "section", "", "roleRow");
    const copy = add(box, "div", "");
    add(copy, "strong", names[key]);
    add(copy, "p", hint);
    const fields = add(box, "div", "", "profileForm");
    const select = field(fields, names[key] + "选择", key, roles[key], choices);
    const dest = add(fields, "small", "");
    select.onchange = () => {
      dest.textContent =
        key === "rerank"
          ? rerankAddress(select.value)
          : key === "embed"
            ? embeddingAddress(select.value)
            : modelDestination(select.value);
      dest.hidden = !dest.textContent;
    };
    select.onchange();
  }
  role(
    "main",
    "新对话默认使用，负责聊天、规划和工具调用。已有会话和 Pi 保留原设置。云端模型会收到聊天上下文。",
    [["session", "沿用原来的会话选择"], ...options],
  );
  role(
    "router",
    "开启后新对话自动分级。可只用本机规则，也可让小模型判断难度。分类模型仅接收本轮文字，不调用工具。",
    [
      ["off", "关闭 · 手动选模型"],
      ["rules", "本机规则 · 无分类费用"],
      ...models,
    ],
  );
  role("fast", "用于寒暄、简短翻译和简单问答，禁用工具。", [
    ["off", "使用主力模型"],
    ...models,
  ]);
  role("expert", "用于复杂推理、深入分析和长文本。工具请求优先交给主力模型。", [
    ["off", "使用主力模型"],
    ...models,
  ]);
  role(
    "mem",
    "在整理记忆页核对并选择历史资料。后台处理与自动保存分开授权，模型调用可能计费。",
    [["off", "关闭 · 手动登记"], ...models],
  );
  const memoryRow = form.lastElementChild;
  const extra = add(
    memoryRow.firstElementChild,
    "label",
    "",
    "roleConsent",
  );
  const compress = add(extra, "input", "");
  compress.type = "checkbox";
  compress.checked = roles.compress;
  extra.append("长对话自动精简 · 发送历史摘要和问题前 300 字，可能额外计费");
  const candidateLabel = add(
    extra.parentElement,
    "label",
    "",
    "candidateConsent roleConsent",
  );
  const extract = add(candidateLabel, "input", "");
  extract.type = "checkbox";
  extract.checked = !!roles.auto_extract;
  candidateLabel.append("后台总结新增的普通聊天，生成待确认记忆");
  const saveLabel = add(extra.parentElement, "label", "", "candidateConsent roleConsent");
  const autoSave = add(saveLabel, "input", "");
  autoSave.type = "checkbox";
  autoSave.checked = !!roles.auto_save;
  saveLabel.append("允许自动保存跨天重复、无已知冲突的偏好原句");
  extract.onchange = () => sync();
  const sync = () => {
    compress.disabled = form.elements.mem.value === "off";
    extract.disabled = compress.disabled;
    if (compress.disabled) extract.checked = false;
    autoSave.disabled = !extract.checked;
    if (autoSave.disabled) autoSave.checked = false;
    if (compress.disabled) compress.checked = false;
  };
  form.elements.mem.addEventListener("change", () => {
    compress.checked = false;
    extract.checked = false;
    sync();
  });
  sync();
  role(
    "embed",
    "选择支持 /embeddings 的档案可建立全库向量索引。自动模式使用本机 ONNX，Ollama 档案仅对关键词候选排序。",
    [
      ["auto", "自动 · 本机混合检索"],
      ["keyword", "仅关键词"],
      ...(data.embedding_profiles || []).map((p) => [
        `embedding:${p.id}`,
        `${p.name} · ${p.model}`,
      ]),
      ...models,
    ],
  );
  const vectorBox = form.lastElementChild.lastElementChild;
  const vectorButtons = add(vectorBox, "div", "", "profileActions");
  action(vectorButtons, "添加 Embedding 模型", () => {
    openModels(false);
    const f = panel.querySelector(".profileForm");
    f.elements.profileKind.value = "embedding";
    f.elements.profileKind.onchange();
    f.elements.profileName.focus();
    f.scrollIntoView({ block: "center" });
  });
  const vectorResult = add(vectorBox, "small", "");
  vectorResult.role = "status";
  const vectorProgress = add(vectorBox, "small", "", "embeddingProgress");
  const embed = form.elements.embed;
  const testVector = action(vectorButtons, "测试向量", async () => {
    const id = embed.value;
    if (
      !(await confirmChange(
        "测试向量服务？",
        `${embeddingAddress(id)}\n仅发送两条固定样例，不发送个人记忆。请求可能计费。`,
        "开始测试",
      ))
    )
      return;
    testVector.disabled = true;
    vectorResult.textContent = "正在测试…";
    try {
      const r = await api("embedding/probe", { provider: id, revision });
      if (embed.value === id)
        vectorResult.textContent = `测试通过 · ${r.dimension} 维`;
    } catch (e) {
      vectorResult.textContent = e.message;
    } finally {
      syncCapabilities();
      testVector.disabled = !usesEmbedding(embed.value);
    }
  });
  const rebuild = action(vectorButtons, "重建索引", async () => {
    const id = embed.value;
    if (
      !(await confirmChange(
        "重建向量索引？",
        `${embeddingAddress(id)}\n清空当前派生向量并重新发送可检索记忆，每条前 550 字。可能再次计费。`,
        "确认重建",
      ))
    )
      return;
    await api("embedding/rebuild", { provider: id, revision });
    updateIndex();
  });
  const retry = action(vectorButtons, "继续索引", async () => {
    await api("embedding/rebuild?retry=true", {
      provider: embed.value,
      revision,
    });
    updateIndex();
  });
  let timer;
  async function updateIndex() {
    clearTimeout(timer);
    const id = embed.value;
    testVector.disabled = !usesEmbedding(id);
    rebuild.hidden = retry.hidden = true;
    vectorProgress.textContent = "";
    if (
      !form.isConnected ||
      !usesEmbedding(id) ||
      data.model_roles.embed !== id
    )
      return;
    try {
      const info = await api("embedding/status");
      if (!form.isConnected || id !== embed.value || info.provider !== id)
        return;
      vectorProgress.textContent =
        `已索引 ${info.ready}/${info.total} 条` +
        (info.dimension ? ` · ${info.dimension} 维` : "") +
        (info.error ? ` · ${info.error}` : "") +
        (info.query && info.query !== info.error ? ` · ${info.query}` : "");
      rebuild.hidden = false;
      retry.hidden = !info.error;
      if (!info.error && info.ready < info.total)
        timer = setTimeout(updateIndex, 3000);
    } catch (e) {
      vectorProgress.textContent = e.message;
    }
  }
  embed.addEventListener("change", () => {
    vectorResult.textContent = "";
    updateIndex();
  });
  updateIndex();
  role(
    "rerank",
    "独立精排召回结果，返回最相关的 5 条。选择支持 /rerank 的服务，失败时保留原排序。",
    [
      ["off", "关闭 · 沿用召回排序"],
      ...(data.rerank_profiles || []).map((p) => [
        `rerank:${p.id}`,
        `${p.name} · ${p.model}`,
      ]),
      ...models.filter(([id]) => providerKind(id) === "openai"),
    ],
  );
  const rankBox = form.lastElementChild.lastElementChild;
  const buttons = add(rankBox, "div", "", "profileActions");
  action(buttons, "添加 Rerank 模型", () => {
    openModels(false);
    const f = panel.querySelector(".profileForm");
    f.elements.profileKind.value = "rerank";
    f.elements.profileKind.onchange();
    f.elements.profileName.focus();
    f.scrollIntoView({ block: "center" });
  });
  const rankReport = add(rankBox, "small", "");
  rankReport.role = "status";
  const probe = action(buttons, "测试重排", async () => {
    const id = form.elements.rerank.value;
    if (
      !(await confirmChange(
        "测试重排服务？",
        `${rerankAddress(id)}\n只发送固定的水果问题与两条样例，不发送个人记忆。请求可能计费。`,
        "开始测试",
      ))
    )
      return;
    probe.disabled = true;
    rankReport.textContent = "正在测试…";
    try {
      await api("rerank/probe", { provider: id, revision });
      rankReport.textContent = "测试通过，已收到有效排序。";
    } catch (e) {
      rankReport.textContent = e.message;
    } finally {
      syncCapabilities();
      probe.disabled = form.elements.rerank.value === "off";
    }
  });
  probe.disabled = form.elements.rerank.value === "off";
  form.elements.rerank.addEventListener("change", () => {
    probe.disabled = form.elements.rerank.value === "off";
    rankReport.textContent = "";
  });
  const status = add(form, "p", "", "profileReport");
  status.role = "status";
  let revision = roles.revision;
  const syncCapabilities = data.features?.includes("capability_checks")
    ? capabilityPanel(models, () => revision)
    : () => {};
  const saveRoles = submit(form, focusMemory ? "保存自动总结设置" : "保存用途", async (values) => {
    values.compress = compress.checked;
    values.auto_extract = extract.checked;
    values.batch_extract = extract.checked;
    values.auto_save = autoSave.checked;
    if (
      extract.checked &&
      (!data.model_roles.batch_extract ||
        data.model_roles.mem !== values.mem) &&
      !(await confirmChange(
        "允许后台提取记忆候选？",
        `${modelDestination(values.mem)}\n授权后会将新增普通发言分批发送给上方模型，每批最多 12 条，同时参考近 14 天已处理的最多 12 条发言，每条前 550 字。可能包含个人信息。失败最多补试两次，可能计费。历史资料须手动选择。`,
        "同意提取",
      ))
    )
      return;
    if (
      values.auto_save &&
      (!data.model_roles.auto_save || data.model_roles.mem !== values.mem) &&
      !(await confirmChange(
        "允许自动保存偏好？",
        "至少两个不同日期出现相同原句、且未检测到冲突时，允许把它保存到用户档案并用于后续对话。可以在记忆手册撤回。其他总结仍需确认。",
        "允许自动保存",
      ))
    )
      return;
    const routeKeys = ["router", "main", "fast", "expert"];
    const changed = routeKeys.some((k) => values[k] !== data.model_roles[k]);
    if (values.router !== "off" && changed) {
      if (
        ["session", "offline"].includes(values.main) ||
        (values.fast === "off" && values.expert === "off")
      ) {
        status.textContent = "请指定主力模型，并至少选择快速或旗舰模型之一。";
        return;
      }
      const destinations = routeKeys
        .filter((k) => values[k] !== "off")
        .map(
          (k) => `${names[k]} · ${modelDestination(values[k]) || "本机规则"}`,
        );
      if (
        !(await confirmChange(
          "开启智能路由？",
          destinations.join("\n") +
            "\n\n分类模型最多接收本轮 1000 字。回答模型可能收到对话历史和记忆。云端请求可能计费，手动选择模型可退出自动模式。",
          "确认分配",
        ))
      )
        return;
    }
    if (
      values.compress &&
      (!data.model_roles.compress || data.model_roles.mem !== values.mem) &&
      !(await confirmChange(
        "允许自动精简长对话？",
        `${modelDestination(values.mem)}\n在普通长对话中自动发送本机早期摘要和本轮问题的前 300 字。模型只挑选原句，每轮最多增加一次调用，可能产生费用。`,
        "允许并保存",
      ))
    )
      return;
    if (
      usesEmbedding(values.embed) &&
      values.embed !== data.model_roles.embed
    ) {
      const info = await api("embedding/status");
      if (
        !(await confirmChange(
          "允许建立向量索引？",
          `${embeddingAddress(values.embed)}\n将分批发送当前可检索的约 ${info.total} 条记忆及今后新增或更新的内容，每条前 550 字，含普通历史发言和私人笔记。检索时发送查询，含 /回忆。可能产生费用。切换模型会重建索引，改用仅关键词可停止发送。`,
          "允许并建立索引",
        ))
      )
        return;
      values.embed_consent = true;
    }
    if (values.rerank !== "off" && values.rerank !== data.model_roles.rerank) {
      if (
        !(await confirmChange(
          "允许向重排服务发送候选记忆？",
          `${rerankAddress(values.rerank)}\n启用后，每次检索或聊天回忆（含 /回忆）会自动发送查询和最多 30 条候选，每条前 550 字，可能包含历史发言和私人笔记。调用可能计费。关闭独立重排可停止后续发送。`,
          "允许并保存",
        ))
      )
        return;
      values.rerank_consent = true;
    }
    status.textContent = "正在保存…";
    try {
      const result = await api("model-roles", { ...values, revision });
      data.model_roles = result;
      await refresh();
      revision = result.revision;
      updateIndex();
      form.querySelector(".error")?.remove();
      if (
        !sid &&
        !controller &&
        result.main !== "session" &&
        (result.main !== previousMain || (changed && result.routing))
      ) {
        provider.value = result.main;
      }
      previousMain = result.main;
      if (!controller) {
        syncRouting(
          !sid ? result.routing : automatic && result.main === provider.value,
        );
        mode(false);
      }
      status.textContent = focusMemory
        ? (result.batch_extract ? "后台总结已开启，新发言将自动整理。" : "后台总结已关闭。")
        : "用途已保存。已有对话保留原模型。";
    } catch (e) {
      status.textContent = e.message;
    }
  });
  if (focusMemory) {
    const group = document.createElement("section");
    group.className = "memorySettings";
    add(group, "h3", "聊天自动总结");
    group.append(memoryRow, saveRoles, status);
    add(group, "p", "只处理开启后的新发言。要总结以前的聊天，请返回整理记忆，点击「立即整理」。");
    action(group, "返回整理记忆", () => desk("整理"));
    form.prepend(group);
    panel.insertBefore(form, intro);
    requestAnimationFrame(() => {
      if (group.isConnected) group.scrollIntoView({ block: "start" });
    });
  }
}
$("#modelRoles").onclick = openModelRoles;

function memoryDraft(row, record, register) {
  const button = action(row, "提取摘要与事实", async () => {
    if (row.querySelector("form")) return warn(Error("请先完成或取消当前登记"));
    const { mem, revision } = data.model_roles;
    const text = Array.from(record.text).slice(0, 550).join("");
    if (
      !(await confirmChange(
        "发送这段记忆生成草稿？",
        `${modelDestination(mem)}\n仅发送以下片段，模型可能产生费用。不会自动登记。\n\n${text}`,
        "发送并提取",
      ))
    )
      return;
    button.disabled = true;
    row.querySelector(".memoryDraft")?.remove();
    const result = add(row, "div", "正在整理…", "memoryDraft");
    try {
      const draft = await api("memory/extract", {
        source: record.digest,
        revision,
        consent: true,
      });
      result.replaceChildren();
      add(result, "strong", `模型草稿 · ${draft.kind}`);
      add(result, "p", draft.summary);
      if (draft.kind !== "不适合登记") {
        add(result, "small", "请核对下方字段。登记后引用原文，摘要仅供参考。");
        register(draft);
      }
    } catch (e) {
      result.textContent = e.message;
    } finally {
      button.disabled = false;
    }
  });
}

function capabilityPanel(models, revision) {
  const section = add(panel, "details", "", "modelManager");
  add(section, "summary", "模型能力实测");
  add(
    section,
    "p",
    "只发送固定样例，不执行工具。未验证不影响使用。向量和重排请使用上方对应测试按钮。",
  );
  const labels = {
    chat: "聊天",
    tools: "工具调用",
    schema: "结构化输出",
    embed: "向量",
    rerank: "重排",
  };
  const opts = [...models];
  for (const kind of ["embedding", "rerank"]) {
    for (const p of data[`${kind}_profiles`] || [])
      opts.push([`${kind}:${p.id}`, `${p.name} · ${p.model}`]);
  }
  const select = field(
    section,
    "选择测试档案",
    "testProvider",
    models[0][0],
    opts,
  );
  const rows = add(section, "div", "", "capabilityRows");
  const note = add(section, "p", "");
  note.role = "status";
  let generation = 0;
  async function draw() {
    const current = ++generation;
    const results = await api("model-capabilities");
    if (current !== generation || !section.isConnected) return;
    const id = select.value;
    rows.replaceChildren();
    const kinds = id.startsWith("embedding:")
      ? ["embed"]
      : id.startsWith("rerank:")
        ? ["rerank"]
        : providerKind(id) === "ollama"
          ? ["chat", "tools", "schema"]
          : Object.keys(labels);
    for (const capability of kinds) {
      const check = results.find(
        (r) => r.provider === id && r.capability === capability,
      );
      const box = add(rows, "div", "", "roleRow");
      const info = add(box, "div", "");
      add(
        info,
        "strong",
        `${labels[capability]} · ${!check ? "未验证" : check.passed ? "通过" : "失败"}`,
      );
      if (check)
        add(
          info,
          "p",
          `${new Date(check.stamp * 1000).toLocaleString()} ${check.detail}`,
        );
      if (["embed", "rerank"].includes(capability)) continue;
      action(box, `测试${labels[capability]}`, async (e) => {
        if (
          !(await confirmChange(
            `测试${labels[capability]}？`,
            `${modelDestination(id)}\n仅发送固定样例，可能产生费用。`,
            "开始测试",
          ))
        )
          return;
        e.target.disabled = true;
        try {
          const res = await api("probe", {
            provider: id,
            revision: revision(),
            capability,
            simulate,
          });
          if (id === select.value) note.textContent = res.message;
        } catch (err) {
          note.textContent = err.message;
        } finally {
          e.target.disabled = false;
          readAvailability();
          await draw();
        }
      });
    }
  }
  section.ontoggle = () => {
    if (section.open) draw().catch(warn);
  };
  select.onchange = () => {
    note.textContent = "";
    draw().catch(warn);
  };
  return () => {
    if (section.open) draw().catch(warn);
  };
}
