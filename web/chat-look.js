// 形象任务与聊天记录隔离。上传素材仅在本机解码，在线请求须由用户确认。
const chatLook = (() => {
  const box = $("#dresser"),
    trigger = $("#chatLook"),
    source = "data:image/png;base64,";
  const slots = {
    idle: "空闲 · 主图",
    thinking: "思考",
    working: "工作",
    waiting: "等待",
    error: "出错",
    done: "完成",
  };
  const names = {
    subject: "主体",
    hair: "发型",
    clothing: "服装",
    palette: "配色",
    style: "风格",
    accessories: "配饰",
    details: "细节",
    background: "背景",
  };
  let view,
    submitting = false,
    watching = false;
  const usage = (c) =>
    `今日估算 ${c.used.toFixed(1)} / ${c.limit.toLocaleString("en-US")} Neurons（用量单位） · 世界时零点重置，仅统计本机请求，其他应用用量以 Cloudflare 为准`;
  const models = { klein: "FLUX.2 klein 4B", schnell: "FLUX.1 schnell" };
  const guidance = {
    klein: "默认 · 速度较慢，较能遵循细节，支持参考图。",
    schnell: "速度快，发色、服装和配饰可能偏离描述，不支持参考图。",
  };
  async function settings(origin = "settings", preferred) {
    modal("生图设置 · Cloudflare / Muse", "settings/images");
    if (origin === "settings" && view) origin = "customize";
    const back = () => {
      if (origin === "customize") {
        dialog.close();
        if (!view) begin();
        else scroll();
      } else if (origin === "profile") personal();
      else if (origin === "models" || origin === "technical")
        openModels(origin === "technical");
      else modal("设置");
    };
    $("#up").onclick = back;
    const root = add(panel, "div", "", "imageSettings");
    let c = await api("character/settings");
    if (!root.isConnected) return;
    const supported = Object.hasOwn(models, c.model);
    function secretField(label, name, value, placeholder) {
      const row = add(root, "div", "", "secretField");
      const input = field(row, label, name, value, "password", false);
      input.id = name;
      input.autocomplete = "new-password";
      input.placeholder = placeholder;
      input.parentElement.htmlFor = name;
      const toggle = action(row, "查看", () => mask(input.type === "text"));
      function mask(hidden = true) {
        input.type = hidden ? "password" : "text";
        toggle.textContent = hidden ? "查看" : "隐藏";
        toggle.ariaLabel =
          toggle.textContent +
          (name === "cfAccount" ? "账户编号" : "新输入的密钥");
        toggle.setAttribute("aria-pressed", String(!hidden));
        toggle.disabled = !input.value;
      }
      input.oninput = () => {
        toggle.disabled = !input.value;
      };
      mask();
      return [input, mask];
    }
    const service = field(
      root,
      "生图服务（保存后启用）",
      "imageService",
      (c.provider && preferred) || c.provider || "cloudflare",
      [
        ["cloudflare", "Cloudflare · FLUX"],
        ["muse", "Meta · Muse Image 1.0"],
      ],
    );
    service.disabled = !c.provider;
    const cf = add(root, "div", "");
    const muse = add(root, "div", "");
    const [museKey, maskMuse] = secretField(
      "Meta Model API Key",
      "museKey",
      "",
      "填写在 dev.meta.ai 申请的密钥",
    );
    muse.append(museKey.closest(".secretField"));
    add(
      muse,
      "p",
      "Muse Image 1.0 支持文字生成、参考图修改和姿态生成。按每张约 $0.01 估算，实际费用以 Meta 账单为准。",
    );
    add(
      muse,
      "small",
      "使用独立的 Meta API 密钥。保存后加密存放在本机，备份不包含密钥。保存只检查格式，不发起生图请求。",
    );
    const [account, maskAccount] = secretField(
      "账户编号（Account ID）",
      "cfAccount",
      c.account,
      "填写 32 位账户编号",
    );
    const [token, maskToken] = secretField(
      "服务密钥（Token）",
      "cfToken",
      "",
      "填写具有生图权限的密钥",
    );
    cf.append(account.closest(".secretField"), token.closest(".secretField"));
    account.maxLength = 32;
    const model = field(
      cf,
      "生图模型（从空白生成）",
      "cfModel",
      supported ? c.model : "klein",
      Object.entries(models).map(([id, name]) => [
        id,
        `${name} · ${guidance[id]}`,
      ]),
    );
    const modelHelp = add(cf, "p", "");
    modelHelp.role = "status";
    model.onchange = () => (modelHelp.textContent = guidance[model.value]);
    add(
      cf,
      "p",
      "参考图修改和姿态变体使用支持参考图的 FLUX.2 klein 4B。从空白生成时，若 Klein 暂时不可用，会尝试 FLUX.1 schnell。",
    );
    add(
      cf,
      "small",
      "密钥加密保存在本机，不包含在导出文件中。保存只检查格式，首次调用时验证权限。",
    );
    const note = add(root, "p", usage(c));
    note.role = "status";
    const saveButton = action(root, "保存生图设置", () => save(false), true);
    const clear = action(root, "清除配置", () => save(true));
    function paint(info) {
      c = info;
      account.value = info.account;
      maskAccount();
      model.value = Object.hasOwn(models, info.model) ? info.model : "klein";
      model.onchange();
      token.value = museKey.value = "";
      maskToken();
      maskMuse();
      token.placeholder = info.cloudflare_configured
        ? "已加密保存 · 留空保留原密钥"
        : "填写具有 Workers AI 权限的密钥";
      museKey.placeholder = info.muse_configured
        ? "已加密保存 · 留空保留原密钥"
        : "填写在 dev.meta.ai 申请的密钥";
      service.onchange();
    }
    service.onchange = () => {
      const meta = service.value === "muse";
      cf.hidden = meta;
      muse.hidden = !meta;
      maskToken();
      maskAccount();
      maskMuse();
      clear.disabled = !(meta ? c.muse_configured : c.cloudflare_configured);
      clear.title = clear.disabled ? "当前没有已保存的配置" : "";
      note.textContent =
        (service.value === c.provider ? "当前服务 · " : "保存后切换 · ") +
        (meta ? "Meta Muse Image" : usage(c));
    };
    paint(c);
    if (!supported) {
      note.textContent =
        "当前服务版本不支持模型选择。请重启本机服务后刷新此页，原有配置不会被修改。";
      model.disabled = saveButton.disabled = clear.disabled = true;
    }
    async function save(forget) {
      if (saveButton.disabled) return;
      const provider = service.value,
        meta = provider === "muse",
        name = meta ? "Meta Muse" : "Cloudflare";
      if (
        forget &&
        !(await confirmChange(
          `清除 ${name} 生图配置`,
          `本机保存的 ${name} ${meta ? "密钥" : "账户编号、密钥和模型选择"}将被永久删除。另一服务和已保存的形象不受影响，重新填写前无法使用此服务。`,
          "确认清除",
        ))
      )
        return;
      const body = forget
        ? { provider, forget: true }
        : meta
          ? { provider, token: museKey.value.trim() }
          : {
              provider,
              account: account.value.trim(),
              token: token.value.trim(),
              model: model.value,
            };
      saveButton.disabled = clear.disabled = service.disabled = true;
      try {
        const info = await api("character/settings", body);
        if (
          !forget &&
          (info.provider !== provider || (!meta && info.model !== body.model))
        )
          throw Error("生图服务或模型未保存，请更新本机服务并刷新后重试。");
        paint(info);
        note.textContent = forget
          ? `已清除。请重新填写${meta ? " Meta API 密钥" : "账户编号和服务密钥"}后保存。`
          : `已保存，尚未验证权限。当前使用 ${name}。`;
        if (forget) (meta ? museKey : account).focus();
        if (view) refreshSettings(view, info);
      } catch (e) {
        note.textContent = friendlyError(e.message);
      } finally {
        saveButton.disabled = service.disabled = false;
        clear.disabled = !(meta ? c.muse_configured : c.cloudflare_configured);
      }
    }
    action(
      root,
      origin === "customize"
        ? "返回定制"
        : origin === "profile"
          ? "返回形象设置"
          : origin === "settings"
            ? "返回设置"
            : "返回模型设置",
      back,
    );
  }
  function close() {
    if (view) clearTimeout(view.timer);
    view = null;
    trigger.setAttribute("aria-pressed", "false");
    box.classList.remove("chat-fitting");
  }
  function refreshSettings(s, c) {
    if (c.configured && !Object.hasOwn(models, c.model)) {
      s.config = { ...c, configured: false };
      s.cost.textContent = "当前服务版本不支持模型选择，请重启服务后刷新。";
      s.go.disabled = true;
      return;
    }
    const meta = c.provider === "muse";
    if (!c.configured || (s.config && c.provider !== s.config.provider)) {
      if (s.online && !s.busy) {
        s.note.textContent = "";
        s.options.hidden = true;
        s.edit.hidden = true;
        s.tiles.replaceChildren();
        s.selected = s.candidate = null;
        s.apply.disabled = true;
      }
      s.savedOnline = null;
    }
    if (
      meta &&
      s.config?.provider !== "muse" &&
      !s.candidate &&
      sessionStorage.getItem("linger.fresh") !== "0"
    )
      s.fresh.checked = true;
    if (
      !meta &&
      c.model === "schnell" &&
      s.config?.model !== c.model &&
      !s.candidate &&
      sessionStorage.getItem("linger.fresh") !== "0"
    )
      s.fresh.checked = true;
    s.config = c;
    estimate(s);
    const name = meta ? "Muse Image" : "Cloudflare";
    s.cloud.textContent = c.configured
      ? `在线生图 · ${name}`
      : "在线生图 · 未配置";
    s.settings.textContent = `设置 ${name}`;
    s.alternate.textContent = meta ? "切换到 Cloudflare" : "切换到 Muse";
    s.cost.textContent = c.configured
      ? meta
        ? "Meta · Muse Image 1.0 · 约 $0.01 / 张，以 Meta 账单为准"
        : usage(c)
      : `未配置 ${name}。请先设置密钥，或直接上传素材。`;
    s.go.disabled = !c.configured || s.busy;
    s.go.title = !c.configured ? "请先填写生图设置" : "";
    s.poseNote.textContent = meta
      ? " 确认时将选定主图的参考副本发送给 Meta，生成五张姿态，另计约 $0.05。"
      : " 确认时授权发送选定主图和档案，由 FLUX.2 klein 4B 生成五张姿态，约 548 Neurons（用量单位），可能计费。完成前使用动效模拟。";
  }
  function estimate(s) {
    const canEdit = !!(s.candidate || s.reference);
    s.fresh.parentElement.hidden = !canEdit;
    if (!canEdit) s.fresh.checked = true;
    const target = s.candidate ? `方案 ${s.candidate.index + 1}` : "当前主图";
    s.modeHelp.textContent = !canEdit
      ? "当前从空白生成，仅发送描述。可先在「上传素材包」应用主图，或选中候选后点「继续修改选中的候选」使用参考图。"
      : `勾选时只用文字生成。取消勾选将发送${target}的参考副本和档案，保留未指定的特征。`;
    if (!s.config?.configured) {
      s.estimate.textContent = "";
      return;
    }
    if (s.config.provider === "muse") {
      if (canEdit)
        s.modeHelp.textContent = `勾选时只发送文字。取消勾选将同时发送${target}的参考副本。`;
      s.estimate.textContent = `提交后将描述${s.fresh.checked ? "" : "及参考图"}发送给 Meta Muse Image 1.0 生成两张候选，约 $0.02。不会调用 Cloudflare，请自行核对细节。`;
      return;
    }
    const fast = s.config.model === "schnell" && s.fresh.checked;
    s.estimate.textContent = `${!s.fresh.checked && s.config.model === "schnell" ? "FLUX.1 schnell 不支持参考图。本次改用支持参考图的模型。" : ""}提交即授权 Cloudflare 云端生图服务整理档案，并用 ${models[fast ? "schnell" : "klein"]} 生成两张候选。仅绘图约 ${fast ? "115.2" : "208–220"} Neurons（用量单位），档案及降级另计，可能计费。${s.fresh.checked ? "将两张候选缩略图和原描述交给 Cloudflare 上的 Gemma 视觉自检，另估 60 Neurons。发现偏差只提示，不自动重画。" : ""}`;
  }
  function busy(s, on) {
    s.busy = on;
    s.go.textContent = on ? "生成中…" : "生成两张候选";
    s.go.setAttribute("aria-busy", String(on));
    s.go.disabled = on || !s.config?.configured;
    s.cancel.hidden = !on;
    s.form.inert = on;
    s.tiles.inert = on;
    if (on) s.edit.hidden = true;
    s.apply.disabled = on || !s.selected;
    s.upload.disabled = on;
    s.cloud.disabled = on;
  }
  function switchTab(s, online) {
    if (s.busy || s.online === online) return;
    if (s.online) {
      s.savedOnline = {
        nodes: [...s.tiles.childNodes],
        note: s.note.textContent,
        selected: s.selected,
        candidate: s.candidate,
        edit: s.edit.hidden,
        options: s.options.hidden,
        fresh: s.fresh.checked,
      };
    }
    mode(s, online);
    if (online && s.savedOnline) {
      const saved = s.savedOnline;
      s.tiles.replaceChildren(...saved.nodes);
      s.note.textContent = saved.note;
      s.selected = saved.selected;
      s.candidate = saved.candidate;
      s.edit.hidden = saved.edit;
      s.options.hidden = saved.options;
      s.fresh.checked = saved.fresh;
      s.apply.disabled = !s.selected;
      s.savedOnline = null;
      estimate(s);
    }
    scroll();
  }
  function mode(s, online) {
    if (!online) s.local.querySelector("input").value = "";
    s.online = online;
    s.cloud.setAttribute("aria-pressed", online);
    s.upload.setAttribute("aria-pressed", !online);
    s.local.hidden = online;
    s.remote.hidden = !online;
    s.tiles.replaceChildren();
    s.selected = null;
    s.candidate = null;
    s.edit.hidden = true;
    estimate(s);
    s.apply.disabled = true;
    s.options.hidden = true;
    s.note.textContent = "";
    scroll();
  }
  function begin(first = false, id) {
    if (controller || !portrait.info()) return false;
    portrait.dismiss();
    if (dialog.open) dialog.close();
    portrait.uncover();
    box.hidden = false;
    box.classList.add("chat-fitting");
    trigger.setAttribute("aria-pressed", "true");
    const s = (view = { first, profile: portrait.profile(), busy: false });
    const header = add(box, "div", "", "lookHeading");
    add(header, "strong", first ? "想给我挑个新形象吗？" : "定制形象");
    action(header, first ? "先用默认形象" : "收起", async () => {
      if (first) {
        await api("profile/skip", {});
        s.profile.welcomed = true;
      }
      if (view === s) portrait.dismiss();
    });
    const tabs = add(box, "div", "", "imageTabs");
    s.upload = action(tabs, "上传素材包", () => switchTab(s, false));
    s.cloud = action(tabs, "在线生图 · 检查配置中", () => switchTab(s, true));
    s.local = add(box, "div", "");
    add(
      s.local,
      "p",
      "单张图用作主图，整套图片可逐张分配姿态。推荐透明底或纯色底，缺少的姿态用主图浮动、倾斜和状态徽标模拟。",
    );
    const files = add(s.local, "input", "");
    files.type = "file";
    files.multiple = true;
    files.id = "poseFiles";
    files.hidden = true;
    files.ariaLabel = "选择素材图片";
    action(s.local, "选择图片", () => files.click(), true);
    add(s.local, "small", " 支持 PNG、JPEG、WebP，一次选择 1–6 张");
    files.accept = "image/png,image/jpeg,image/webp";
    files.onchange = () => upload(s, files);
    s.remote = add(box, "div", "");
    s.cost = add(s.remote, "small", "正在读取配置…", "fitService");
    s.settings = action(s.remote, "设置 Cloudflare", () =>
      settings("customize"),
    );
    s.alternate = action(s.remote, "切换到 Muse", () =>
      settings(
        "customize",
        s.config?.provider === "muse" ? "cloudflare" : "muse",
      ),
    );
    s.form = add(s.remote, "div", "");
    const styles = add(s.form, "div", "", "imageStyles");
    for (const style of ["水彩", "手绘插画", "立体玩偶", "自由描述"])
      action(styles, style, () => {
        s.text.value = style === "自由描述" ? "" : style + "，" + s.text.value;
        s.text.oninput();
        s.text.focus();
      });
    s.text = add(s.form, "textarea", "");
    s.text.id = "lookText";
    s.text.rows = 2;
    s.text.maxLength = 1200;
    s.text.placeholder = "描述你想要的角色，或只说要修改的部分";
    const draftKey = `linger.imageDescription.${sid}`;
    s.draftKey = draftKey;
    s.text.value = sessionStorage.getItem(draftKey) || "";
    s.text.oninput = () => sessionStorage.setItem(draftKey, s.text.value);
    const ref = add(s.form, "label", "");
    s.fresh = add(ref, "input", "");
    s.fresh.type = "checkbox";
    s.reference = !!portrait.info().active_pack?.reference;
    s.fresh.checked =
      !s.reference || sessionStorage.getItem("linger.fresh") === "1";
    s.fresh.onchange = () => {
      sessionStorage.setItem("linger.fresh", s.fresh.checked ? "1" : "0");
      estimate(s);
      if (s.candidate)
        s.note.textContent = s.fresh.checked
          ? "将从空白开始，不发送候选参考图。"
          : "将使用选中候选作为参考图。";
    };
    ref.append(" 从空白开始");
    s.modeHelp = add(s.form, "small", "", "generationMode");
    s.estimate = add(s.form, "p", "");
    estimate(s);
    s.go = action(s.form, "生成两张候选", () => submit(s), true);
    s.go.classList.add("imageSubmit");
    s.go.disabled = true;
    s.edit = action(s.form, "继续修改选中的候选", () => {
      s.candidate = s.selected;
      s.note.textContent = `下一次提交将发送方案 ${s.candidate.index + 1} 的参考图、档案与修改要求。勾选从空白开始可取消引用。`;
      s.fresh.checked = false;
      estimate(s);
      s.text.value = "";
      s.text.focus();
      s.text.oninput();
    });
    s.note = add(box, "div", "", "fitNote");
    s.note.id = "fitNote";
    s.note.role = "status";
    s.tiles = add(box, "div", "", "imageTiles");
    s.options = add(box, "label", "");
    s.poses = add(s.options, "input", "");
    s.poses.type = "checkbox";
    s.poses.checked = true;
    s.poseNote = add(s.options, "span", "");
    const controls = add(box, "div", "", "lookButtons");
    s.apply = action(controls, "确认应用", () => apply(s), true);
    s.cancel = action(controls, "取消生成", () => cancel(s));
    s.cancel.hidden = true;
    mode(s, true);
    api("character/settings")
      .then(async (c) => {
        if (view !== s) return;
        refreshSettings(s, c);
        if (!s.config.configured) return;
        if (id) return track(s, id);
        const row = await api("character/latest");
        if (view !== s || !s.config.configured || s.busy || !row) return;
        if (
          ["running", "queued"].includes(row.status) ||
          (s.online &&
            !s.text.value &&
            row.id !== localStorage.getItem("linger.dismissedTask"))
        )
          track(s, row.id);
      })
      .catch((e) => (s.cost.textContent = friendlyError(e.message)));
    return true;
  }
  async function upload(s, input) {
    const files = Array.from(input.files);
    if (!files.length) return;
    s.tiles.replaceChildren();
    s.apply.disabled = true;
    s.selected = null;
    if (files.length > 6) {
      s.note.textContent = "请一次选择 1–6 张图片";
      return;
    }
    const choices = [],
      epoch = (s.epoch = (s.epoch || 0) + 1);
    function check() {
      const set = {};
      for (const [select, pic] of choices) set[select.value] = pic;
      s.selected =
        set.idle && Object.keys(set).length === files.length ? set : null;
      s.apply.disabled = !s.selected;
      s.note.textContent = s.selected
        ? `已就绪 · ${files.length} 张，本机处理，不联网`
        : "请指定一张主图，且每个状态只分配一张图片";
    }
    try {
      for (const [i, file] of files.entries()) {
        s.note.textContent = `本机裁切 ${i + 1}/${files.length}`;
        if (!["image/png", "image/jpeg", "image/webp"].includes(file.type))
          throw Error("请选择 PNG、JPEG 或 WebP");
        const pic = await portraitImages.fit(file);
        if (view !== s || s.epoch !== epoch || s.online) return;
        const cell = add(s.tiles, "label", "");
        add(cell, "img", "").src = source + pic.png;
        add(cell, "small", `图片 ${i + 1}`);
        const select = add(cell, "select", "");
        for (const [k, name] of Object.entries(slots))
          select.add(new Option(name, k));
        select.selectedIndex = i;
        select.onchange = check;
        choices.push([select, pic]);
      }
      check();
      scroll();
    } catch (e) {
      s.note.textContent = friendlyError(e.message);
    }
  }
  async function submit(s) {
    if (s.busy || submitting) return;
    if (!s.config?.configured) {
      s.note.textContent = "请先设置生图服务或选择上传素材包。";
      return;
    }
    if (!s.text.value.trim()) {
      s.note.textContent = "请填写想要的形象";
      return;
    }
    submitting = true;
    s.selected = null;
    s.tiles.replaceChildren();
    s.options.hidden = true;
    busy(s, true);
    s.cancel.disabled = true;
    s.note.textContent = "正在提交…";
    try {
      const row = await api("character/tasks", {
        text: s.text.value,
        provider: s.config.provider,
        review: s.config.provider !== "muse" && s.fresh.checked,
        avatar: s.fresh.checked || s.candidate ? "" : s.profile.avatar,
        ...(!s.fresh.checked && s.candidate
          ? { candidate_task: s.candidate.task, index: s.candidate.index }
          : {}),
        consent: true,
      });
      sessionStorage.removeItem(s.draftKey);
      sessionStorage.removeItem("linger.fresh");
      if (view === s) track(s, row.id);
    } catch (e) {
      busy(s, false);
      s.note.textContent = friendlyError(e.message);
    } finally {
      submitting = false;
    }
  }
  async function retryTask(id, button, status) {
    if (submitting || button.disabled) return;
    if (controller) {
      status.textContent = "请等待当前对话结束";
      return;
    }
    submitting = true;
    button.disabled = true;
    status.textContent = "正在重新提交…";
    try {
      const row = await api("character/tasks", { retry_of: id, consent: true });
      workspace.close();
      begin(false, row.id);
    } catch (e) {
      status.textContent = friendlyError(e.message);
      button.disabled = false;
    } finally {
      submitting = false;
    }
  }
  async function cancel(s) {
    s.cancel.disabled = true;
    s.note.textContent = "正在停止…";
    try {
      await api(`character/tasks/${s.id}/cancel`, {});
      if (view === s) track(s, s.id);
    } catch (e) {
      s.note.textContent = friendlyError(e.message);
      s.cancel.disabled = false;
    }
  }
  function track(s, id) {
    clearTimeout(s.timer);
    const epoch = (s.epoch = (s.epoch || 0) + 1);
    s.id = id;
    s.loaded = false;
    mode(s, true);
    busy(s, true);
    s.cancel.disabled = false;
    async function poll() {
      if (view !== s || epoch !== s.epoch) return;
      let r;
      try {
        r = await api("character/tasks/" + id);
      } catch (e) {
        if (view !== s || epoch !== s.epoch) return;
        s.note.textContent = friendlyError(e.message) + " · 3 秒后重连";
        s.timer = setTimeout(poll, 3000);
        return;
      }
      if (view !== s || epoch !== s.epoch) return;
      if (
        r.kind === "candidates" &&
        !s.loaded &&
        ["running", "queued"].includes(r.status)
      ) {
        s.loaded = true;
        s.text.value = r.description;
      }
      const prefix = `已等待 ${r.elapsed} 秒 · `;
      if (["running", "queued"].includes(r.status)) {
        s.note.textContent =
          prefix +
          r.stage +
          " · 预计 " +
          (r.kind === "poses" ? "1–4 分钟" : "30–180 秒") +
          "，总时限 4 分钟，收起后继续";
        s.timer = setTimeout(poll, 900);
        return;
      }
      busy(s, false);
      if (r.provider && r.provider !== s.config.provider) {
        s.note.textContent = "请切回生成该候选时使用的服务。";
        return;
      }
      s.note.textContent = r.detail;
      daily.sync();
      api("character/settings").then((c) => refreshSettings(s, c));
      if (r.result?.updated) {
        syncPack(r.result.updated);
        localStorage.setItem("linger.dismissedTask", id);
        return;
      }
      if (r.legacy) s.note.textContent = "历史形象 · 仅供查看";
      if (r.result?.candidates) {
        if (!r.legacy) {
          s.options.hidden = false;
          const fields = Object.keys(r.result.profile)
            .map((k) => names[k])
            .filter(Boolean);
          if (fields.length)
            s.note.textContent += " · 形象档案包含" + fields.join("、");
        }
        r.result.candidates.forEach((pic, i) => {
          if (r.legacy) {
            designArt.surface(add(s.tiles, "div", ""), pic);
            return;
          }
          const b = action(s.tiles, "", () => {
            s.selected = { task: id, index: i };
            if (s.candidate) {
              s.candidate = null;
              s.fresh.checked = !s.reference;
              estimate(s);
              s.note.textContent = "已切换选择，点继续修改可将新候选作为参考。";
            }
            s.edit.hidden = false;
            s.apply.disabled = false;
            for (const el of s.tiles.children)
              el.setAttribute("aria-pressed", el === b);
          });
          add(b, "img", "").src = source + pic.png;
          add(b, "strong", `方案 ${i + 1}`);
          const check = r.result.checks?.[i];
          if (check) add(b, "small", check, "candidateCheck");
        });
      } else if (!r.legacy) {
        const line = add(s.tiles, "div", "");
        add(line, "small", "按原描述和参考主图重试，点击即授权，可能计费。");
        action(line, "重试生成", (e) =>
          retryTask(id, e.currentTarget, s.note),
        ).className = "retryDesign";
      }
      scroll();
    }
    poll();
  }
  async function apply(s) {
    if (s.apply.disabled || !s.selected || s.busy) return;
    s.apply.disabled = true;
    const body = {
      expected: s.profile.avatar,
      revision: s.profile.look_revision,
    };
    if (s.online) Object.assign(body, s.selected, { poses: s.poses.checked });
    else {
      const upload = {
        icon: s.selected.idle.icon,
        reference: s.selected.idle.reference,
      };
      for (const [slot, pic] of Object.entries(s.selected))
        upload[slot] = pic.png;
      body.upload = upload;
    }
    try {
      const result = await api("profile/look", body);
      applyIdentity(result);
      sessionStorage.removeItem("linger.fresh");
      if (s.id) localStorage.setItem("linger.dismissedTask", s.id);
      portrait.dismiss();
      if (result.pose_task) {
        begin(false, result.pose_task);
        monitor();
      }
    } catch (e) {
      s.note.textContent = friendlyError(e.message);
      s.apply.disabled = false;
    }
  }
  async function syncPack(key) {
    if (portrait.profile()?.avatar !== key) return;
    const data = await api("profile");
    if (data.profile.avatar === key && portrait.profile()?.avatar === key)
      applyIdentity(data);
  }
  async function monitor() {
    if (watching) return;
    watching = true;
    try {
      const p = portrait.info()?.active_pack;
      if (
        !p?.id ||
        !Object.keys(p.profile).length ||
        Object.keys(p.frames).length > 1
      )
        return;
      const latest = await api("character/latest?poses_for=" + p.id);
      if (latest?.status === "done") {
        const row = await api("character/tasks/" + latest.id);
        if (row.result?.updated === p.id) await syncPack(p.id);
      }
    } finally {
      watching = false;
    }
  }
  function command(text) {
    if (!text) return false;
    if (view && /^(取消|取消生成|退出)$/.test(text)) {
      if (view.busy) view.cancel.click();
      else portrait.dismiss();
      return true;
    }
    if (view && /^(确认应用|应用)$/.test(text)) {
      view.apply.click();
      return true;
    }
    const explicit =
      /^\/?(?:形象|定制形象|换个?造型|换个?形象|换头像|修改形象)[，,:：\s]*/;
    const natural =
      /(换|改|加|变|戴|穿|去掉|调整|缩小|放大).{0,16}(造型|发型|头发|衣服|服装|外套|头像|形象|帽子|发色|眼睛|裙子|配饰)|(发型|头发|服装|头像|形象|造型).{0,12}(改|换|变|调)/.test(
        text,
      ) && !/(如何|推荐|教程|为什么|怎么办|[?？])/.test(text);
    if (
      !natural &&
      !explicit.test(text) &&
      (!view || view.first || !view.online || view.busy || text.startsWith("/"))
    )
      return false;
    if (!view && !begin()) return false;
    const s = view;
    if (s.busy) {
      s.note.textContent = "任务运行中，请先等待或取消";
      return true;
    }
    if (!s.online) switchTab(s, true);
    s.text.value = text.replace(explicit, "");
    s.text.oninput();
    s.note.textContent = "请核对描述和发送范围，点击生成两张候选。";
    scroll();
    return true;
  }
  trigger.onclick = () => (view ? portrait.dismiss() : begin());
  input.addEventListener("keydown", (e) => {
    if (e.key === "Escape" && view) portrait.dismiss();
  });
  return {
    begin,
    close,
    command,
    retryTask,
    settings,
    monitor,
    slots,
    opened: () => !!view,
  };
})();
