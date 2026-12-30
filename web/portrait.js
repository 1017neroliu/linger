// 本机形象编辑卡不写入模型上下文，确认后复用头像库与加密备份。
const portrait = (() => {
  const rail = $("#rail"),
    orb = $("#orb"),
    box = $("#dresser"),
    scene = $("#scene"),
    small = matchMedia("(max-width: 1060px)");
  const pack = costumePack;
  let info,
    lastNotice,
    remote = "idle",
    tool = "",
    speech = "",
    disconnected = false;
  const base64 = (png) => "data:image/png;base64," + png;
  let actorImage, activeFrames;
  function versionName(key, source = info) {
    if (!key) return "灵儿 v1.1 · 默认形象";
    const ids = [
      ...new Set([
        ...Object.keys(source.packs),
        ...Object.keys(source.costumes).reverse(),
        ...Object.keys(source.pictures),
      ]),
    ];
    return `历史形象 ${ids.indexOf(key) + 1}`;
  }
  function syncMain(src) {
    for (const image of document.querySelectorAll(".reactor img, #orb img, .currentPortrait")) image.src = src;
    $("#topPortrait").src = src;
    $("#face").replaceChildren();
    add($("#face"), "img", "").src = src;
    document.documentElement.style.setProperty(
      "--assistant-icon",
      `url("${src}")`,
    );
  }
  function updatePose() {
    if (!actorImage) return;
    const state = rail.dataset.state || "idle",
      slot =
        {
          typing: "working",
          background: "working",
          offline: "error",
          warming: "thinking",
        }[state] || state;
    const frames = activeFrames;
    const pose = frames[slot] ? slot : "idle";
    if (actorImage.dataset.pose !== pose) {
      actorImage.dataset.pose = pose;
      actorImage.src = base64(frames[pose]);
    }
  }
  function draw() {
    if (!info) return;
    const { profile: p, pictures, costumes } = info,
      recipe = costumes[p.avatar],
      raster =
        info.active_pack?.frames ||
        (!recipe && pictures[p.avatar] ? { idle: pictures[p.avatar] } : null);
    activeFrames = raster;
    actorImage = null;
    snowPortrait.mount(!recipe && !raster, p.stage);
    const custom = designArt.is(recipe);
    $("#orb").classList.toggle("noMotion", custom && !recipe.motion.enabled);
    if (raster) {
      $("#actor").replaceChildren();
      actorImage = add($("#actor"), "img", "", "rasterActor");
      actorImage.alt = p.name;
      actorImage.dataset.pose = "idle";
      actorImage.src = base64(raster.idle);
    } else if (custom) $("#actor").replaceChildren();
    else if (recipe) $("#actor").innerHTML = pack.draw(recipe);
    scene.dataset.background = p.backdrop
      ? "theme"
      : recipe?.background || "theme";
    const actor = $("#actor");
    actor.dataset.style = raster
      ? "raster"
      : custom
        ? "open"
        : recipe?.style || "original";
    actor.dataset.reply = recipe?.reply || "desk";
    actor.dataset.idle = recipe?.idle || "natural";
    snowPortrait.particles(
      recipe?.particle || "snow",
      recipe?.density || "medium",
      p.particles && !custom,
    );
    liveActor.mount({
      ...p,
      pose: recipe,
      raster: !!raster,
      particles: p.particles && recipe?.particle !== "none",
    });
    $("#actorName").textContent = p.name;
    const src = raster
      ? base64(raster.idle)
      : recipe
        ? pack.avatar(recipe)
        : snowPortrait.mainImage();
    $("#previewPoses").hidden = !raster && !!recipe;
    syncMain(src);
    $(".reactor").classList.add("custom");
    $(".railContent").scrollTop = 0;
    $("#undoLook").hidden = p.previous == null;
    scene.style.backgroundColor = p.backdrop.startsWith("#") ? p.backdrop : "";
    scene.style.backgroundImage = pictures[p.backdrop]
      ? `url("${base64(pictures[p.backdrop])}")`
      : p.backdrop
        ? "none"
        : "";
    $("#lookWarning").textContent = raster
      ? (Object.keys(raster).length === 1
          ? "单图 · 状态动效模拟"
          : "姿态图 · 缺失状态使用主图") +
        (!p.animate ||
        p.reduced ||
        matchMedia("(prefers-reduced-motion: reduce)").matches
          ? "，当前已关闭动效"
          : p.tracking
            ? "，浮动与指针倾斜模拟"
            : "，仅浮动，跟随已关闭") +
        "，无独立眨眼和眼球跟随"
      : (info.warnings || [])
          .map((message) => message.replace(/\b[a-f0-9]{12,}\b/gi, "历史版本"))
          .join(" · ");
  }
  function apply(v) {
    info = v;
    draw();
  }
  function dismiss() {
    chatLook.close();
    box.hidden = true;
    box.replaceChildren();
  }
  async function select() {
    applyIdentity(
      await api("profile/look", {
        expected: info.profile.avatar,
        revision: info.profile.look_revision ?? 0,
      }),
    );
    dismiss();
    if (!small.matches) expand(true);
  }
  function show(first = false) {
    return chatLook.begin(first);
  }
  function command(text) {
    return chatLook.command(text);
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
      particles = check("显示场景粒子", p.particles);
    const tracking = check(
        activeFrames || !p.avatar ? "位图跟随指针倾斜（模拟）" : "视线跟随指针",
        p.tracking,
      ),
      reactions = check("根据我发出的文字调整表情", p.reactions);
    if (activeFrames || !p.avatar) reactions.parentElement.hidden = true;
    if (!p.avatar) tracking.parentElement.hidden = true;
    add(root, "p", "位图随指针轻微倾斜，无法独立驱动眼球、眼睑或口型。");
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
    if (!dailyLayout) action(root, "定制形象", () => show());
    if (activeFrames || !info.profile.avatar) action(root, "预览姿态", preview);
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
    rail.dataset.action = ({
      waiting: "confirm", notifying: "notice", thinking: "think",
      speaking: "speak", typing: "reply", rest: "rest", idle: "standby",
    })[state] || (state === "background" && key === "curate" ? "organize" : state);
    updatePose();
    snowPortrait.update();
    liveActor.refresh();
    for (const node of document.querySelectorAll(
      "#activity,#status,#profileState",
    ))
      node.textContent = label;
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
        ? `<svg viewBox="0 0 24 24" fill="none" stroke="currentColor" class="lineIcon" aria-hidden="true">${path}</svg>`
        : "";
    $("#signal").innerHTML = icon(
      ["working", "background", "waiting", "notifying", "thinking"].includes(
        state,
      )
        ? symbol
        : null,
    );
    $("#orb span").innerHTML = icon(
      symbol ||
        (orb.classList.contains("unread")
          ? symbols.notifying
          : '<circle cx="12" cy="12" r="5" fill="currentColor"/>'),
    );
    orb.setAttribute("aria-label", label + " · 展开伙伴信息栏");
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
      if (event.state === "breaking") {
        newsDesk.notify(event);
        return;
      }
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
        ["idle", "background", "typing"].includes(remote) &&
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
    else tasks();
  };
  const storage = "linger.rail.",
    spot = "linger.orb";
  let side = "right",
    ratio = 0.64,
    placed = false;
  function dock() {
    const top = $("header").getBoundingClientRect().bottom + 6,
      bottom = $(".bottom").getBoundingClientRect().top - 60;
    orb.style.left =
      side === "left" ? "16px" : Math.max(0, innerWidth - 68) + "px";
    // 默认停在标题旁，避免遮住手机首页的日程按钮。手动拖放后沿用用户位置。
    const home = dailyLayout && !placed && !$("#intro").hidden;
    orb.style.top = (home ? top : Math.max(2, Math.min(bottom, top + ratio * (bottom - top)))) + "px";
  }
  function expand(open, persist = true) {
    if (persist)
      localStorage.setItem(storage + small.matches, open ? "1" : "0");
    rail.inert = !open;
    rail.classList.toggle("shown", open);
    orb.hidden = open;
    if (!open) dock();
    else {
      $(".railBody").scrollTop = 0;
      $(".railContent").scrollTop = 0;
    }
  }
  function restore() {
    const value = localStorage.getItem(storage + small.matches);
    expand(value === null ? !small.matches : value === "1", false);
  }
  $("#fold").onclick = () => {
    expand(false);
    orb.focus({ preventScroll: true });
  };
  $("#railStop").onclick = () => controller?.abort();
  if (dailyLayout) {
    $(".railTitle span").replaceWith($("#actorName"), $("#activity"));
    const menu = add($(".railDetails"), "details", "", "avatarMenu");
    add(menu, "summary", "头像与形象设置");
    for (const id of ["dress", "motion", "previewPoses", "undoLook"]) menu.append(document.getElementById(id));
    $("#activity").classList.add("stateLabel");
    $("#today").classList.add("taskCard");
  }
  $("#dress").onclick = () => show();
  $("#motion").onclick = () => personal();
  $("#undoLook").onclick = async () => {
    const previous = info.profile.previous;
    if (previous == null) return;
    const revision = info.profile.look_revision;
    if (
      !(await confirmChange(
        "回退上一版",
        `将从「${versionName(info.profile.avatar)}」回退到「${versionName(previous)}」。确认后立即保存，当前版本仍可从历史中选择。`,
        "确认回退",
      ))
    )
      return;
    if (revision !== info.profile.look_revision)
      throw Error("形象已变化，请重新确认");
    return select();
  };
  function preview() {
    const raster = activeFrames;
    const frames = raster || snowPortrait.previewFrames();
    const fromSettings = dialog.open;
    modal("姿态预览", "settings/poses");
    if (fromSettings) $("#up").onclick = () => personal();
    const labels = {
      ...chatLook.slots,
      warming: "伸懒腰",
      glance: "环顾",
      listening: "聆听",
    };
    const slots = Object.keys(labels).filter((k) => frames[k]);
    const src = (key) => (raster ? base64(frames[key]) : frames[key]);
    const current = actorImage?.dataset.pose || snowPortrait.currentPose();
    const image = add(panel, "img", "", "posePreview");
    const caption = add(panel, "p", "");
    caption.role = "status";
    const strip = add(panel, "div", "", "poseStrip");
    function display(index) {
      const slot = slots[index];
      image.src = src(slot);
      image.alt = labels[slot];
      caption.textContent = `正在预览 · ${image.alt}（${index + 1}/${slots.length}）`;
      dialog.scrollTop = 0;
      Array.from(strip.children).forEach((b, i) =>
        b.setAttribute("aria-pressed", String(i === index)),
      );
    }
    slots.forEach((slot, i) => {
      const b = action(strip, labels[slot], () => display(i));
      const thumb = add(b, "img", "");
      thumb.alt = "";
      thumb.src = src(slot);
      if (slot === current) {
        b.setAttribute("aria-current", "true");
        add(b, "small", "打开时的状态");
      }
      b.prepend(thumb);
    });
    display(Math.max(0, slots.indexOf(current)));
    dialog.scrollTop = 0;
    add(
      panel,
      "p",
      "未提供的姿态使用主图。位图只模拟浮动与倾斜，没有独立眨眼或眼球跟随。",
    );
  }
  $("#previewPoses").onclick = preview;
  let drag,
    moved = false;
  orb.querySelector("img").draggable = false;
  orb.ondragstart = () => false;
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
    moved = placed = true;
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
      if (pos && Number.isFinite(pos[1])) {
        [side, ratio] = pos;
        placed = true;
      }
    } catch {}
    small.addEventListener("change", restore);
    window.addEventListener("resize", dock);
    const observer = new ResizeObserver(dock);
    observer.observe($(".bottom"));
    observer.observe($("#intro"));
    restore();
    connect();

    if (
      !v.profile.avatar &&
      !v.profile.welcomed &&
      !v.profile.look_revision &&
      !sid &&
      !controller
    ) {
      box.hidden = false;
      const invite = add(box, "div", "", "lookHeading");
      action(invite, "挑选伙伴形象", () => show(true));
      action(invite, "先用默认形象", async () => {
        await api("profile/skip", {});
        v.profile.welcomed = true;
        if (invite.isConnected) dismiss();
      });
    }
  }
  return {
    apply,
    profile: () => info?.profile,
    versionName,
    syncMain,
    preview,
    select,
    start,
    settings,
    command,
    info: () => info,
    uncover: () => {
      if (small.matches) expand(false);
    },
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
