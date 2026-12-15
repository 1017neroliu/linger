// 本机形象编辑卡不写入模型上下文，确认后复用头像库与加密备份。
const portrait = (() => {
  const rail = $("#rail"),
    orb = $("#orb"),
    box = $("#dresser"),
    scene = $("#scene"),
    small = matchMedia("(max-width: 1060px)");
  const pack = costumePack,
    defaultLook = pack.winterLook;
  let info,
    draftLook,
    staged,
    lastNotice,
    remote = "idle",
    tool = "",
    speech = "",
    disconnected = false;
  const base64 = (png) => "data:image/png;base64," + png;
  function draw() {
    if (!info) return;
    const { profile: p, pictures, costumes } = info,
      recipe = costumes[p.avatar];
    snowPortrait.mount(!recipe, p.stage);
    if (recipe) $("#actor").innerHTML = pack.draw(recipe);
    liveActor.mount(p);
    $("#actorName").textContent = p.name;
    const src = recipe ? pack.avatar(recipe) : snowPortrait.head;
    $("#orb img").src = src;
    $("#face").replaceChildren();
    add($("#face"), "img", "").src = src;
    document.documentElement.style.setProperty(
      "--assistant-icon",
      `url("${src}")`,
    );
    $(".reactor").classList.add("custom");
    $(".reactor img").src = src;
    $("#undoLook").hidden = p.previous == null;
    scene.style.backgroundColor = p.backdrop.startsWith("#") ? p.backdrop : "";
    scene.style.backgroundImage = pictures[p.backdrop]
      ? `url("${base64(pictures[p.backdrop])}")`
      : p.backdrop
        ? "none"
        : "";
    $("#flakes").hidden = !p.particles;
  }
  function apply(v) {
    info = v;
    draw();
  }
  function dismiss() {
    chatLook.close();
    box.hidden = true;
    box.replaceChildren();
    staged = null;
    draftLook = null;
  }
  async function select(picture, stage) {
    if (stage && info.profile.look_revision == null)
      throw Error("服务正在升级，请稍后刷新再试");
    applyIdentity(
      await api("profile/look", {
        expected: info.profile.avatar,
        revision: info.profile.look_revision ?? 0,
        picture,
        stage,
      }),
    );
    dismiss();
    if (!small.matches) expand(true);
  }
  function show(first = false) {
    if (chatLook.opened()) dismiss();
    if (!info) return;
    if (dialog.open) dialog.close();
    if (small.matches) expand(false);
    if (!box.hidden) {
      $("#lookText")?.focus();
      return;
    }
    box.hidden = false;
    box.dataset.author = info.profile.name;
    draftLook = info.costumes[info.profile.avatar] || defaultLook();
    const heading = add(box, "div", "", "lookHeading");
    add(
      heading,
      "strong",
      first ? "想给我挑个新形象吗？" : "我们来试试新造型吧",
    );
    const mode = add(heading, "small", "组装模式 · 本机");
    add(
      box,
      "p",
      "默认形象为灵儿 v1.1。点聊天框的「定制形象」可换配色和动作，以下选项可切换到分层组装模式。",
    );
    const options = add(box, "div", "", "styleChoices");
    const preview = add(box, "div", "", "candidate");
    const note = add(
      box,
      "small",
      info.pictures[info.profile.avatar] && !info.costumes[info.profile.avatar]
        ? "旧图片已保留，当前使用灵儿 v1.1。上传参考图只为组装模式取色。"
        : "",
    );
    note.role = "status";
    const form = add(box, "form", "");
    const field = add(form, "input", "");
    field.id = "lookText";
    field.placeholder = "大眼睛、白皮肤、仙气斗篷、粉蓝发饰";
    field.maxLength = 240;
    field.ariaLabel = "描述形象或修改细节";
    const tryOn = add(form, "button", "预览");
    const buttons = add(box, "div", "", "lookButtons");
    const save = action(
      buttons,
      "确认应用",
      async () => {
        save.disabled = true;
        try {
          const candidate = staged;
          const pic = {
            png: await pack.png(candidate.costume),
            costume: candidate.costume,
          };
          if (candidate === staged) await select(pic);
        } catch (e) {
          note.textContent = e.message;
          save.disabled = false;
        }
      },
      true,
    );
    save.hidden = true;
    function display(c) {
      staged = { costume: c };
      preview.replaceChildren();
      save.hidden = false;
      save.disabled = false;
      {
        draftLook = c;
        preview.innerHTML = pack.draw(c, "preview");
        const desc = add(preview, "div", "");
        add(desc, "strong", pack.styles[c.style]);
        add(
          desc,
          "p",
          `眼睛 ${c.eyes + 1}/5 · ${{ pale: "白皙", peach: "自然", tan: "小麦", brown: "深色" }[c.skin]}肤色`,
        );
        add(
          desc,
          "p",
          `${c.length === "long" ? "长发" : "短发"} · ${{ winter: "冬日斗篷", mist: "仙气斗篷", plain: "轻装" }[c.cape]} · ${{ none: "无发饰", bow: "蝴蝶结", flower: "花饰", star: "星星" }[c.accessory]}`,
        );
        for (const [part, key] of [
          ["发色", "hair"],
          ["服装", "cloth"],
          ["发饰", "trim"],
        ]) {
          const dot = add(desc, "i", "");
          dot.title = part + " " + c[key];
          dot.style.backgroundColor = c[key];
        }
      }
      note.textContent =
        "可以继续说「眼睛再大一点」「换成冬日斗篷」或「银色长发」。";
      field.value = "";
      tryOn.textContent = "再调整";
      scroll();
    }
    for (const [id, label] of Object.entries(pack.styles))
      action(options, label, () => {
        mode.textContent = "组装模式 · 本机";
        display(pack.preset(id));
      });
    form.onsubmit = (e) => {
      e.preventDefault();
      const text = field.value.trim();
      if (!text) return;
      const next = pack.revise(draftLook, text);
      if (
        JSON.stringify(next) === JSON.stringify(draftLook) &&
        !Object.values(pack.styles).some((v) => text.includes(v))
      ) {
        note.textContent =
          "没有识别到新的变化。可以换长短发、发色、发饰、肤色、眼睛大小或斗篷，部分部件已有限值。";
        scroll();
        return;
      }
      mode.textContent = "组装模式 · 本机";
      display(next);
    };
    const upload = add(box, "input", "");
    upload.type = "file";
    upload.accept = "image/png,image/jpeg,image/webp";
    upload.hidden = true;
    action(buttons, "上传参考图取色", () => upload.click());
    upload.onchange = async () => {
      if (upload.files.length) {
        try {
          const png = await resizePicture(upload.files[0]);
          mode.textContent = "组装模式 · 参考图取色";
          display(await pack.palette(png, draftLook));
        } catch (e) {
          note.textContent = e.message;
        }
      }
    };
    // 仅受信的本地插件能注册。显式选择并确认后只传当前描述。
    if (typeof window.lingerImagePlugin?.generate === "function") {
      const plugin = window.lingerImagePlugin;
      const button = action(buttons, "生成参考配色", async () => {
        const text = field.value.trim();
        if (
          !text ||
          !confirm(
            `将当前描述交给 ${plugin.name} 生成图片，可能联网并产生费用。继续吗？`,
          )
        )
          return;
        button.disabled = true;
        try {
          const png = await resizePicture(await plugin.generate(text));
          if (button.isConnected) {
            mode.textContent = "组装模式 · 插件取色";
            display(await pack.palette(png, draftLook));
          }
        } catch {
          note.textContent = "插件没有返回可用图片，请重试或选择预置风格。";
        } finally {
          button.disabled = false;
        }
      });
    }
    action(buttons, first ? "先用默认形象" : "取消", async () => {
      if (first) {
        await api("profile/skip", {});
        info.profile.welcomed = true;
      }
      dismiss();
    });
    if (!first) field.focus();
    scroll();
  }
  function command(text) {
    if (!box.hidden && staged && !chatLook.opened()) {
      if (/^(确认应用|确认|就这样|应用|保存形象)$/.test(text)) {
        $("#dresser .primary").click();
        return true;
      }
      if (/^(取消|不改了|算了)$/.test(text)) {
        dismiss();
        return true;
      }
      if (
        !text.startsWith("/") &&
        text.length < 80 &&
        /发型|长发|短发|衣服|裙子|斗篷|发饰|眼睛|肤色|蝴蝶结|发簪/.test(text) &&
        !/[?？]|怎么|为什么|教程/.test(text)
      )
        return assemble(text);
    }
    if (chatLook.command(text)) return true;
    const cmd = text.match(
      /^\/?(?:定制形象|修改形象|换形象|换头像|改形象)[：:，,\s]*(.*)$/s,
    );
    if (
      !info ||
      (!cmd &&
        !/^(?:眼睛再?[大小](?:一?点)?|换(?:成|上)?(?:冬日|冬季|仙气|毛绒)斗篷|(?:大眼睛|白皮肤)[、，,].{1,80})[！。]?$/.test(
          text,
        ))
    )
      return false;
    return assemble(cmd ? cmd[1] : text);
  }
  function assemble(text) {
    show();
    const field = $("#lookText");
    field.value = text;
    if (field.value) field.form.requestSubmit();
    return true;
  }
  function settings(root, p, pics) {
    add(root, "h3", "背景与动效");
    const check = (label, on) => {
      const l = add(root, "label", ""),
        b = add(l, "input", "");
      b.type = "checkbox";
      b.checked = on;
      l.append(" " + label);
      return b;
    };
    const reduced = check("减弱动效（静态姿势）", p.reduced),
      particles = check("落雪粒子", p.particles);
    const tracking = check("视线跟随指针", p.tracking),
      reactions = check("根据我发出的文字调整表情", p.reactions);
    add(
      root,
      "p",
      "我的头像第一项是灵儿 v1.1，按实时状态切换九种姿势。视线跟随、五官表情与语音口型仅用于分层组装形象。",
    );
    const mode = field(
      root,
      "场景背景",
      "sceneType",
      p.backdrop.startsWith("#") ? "color" : p.backdrop ? "image" : "auto",
      [
        ["auto", "跟随主题"],
        ["color", "自选颜色"],
        ["image", "上传背景图片"],
      ],
    );
    const color = field(
      root,
      "背景颜色",
      "sceneColor",
      p.backdrop.startsWith("#") ? p.backdrop : "#39465a",
      "color",
    );
    const image = field(
      root,
      "背景图片 · 也会保存到头像库",
      "scenePicture",
      "",
      "file",
      false,
    );
    image.accept = "image/png,image/jpeg,image/webp";
    mode.onchange = () => {
      color.parentElement.hidden = mode.value !== "color";
      image.parentElement.hidden = mode.value !== "image";
    };
    mode.onchange();
    action(root, "用描述定制形象", () => show());
    return async () => {
      let backdrop = mode.value === "color" ? color.value : "";
      if (mode.value === "image") {
        backdrop = p.backdrop;
        if (image.files.length)
          backdrop = await api("pictures", {
            png: await resizePicture(image.files[0]),
          });
        else if (!pics[backdrop]) throw Error("请选择背景图片");
      }
      return {
        backdrop,
        tracking: tracking.checked,
        reactions: reactions.checked,
        reduced: reduced.checked,
        particles: particles.checked,
      };
    };
  }
  const verbs = {
    browse: "正在浏览网页",
    search: "正在查资料",
    fetch: "正在读取网页",
    read: "正在读文件",
    recall: "正在查记忆",
    write: "正在写文件",
    remember: "正在记笔记",
    agent: "后台分析中",
    curate: "正在整理记忆",
    watch: "正在巡检",
    reminder: "正在送达提醒",
  };
  function mood(state, key = "") {
    if (!key && remote === state) key = tool;
    const label =
      (["working", "background"].includes(state) && verbs[key]) ||
      states[state];
    for (const el of [rail, orb]) el.dataset.state = state;
    snowPortrait.update();
    $("#activity").textContent = label;
    const symbols = {
      waiting: '<circle cx="12" cy="12" r="9"/><path d="M8 12l3 3 5-6"/>',
      notifying:
        '<path d="M5 16q2-2 2-6a5 5 0 0110 0q0 4 2 6zM10 19q2 2 4 0"/>',
      web: '<circle cx="12" cy="12" r="9"/><ellipse cx="12" cy="12" rx="4" ry="9"/><path d="M3 12h18"/>',
      write: '<path d="M4 20l1-5L17 3l4 4L9 19zM14 6l4 4"/>',
      research: '<circle cx="10" cy="10" r="6"/><path d="M14 14l6 6"/>',
      thinking: '<circle cx="14" cy="9" r="6"/><circle cx="6" cy="18" r="2"/>',
      error: '<path d="M6 6l12 12M6 18L18 6"/>',
      done: '<path d="M12 3Q13 11 21 12Q13 13 12 21Q11 13 3 12Q11 11 12 3Z"/>',
      typing: '<path d="M4 7h16v11H4zM8 10h1m3 0h1m3 0h1m-8 4h6"/>',
      listening: '<path d="M4 10v4m4-8v12m4-15v18m4-15v12m4-8v4"/>',
    };
    const category = ["write", "remember", "artifact"].includes(key)
      ? "write"
      : ["browse", "fetch"].includes(key)
        ? "web"
        : "research";
    rail.dataset.tool = category;
    const symbol =
      symbols[
        {
          working: category,
          background: category,
          offline: "error",
          speaking: "listening",
        }[state] || state
      ];
    const icon = (path) =>
      path
        ? `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round">${path}</svg>`
        : "";
    $("#signal").innerHTML = icon(
      ["working", "background", "waiting", "notifying", "thinking"].includes(
        state,
      )
        ? symbol
        : null,
    );
    $("#orb span").innerHTML = icon(
      symbol || (orb.classList.contains("unread") ? symbols.notifying : null),
    );
    if (state === "done") liveActor.celebrate();
    orb.title = label + " · 展开伙伴信息栏";
  }
  function occupied() {
    return !!speech || remote !== "idle";
  }
  function settle() {
    setMood(
      remote === "waiting"
        ? remote
        : speech || (disconnected ? "offline" : remote),
      tool,
    );
  }
  function voice(value) {
    speech = value;
    settle();
  }
  function pulse(length) {
    liveActor.pulse(length);
    if (rail.dataset.state !== "typing" && !speech && remote !== "waiting")
      setMood("typing");
  }
  function connect() {
    const socket = new WebSocket(`ws://${location.host}/api/presence`);
    socket.onmessage = (e) => {
      const event = JSON.parse(e.data);
      disconnected = false;
      if (event.state === "delivery") {
        updates();
        return;
      }
      tool = event.tool;
      if (event.state === "typing" && !controller && !speech)
        liveActor.pulse(1);
      const end = ["error", "done"].includes(event.state);
      remote = end ? "idle" : event.state;
      if (speech && remote !== "waiting") return;
      if (controller && (end || remote === "idle" || remote === "background"))
        return;
      if (
        !controller &&
        remote === "idle" &&
        !end &&
        ["done", "error", "notifying"].includes(rail.dataset.state)
      )
        return;
      setMood(event.state, tool);
    };
    socket.onclose = () => {
      remote = "idle";
      disconnected = true;
      if (!controller) settle();
      setTimeout(connect, 3000);
    };
  }
  function delivery(row) {
    lastNotice = row;
    $("#inboxHint").textContent =
      "查看提醒 · " + row.content.split("\n")[0].slice(0, 36);
  }
  function notice() {
    orb.classList.add("unread");
    $("#inboxHint").hidden = false;
  }
  $("#inboxHint").onclick = () => {
    if (controller) return;
    orb.classList.remove("unread");
    if (["idle", "rest"].includes(orb.dataset.state))
      $("#orb span").replaceChildren();
    $("#inboxHint").hidden = true;
    if (small.matches) expand(false);
    if (lastNotice?.sid === sid) scroll();
    else if (lastNotice?.sid && !input.value.trim())
      openSession(lastNotice.sid);
    else $("#jobs").click();
  };
  const storage = "linger.rail.",
    spot = "linger.orb";
  let side = "right",
    ratio = 0.64;
  function dock() {
    const top = $("header").getBoundingClientRect().bottom + 6,
      bottom = $(".bottom").getBoundingClientRect().top - 60;
    orb.style.left =
      side === "left" ? "8px" : Math.max(0, innerWidth - 60) + "px";
    orb.style.top =
      Math.max(2, Math.min(bottom, top + ratio * (bottom - top))) + "px";
  }
  function expand(open, persist = true) {
    if (persist)
      localStorage.setItem(storage + small.matches, open ? "1" : "0");
    rail.inert = !open;
    rail.classList.toggle("shown", open);
    orb.hidden = open;
    if (!open) dock();
  }
  function restore() {
    const value = localStorage.getItem(storage + small.matches);
    expand(value === null ? !small.matches : value === "1", false);
  }
  $("#fold").onclick = () => {
    expand(false);
    orb.focus({ preventScroll: true });
  };
  $("#dress").onclick = () => show();
  $("#motion").onclick = () => personal();
  $("#undoLook").onclick = () => select();
  let drag,
    moved = false;
  orb.onpointerdown = (e) => {
    if (!e.isPrimary || e.button !== 0) return;
    moved = false;
    drag = { x: e.clientX, y: e.clientY };
    orb.setPointerCapture(e.pointerId);
  };
  orb.onpointermove = (e) => {
    if (!drag || !e.isPrimary) return;
    if (!moved && Math.hypot(e.clientX - drag.x, e.clientY - drag.y) < 6)
      return;
    moved = true;
    orb.classList.add("drag");
    side = e.clientX < innerWidth / 2 ? "left" : "right";
    const top = $("header").getBoundingClientRect().bottom + 6,
      bottom = $(".bottom").getBoundingClientRect().top - 60;
    ratio = Math.max(
      0,
      Math.min(1, (e.clientY - 26 - top) / Math.max(1, bottom - top)),
    );
    dock();
    orb.style.left =
      Math.min(innerWidth - 52, Math.max(0, e.clientX - 26)) + "px";
  };
  orb.onpointerup = orb.onpointercancel = () => {
    drag = null;
    orb.classList.remove("drag");
    dock();
    if (moved) localStorage.setItem(spot, JSON.stringify([side, ratio]));
  };
  orb.onclick = (e) => {
    if (!e.detail || !moved) {
      expand(true);
      $("#fold").focus({ preventScroll: true });
    }
    moved = false;
  };
  function start(v) {
    try {
      const pos = JSON.parse(localStorage.getItem(spot));
      if (pos && Number.isFinite(pos[1])) [side, ratio] = pos;
    } catch {}
    document.addEventListener("keydown", (e) => {
      if (e.key === "Escape" && small.matches && !rail.inert && !dialog.open)
        expand(false);
    });
    small.addEventListener("change", restore);
    window.addEventListener("resize", dock);
    new ResizeObserver(dock).observe($(".bottom"));
    restore();
    connect();

    if (!v.profile.avatar && !v.profile.welcomed && !sid && !controller)
      show(true);
  }
  return {
    apply,
    profile: () => info?.profile,
    select,
    start,
    settings,
    command,
    assemble,
    dismiss,
    mood,
    delivery,
    notice,
    occupied,
    voicing: () => !!speech,
    settle,
    voice,
    pulse,
  };
})();
