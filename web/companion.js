const states = {
  idle: "待机",
  rest: "空闲",
  warming: "启动中",
  thinking: "思考中",
  working: "工作中",
  typing: "正在回复",
  listening: "正在听",
  speaking: "正在朗读",
  background: "后台任务中",
  offline: "连接已断开",
  waiting: "等待确认",
  notifying: "新提醒",
  error: "出错",
  done: "完成",
};
let idleTimer, resetTimer;
function setMood(state, tool = "") {
  portrait.mood(state, tool);
  const button = $("#companion");
  clearTimeout(resetTimer);
  clearTimeout(idleTimer);
  button.dataset.state = state;

  button.title = $("#activity").textContent + " · 设置形象与查看运行状态";
  if (["error", "done", "notifying"].includes(state))
    resetTimer = setTimeout(
      () => portrait.settle(),
      state === "notifying" ? 3000 : state === "done" ? 2000 : 2200,
    );
  if (state === "idle") idleTimer = setTimeout(() => setMood("rest"), 120000);
}
for (const event of ["pointerdown", "keydown"])
  document.addEventListener(event, () => {
    if (["idle", "rest"].includes($("#companion").dataset.state))
      setMood("idle");
  });
window.addEventListener("linger-state", ({ detail }) => {
  if (detail === "notifying") {
    portrait.notice();
    if (controller || portrait.occupied()) return;
  }
  if (portrait.voicing() && detail !== "waiting") return portrait.settle();
  if (states[detail]) setMood(detail);
});
function applyIdentity(info) {
  const { profile: p, pictures } = info;
  $("#brandName").textContent = p.name;
  if (!sid) {
    $("#chatHeading").textContent = p.name;
    $(".chatTitle").ariaLabel = `${p.name}，查看形象与运行状态`;
  }
  document.title = p.name + " · Linger";
  $("h1").textContent =
    `${new Date().getHours() < 12 ? "早上好" : new Date().getHours() < 18 ? "下午好" : "晚上好"}${p.address ? "，" + p.address : ""}，我是${p.name}`;
  document.body.classList.toggle("still", !p.animate || p.reduced);
  $(".reactor").classList.toggle("custom", !!p.avatar);
  window.dispatchEvent(new Event("linger-avatar"));
  document
    .querySelectorAll(".assistant")
    .forEach((el) => (el.dataset.name = p.name));
  portrait.apply(info);
}
setMood("warming");
api("profile")
  .then((v) => {
    applyIdentity(v);
    portrait.start(v);
    if (!controller && $("#companion").dataset.state === "warming")
      setMood("idle");
  })
  .catch(() => setMood("error"));
