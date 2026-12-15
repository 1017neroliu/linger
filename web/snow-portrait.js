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
    working: 4,
    background: 4,
    typing: 5,
    listening: 6,
    speaking: 6,
    waiting: 7,
    notifying: 7,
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
    idle = false,
    nextLook,
    nextStretch,
    end = 0,
    version = 0;
  function icon() {
    return avatar.naturalWidth && style.color !== "original"
      ? deskArt.tinted(avatar, style.color, true).toDataURL()
      : head;
  }
  const glance = () => 6000 + Math.random() * 4000;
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
    const state = rail.dataset.state,
      free = motion && state === "idle" && style.idle === "natural";
    if (free && idle && current) return;
    idle = free;
    if (free) {
      const now = performance.now();
      nextLook = now + glance();
      nextStretch = now + 25000;
      end = 0;
    }
    let id = mapping[state] || 1;
    if (
      (id === 1 && style.idle === "listen") ||
      (id === 5 && style.reply === "listen")
    )
      id = 6;
    show(id);
  }
  function build(config, preview) {
    const images = frames.map((img, i) => {
      if (preview && ![0, 4, 5].includes(i)) return null;
      const layer = deskArt.tinted(img, config.color);
      if (layer === img && preview) return img.cloneNode();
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
  async function preview(config) {
    await ready;
    return build(config, true);
  }
  async function mount(enabled, config) {
    const token = ++version;
    actor.classList.toggle("snowPack", enabled);
    keyboard = null;
    current = null;
    idle = false;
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
      for (const sel of ["#face img", "#orb img", ".reactor img"])
        $(sel).src = url;
      document.documentElement.style.setProperty(
        "--assistant-icon",
        `url("${url}")`,
      );
    }
  }
  const snow = Array.from({ length: 45 }, () => ({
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
    if (idle) {
      if (t >= nextStretch) {
        show(2);
        end = t + 2500;
        nextStretch = t + 25000;
        nextLook = end + glance();
      } else if (end && t >= end) {
        show(1);
        end = 0;
      } else if (!end && t >= nextLook && nextStretch - t > 2400) {
        show(3);
        end = t + 2000;
        nextLook = t + glance();
      }
    }
    if (canvas.hidden || ["offline", "error"].includes(rail.dataset.state))
      return;
    ctx.clearRect(0, 0, 640, 720);
    ctx.fillStyle = "#fff";
    for (const f of snow) {
      f.y = (f.y + f.v * dt) % 360;
      ctx.globalAlpha = 0.38 + 0.16 * f.r;
      ctx.beginPath();
      ctx.arc(
        2 * f.x + 10 * Math.sin(t / 1700 + f.x),
        2 * f.y,
        2 * f.r,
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
  return { defaults, preview, icon, head, mount, update, tick, sync, pulse };
})();
