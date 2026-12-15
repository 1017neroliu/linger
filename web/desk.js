// 使用 v1.1 原图坐标。耳机、衣领、双手和键盘按各自所在区域合成。
const deskArt = (() => {
  const colors = {
    jade: [66, 188, 159],
    violet: [158, 121, 225],
    rose: [238, 115, 167],
    blue: [86, 156, 240],
  };
  function canvas(w = 640, h = 640) {
    const c = document.createElement("canvas");
    c.width = w;
    c.height = h;
    return c;
  }
  function tinted(img, color, icon = false) {
    const rgb = colors[color];
    if (!rgb) return img;
    const c = canvas(),
      ctx = c.getContext("2d");
    ctx.drawImage(img, 0, 0);
    const pixels = ctx.getImageData(0, 0, 640, 640),
      d = pixels.data;
    for (let y = 0; y < 640; y++) {
      if (icon ? y > 371 : y > 166 && y < 348) continue;
      for (let i = y * 2560; i < (y + 1) * 2560; i += 4) {
        if (!d[i + 3]) continue;
        const r = d[i],
          g = d[i + 1],
          b = d[i + 2],
          v = Math.max(r, g, b),
          sat = v - Math.min(r, g, b);
        if (v < 99 || sat < 9 || (r > b + 16 && g > b + 6)) continue;
        const mix =
          Math.min(0.92, (sat - 8) / 43) * (v < 140 ? (v - 99) / 41 : 1);
        for (let j = 0; j < 3; j++)
          d[i + j] += mix * (v * (0.15 + (0.85 * rgb[j]) / 255) - d[i + j]);
      }
    }
    ctx.putImageData(pixels, 0, 0);
    return c;
  }
  // 软边取样保留原画的手指和眼睫。原图作底，抬手时不出现透明孔洞。
  function patch(img, x, y, w, h) {
    const c = canvas(w, h),
      ctx = c.getContext("2d");
    ctx.drawImage(img, -x, -y);
    ctx.globalCompositeOperation = "destination-in";
    ctx.scale(w / 2, h / 2);
    const g = ctx.createRadialGradient(1, 1, 0.64, 1, 1, 1);
    g.addColorStop(0, "#fff");
    g.addColorStop(1, "#fff0");
    ctx.fillStyle = g;
    ctx.fillRect(0, 0, 2, 2);
    return c;
  }
  function desk(keys, phones, headset, pace) {
    const base = canvas(),
      b = base.getContext("2d");
    b.drawImage(keys, 0, 0);
    if (headset) {
      // 沿毛领过渡。用预乘透明度合并边缘，避免外轮廓叠出重影。
      const top = canvas(),
        t = top.getContext("2d");
      t.drawImage(phones, -2, 3);
      const g = t.createLinearGradient(0, 353, 0, 376);
      g.addColorStop(0, "white");
      g.addColorStop(1, "#fff0");
      t.globalCompositeOperation = "destination-in";
      t.fillStyle = g;
      t.fillRect(0, 0, 640, 640);
      b.globalCompositeOperation = "destination-out";
      b.fillStyle = g;
      b.fillRect(0, 0, 640, 640);
      b.globalCompositeOperation = "lighter";
      b.drawImage(top, 0, 0);
    }
    const hands = [
      patch(keys, 258, 381, 95, 64),
      patch(keys, 354, 376, 90, 65),
    ];
    const eyes = [patch(keys, 281, 261, 58, 48), patch(keys, 359, 261, 47, 48)];
    const output = canvas(),
      ctx = output.getContext("2d");
    output.className = "typingDesk";
    output.setAttribute("aria-hidden", "true");
    const duration = { normal: 166, soft: 240, quick: 120 }[pace] || 166;
    let turn = 0,
      last = -Infinity,
      nextBlink = 0,
      dirty = true;
    const taps = [-Infinity, -Infinity];
    function pulse(t) {
      if (t - last < duration * 0.44) return;
      last = t;
      taps[turn] = t;
      turn = 1 - turn;
      dirty = true;
    }
    function paint(t, animate) {
      if (animate && t > nextBlink) nextBlink = t + 2600 + Math.random() * 3200;
      const blink =
        animate && headset
          ? Math.max(0, 1 - Math.abs(nextBlink - t - 100) / 100)
          : 0;
      if (!dirty && !blink && animate) return;
      dirty = !!blink || t - last < duration;
      ctx.clearRect(0, 0, 640, 640);
      ctx.drawImage(base, 0, 0);
      if (headset) {
        ctx.save();
        ctx.translate(303, 275);
        ctx.rotate(-0.1);
        ctx.globalAlpha = 1 - blink;
        ctx.drawImage(eyes[0], -29, -24);
        ctx.drawImage(eyes[1], 50, -24);
        ctx.restore();
      }
      // 每个按键有独立的回弹和高光，输出停顿后最后一次击键自然结束。
      for (let i = 0; i < 2; i++) {
        const f = (t - taps[i]) / duration;
        const press = animate && f >= 0 && f < 1 ? Math.sin(f * Math.PI) : 0;
        if (!press) continue;
        ctx.save();
        ctx.globalAlpha = press * 0.92;
        ctx.shadowColor = "#8bdfff";
        ctx.shadowBlur = 10;
        ctx.fillStyle = "#e2fcff";
        ctx.beginPath();
        ctx.roundRect(i ? 390 : 309, i ? 429 : 435, 14, 6, 2);
        ctx.fill();
        ctx.restore();
        ctx.drawImage(
          hands[i],
          i ? 354 : 258,
          (i ? 376 : 381) + press * (pace === "soft" ? 3 : 6),
        );
      }
    }
    paint(0, false);
    return { output, paint, pulse };
  }
  return { desk, tinted };
})();
