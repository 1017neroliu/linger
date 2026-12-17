// 只对位图测量、缩放和居中。圆形头像按最远可见像素保留安全边缘。
const portraitImages = (() => {
  async function fit(file) {
    if (file.size > 10 * 1024 * 1024) throw Error("单图上限 10 MiB");
    const img = await createImageBitmap(file);
    const scale = Math.min(1, 1400 / Math.max(img.width, img.height));
    const c = document.createElement("canvas");
    c.width = Math.max(1, Math.round(img.width * scale));
    c.height = Math.max(1, Math.round(img.height * scale));
    const w = c.width,
      h = c.height,
      ctx = c.getContext("2d");
    ctx.drawImage(img, 0, 0, w, h);
    img.close();
    const pixels = ctx.getImageData(0, 0, w, h).data;
    const corners = [0, w - 1, w * (h - 1), w * h - 1].map((i) =>
      pixels.slice(i * 4, i * 4 + 4),
    );
    const bg = corners[0],
      flat =
        corners.every((p) => p.every((x, i) => Math.abs(x - bg[i]) < 22)) &&
        bg[3] > 245;
    function visible(i) {
      return (
        pixels[i + 3] > 16 &&
        (!flat ||
          Math.max(...[0, 1, 2].map((j) => Math.abs(pixels[i + j] - bg[j]))) >
            32)
      );
    }
    let x = w,
      y = h,
      r = -1,
      b = -1;
    for (let i = 0; i < w * h; i++)
      if (visible(i * 4)) {
        const u = i % w,
          v = Math.floor(i / w);
        x = Math.min(x, u);
        r = Math.max(r, u);
        y = Math.min(y, v);
        b = Math.max(b, v);
      }
    if (r < 0) {
      throw Error(flat ? "未识别出主体，请使用轮廓清晰的素材" : "图片完全透明");
    }
    const cx = (x + r + 1) / 2,
      cy = (y + b + 1) / 2,
      side = Math.max(r - x + 1, b - y + 1) / 0.8;
    let radius = 0;
    for (let i = 0; i < w * h; i++)
      if (visible(i * 4))
        radius = Math.max(
          radius,
          ((i % w) + 0.5 - cx) ** 2 + (Math.floor(i / w) + 0.5 - cy) ** 2,
        );
    function render(size, span) {
      const out = document.createElement("canvas");
      out.width = out.height = size;
      const g = out.getContext("2d");
      if (flat) {
        g.fillStyle = `rgb(${bg[0]},${bg[1]},${bg[2]})`;
        g.fillRect(0, 0, size, size);
      }
      g.imageSmoothingQuality = "high";
      g.drawImage(
        c,
        cx - span / 2,
        cy - span / 2,
        span,
        span,
        0,
        0,
        size,
        size,
      );
      return out.toDataURL("image/png").split(",")[1];
    }
    return {
      png: render(768, side),
      icon: render(
        160,
        Math.max(side * 0.91, (Math.sqrt(radius) + 0.71) * 2.1),
      ),
      reference: render(480, side),
    };
  }
  return { fit };
})();
