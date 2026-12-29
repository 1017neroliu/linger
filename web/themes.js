// 在加载样式前确定主题，避免刷新时闪过其他主题。
(() => {
  const assets = {
    studio: ["bloom", "bloom"],
    geek: ["bloom", "bloom"],
    armor: ["mark", "unit"],
    ink: ["seal", "landscape"],
  };
  const key = "linger.theme";
  const root = document.documentElement;
  function apply(value) {
    const id = Object.hasOwn(assets, value) ? value : "studio";
    const [mark, hero] = assets[id];
    root.dataset.theme = id;
    document.querySelector("link[rel=icon]").href = `/${mark}.svg`;
    const select = document.querySelector("#theme");
    if (!select) return;
    select.value = id;
    document.querySelector(".brand img").src = `/${mark}.svg`;
    const image = document.querySelector(".reactor:not(.custom) img");
    if (image) image.src = `/${hero}.svg`;
    window.dispatchEvent(new Event("linger-theme"));
  }
  let saved;
  try {
    saved = localStorage.getItem(key);
  } catch {}
  apply(saved);
  document.addEventListener("DOMContentLoaded", () => {
    apply(root.dataset.theme);
    document.querySelector("#theme").onchange = (e) => {
      apply(e.target.value);
      try {
        localStorage.setItem(key, root.dataset.theme);
      } catch {
        e.target.title = "浏览器无法保存偏好，本次切换仅对当前页面有效";
      }
    };
    window.addEventListener("storage", (e) => {
      if (e.key === key || e.key === null) apply(e.newValue);
    });
    window.addEventListener("linger-avatar", () => apply(root.dataset.theme));
  });
})();
