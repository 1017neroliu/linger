// 隔离数据库，不接入真实语音或付费模型。
const { chromium } = require("playwright-core"),
  assert = require("node:assert/strict"),
  { spawn } = require("node:child_process"),
  fs = require("node:fs"),
  os = require("node:os"),
  path = require("node:path");
const dir = fs.mkdtempSync(path.join(os.tmpdir(), "linger-portrait-"));
const server = spawn("./run.sh", [], {
  env: { ...process.env, PORT: "18777", LINGER_DATA: dir },
  stdio: "inherit",
});
(async () => {
  const browser = await chromium.launch({ channel: "chrome" });
  try {
    const context = await browser.newContext({
      viewport: { width: 1320, height: 840 },
    });
    const page = await context.newPage(),
      errors = [],
      events = [];
    const api = () =>
      page.evaluate(() =>
        window
          .fetch("/api/profile", { headers: { "X-Linger": "1" } })
          .then((r) => r.json()),
      );
    page.setDefaultTimeout(4500);
    page.on("pageerror", (e) => errors.push(e.message));
    page.on("dialog", (d) => d.accept());
    page.on("websocket", (ws) =>
      ws.on("framereceived", (f) => events.push(JSON.parse(f.payload))),
    );
    await page.addInitScript(() => {
      window.SpeechRecognition = class {
        start() {
          this.onstart();
        }
        stop() {
          this.onend();
        }
      };
    });
    for (let i = 0; i < 50; i++) {
      if (server.exitCode !== null) throw Error("test server failed");
      if (await page.goto("http://127.0.0.1:18777/").catch(() => null)) break;
      await page.waitForTimeout(100);
    }
    const click = (s) => page.click(s),
      wait = (s) => page.waitForSelector(s),
      text = (s) => page.getByText(s, { exact: true }).first().click();
    const send = async (s) => {
      await page.fill("#chat textarea", s);
      await click("#send");
    };
    const applied = () => page.waitForSelector("#dresser", { state: "hidden" });
    await wait("#lookText");
    await wait("#actor.snowPack[data-pose=idle]");
    const layers = await page
      .locator("#actor > [data-pose]")
      .evaluateAll(async (imgs) => {
        await Promise.all(imgs.map((x) => x.decode?.()));
        return imgs.map((x) => [
          x.naturalWidth || x.width,
          x.naturalHeight || x.height,
          getComputedStyle(x).transitionDuration,
        ]);
      });
    assert.equal(layers.length, 9);
    assert(
      layers.every(
        ([w, h, d]) => w === 640 && h === 640 && d.includes("0.25s"),
      ),
    );
    assert.equal(
      await page.getAttribute("#orb img", "src"),
      "/linger-v11/00-floating-ball-head.png",
    );
    assert.equal(await page.locator("canvas#flakes").count(), 1);
    await page.emulateMedia({ reducedMotion: "reduce" });
    assert.equal(
      await page
        .locator("#actor img.visible")
        .evaluate((n) => n.getAnimations().length),
      0,
    );
    await click("#voice");
    await wait("#actor[data-pose=listening-headphones]");
    assert.equal(
      await page
        .locator("#actor img.visible")
        .evaluate((n) => n.getAnimations().length),
      0,
    );
    await click("#voice");
    await wait("#actor[data-pose=idle]");
    await page.emulateMedia({ reducedMotion: "no-preference" });
    assert.match(await page.innerText("#dresser"), /组装模式/);
    await text("先用默认形象");
    await applied();
    await page.reload();
    await wait("#rail.shown");
    assert.equal(await page.isVisible("#dresser"), false);
    const previousPosts = events.length;
    await send("平时站着，回复时戴耳机敲键盘");
    await wait("#dresser.chat-fitting .primary:enabled");
    await send("换成青玉色，打字轻快一点");
    await wait("#dresser.chat-fitting .primary:enabled");
    assert.equal((await api()).profile.stage.color, "original");
    assert.equal(await page.locator(".fitPair canvas").count(), 2);
    await send("确认应用");
    await applied();
    await page.reload();
    await wait("#actor.snowPack[data-pose=idle]");
    assert.deepEqual((await api()).profile.stage, {
      idle: "stand",
      reply: "desk",
      pace: "quick",
      color: "jade",
    });
    assert(!events.slice(previousPosts).some((e) => e.state === "thinking"));
    await click("#undoLook");
    await wait("#actor img.visible");
    await click("#chatLook");
    await wait("#dresser.chat-fitting");
    await send("取消");
    await applied();
    assert.equal(
      await page.evaluate(() =>
        portrait.command("请推荐一副适合敲键盘时戴的耳机"),
      ),
      false,
    );
    await click("#companion");
    await text("用描述定制形象");
    for (const style of ["像素风", "简约扁平", "Q 版仙侠"]) {
      await text(style);
      assert.equal(await page.textContent(".candidate strong"), style);
    }
    await page.fill("#lookText", "大眼睛、白皮肤、仙气斗篷、粉蓝发饰");
    await page.press("#lookText", "Enter");
    assert.equal((await api()).profile.avatar, "");
    await click("#dresser .primary");
    await applied();
    for (const part of [
      "head",
      "eyes",
      "eyeball",
      "eyelids",
      "mouth",
      "hair-front",
      "hair-back",
      "body",
      "arm-left",
      "arm-right",
      "cloak",
      "accessories",
      "prop",
    ])
      assert(await page.locator("#actor ." + part).count(), part);
    assert.equal(
      await page
        .locator("#actor image,#actor text,#actor foreignObject")
        .count(),
      0,
    );
    assert.equal(await page.locator("#actor").innerText(), "");
    let info = await api();
    const key = info.profile.avatar,
      initial = info.costumes[key];
    assert.equal(initial.skin, "pale");
    assert.equal(initial.eyes, 3);
    assert.equal(initial.cape, "mist");
    assert.equal(initial.accessory, "bow");
    const originalIcon = await page.getAttribute("#orb img", "src");
    await send("/时间");
    await wait("#log .assistant");
    await wait("#new:enabled");
    assert(
      await page.evaluate(() =>
        getComputedStyle(
          document.querySelector("#log .assistant"),
          "::before",
        ).backgroundImage.includes(document.querySelector("#orb img").src),
      ),
    );
    await send("眼睛再大一点");
    await page.fill("#lookText", "换冬日斗篷");
    await page.press("#lookText", "Enter");
    await click("#dresser .primary");
    await applied();
    info = await api();
    const changed = info.costumes[info.profile.avatar];
    assert.equal(changed.cape, "winter");
    assert.equal(changed.eyes, 4);
    assert.equal(changed.trim, initial.trim);
    assert.equal(info.profile.previous, key);
    await click("#undoLook");
    await page.waitForFunction(
      (url) => document.querySelector("#orb img").src === url,
      originalIcon,
    );
    assert.equal((await api()).profile.avatar, key);
    assert.equal(await page.locator("#log .assistant").count(), 1);
    await page.reload();
    await wait("#actor .blink");
    assert.equal(await page.isVisible("#dresser"), false);
    await page.waitForFunction(
      () => document.querySelector("#rail").dataset.state === "idle",
    );
    const animations = () =>
      page.evaluate(() =>
        document
          .querySelector("#scene")
          .getAnimations({ subtree: true })
          .map((a) => a.animationName),
      );
    for (const anim of ["inhale", "drift"])
      assert((await animations()).includes(anim), anim);
    const snowFrame = () =>
      page.locator("canvas#flakes").evaluate((c) => c.toDataURL());
    const firstSnow = await snowFrame();
    await page.waitForTimeout(160);
    assert.notEqual(await snowFrame(), firstSnow, "雪层逐帧变化");
    // 检查逐帧驱动的视线、惯性、眨眼、随机手势和输入反应。
    await wait("#actor[data-gesture]");
    await page.waitForFunction(
      () =>
        parseFloat(
          document.querySelector("#actor .blink").style.scale.split(" ")[1],
        ) < 0.8,
    );
    await page.waitForFunction(
      () => document.querySelector("#actor").dataset.gesture === "stretch",
      null,
      { timeout: 27000 },
    );
    await page.mouse.move(16, 140);
    await page.waitForFunction(
      () =>
        parseFloat(document.querySelector("#actor .gaze").style.translate) < -3,
    );
    const hair = await page
      .locator("#actor .locks")
      .first()
      .evaluate((n) => n.style.rotate);
    await page.mouse.move(1315, 200);
    await page.waitForFunction(
      () =>
        parseFloat(document.querySelector("#actor .gaze").style.translate) > 1,
    );
    assert.notEqual(
      hair,
      await page
        .locator("#actor .locks")
        .first()
        .evaluate((n) => n.style.rotate),
    );
    await page.fill("#chat textarea", "正在输入");
    await wait("#actor[data-gesture=attentive]");
    await click("#scene");
    await wait("#actor:is([data-expression=shy],[data-expression=smile])");
    for (const [line, mood] of [
      ["今天工作很累", "care"],
      ["项目成功了", "joy"],
      ["谢谢你", "shy"],
      ["怎么了？", "curious"],
    ]) {
      await send(line);
      await wait("#actor[data-expression=" + mood + "]");
      await wait("#new:enabled");
    }
    await text("本机朗读");
    await wait("#rail[data-state=speaking]");
    const changes = await page.evaluate(async () => {
      const curves = [];
      for (let i = 0; i < 26; i++) {
        await new Promise((r) => setTimeout(r, 40));
        const values = document
          .querySelector("#actor .lips")
          .getAttribute("d")
          .match(/[0-9.]+/g)
          .map(Number);
        curves.push(values[7] - values[3]);
      }
      return Math.max(...curves) - Math.min(...curves);
    });
    assert(changes > 1, "音频驱动嘴部开合");
    await text("停止本机朗读");
    await wait("#rail[data-state=idle]");
    await click("#motion");
    await page.setInputFiles("[name=picture]", {
      name: "avatar.png",
      mimeType: "image/png",
      buffer: Buffer.from(info.pictures[key], "base64"),
    });
    await text("上传并选中");
    await wait(".faces button:nth-child(4) img");
    await text("保存形象与称呼");
    await wait("#actor .arm-left");
    await page.waitForSelector("dialog", { state: "hidden" });
    assert.equal(
      await page
        .locator("#actor image,#actor text,#actor foreignObject")
        .count(),
      0,
    );
    assert.match(
      await page.getAttribute("#orb img", "src"),
      /^data:image\/svg/,
    );
    await page.reload();
    await wait("#actor .arm-left");
    await click("#undoLook");
    await wait("#actor .blink");
    await click("#voice");
    await wait("#rail[data-state=listening]");
    assert((await animations()).includes("listen"));
    await click("#voice");
    const other = await page.context().newPage();
    await other.goto(page.url());
    await other.waitForSelector("#rail.shown");
    await send("/记住 偏好：测试用");
    await wait("#approval .primary");
    await other.waitForSelector("#rail[data-state=waiting]", { timeout: 4500 });
    assert((await animations()).includes("wave"));
    await click("#fold");
    await wait("#orb[data-state=waiting] span svg");
    await page.waitForFunction(
      () => !document.querySelector("#actor .head").style.rotate,
    );
    await click("#approval .primary");
    await wait("#orb[data-state=done]");
    await other.close();
    await page.waitForTimeout(450);
    const orb = await page.locator("#orb").boundingBox();
    await page.mouse.move(orb.x + 20, orb.y + 20);
    await page.mouse.down();
    await page.mouse.move(34, 234, { steps: 10 });
    await page.mouse.up();
    await page.waitForTimeout(350);
    const pos = await page.locator("#orb").boundingBox();
    assert(pos.x < 10 && Math.abs(pos.y - 208) < 3);
    await page.reload();
    await wait("#orb");
    await page.waitForTimeout(400);
    const restored = await page.locator("#orb").boundingBox();
    assert.equal(restored.x, pos.x);
    assert(Math.abs(restored.y - pos.y) < 3);
    await click("#orb");
    await wait("#rail.shown");
    for (const [state, part] of Object.entries({
      thinking: ".left",
      typing: ".keys",
      working: ".book",
      done: ".love",
      error: ".sweat",
      listening: ".phones",
      warming: ".arm",
      waiting: ".right",
      notifying: ".lean",
    })) {
      await page.evaluate((s) => setMood(s), state);
      await page.waitForTimeout(460);
      const partStyle = await page
        .locator("#actor " + part)
        .first()
        .evaluate((el) => {
          const s = getComputedStyle(el);
          return [Number(s.opacity), s.transform];
        });
      assert(partStyle[0] > 0, state);
      if ([".left", ".arm", ".right", ".lean"].includes(part))
        assert.notEqual(partStyle[1], "none");
    }
    await page.emulateMedia({ reducedMotion: "reduce" });
    assert.equal((await animations()).length, 0);
    await page.waitForFunction(
      () => !document.querySelector("#actor .head").style.rotate,
    );
    await page.emulateMedia({ reducedMotion: "no-preference" });
    await click("#motion");
    await page.selectOption("[name=sceneType]", "color");
    await page.fill("[name=sceneColor]", "#123456");
    await page.getByLabel("落雪粒子").uncheck();
    await page.getByLabel("减弱动效（静态姿势）").check();
    await text("保存形象与称呼");
    await wait("body.still #rail");
    assert.equal((await animations()).length, 0);
    assert.equal(await page.isVisible("#flakes"), false);
    assert.equal(
      await page.evaluate(
        () =>
          getComputedStyle(document.querySelector("#scene")).backgroundColor,
      ),
      "rgb(18, 52, 86)",
    );
    await click("#motion");
    for (const [label, file] of [
      ["导出选中头像", "avatar.png"],
      ["导出部件配置", "costume.json"],
    ]) {
      const [download] = await Promise.all([
        page.waitForEvent("download"),
        text(label),
      ]);
      assert.equal(download.suggestedFilename(), file);
      const content = fs.readFileSync(await download.path());
      if (file.endsWith(".png"))
        assert.equal(content.toString("base64"), info.pictures[key]);
      else assert.deepEqual(JSON.parse(content.toString()), initial);
    }
    await page.selectOption("[name=sceneType]", "image");
    await page.setInputFiles("[name=scenePicture]", {
      name: "bg.png",
      mimeType: "image/png",
      buffer: Buffer.from(info.pictures[key], "base64"),
    });
    await page.getByLabel("减弱动效（静态姿势）").uncheck();
    await page.uncheck("#identityForm input[type=checkbox]");
    await text("保存形象与称呼");
    await page.waitForSelector("dialog", { state: "hidden" });
    assert(
      await page.evaluate(() =>
        document
          .querySelector("#scene")
          .style.backgroundImage.includes("data:image/png"),
      ),
    );
    assert.equal((await animations()).length, 0);
    for (const width of [390, 320]) {
      await page.setViewportSize({ width, height: 650 });
      await wait("#orb");
      assert(
        await page.evaluate(
          () =>
            document.querySelector("#orb").getBoundingClientRect().bottom <=
              document.querySelector("#chat").getBoundingClientRect().top &&
            document.documentElement.scrollWidth <= innerWidth,
        ),
      );
      await click("#orb");
      await click("#fold");
    }
    await page.evaluate(() =>
      api("jobs", { kind: "reminder", text: "试验提醒" }),
    );
    await wait("#orb.unread");
    await wait("#orb.unread[data-state=idle] span svg");
    await click("#orb");
    await wait("#inboxHint");
    assert.match(await page.innerText("#inboxHint"), /提醒/);
    for (const state of [
      "waiting",
      "thinking",
      "working",
      "typing",
      "done",
      "delivery",
    ])
      assert(
        events.some((e) => e.state === state),
        state,
      );
    assert.deepEqual(errors, []);
    console.log("portrait OK");
  } finally {
    await browser.close();
    server.kill();
    server.once("exit", () => fs.rmSync(dir, { recursive: true, force: true }));
  }
})();
