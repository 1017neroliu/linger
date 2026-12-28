// v1.1 的姿势仅影响显示，不写回任务或会话状态。
const snowPortrait = (() => {
  const actor = $("#actor"),
    rail = $("#rail"),
    canvas = $("#flakes"),
    ctx = canvas.getContext("2d");
  const root = "/linger-v11/",
    head = root + "00-floating-ball-head.png";
  const names = [
    "idle",
    "warming-stretch",
    "look-around",
    "thinking",
    "typing",
    "listening-headphones",
    "waiting",
    "error",
    "done",
  ];
  const mapping = {
    warming: 2,
    thinking: 4,
    working: 5,
    background: 4,
    typing: 5,
    listening: 6,
    speaking: 6,
    waiting: 7,
    notifying: 3,
    error: 8,
    offline: 8,
    done: 9,
  };
  const frames = names.map((name, i) => {
    const img = new Image(640, 640);
    img.alt = "";
    img.dataset.pose = name;
    img.src = `${root}0${i + 1}-${name}.png`;
    return img;
  });
  const defaults = {
    idle: "natural",
    reply: "desk",
    pace: "normal",
    color: "original",
  };
  const avatar = new Image();
  avatar.src = head;
  const ready = Promise.all([...frames, avatar].map((img) => img.decode()));
  let style = defaults,
    layers = frames,
    keyboard,
    current,
    motion = false,
    version = 0;
  function mainImage() {
    return layers[0]?.toDataURL?.() || frames[0].src;
  }
  const previewSlots = {
    idle: 0,
    warming: 1,
    glance: 2,
    thinking: 3,
    working: 4,
    listening: 5,
    waiting: 6,
    error: 7,
    done: 8,
  };
  function previewFrames() {
    return Object.fromEntries(
      Object.entries(previewSlots).map(([slot, i]) => [
        slot,
        layers[i]?.toDataURL?.() || frames[i].src,
      ]),
    );
  }
  function currentPose() {
    return (
      Object.keys(previewSlots).find(
        (k) => layers[previewSlots[k]] === current,
      ) || "idle"
    );
  }
  function icon() {
    return avatar.naturalWidth && style.color !== "original"
      ? deskArt.tinted(avatar, style.color, true).toDataURL()
      : head;
  }
  function show(id) {
    const img = layers[id - 1];
    if (!img || current === img) return;
    current?.classList.remove("visible");
    img.classList.add("visible");
    current = img;
    actor.dataset.pose = img.dataset.pose;
    if (id === 5) keyboard?.paint(0, false);
  }
  function update() {
    if (!actor.classList.contains("snowPack")) return;
    // 待确认、提醒与整理记忆各使用独立姿态。
    let id = mapping[rail.dataset.state] || 1;
    if (rail.dataset.action === "organize") id = 5;
    if (id === 5 && style.reply === "listen") id = 6;
    show(id);
  }
  function build(config) {
    const images = frames.map((img, i) => {
      const layer = deskArt.tinted(img, config.color);
      // 合成使用预解码的原始图像，cloneNode 的像素不一定就绪。
      return layer;
    });
    const desk = deskArt.desk(
      images[4],
      images[5],
      config.reply === "desk",
      config.pace,
    );
    images[4] = desk.output;
    images.forEach((img, i) => {
      if (img) img.dataset.pose = names[i];
    });
    return { images, desk };
  }
  async function mount(enabled, config) {
    const token = ++version;
    actor.classList.toggle("snowPack", enabled);
    keyboard = null;
    current = null;
    layers = [];
    delete actor.dataset.pose;
    if (!enabled) return;
    actor.replaceChildren();
    style = config || defaults;
    try {
      await ready;
    } catch {
      if (token === version) {
        actor.replaceChildren(frames[0]);
        frames[0].classList.add("visible");
        actor.title = "部分姿势未加载，请刷新重试";
      }
      return;
    }
    if (token !== version) return;
    const set = build(style, false);
    layers = set.images;
    keyboard = set.desk;
    for (const img of layers) img.classList.remove("visible");
    actor.replaceChildren(...layers);
    update();
    if (style.color !== "original") {
      const url = icon();
      $("#orb img").src = url;
      portrait.syncMain(mainImage());
    }
  }
  let kind = "snow",
    count = 45;
  function particles(type, density, enabled) {
    kind = type;
    count = { low: 14, medium: 45, high: 96 }[density] || 45;
    ctx.clearRect(0, 0, 640, 720);
    canvas.hidden = !enabled || type === "none";
    canvas.dataset.count = canvas.hidden ? 0 : count;
  }
  const snow = Array.from({ length: 96 }, () => ({
    x: Math.random() * 320,
    y: Math.random() * 360,
    r: 0.6 + Math.random() * 1.65,
    v: 11 + Math.random() * 25,
  }));
  function pulse() {
    if (motion) keyboard?.pulse(performance.now());
  }
  function tick(t, dt) {
    if (current === keyboard?.output) keyboard?.paint(t, true);
    if (canvas.hidden || ["offline", "error"].includes(rail.dataset.state))
      return;
    ctx.clearRect(0, 0, 640, 720);
    ctx.fillStyle = { snow: "#fff", star: "#ffe5a2", petal: "#ffadc5" }[kind];
    for (let i = 0; i < count; i++) {
      const f = snow[i];
      f.y = (f.y + f.v * dt) % 360;
      ctx.globalAlpha = 0.38 + 0.16 * f.r;
      ctx.beginPath();
      const x = 2 * f.x + 12 * Math.sin(t / 1400 + f.x),
        y = 2 * f.y;
      if (kind === "star") {
        for (let n = 0; n < 8; n++) {
          const r = f.r * (n % 2 ? 1 : 4);
          ctx.lineTo(
            x + r * Math.cos((n * Math.PI) / 4),
            y + r * Math.sin((n * Math.PI) / 4),
          );
        }
      } else
        ctx.ellipse(
          x,
          y,
          2 * f.r,
          (kind === "petal" ? 5 : 2) * f.r,
          t / 800 + f.x,
          0,
          Math.PI * 2,
        );
      ctx.fill();
    }
  }
  function sync(active) {
    motion = active;
    if (!active) keyboard?.paint(0, false);
    update();
  }
  return {
    particles,
    mainImage,
    previewFrames,
    currentPose,
    defaults,
    icon,
    head,
    mount,
    update,
    tick,
    sync,
    pulse,
  };
})();
