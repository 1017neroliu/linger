$("#extensions").onclick = () => extensions();
const providers = { telegram: "Telegram", slack: "Slack", google: "Gmail" };
const grants = {
  gmail: "Gmail · 检索邮件",
  calendar: "日历 · 读取日程",
  drive: "云端硬盘 · 读取元数据",
  send: "Gmail · 发送邮件",
};
async function extensions(tab = "技能", notice = "", draftSkill = null) {
  const separate = ["数据安全检查", "加密备份与恢复"].includes(tab);
  modal(
    separate ? tab : "扩展与连接",
    {
      加密备份与恢复: "settings/backup",
      数据安全检查: "settings/migration",
      私聊渠道: "settings/channels",
      "Google 服务": "settings/google",
    }[tab] || "settings/extensions",
  );
  dialog.scrollTop = 0;
  const wrap = add(panel, "div", "", "studio extensions"),
    bar = add(wrap, "div", "", "switches");
  bar.hidden = separate;
  for (const label of ["技能", "私聊渠道", "Google 服务"])
    action(bar, label, () => extensions(label)).ariaPressed = String(label === tab);
  if (notice)
    add(wrap, "div", notice, "reviewReport").setAttribute("role", "status");
  const state = await api("extensions");
  if (!wrap.isConnected) return;
  const root = add(wrap, "div", "", "studioBody"),
    left = add(root, "div", "", "controls"),
    right = add(root, "div", "", "results");
  async function save(path, values, msg) {
    const result = await api(path, values);
    if (wrap.isConnected) {
      await refresh();
      await extensions(tab, msg || result);
    }
  }
  if (tab === "技能") {
    const s = draftSkill || {};
    add(
      left,
      "h3",
      s.revision ? "编辑技能 · v" + s.revision : "创建或安装技能",
    );
    add(
      left,
      "p",
      "匹配触发词时，离线对话展示说明，模型对话参考步骤。匹配技能的模型对话禁用工具。",
    );
    const f = add(left, "form", "");
    const name = field(
      f,
      "名称（中英文、数字、- 或 _）",
      "name",
      s.name || "",
    );
    name.readOnly = !!s.revision;
    name.maxLength = 40;
    field(f, "维护人", "maintainer", s.maintainer || "本人").maxLength = 40;
    const phrase = field(f, "触发词（如「周报」）", "phrase", s.phrase || "");
    phrase.minLength = 2;
    phrase.maxLength = 60;
    const file = field(
      f,
      "导入本机 Markdown 文件（可选）",
      "file",
      "",
      "file",
      false,
    );
    file.accept = ".md";
    const body = field(
      f,
      "方法与步骤（最多 4000 字）",
      "body",
      s.body || "",
      "textarea",
    );
    body.maxLength = 4000;
    file.onchange = async () => {
      const item = file.files[0];
      if (!item) return;
      if (item.size > 16000 || !item.name.endsWith(".md"))
        throw Error("请选择 4000 字以内的 .md 文件");
      const text = await item.text();
      if (text.length > 4000) throw Error("说明超过 4000 字");
      body.value = text;
      if (!name.value) name.value = item.name.slice(0, -3);
    };
    add(f, "p", "请删除一次性结果、个人信息和敏感数据，保留可复用的方法。");
    submit(f, "确认保存并启用", ({ name, body, phrase, maintainer }) =>
      save(
        "skills",
        { name, body, phrase, maintainer, revision: s.revision || 0 },
        "技能已保存，下次匹配时生效。",
      ),
    );
    if (draftSkill) action(left, "取消编辑", () => extensions());
    add(right, "h3", `本地技能 · ${state.skills.length}`);
    const filter = field(
      right,
      "搜索名称或触发词",
      "filter",
      "",
      "search",
      false,
    );
    if (!state.skills.length)
      add(right, "p", "完成多步任务后，可从回答下方提取步骤，再编辑保存。");
    for (const skill of state.skills) {
      const box = card(
        right,
        skill.name + " · v" + skill.revision,
        (skill.enabled ? "启用中" : "已停用") + " · " + skill.phrase,
      );
      add(box, "small", `维护人 ${skill.maintainer} · 最后验证 ${skill.verified_revision ? "v" + skill.verified_revision : "尚未验证"}`);
      if (skill.verified_revision !== skill.revision) action(box, "我已验证此版本", () =>
        save("skills/verify", {name:skill.name,revision:skill.revision}, "已记录手动验证版本"));
      box.dataset.filter = skill.name + skill.phrase;
      const d = add(box, "details", "");
      add(d, "summary", "查看方法");
      add(d, "p", skill.body);
      action(box, "编辑", () => extensions(tab, "", skill));
      action(box, skill.enabled ? "停用" : "启用", () =>
        save("skills", { ...skill, enabled: !skill.enabled }, "状态已更新"),
      );
      action(box, "导出说明", () =>
        downloadFile(new Blob([skill.body]), skill.name + ".md"),
      );
    }
    filter.oninput = () => {
      for (const el of right.querySelectorAll("[data-filter]"))
        el.hidden = !el.dataset.filter
          .toLowerCase()
          .includes(filter.value.toLowerCase());
    };
  } else if (tab === "私聊渠道") {
    add(left, "h3", "连接我的私聊");
    add(
      left,
      "p",
      "仅配对本人账号。两个渠道共享一个会话和本机记忆。点击同步才收取消息，未配对内容会被丢弃。Slack 需 im:read、im:history 和 chat:write，Telegram 请使用未绑定 Webhook 的专用机器人。",
    );
    for (const key of ["telegram", "slack"]) {
      const paired = state.peers.find((x) => x.channel === key),
        linked = state.services.includes(key),
        base = `channels/${key}/`;
      const box = card(
        left,
        providers[key],
        paired ? "已配对 · 手动同步后可拟稿" : linked ? "等待配对" : "未连接",
      );
      if (!linked) {
        const form = add(box, "form", "");
        field(
          form,
          key === "telegram" ? "BotFather 机器人令牌" : "机器人访问密钥",
          "token",
          "",
          "password",
        ).autocomplete = "new-password";
        submit(form, "保存到本机", (v) =>
          save(base + "config", v, "请生成一次性配对码。"),
        );
        continue;
      }
      if (!paired) {
        const tip = add(box, "p", "");
        action(box, "生成配对码", async () => {
          const cmd = await api(base + "pair", {});
          tip.textContent = `5 分钟内将下行文字私聊发给机器人，再点击同步。\n${cmd}`;
        });
      } else jump(box, paired.sid);
      action(box, "同步私聊", () => save(base + "sync", {}), true);
      action(box, "断开", async () => {
        if (
          await confirmChange(
            "断开机器人连接",
            "清除本机机器人授权与配对，已收消息仍保留。",
            "确认断开",
          )
        )
          return save(base + "config", { token: "" }, "已断开");
      });
    }
    add(right, "h3", "收件箱 · 最近 50 条");
    add(
      right,
      "p",
      "拟稿会将消息、记忆与历史提供给所选模型并写入共享会话。仅在最后确认时发送。",
    );
    for (const item of state.inbox) {
      const box = card(
        right,
        providers[item.channel] + " · " + item.peer + " · " + item.status,
        item.text,
      );
      const base = `inbox/${item.id}/`;
      if (item.status === "待处理")
        action(box, service() + "拟稿", async (e) => {
          e.target.disabled = true;
          try {
            await save(
              base + "draft",
              { provider: provider.value },
              "草稿已生成，请检查内容。",
            );
          } finally {
            e.target.disabled = false;
          }
        });
      else if (item.status === "已拟稿") {
        const form = add(box, "form", "");
        field(
          form,
          "回复内容 · 限 3500 字",
          "body",
          item.reply,
          "textarea",
        ).maxLength = 3500;
        submit(form, "预览回复", (v) =>
          previewOutbound(tab, base + "prepare", v),
        );
      } else if (item.reply) add(box, "p", item.reply);
    }
  } else if (tab === "Google 服务") {
    add(left, "h3", "Google OAuth");
    add(
      left,
      "p",
      "使用桌面应用的 OAuth 客户端。仅勾选需要的权限。重新授权会替换本机连接。",
    );
    const f = add(left, "form", "");
    field(f, "应用编号", "client");
    field(f, "客户端密钥", "secret", "", "password").autocomplete =
      "new-password";
    for (const [k, title] of Object.entries(grants)) {
      const label = add(f, "label", ""),
        el = add(label, "input", "");
      el.type = "checkbox";
      el.checked = state.scopes.includes(k);
      el.value = k;
      label.append(" " + title);
    }
    submit(f, "生成授权链接", async (v) => {
      const scopes = [...f.querySelectorAll(":checked")].map((x) => x.value);
      if (!scopes.length) throw Error("请选择权限");
      const link = await api("google/start", { ...v, scopes });
      f.elements.secret.value = "";
      const a = add(f, "a", "前往 Google 确认授权");
      a.href = link;
      a.target = "_blank";
      a.rel = "noreferrer";
    });
    action(left, "刷新连接状态", () => extensions(tab));
    if (state.scopes.length)
      action(left, "断开本机授权", async () => {
        if (
          await confirmChange(
            "断开本机授权",
            "本机授权将被清除。如需撤销云端授权，请在 Google 账号中操作。",
            "确认断开",
          )
        )
          return save("google/disconnect", {}, "已断开");
      });
    add(
      right,
      "p",
      "仅支持在此页手动查询或确认发送，当前没有向对话模型开放 Google 工具。",
    );
    add(right, "h3", state.scopes.length ? "已授权服务" : "尚未连接");
    add(
      right,
      "p",
      state.scopes.map((k) => grants[k]).join("\n") ||
        "完成授权后返回此页刷新。邮件、日程和文件名只在本页显示，不传给模型。",
    );
    const choices = state.scopes
      .filter((k) => k !== "send")
      .map((k) => [k, grants[k]]);
    if (choices.length) {
      const search = add(right, "form", "");
      field(search, "来源", "service", choices[0][0], choices);
      field(search, "关键词", "query");
      const results = add(right, "div", "");
      submit(search, "确认向 Google 检索", async (v) => {
        results.replaceChildren();
        const list = await api("google/search", v);
        if (!list.length) add(results, "p", "未找到匹配项");
        for (const item of list) add(results, "p", item, "sheet");
      });
    }
    if (state.scopes.includes("send")) {
      const send = add(right, "form", "");
      field(send, "收件地址", "to", "", "email");
      field(send, "主题", "subject");
      field(send, "正文", "body", "", "textarea");
      submit(send, "预览邮件", (v) =>
        previewOutbound(tab, "google/prepare", v),
      );
    }
  } else {
    add(
      left,
      "p",
      "只读检查数据目录权限、常见明文凭据和服务配置。仅显示修复建议。",
    );
    const out = add(left, "div", "");
    action(
      left,
      "运行安全检查",
      async () => {
        const issues = await api("security");
        out.replaceChildren();
        for (const msg of issues.length ? issues : ["未发现已知风险"])
          add(out, "p", msg, "sheet");
      },
      true,
    );
    if (tab === "数据安全检查") {
      right.remove();
      root.classList.add("singleColumn");
      return;
    }
    left.remove();
    root.classList.add("singleColumn");
    add(
      right,
      "p",
      "在项目目录的终端中执行。请先停止服务，再输入至少 12 位的独立口令。默认排除托管密钥。",
    );
    for (const [label, cmd] of [
      ["导出到新文件", "export --file ~/linger.lgr"],
      ["恢复到新目录", "import --file ~/linger.lgr --target ~/linger-restored"],
    ]) {
      const box = card(right, label);
      add(box, "code", ".venv/bin/python maintenance.py " + cmd);
    }
    add(
      right,
      "p",
      "口令无法找回。恢复后请重新配对渠道，并在启动前检查定时任务。",
    );
  }
}
async function previewOutbound(tab, path, v) {
  const p = await api(path, v);
  modal("确认发送 · " + providers[p.channel]);
  const box = card(panel, "收件人 · " + p.to, p.subject);
  add(box, "div", p.body, "outgoing");
  add(box, "p", "请检查收件人和正文。60 秒后确认失效。");
  for (const accept of [false, true])
    action(
      box,
      accept ? "确认发送" : "取消发送",
      async () => {
        for (const b of box.querySelectorAll("button")) b.disabled = true;
        await api("outbound", { token: p.token, accept });
        if (box.isConnected)
          await extensions(tab, accept ? "已发送" : "已取消，未发送");
      },
      accept,
    );
}