async function resizePicture(file) {
  if (
    !["image/png", "image/jpeg", "image/webp"].includes(file.type) ||
    file.size > 5 * 1024 * 1024
  )
    throw Error("请选择 5 MiB 以内的 PNG、JPEG 或 WebP");
  const bitmap = await createImageBitmap(file);
  const size = Math.min(bitmap.width, bitmap.height),
    c = document.createElement("canvas");
  c.width = c.height = 256;
  c.getContext("2d").drawImage(
    bitmap,
    (bitmap.width - size) / 2,
    (bitmap.height - size) / 2,
    size,
    size,
    0,
    0,
    256,
    256,
  );
  bitmap.close();
  return c.toDataURL().split(",")[1];
}
async function personal(selected) {
  modal("形象与运行状态");
  const root = add(panel, "div", "", "studio studioBody personal"),
    left = add(root, "div", ""),
    right = add(root, "div", "");
  const latest = await api("profile");
  const { profile: p, pictures, costumes } = latest;
  if (!root.isConnected) return;
  if (p.look_revision !== portrait.profile()?.look_revision || p.address_revision !== portrait.profile()?.address_revision)
    applyIdentity(latest);
  const currentImage = add(left, "img", "", "currentPortrait");
  currentImage.src = $("#topPortrait").src;
  currentImage.alt = p.name;
  currentImage.width = currentImage.height = 76;
  if (dailyLayout) action(left, "定制形象", () => chatLook.begin());
  add(left, "h3", "称呼与语气");
  if(latest.address_info)add(left,"small",latest.address_info+" · 可说“撤销称呼修改”。");
  if (latest.preferences?.length) {
    const rules = add(left, "details", "");
    add(rules, "summary", `启用中的场景偏好 · ${latest.preferences.length} 条`);
    for (const r of latest.preferences) add(rules, "p", `#${r.id} · ${r.scene} · ${r.rule}`);
    action(rules, "管理场景偏好", experienceDesk);
  }
  const form = add(left, "form", "");
  field(form, "助手名字", "name", p.name).maxLength = 20;
  field(form, "怎么称呼你", "address", p.address, "text", false).maxLength = 32;
  field(form, "回答语气", "tone", p.tone, "text", false).maxLength = 100;
  const label = add(form, "label", "");
  const toggle = add(label, "input", "");
  toggle.type = "checkbox";
  toggle.checked = p.animate;
  label.append(" 启用状态动画（遵循系统减弱动效设置）");
  const recallLabel = add(left, "label", "");
  const follow = add(recallLabel, "input", "");
  follow.type = "checkbox";
  follow.checked = p.followups;
  recallLabel.append(" 在问候时接着聊以前的话题");
  add(
    left,
    "p",
    "在本机从近 21 天的对话提取一个兴趣、城市和日期，模型模式会发送这些线索与当天相关的周末巡检结果。每天最多一次，不自动联网查询。也可以在记忆手册中写「跟进：我的第一场摄影展」。",
  );
  action(left, "生图设置 · Cloudflare / Muse", () => chatLook.settings("profile"));
  if (latest.preferences && !latest.preferences.length) action(left, "管理场景偏好", experienceDesk);
  const preferences = portrait.settings(right, p, pictures);
  let current = selected ?? p.avatar;
  add(left, "h3", "我的头像 · 历史版本");
  add(left, "small", "选择头像后保存生效。");
  const choices = add(left, "div", "", "faces");
  for (const key of new Set([
    "",
    ...Object.keys(latest.packs),
    ...Object.keys(costumes).reverse(),
    ...Object.keys(pictures),
  ])) {
    const b = action(choices, "", () => {
      current = key;
      removalState();
      for (const el of choices.children)
        el.setAttribute("aria-pressed", el === b);
    });
    b.title = b.ariaLabel =
      portrait.versionName(key, latest) +
      (key === p.avatar ? " · 正在使用" : "");
    b.setAttribute("aria-pressed", key === current);
    add(b, "small", key ? b.title : "默认形象");
    const thumb = add(b, "img", "");
    if (key === p.avatar) {
      thumb.src = currentImage.src;
      thumb.className = "currentPortrait";
    } else if (!key) thumb.src = snowPortrait.mainImage();
    else if (costumes[key]) thumb.src = costumePack.avatar(costumes[key]);
    else thumb.src = "data:image/png;base64," + (latest.packs[key] || pictures[key]);
  }
  action(left, "导出选中头像", async () => {
    if (!current) throw Error("请选择已上传的头像");
    const png =
      (latest.packs[current]
        ? (await api("character/pack/" + current)).frames.idle
        : null) ||
      pictures[current] ||
      (await costumePack.png(costumes[current]));
    downloadFile(
      new Blob([Uint8Array.from(atob(png), (x) => x.charCodeAt(0))], {
        type: "image/png",
      }),
      "avatar.png",
    );
  });
  const remove = action(left, "移除头像", async () => {
    const active = current === p.avatar;
    const label = portrait.versionName(current, latest);
    if (
      !(await confirmChange(
        "移除头像",
        `永久移除「${label}」及其姿态图，移除后不可恢复。${active ? "当前正在使用此形象，将同时切换到默认形象。" : ""}`,
        "确认移除",
      ))
    )
      return;
    await api(`pictures/${current}/delete`, {
      revision: p.look_revision,
      use_default: active,
    });
    applyIdentity(await api("profile"));
    portrait.dismiss();
    await personal();
    const feedback = $(".removeFeedback");
    if (feedback) {
      feedback.textContent = `已移除「${label}」。${active ? "已恢复默认形象。" : ""}`;
      feedback.scrollIntoView({ block: "nearest" });
    }
  });
  const feedback = add(left, "p", "", "removeFeedback");
  feedback.role = "status";
  function removalState() {
    remove.disabled = !current || current === p.backdrop;
    feedback.textContent = !current
      ? "默认形象不能移除，请先选择一个历史版本。"
      : current === p.backdrop
        ? "此图正在用作背景，请先更换背景并保存。"
        : "";
    remove.title = feedback.textContent;
  }
  removalState();
  const save = submit(form, "保存形象与称呼", async (v) => {
    const payload = {
      ...p,
      ...v,
      ...(await preferences()),
      animate: toggle.checked,
      followups: follow.checked,
      avatar: current,
    };
    await api("profile", payload);
    applyIdentity(await api("profile"));
    if (current !== p.avatar) portrait.dismiss();
    dialog.close();
  });
  save.setAttribute("form", "identityForm");
  form.id = "identityForm";
  left.append(save);
  add(right, "h3", "运行状态");
  add(right, "strong", $("#activity").textContent).id = "profileState";
  const health = add(right, "div", "");
  async function check() {
    try {
      const h = await api("health");
      health.replaceChildren();
      card(
        health,
        h.database && h.scheduler ? "本机服务正常" : "调度器异常",
        `已运行 ${Math.floor(h.uptime / 60)} 分钟 · 可用空间 ${(h.free / 2 ** 30).toFixed(1)} GiB`,
      );
      card(
        health,
        "任务与断点",
        `进行中 ${h.active} 个对话、${h.jobs} 个任务\n未完成正文 ${h.partial} 条 · 中断任务 ${h.interrupted} 个`,
      );
    } catch {
      health.textContent = "无法读取服务状态，请检查本机服务。";
      setMood("error");
    }
  }
  action(right, "刷新状态", check);
  action(right, "打开任务中心", tasks);
  await check();
  const checkpoints = await api("checkpoints");
  if (checkpoints.length) add(right, "p", "打开最近中断的对话可继续生成。");
  for (const r of checkpoints)
    action(right, r.title + " · " + r.size + " 字", () => {
      if (controller) return;
      dialog.close();
      openSession(r.sid);
    });
}
for (const entry of [$("#personal"), $("#companion"), $(".chatTitle")])
  entry.onclick = () => personal();
