// 本机只读授权与云端分享分离，文件操作沿用聊天流和审批卡。
$("#localFiles").onclick = async () => {
  modal("可信目录与文件搜索", "settings/local-files");
  const host = add(panel, "div", "", "localFiles");
  add(
    host,
    "p",
    "可信目录及其子目录可在本机各会话中定位。每次浏览、搜索和预览须单独确认。向模型发送文件内容仍需确认。撤销时同时清除重叠的会话目录授权和文件列表，已有聊天记录保留。",
  );
  const form = add(host, "form", "", "profileForm");
  const label = add(form, "label", "目录路径");
  const path = add(label, "input", "");
  path.required = true;
  path.placeholder = "例如 ~/Downloads";
  path.maxLength = 1024;
  const duration = add(form, "label", "授权时长");
  const select = add(duration, "select", "");
  for (const [n, text] of [
    [30, "30 分钟"],
    [1440, "24 小时"],
    [0, "长期，直到撤销"],
  ])
    add(select, "option", text).value = n;
  const save = add(form, "button", "添加只读目录", "primary");
  const status = add(host, "p", "");
  status.role = "status";
  const list = add(host, "div", "", "profileList");
  function compose(text) {
    if (controller || input.value.trim() || pendingFiles.length) {
      status.textContent = "请先处理对话或输入框中的草稿和附件。";
      return;
    }
    workspace.close();
    input.value = text;
    input.dispatchEvent(new Event("input"));
    input.focus();
    input.scrollIntoView({ block: "nearest" });
  }
  function paint(items) {
    list.replaceChildren();
    if (!items.length)
      add(list, "small", "尚未添加可信目录。也可以直接发送路径，按次确认。");
    for (const item of items) {
      const box = add(list, "div", "", "profileCard");
      add(box, "strong", item.path);
      add(
        box,
        "small",
        item.active
          ? item.expires
            ? `有效至 ${new Date(item.expires * 1000).toLocaleString()}`
            : "长期只读"
          : "目录不可用或已变化，请重新授权",
      );
      const buttons = add(box, "div", "", "ideaActions");
      if (item.active) {
        const location = `「${item.path}」`;
        action(buttons, "浏览", () => compose(`/文件列表 ${location}`));
        action(buttons, "目录树", () => compose(`/目录树 ${location}`));
        action(buttons, "搜索", () => {
          path.value = item.path;
          term.focus();
        });
      }
      action(buttons, "撤销授权", async () => {
        paint(await api("local-files/roots/remove", { path: item.path }));
        for (const picker of document.querySelectorAll("#log .filePicker")) {
          if (picker.textContent.includes(item.path + "/")) picker.remove();
        }
        status.textContent = "已撤销该目录的可信授权。";
      });
    }
  }
  form.onsubmit = async (e) => {
    e.preventDefault();
    const req = { path: path.value.trim(), minutes: Number(select.value) };
    if (
      !req.path ||
      !(await confirmChange(
        "信任此目录及子目录？",
        `${req.path} · ${select.selectedOptions[0].textContent}。本机所有会话均可选择此目录，读取时仍需单独确认，请避免包含敏感资料的目录。`,
        "允许只读",
      ))
    )
      return;
    save.disabled = true;
    try {
      paint(await api("local-files/roots/add", req));
      status.textContent = "已保存本机只读授权。";
    } finally {
      save.disabled = false;
    }
  };
  add(host, "h3", "搜索本机文件");
  add(
    host,
    "small",
    "使用上方目录。下方操作只填入聊天框，发送后开始搜索。正文搜索检查每份文件的前 5000 字。",
  );
  const term = add(host, "input", "");
  term.placeholder = "关键词或文件名，例如 *.xlsx";
  term.ariaLabel = "搜索关键词";
  const bar = add(host, "div", "", "ideaActions");
  for (const [caption, cmd] of [
    ["按名称找", "找文件"],
    ["按正文找", "搜内容"],
  ])
    action(bar, caption, () => {
      if (!term.value.trim() || !path.value.trim()) {
        status.textContent = "请填写上方目录和搜索关键词。";
        return;
      }
      compose(`/${cmd} 「${term.value.trim()}」 「${path.value.trim()}」`);
    });
  add(
    host,
    "p",
    "拿到编号后，可以继续输入“读取第 2 个”“对比前两个”或“/分析 1,2 总结要点”。每次最多选择 6 份文件。",
  );
  paint(await api("local-files/roots"));
};

function showFileChoices(host, items) {
  const picker = add(host, "details", "", "filePicker");
  add(picker, "summary", `选择文件或进入目录 · ${items.length} 项`);
  const list = add(picker, "div", "", "fileOptions");
  const selected = new Set();
  const bar = add(picker, "div", "", "ideaActions");
  const status = add(picker, "small", "");
  status.role = "status";
  function prepare(verb, paths) {
    if (controller || input.value.trim() || pendingFiles.length) {
      status.textContent = "请先处理当前草稿或附件。";
      return;
    }
    input.value = `/${verb} ` + paths.map((p) => `「${p}」`).join(" ");
    input.dispatchEvent(new Event("input"));
    input.focus();
  }
  for (const { path, folder } of items) {
    if (folder) {
      action(list, `进入 ${path}`, () => prepare("进入", [path]));
      continue;
    }
    const label = add(list, "label", "");
    const choice = add(label, "input", "");
    choice.type = "checkbox";
    add(label, "span", path);
    choice.onchange = () => {
      if (choice.checked && selected.size >= 6) {
        choice.checked = false;
        status.textContent = "每次最多选择 6 份文件。";
        return;
      }
      if (choice.checked) selected.add(path);
      else selected.delete(path);
      sync();
    };
  }
  const buttons = ["批量读取", "对比", "分析"].map((verb) =>
    action(bar, verb, () => prepare(verb, [...selected])),
  );
  function sync() {
    status.textContent = `已选 ${selected.size} / 6 · 选择操作后填入聊天框`;
    buttons.forEach(
      (button, i) =>
        (button.disabled = i === 1 ? selected.size !== 2 : !selected.size),
    );
  }
  sync();
}
