// 仅供历史形象显示。
const designArt = (() => {
  const is = (d) => d?.version === "svg-1";
  const head = (l) => ["head", "eye", "pupil", "lid", "mouth"].includes(l.bind);
  const source = (parts, box = [0, 0, 512, 512]) =>
    "data:image/svg+xml;charset=utf-8," +
    encodeURIComponent(
      `<svg xmlns="http://www.w3.org/2000/svg" width="512" height="512" viewBox="${box.join(" ")}">${parts.map((l) => l.svg).join("")}</svg>`,
    );
  function avatar(doc) {
    return source(doc.layers.filter(l=>l.visible&&!l.state));
  }
  // 某些文档把支点留在原点。只在解码时测量透明边界，动效循环不回读像素。
  function autoPivot(l, img) {
    if ((l.x || l.y) && !["eye", "pupil", "lid", "mouth"].includes(l.bind))
      return l;
    const c = document.createElement("canvas");
    c.width = c.height = 128;
    const ctx = c.getContext("2d");
    ctx.drawImage(img, 0, 0, 128, 128);
    const p = ctx.getImageData(0, 0, 128, 128).data;
    let a = 128,
      b = 128,
      u = 0,
      v = 0;
    for (let i = 3; i < p.length; i += 4)
      if (p[i]) {
        const x = (i >> 2) % 128,
          y = i >> 9;
        a = Math.min(a, x);
        b = Math.min(b, y);
        u = Math.max(u, x);
        v = Math.max(v, y);
      }
    return {
      ...l,
      x: (a + u + 1) * 2,
      y: ["left", "right"].includes(l.bind)
        ? (b + 0.14 * (v - b)) * 4
        : (b + v + 1) * 2,
    };
  }
  async function load(doc) {
    const layers = await Promise.all(
      doc.layers.map(async (l) => {
        const img = new Image();
        img.src = source([l]);
        await img.decode();
        return { ...autoPivot(l, img), img };
      }),
    );
    const core = layers.filter(
      (l) =>
        l.visible &&
        (!l.state || l.state.split(" ").includes("idle")) &&
        !["background", "particle"].includes(l.bind),
    );
    const subject = core;
    const c = document.createElement("canvas");
    c.width = c.height = 512;
    const ctx = c.getContext("2d");
    for (const l of subject) ctx.drawImage(l.img, 0, 0);
    const pixels = ctx.getImageData(0, 0, 512, 512).data;
    let a = 512,
      b = 512,
      u = -1,
      v = -1;
    for (let i = 3; i < pixels.length; i += 4)
      if (pixels[i] > 12) {
        const x = (i >> 2) % 512,
          y = i >> 11;
        a = Math.min(a, x);
        b = Math.min(b, y);
        u = Math.max(u, x);
        v = Math.max(v, y);
      }
    if (u < 0) throw Error("SVG_INVALID");
    const scale = 409.6 / Math.max(u - a + 1, v - b + 1);
    layers.fit = {
      scale,
      x: (a + u + 1) / 2,
      y: (b + v + 1) / 2,
    };
    return layers;
  }
  function pivot(ctx, l, angle, sx = 1, sy = 1) {
    ctx.translate(l.x, l.y);
    ctx.rotate(angle);
    ctx.scale(sx, sy);
    ctx.translate(-l.x, -l.y);
  }
  function paint(
    canvas,
    layers,
    doc,
    {
      state = "idle",
      t = 0,
      x = 0,
      y = 0,
      blink = 0,
      gesture = "",
      volume = 0,
      active = false,
      particles = true,
      backdrop = false,
      beat = 0,
      faceOnly = false,
    } = {},
  ) {
    const ctx = canvas.getContext("2d");
    ctx.setTransform(1, 0, 0, 1, 0, 0);
    ctx.clearRect(0, 0, canvas.width, canvas.height);
    ctx.scale(canvas.width / 512, canvas.height / 512);
    const fit = layers.fit;
    const m = doc.motion,
      moving = active && m.enabled,
      phase = moving ? t * 0.002 * m.tempo : 0;
    const breath = m.breath ? Math.max(5, m.breath) : 0,
      gaze = m.gaze ? Math.max(3, m.gaze) : 0;
    const neck = layers.find(
      (l) => l.bind === "head" && l.visible && !l.state,
    ) || { x: 256, y: 230 };
    const stretch = gesture === "stretch",
      bad = ["error", "offline"].includes(state),
      done = state === "done",
      work = ["working", "background"].includes(state);
    const turn =
      ({ thinking: -0.14, waiting: 0.09, listening: 0.065, typing: 0.035 }[
        state
      ] || 0) +
      (bad ? 0.14 : 0) +
      (moving ? x * 0.06 + (gesture === "tilt" ? 0.08 : 0) : 0);
    for (const l of layers) {
      if (
        !l.visible ||
        (l.state && !l.state.split(" ").includes(state)) ||
        (faceOnly && !head(l))
      )
        continue;
      const b = l.bind;
      if ((b === "background" && backdrop) || (b === "particle" && !particles))
        continue;
      ctx.save();
      if (!faceOnly && fit && b !== "background") {
        ctx.translate(256, 256);
        ctx.scale(fit.scale, fit.scale);
        ctx.translate(-fit.x, -fit.y);
      }
      if (b === "particle" && moving)
        ctx.translate(Math.sin(phase + l.x) * 5, Math.cos(phase + l.y) * 13);
      if (!["background", "particle", "fixed"].includes(b)) {
        ctx.translate(
          0,
          (Math.sin(phase) * breath) / (fit?.scale || 1) +
            (bad
              ? 11
              : done
                ? -12 - Math.abs(Math.sin(phase * 3)) * 12
                : stretch
                  ? -9
                  : work
                    ? 5
                    : 0),
        );
        if (head(l)) {
          pivot(ctx, neck, turn);
          if (moving) {
            if (["pupil", "eye", "lid"].includes(b)) {
              const close = Math.min(1, blink * 1.35);
              pivot(ctx, l, 0, 1, 1 - (b === "lid" ? 0.82 : 0.99) * close);
              if (b === "pupil") ctx.globalAlpha = 1 - close;
            }
            if (b === "pupil")
              ctx.translate(
                (x * gaze) / (fit?.scale || 1),
                (y * gaze) / (fit?.scale || 1),
              );
            if (b === "mouth") pivot(ctx, l, 0, 1, 1 + volume * 1.6);
          }
        }
        if (b === "left" || b === "right") {
          const side = b === "left" ? 1 : -1;
          pivot(
            ctx,
            l,
            side *
              (stretch
                ? 1.75
                : done
                  ? 1.1
                  : state === "waiting" && side < 0
                    ? 1.55
                    : state === "thinking" && side > 0
                      ? 1
                      : state === "typing"
                        ? 0.51
                        : work
                          ? 0.35
                          : bad
                            ? -0.17
                            : 0),
          );
          if (state === "typing" && moving)
            ctx.translate(0, side * Math.sin(phase * 16) * beat * 10);
        }
        if (b === "prop" && work) pivot(ctx, l, 0.07 * Math.cos(phase * 3));
      }
      ctx.drawImage(l.img, 0, 0);
      ctx.restore();
    }
    canvas.dataset.state = state;
  }
  function surface(root, doc, state = "idle") {
    const canvas = document.createElement("canvas");
    canvas.width = canvas.height = 512;
    canvas.className = "designSurface";
    canvas.ariaLabel = "历史形象预览";
    root.append(canvas);
    const ready = load(doc).then((layers) => {
      paint(canvas, layers, doc, { state });
      return layers;
    });
    ready.catch(() => {
      if (canvas.isConnected) canvas.replaceWith("图层无法解码，请重新设计");
    });
    return { canvas, ready };
  }
  return { is, avatar, surface, paint };
})();