$("#shortcuts").onclick = () => {
  modal("快捷指令");
  add(panel, "p", "只填入输入框，检查后再发送。斜杠指令适用于离线模式。");
  for (const [name, text] of [
    ["查看时间", "/时间"],
    ["查看记忆", "/记忆"],
    ["检索记忆", "/回忆 "],
    ["记录偏好", "/记住 偏好："],
    ["会话摘要", "/摘要"],
    ["搜索网页", "/搜索 "],
  ])
    action(panel, name, () => {
      dialog.close();
      input.value += text;
      input.focus();
    });
  action(panel, "打开技能库", () => extensions());
  action(panel, "查看运行状态", () => personal());
};
const Recognition = window.SpeechRecognition || window.webkitSpeechRecognition;
let recorder, voiceDraft = false;
const mic = $("#voice"), voiceEnabled = $("#voiceEnabled"), speechStatus = $("#speechStatus");
voiceEnabled.checked = localStorage.getItem("linger.voice") !== "off";
mic.hidden = !voiceEnabled.checked;
voiceEnabled.onchange = () => {
  localStorage.setItem("linger.voice", voiceEnabled.checked ? "on" : "off");
  mic.hidden = !voiceEnabled.checked;
  if (mic.hidden) recorder?.stop();
};
function speechHint(message) {
  speechStatus.hidden = !message;
  speechStatus.textContent = message;
}
function confirmTranscript() {
  if (recorder) {
    recorder.stop();
    speechHint("已停止录音。请核对日期、姓名和操作后再次发送。");
    return false;
  }
  if (voiceDraft && !confirm("请核对语音转写中的日期、姓名和操作。仅提交到对话，外部动作仍需单独批准。\n" + input.value)) return false;
  voiceDraft = false;
  speechHint("");
  return true;
}
let press, held = false;
mic.style.touchAction = "none";
mic.onpointerdown = (e) => {
  if (e.button || recorder || !voiceEnabled.checked) return;
  held = false;
  if (mic.hasPointerCapture(e.pointerId) || e.isTrusted) mic.setPointerCapture(e.pointerId);
  press = setTimeout(() => { held = true; startVoice(); }, 320);
};
function endHold() {
  clearTimeout(press);
  if (held) recorder?.stop();
}
mic.onpointerup = mic.onpointercancel = mic.onlostpointercapture = endHold;
mic.oncontextmenu = e => e.preventDefault();
mic.onclick = (e) => {
  if (held && e.detail) { held = false; return; }
  startVoice();
};
function startVoice() {
  if (!voiceEnabled.checked) return;
  if (recorder) {
    recorder.stop();
    return;
  }
  if (!Recognition) {
    warn(Error("当前浏览器不支持语音识别，可使用系统输入法。"));
    return;
  }
  if (
    !confirm(
      "本次使用麦克风，音量在本机驱动角色动作。浏览器可能将音频交给在线语音服务识别。允许本次语音输入？识别结果不会自动发送。",
    )
  )
    return;
  localReader.stop();
  if (reading) readAloud("", reading);
  const r = new Recognition();
  r.lang = "zh-CN";
  r.interimResults = true;
  r.continuous = held;
  const prefix = input.value, session = sid;
  let previous = prefix, failure = "";
  speechHint("正在听，松开或点击停止录音。不会自动发送。");
  let stream,
    context,
    ended = false;
  function release() {
    ended = true;
    stream?.getTracks().forEach((track) => track.stop());
    if (context && context.state !== "closed") context.close();
    liveActor.microphone(null);
    window.removeEventListener("pagehide", release);
  }
  r.onstart = async () => {
    portrait.voice("listening");
    window.addEventListener("pagehide", release);
    try {
      stream = await navigator.mediaDevices.getUserMedia({ audio: true });
      if (ended) {
        stream.getTracks().forEach((track) => track.stop());
        return;
      }
      context = new AudioContext();
      const analyser = context.createAnalyser();
      analyser.fftSize = 512;
      context.createMediaStreamSource(stream).connect(analyser);
      const buf = new Float32Array(analyser.fftSize);
      liveActor.microphone(() => {
        analyser.getFloatTimeDomainData(buf);
        let sum = 0;
        for (const v of buf) sum += v * v;
        return Math.min(1, Math.sqrt(sum / buf.length) * 9);
      });
    } catch {
      release();
      if (recorder === r) $("#progress").textContent = "麦克风音量不可用";
    }
  };
  r.onresult = (e) => {
    if (recorder !== r || session !== sid || input.value !== previous) {
      if (recorder === r) r.stop();
      return;
    }
    const transcript = Array.from(e.results, item => item[0].transcript).join("");
    previous = (prefix + transcript).slice(0, input.maxLength);
    input.value = previous;
    voiceDraft = true;
    input.dispatchEvent(new Event("input", {bubbles:true}));
  };
  r.onerror = (e) => {
    failure = e.error === "not-allowed" ? "麦克风权限被拒绝，可继续打字。" : "语音识别失败，请核对文字或继续打字。";
    speechHint(failure);
  };
  r.onend = () => {
    if (recorder !== r) return;
    release();
    recorder = null;
    if ($("#progress").textContent === "麦克风音量不可用") $("#progress").textContent = "";
    portrait.voice("");
    iconLabel(mic, "voice", "语音输入");
    speechHint(failure || (voiceDraft ? "可修改转写，发送前请核对日期、姓名和操作。" : ""));
    if (session === sid && !mic.hidden) input.focus();
  };
  recorder = r;
  iconLabel(mic, "stop", "停止录音");
  try { r.start(); } catch { r.onerror({}); r.onend(); }
}
window.addEventListener("keydown", e => {
  if (e.key !== "Escape") return;
  if (reading) readAloud("",reading);
  localReader.stop();
  recorder?.stop();
});
let reading;
function readAloud(text, button) {
  localReader.stop();
  if (recorder) return warn(Error("请先停止语音输入"));
  if (!window.speechSynthesis) {
    warn(Error("浏览器不支持朗读"));
    return;
  }
  const last = reading;
  reading = null;
  speechSynthesis.cancel();
  if (last) portrait.voice("");
  if (last) iconLabel(last, "play", "朗读");
  if (button === last) return;
  const voice = speechSynthesis
    .getVoices()
    .find((v) => v.localService && v.lang.startsWith("zh"));
  if (
    !voice &&
    !confirm("未找到本地中文声音。浏览器可能使用在线语音服务，是否继续？")
  )
    return;
  reading = button;
  iconLabel(button, "stop", "停止朗读");
  const parts = Array.from(text);
  let index = 0;
  function next() {
    if (reading !== button) return;
    if (index >= parts.length) {
      reading = null;
      portrait.voice("");
      iconLabel(button, "play", "朗读");
      return;
    }
    const u = new SpeechSynthesisUtterance(
      parts.slice(index, index + 120).join(""),
    );
    index += 120;
    u.lang = "zh-CN";
    if (voice) u.voice = voice;
    u.onstart = () => {
      if (reading === button) {
        liveActor.syllable(u.text.length * 245);
        portrait.voice("speaking");
      }
    };
    u.onboundary = () => {
      if (reading === button) liveActor.syllable(280);
    };
    u.onend = next;
    u.onerror = () => {
      if (reading === button) {
        reading = null;
        portrait.voice("");
        iconLabel(button, "play", "朗读");
        warn(Error("朗读失败，请检查中文语音包"));
      }
    };
    speechSynthesis.speak(u);
  }
  next();
}
