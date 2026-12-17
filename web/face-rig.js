// 在头像原尺寸上做局部采样，所有帧都以原图为起点，防止累积变形。
const photoRig = (() => {
  let key,
    points,
    source,
    render,
    version = 0;
  function painter(node, image, anchors) {
    const canvas = document.createElement("canvas");
    canvas.width = canvas.height = 256;
    const ctx = canvas.getContext("2d", { willReadFrequently: true });
    ctx.drawImage(image, 0, 0);
    const pixels = ctx.getImageData(0, 0, 256, 256),
      frame = ctx.createImageData(256, 256);
    const src = new Uint32Array(pixels.data.buffer),
      dst = new Uint32Array(frame.data.buffer);
    const { left, right, mouth } = anchors,
      d = Math.hypot(right[0] - left[0], right[1] - left[1]);
    const zones = [];
    for (const [i, [cx, cy]] of [left, right, mouth].entries()) {
      const rx = d * (i === 2 ? 0.47 : 0.37),
        ry = d * (i === 2 ? 0.28 : 0.26);
      const samples = [];
      for (
        let y = Math.max(0, Math.floor(cy - ry));
        y < Math.min(256, cy + ry);
        y++
      ) {
        for (
          let x = Math.max(0, Math.floor(cx - rx));
          x < Math.min(256, cx + rx);
          x++
        ) {
          const u = (x - cx) / rx,
            v = (y - cy) / ry,
            f = 1 - u * u - v * v;
          if (f > 0) samples.push({ x, y, u, v, w: f * f * (3 - 2 * f) });
        }
      }
      zones.push({ cx, cy, rx, ry, samples });
    }
    const slot = document.createElementNS(
      "http://www.w3.org/2000/svg",
      "foreignObject",
    );
    for (const [name, value] of Object.entries({
      x: 64,
      y: 45,
      width: 152,
      height: 152,
    }))
      slot.setAttribute(name, value);
    slot.append(canvas);
    node.after(slot);
    node.style.visibility = "hidden";
    return ({ x, y, blink, open, smile, shy }) => {
      dst.set(src);
      zones.forEach(({ samples, rx, ry }, i) => {
        for (const p of samples) {
          let dx, dy;
          if (i === 2) {
            dx = -p.u * smile * rx * 0.12;
            dy =
              ry *
              (smile * (p.u * p.u * 1.6 - 0.09) -
                open * Math.tanh(p.v * 8) * 0.25);
          } else {
            dx = -x * rx * 0.12;
            dy =
              ry *
              (-y * 0.12 +
                (blink * 0.8 + shy * 0.18) * Math.tanh(p.v * 14) * 0.75);
          }
          const sx = Math.max(0, Math.min(255, Math.round(p.x + dx * p.w))),
            sy = Math.max(0, Math.min(255, Math.round(p.y + dy * p.w)));
          dst[p.y * 256 + p.x] = src[sy * 256 + sx];
        }
      });
      ctx.putImageData(frame, 0, 0);
      if (open > 0.06) {
        ctx.save();
        ctx.translate(...mouth);
        ctx.rotate(Math.atan2(right[1] - left[1], right[0] - left[0]));
        ctx.fillStyle = `rgba(63,24,38,${open * 0.8})`;
        ctx.beginPath();
        ctx.ellipse(0, 0, d * 0.16, d * 0.087 * open, 0, 0, Math.PI * 2);
        ctx.fill();
        ctx.restore();
      }
    };
  }
  async function bind(id, png) {
    const token = ++version;
    key = id;
    source = png;
    points = null;
    render = null;
    const button = $("#calibrate");
    button.hidden = !id;
    if (!id) return;
    button.textContent = "校准五官";
    const node = $("#actor image");
    try {
      const image = new Image();
      image.src = "data:image/png;base64," + png;
      const [data] = await Promise.all([api("rig/" + id), image.decode()]);
      if (version !== token || !node?.isConnected) return;
      points = data.points;
      if (points) render = painter(node, image, points);
      button.textContent = points
        ? `校准五官 · ${data.source === "manual" ? "已标记" : "自动定位"}`
        : "标记眼睛和嘴巴";
    } catch {
      if (token === version) button.textContent = "手动标记五官";
    }
  }
  function edit() {
    if (!key) return;
    const id = key;
    modal("校准五官");
    add(
      panel,
      "p",
      "按画面从左到右，依次点两只眼睛的中心，再点嘴巴中心。原图不变。",
    );
    const canvas = add(panel, "canvas", "", "markFace");
    canvas.width = canvas.height = 256;
    const ctx = canvas.getContext("2d"),
      image = new Image(),
      marks = [];
    const msg = add(panel, "p", "");
    function draw() {
      ctx.clearRect(0, 0, 256, 256);
      ctx.drawImage(image, 0, 0);
      for (const [x, y] of marks.length ? marks : Object.values(points || {})) {
        ctx.beginPath();
        ctx.arc(x, y, 5, 0, Math.PI * 2);
        ctx.strokeStyle = "#172034";
        ctx.lineWidth = 4;
        ctx.stroke();
        ctx.strokeStyle = "#80ffdd";
        ctx.lineWidth = 2;
        ctx.stroke();
      }
      msg.textContent = [
        "请点画面左侧眼睛",
        "请点画面右侧眼睛",
        "请点嘴巴中心",
        "检查标记，可以保存或重新点选",
      ][marks.length];
      save.disabled = marks.length !== 3;
    }
    canvas.onclick = (e) => {
      const rect = canvas.getBoundingClientRect();
      if (marks.length === 3) marks.length = 0;
      marks.push([
        Math.round(((e.clientX - rect.left) * 256) / rect.width),
        Math.round(((e.clientY - rect.top) * 256) / rect.height),
      ]);
      draw();
    };
    async function commit(value) {
      if (
        !value &&
        !(await confirmChange(
          "恢复自动定位",
          "已保存的手动标记将被清除，需重新标记。",
          "确认重置",
        ))
      )
        return;
      await api("rig/" + id, value || { reset: true });
      dialog.close();
      applyIdentity(await api("profile"));
    }
    const save = action(
      panel,
      "保存标记",
      () => commit({ left: marks[0], right: marks[1], mouth: marks[2] }),
      true,
    );
    save.disabled = true;
    action(panel, "重新标记", () => {
      marks.length = 0;
      draw();
    });
    action(panel, "恢复自动定位", () => commit(null));
    image.onload = draw;
    image.src = "data:image/png;base64," + source;
  }
  $("#calibrate").onclick = edit;
  return { bind, frame: (pose) => render?.(pose) };
})();
