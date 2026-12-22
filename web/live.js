// 运行状态由 portrait 管理。表情、注意力和物理偏移只改变姿势，不产生任务事件。
const liveActor = (() => {
  const rail = $("#rail"),
    actor = $("#actor"),
    scene = $("#scene"),
    fx = $("#sparks"),
    ctx = fx.getContext("2d");
  const reduced = matchMedia("(prefers-reduced-motion: reduce)");
  const clamp = (v) => Math.max(-1, Math.min(v, 1)),
    rand = (a, b) => a + (b - a) * Math.random();
  let profile = {},
    nodes = {},
    raf = 0,
    last = 0,
    active = false,
    mouse = null,
    writing = 0,
    emotion = "",
    expires = 0,
    nextIdle = 0,
    gesture = "",
    until = 0,
    nextBlink = 0,
    blinkAt = -1000,
    firstStretch = true,
    mic = null,
    beat = 0,
    step = 0,
    energy = null,
    boundary = 0,
    spokenUntil = 0;
  const parts = [],
    joints = new Map();
  function spring(id, target, dt, k = 155, damping = 21) {
    if (!joints.has(id)) joints.set(id, { p: 0, v: 0 });
    const joint = joints.get(id);
    for (let t = dt; t > 0; t -= 0.01) {
      const h = Math.min(0.01, t);
      joint.v += ((target - joint.p) * k - joint.v * damping) * h;
      joint.p += joint.v * h;
    }
    return joint.p;
  }
  function classify(text) {
    if (
      /累死|很累|好累|太累|疲惫|压力|难过|不开心|不高兴|没成功|没有成功|失败|生病|不舒服|委屈|焦虑|崩溃|失眠|伤心|糟糕|沮丧|想哭|加班|😢|😭/.test(
        text,
      )
    )
      return "care";
    if (
      /成功|搞定|完成了|做到了|太好了|开心|好消息|升职|通过了|下班啦|赢了|🎉|🥳/.test(
        text,
      )
    )
      return "joy";
    if (/可爱|喜欢你|谢谢你|好漂亮|好看|夸夸|真棒|好厉害|❤️/.test(text))
      return "shy";
    if (/怎么|为什么|难道|不懂|疑惑|[?？]/.test(text)) return "curious";
    if (/哈哈|好笑|😂|😀/.test(text)) return "smile";
    return "";
  }
  function burst(n) {
    if (!active || !profile.particles) return;
    for (let i = 0; i < n; i++)
      parts.push({
        x: rand(80, 200),
        y: rand(95, 160),
        vx: rand(-122, 122),
        vy: rand(-204, -95),
        life: rand(0.65, 1.45),
        color: ["#ff9fba", "#ffd981", "#a8cfff", "#a5e6ce"][i % 4],
      });
    if (parts.length > 36) parts.splice(0, parts.length - 36);
  }
  function react(kind, time = 5600) {
    emotion = kind;
    expires = performance.now() + time;
    if (kind === "joy") burst(22);
  }
  function message(text) {
    writing = 0;
    react(
      profile.reactions && !text.startsWith("/")
        ? classify(text.slice(0, 600))
        : "",
    );
  }
  function effect(dt) {
    if (!parts.length) return;
    ctx.clearRect(0, 0, 280, 300);
    for (let i = parts.length - 1; i >= 0; i--) {
      const p = parts[i];
      p.life -= dt;
      if (p.life <= 0) {
        parts.splice(i, 1);
        continue;
      }
      p.vy += 228 * dt;
      p.x += p.vx * dt;
      p.y += p.vy * dt;
      ctx.save();
      ctx.globalAlpha = Math.min(1, p.life * 2);
      ctx.fillStyle = p.color;
      ctx.translate(p.x, p.y);
      ctx.rotate(p.life * 6);
      ctx.fillRect(-2, -4, 4, 8);
      ctx.restore();
    }
  }
  function pose(t, dt) {
    const state = rail.dataset.state,
      free = state === "idle" || state === "rest",
      work = ["typing", "working", "background"].includes(state),
      typing = state === "typing";
    snowPortrait.tick(t, dt);
    const talk = state === "speaking";
    const amplitude = talk
      ? energy
        ? energy()
        : t < boundary
          ? 1
          : t < spokenUntil
            ? 0.23 + 0.21 * Math.sin(t * 0.029)
            : 0
      : 0;
    const level = state === "listening" && mic ? mic() : amplitude;
    const volume = spring("volume", level, dt, 270, 24);
    if (state === "listening" || talk) {
      nodes.bars.forEach(
        (n, i) =>
          (n.style.scale = `1 ${0.18 + volume * (1 + 0.5 * Math.sin(i * 3 + t / 94))}`),
      );
    }
    if (profile.raster) {
      const img = actor.querySelector(".rasterActor");
      if (img) {
        const gaze =
          profile.tracking && mouse && t - mouse.time < 2600
            ? mouse
            : { x: 0, y: 0 };
        // 单张位图缺少五官分层时，用真实播音强度驱动轻微点头。
        const speech = talk ? Math.min(1, volume) : 0;
        const shake = state === "error" ? 3 * Math.sin(t / 55) : 0,
          bounce = state === "done" ? -9 * Math.abs(Math.sin(t / 190)) : 0;
        const tilt =
          state === "thinking"
            ? -4
            : state === "waiting"
              ? 3
              : work
                ? 2 * Math.sin(t / 140)
                : 0;
        img.style.transform = `translate(${shake + gaze.x * 3}px,${bounce + Math.sin(t / 740) * 4 + gaze.y * 2 + speech * 2}px) rotate(${tilt + gaze.x * 2.5 + speech * 1.2}deg) scale(${1 + 0.009 * Math.sin(t / 740)})`;
      }
      effect(dt);
      return;
    }
    if (!nodes.body && !nodes.open) {
      effect(dt);
      return;
    }
    if (t > expires) emotion = "";
    const mood = ["error", "offline"].includes(state) ? "care" : emotion;
    actor.classList.toggle("concerned", mood === "care");
    const care = mood === "care",
      happy = mood === "joy" || mood === "smile",
      curious = mood === "curious",
      bashful = mood === "shy";
    const focus = free && t < writing,
      look = profile.tracking && mouse && t - mouse.time < 2600;
    if (t > nextBlink) {
      blinkAt = t;
      nextBlink = t + rand(2150, 3750);
    }
    const blink = Math.max(0, 1 - Math.abs(t - blinkAt - 86) / 86);
    if (
      !free ||
      focus ||
      mood ||
      (profile.pose?.idle && profile.pose.idle !== "natural")
    ) {
      gesture = "";
      nextIdle = t + 2800;
      firstStretch = true;
    } else if (t >= nextIdle) {
      gesture = firstStretch ? "tilt" : "stretch";
      firstStretch = !firstStretch;
      until = t + rand(2100, 2800);
      nextIdle = t + (firstStretch ? 7400 : 3600);
    }
    const g = t < until ? gesture : "";
    const expression = mood || "neutral",
      movement = focus ? "attentive" : g || "none";
    if (actor.dataset.expression !== expression)
      actor.dataset.expression = expression;
    if (actor.dataset.gesture !== movement) actor.dataset.gesture = movement;
    const glance = work && Math.sin(t / 1220) < 0.7;
    const tx =
      g === "tilt" && !look
        ? Math.sin((until - t) * 0.003) * 0.96
        : focus
          ? -0.72
          : glance
            ? 0
            : look
              ? mouse.x
              : Math.sin(t * 0.0012) * 0.5;
    let ty = focus
      ? 0.92
      : glance
        ? 0.86
        : look
          ? mouse.y
          : Math.sin(t * 0.00077) * 0.2;
    if (state === "thinking") ty = -0.78 + 0.15 * Math.sin(t / 510);
    if (bashful) ty = 0.55;
    const x = spring("x", tx, dt, 270, 26),
      y = spring("y", ty, dt, 270, 26);
    if (nodes.open) {
      refresh({
        t,
        x,
        y,
        blink,
        gesture: g,
        volume,
        active: true,
        beat: Math.max(0, 1 - (t - beat) / 240),
      });
      effect(dt);
      return;
    }
    const delight = spring("joy", happy ? 1 : 0, dt),
      shy = spring("shy", bashful ? 1 : 0, dt),
      worried = spring("care", care ? 1 : 0, dt);
    const smile = 0.32 + 0.62 * delight + 0.48 * shy - 0.96 * worried;
    const angle = spring(
      "head",
      x * 5 +
        (curious ? 11 : care ? -6 : g === "tilt" ? 13 : bashful ? -9 : 0) +
        Math.sin(t / 820) * 1.4,
      dt,
      98,
      15,
    );
    const lean = spring(
      "lean",
      focus ? 1 : g === "peek" ? 0.86 : care ? 0.6 : 0,
      dt,
      95,
      16,
    );
    const swing = spring(
      "hair",
      -joints.get("head").v * 0.17 + Math.sin(t / 590) * 2,
      dt,
      63,
      7,
    );
    const coat = spring(
      "coat",
      -joints.get("lean").v * 1.3 + Math.sin(t / 750) * 1.2,
      dt,
      49,
      6,
    );
    const jump = delight * Math.abs(Math.sin(t * 0.006)) * 7;
    nodes.body.style.translate = `0 ${-jump - lean * 4}px`;
    nodes.body.style.scale = String(1 + lean * 0.059);
    // 留出发饰的摆动空间，避免状态倾角再叠加鼠标极限角度。
    const headLimit = [
      "thinking",
      "error",
      "offline",
      "notifying",
      "waiting",
    ].includes(state)
      ? 3
      : 8;
    nodes.head.style.rotate = clamp(angle / headLimit) * headLimit + "deg";
    nodes.head.style.translate = `${x * 3}px ${y * 4 + shy * 4}px`;
    nodes.hair.forEach((n) => (n.style.rotate = swing + "deg"));
    if (nodes.coat) nodes.coat.style.rotate = coat + "deg";
    if (state === "listening" || talk) {
      nodes.head.style.translate = `${x * 3}px ${y * 3 + volume * 13}px`;
      nodes.head.style.rotate = clamp((angle + volume * 8) / 7) * 7 + "deg";
    }
    const open = spring("mouth", amplitude, dt, 460, 32);
    nodes.eyes.forEach(
      (n, i) => (n.style.translate = `${(i ? -1 : 1) * x * 5}px ${y * 3}px`),
    );
    const height = Math.max(
      0.025,
      (1 - blink) * (1 - 0.2 * shy - 0.14 * delight + 0.07 * Number(curious)),
    );
    nodes.lids.forEach((n) => (n.style.scale = `1 ${height}`));
    nodes.lines.forEach((n) => (n.style.scale = `1 ${height - 0.22 * blink}`));
    nodes.cheeks.forEach(
      (el) => (el.style.opacity = 0.42 + 0.52 * shy + 0.23 * delight),
    );
    nodes.brows.forEach((el, i) => {
      el.style.rotate = `${(i ? -1 : 1) * (-worried * 21 + delight * 7)}deg`;
      el.style.translate = `0 ${curious && !i ? -6 : worried ? -2 : 0}px`;
    });
    const w = 6 + smile * 3,
      curve = smile * 11;
    nodes.lips.setAttribute(
      "d",
      `M${140 - w} 163 Q140 ${163 + curve - open * 7} ${140 + w} 163 Q140 ${163 + curve + open * 16} ${140 - w} 163Z`,
    );
    const greet = free && mood === "smile";
    const reach = g === "stretch" || (free && mood === "joy");
    for (const [i, arm] of nodes.arms.entries()) {
      const target = reach
        ? 157
        : greet && i
          ? 136 + Math.sin(t / 110) * 14
          : 0;
      arm.style.rotate = spring("arm" + i, target, dt, 220, 26) + "deg";
      if (!typing) arm.style.translate = "";
    }
    effect(dt);
  }
  function loop(t) {
    if (!active) return;
    raf = requestAnimationFrame(loop);
    if (t - last < 22) return;
    pose(t, Math.min(0.06, (t - last) / 1000));
    last = t;
  }
  function sync() {
    const enabled =
      (profile.raster ||
        !!nodes.body ||
        actor.classList.contains("snowPack") ||
        (nodes.open && profile.pose.motion.enabled)) &&
      !document.hidden &&
      !reduced.matches &&
      !document.body.classList.contains("still") &&
      rail.classList.contains("shown");
    snowPortrait.sync(enabled);
    if (!enabled) {
      const img = actor.querySelector(".rasterActor");
      if (img) img.style.transform = "";
      refresh();
    }
    if (enabled === active) return;
    active = enabled;
    cancelAnimationFrame(raf);
    if (active) {
      last = performance.now();
      nextIdle = last + 2800;
      firstStretch = true;
      nextBlink = last + rand(700, 2600);
      raf = requestAnimationFrame(loop);
    } else {
      actor
        .getAnimations({ subtree: true })
        .filter((a) => a.constructor === Animation)
        .forEach((a) => a.cancel());
      parts.length = 0;
      ctx.clearRect(0, 0, 280, 300);
      actor
        .querySelectorAll("svg [style]:not(image)")
        .forEach((n) => n.removeAttribute("style"));
      if (nodes.lips) nodes.lips.setAttribute("d", "M133 163Q140 171 147 163");
      for (const n of nodes.bars) n.style.scale = "";
      joints.clear();
      actor.classList.remove("concerned");
      actor.dataset.expression = "neutral";
      actor.dataset.gesture = "none";
    }
  }
  function refresh(frame = {}) {
    if (!nodes.layers) return;
    designArt.paint(nodes.open.canvas, nodes.layers, profile.pose, {
      state: rail.dataset.state,
      particles: profile.particles,
      backdrop: !!profile.backdrop,
      ...frame,
    });
  }
  function mount(p) {
    profile = p;
    nextIdle = performance.now() + 2600;
    firstStretch = true;
    until = 0;
    gesture = "";
    const find = (sel) => actor.querySelector(sel),
      all = (sel) => actor.querySelectorAll(sel);
    nodes = {
      body: find(".lean"),
      head: find(".head"),
      eyes: all(".gaze"),
      lids: all(".blink"),
      lines: all(".lid-line,.lash"),
      bars: document.querySelectorAll("#waves i"),
      lips: find(".lips"),
      cheeks: all(".cheek"),
      brows: all(".brow"),
      arms: all(".arm"),
      hair: all(".locks"),
      coat: find(".hem"),
    };
    if (designArt.is(p.pose)) {
      const open = (nodes.open = designArt.surface(actor, p.pose));
      open.ready
        .then((layers) => {
          if (open === nodes.open) {
            nodes.layers = layers;
            refresh();
          }
        })
        .catch(() => {});
    }
    joints.clear();
    if (!p.reactions) emotion = "";
    if (!p.tracking) mouse = null;
    if (!p.particles) {
      actor
        .getAnimations({ subtree: true })
        .filter((a) => a.constructor === Animation)
        .forEach((a) => a.cancel());
      parts.length = 0;
      ctx.clearRect(0, 0, 280, 300);
    }
    sync();
  }
  document.addEventListener(
    "pointermove",
    (e) => {
      if (!active || !profile.tracking || e.pointerType === "touch") return;
      const rect = scene.getBoundingClientRect();
      mouse = {
        time: performance.now(),
        x: clamp(
          (e.clientX - rect.left - rect.width * 0.5) / (rect.width * 0.85 || 1),
        ),
        y: clamp(
          (e.clientY - rect.top - rect.height * 0.47) /
            (rect.height * 0.8 || 1),
        ),
      };
    },
    { passive: true },
  );
  input.addEventListener("input", () => {
    writing = input.value.trim() ? performance.now() + 2300 : 0;
  });
  function touch() {
    react(Math.random() < 0.5 ? "shy" : "smile", 2200);
    burst(8);
  }
  scene.onclick = touch;
  scene.onkeydown = (e) => {
    if (["Enter", " "].includes(e.key)) {
      e.preventDefault();
      touch();
    }
  };
  document.addEventListener("visibilitychange", sync);
  reduced.addEventListener("change", sync);
  new MutationObserver(sync).observe(rail, {
    attributes: true,
    attributeFilter: ["class"],
  });
  return {
    mount,
    message,
    celebrate() {
      burst(32);
    },
    microphone(fn) {
      mic = fn;
    },
    refresh,
    pulse(length) {
      const now = performance.now();
      if (nodes.open) {
        beat = now;
        return;
      }
      if (!nodes.body) return snowPortrait.pulse();
      if (
        !active ||
        profile.pose?.reply === "listen" ||
        now - beat < ({ soft: 130, quick: 40 }[profile.pose?.pace] || 65)
      )
        return;
      const span = Math.min(
        195,
        Math.max(95, ((now - beat) * 2) / Math.sqrt(length || 1)),
      );
      beat = now;
      step = 1 - step;
      const hand = nodes.arms[step].querySelector(".hand");
      hand.animate(
        [
          { translate: "0 -6px" },
          { translate: "0 5px", offset: 0.5 },
          { translate: "0 0" },
        ],
        { duration: span, easing: "ease-in-out" },
      );
      nodes.arms[step]
        .querySelector(".sleeve")
        .animate(
          [
            { translate: "0 -5px" },
            { translate: "0 4px" },
            { translate: "0 0" },
          ],
          { duration: span },
        );
    },
    audio(fn) {
      energy = fn;
    },
    syllable(duration) {
      boundary = performance.now() + 110;
      spokenUntil = performance.now() + duration;
    },
    reset() {
      writing = expires = 0;
      mouse = null;
    },
  };
})();
