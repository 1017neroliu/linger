// 在加载样式前确定主题，避免刷新时闪过其他主题。
(() => {
  const assets = {
    studio: ["bloom", "bloom"],
    geek: ["bloom", "bloom"],
    armor: ["mark", "unit"],
    ink: ["seal", "landscape"],
    folio: ["folio", "folio"],
    pine: ["pine", "pine"],
    iris: ["iris", "iris"],
    deco: ["deco", "deco"],
  };
  const key = "linger.theme";
  const root = document.documentElement;
  function apply(value) {
    const id = Object.hasOwn(assets, value) ? value : "studio";
    const [mark, hero] = assets[id];
    root.dataset.theme = id;
    root.style.setProperty("--brand-mark", `url("/${mark}.svg")`);
    document.querySelector("link[rel=icon]").href = `/${mark}.svg`;
    const select = document.querySelector("#theme");
    if (!select) return;
    select.value = id;
    for (const sample of document.querySelectorAll("#themeSamples button"))
      sample.setAttribute("aria-pressed", String(sample.dataset.palette === id));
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
    const picker = document.querySelector("#theme");
    for (const option of picker.options) {
      if (assets[option.value]?.[0] !== option.value) continue;
      const sample = document.createElement("button");
      sample.type = "button";
      sample.dataset.palette = option.value;
      sample.textContent = option.textContent;
      sample.onclick = () => {
        picker.value = option.value;
        picker.dispatchEvent(new Event("change", { bubbles: true }));
      };
      document.querySelector("#themeSamples").append(sample);
    }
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
