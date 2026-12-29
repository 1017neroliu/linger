// 使用独立临时资料库验证页面导航和刷新恢复。
const { chromium } = require("playwright-core");
const assert = require("node:assert/strict");
const { spawn } = require("node:child_process");
const fs = require("node:fs"),
  os = require("node:os"),
  path = require("node:path");
const dir = fs.mkdtempSync(path.join(os.tmpdir(), "linger-ui-"));
const server = spawn("./run.sh", [], {
  env: { ...process.env, PORT: "18984", LINGER_DATA: dir },
  stdio: "inherit",
});
(async () => {
  const browser = await chromium.launch({ channel: "chrome" });
  try {
    for (const width of [1440, 820, 390, 320]) {
      const p = await browser.newPage({ viewport: { width, height: 844 } });
      p.setDefaultTimeout(4000);
      const errors = [];
      p.on("pageerror", (e) => errors.push(e.message));
      for (let i = 0; i < 30; i++) {
        if (server.exitCode !== null) throw Error("启动失败");
        if (await p.goto("http://127.0.0.1:18984").catch(() => null)) break;
        await p.waitForTimeout(100);
      }
      await p.waitForSelector("#examples button");
      async function menu() {
        if (width <= 760) await p.click("#menu");
      }
      async function check() {
        assert.deepEqual(
          await p.evaluate(() =>
            [
              ...document.querySelectorAll(
                "main,aside,dialog[open],#inboxView,header,#chat,section,body,html",
              ),
            ]
              .filter((x) => x.clientWidth && x.scrollWidth > x.clientWidth + 1)
              .map((x) => [x.tagName, x.id, x.clientWidth, x.scrollWidth]),
          ),
          [],
        );
        assert.deepEqual(errors, []);
      }
      await check();
      assert.equal(await p.getAttribute("html", "data-theme"), "studio");
      await p.waitForSelector("#intro #chat");
      assert.equal(await p.locator("#quickActions button").count(), 4);
      if (width === 1440) {
        await p.fill("#chat textarea", "保留这份草稿");
        await p.click("#toggleNav");
        assert(await p.locator("aside").isHidden());
        await p.keyboard.press("Control+k");
        await p.waitForSelector("#searchSessions:focus");
        await p.click("#dailyToggle");
        await p.click("#backToInput");
        assert.equal(await p.inputValue("#chat textarea"), "保留这份草稿");
        await p.fill("#chat textarea", "");
      }
      await menu();
      await check();
      assert.deepEqual(
        (await p.locator(".destinations button").allInnerTexts()).map((label) =>
          label.replace(/\s+\d+$/, ""),
        ),
        ["对话", "动态", "新闻", "点子", "产物"],
      );
      assert.equal(await p.locator("footer button").count(), 2);
      for (const [id, sel] of [
        ["inbox", ".inboxList"],
        ["news", ".newsDesk"],
        ["ideas", ".allIdeas"],
        ["library", ".studioBody form"],
        ["preferences", "#settingsIndex"],
      ]) {
        await p.click("#" + id);
        await p.waitForSelector(sel);
        await check();
        const url = p.url();
        await p.reload();
        await p.waitForSelector(sel);
        assert.equal(p.url(), url);
        await check();
        if (id === "preferences") {
          assert.equal(await p.locator("#settingsIndex h3").count(), 6);
          assert.equal(await p.locator(".settingsGroup").count(), 6);
          await p.click('[data-settings-group="models"]');
          await p.waitForSelector("#config");
          await p.click("#config");
          await p.waitForSelector("#probe");
          await p.reload();
          await p.waitForSelector("#probe");
          await check();
          await p.click("#up");
          await p.waitForSelector("#settingsIndex");
          await p.waitForSelector('[data-panel="models"]:not([hidden])');
          assert.equal(
            await p.getAttribute("#settingsIndex", "data-group"),
            "models",
          );
          await p.click('[data-panel="models"] .settingsBack');
          await p.waitForSelector(".settingsGroups:not([hidden])");
        }
        await p.keyboard.press("Escape");
        await p.waitForSelector("dialog[open],#inboxView:not([hidden])", {
          state: "hidden",
        });
        await menu();
      }
      await p.click("#inbox");
      await p.getByRole("button", { name: "巡检", exact: true }).click();
      await p.waitForSelector("[name=source]");
      await p.reload();
      await p.waitForSelector("[name=source]");
      await check();
      await p.click("#up");
      await p.waitForSelector(".inboxList");
      await p.keyboard.press("Escape");
      if (width === 320) {
        await menu();
        await p.click("#preferences");
        for (const [id, sel, group] of [
          ["watchSettings", "[name=selector]", "automation"],
          ["scheduleSettings", "[name=cron]", "automation"],
          ["reviewSettings", "[name=cron]", "automation"],
          ["backup", "article code", "data"],
          ["migration", ".extensions .controls button", "data"],
        ]) {
          if (
            (await p.getAttribute("#settingsIndex", "data-group")) !== group
          ) {
            if (await p.locator('[data-panel]:not([hidden])').count())
              await p.click(`[data-panel]:not([hidden]) .settingsBack`);
            await p.click(`[data-settings-group="${group}"]`);
          }
          await p.click("#" + id);
          await p.waitForSelector(sel);
          await check();
          await p.click("#up");
          await p.waitForSelector(`[data-panel="${group}"]:not([hidden])`);
        }
        await p.click('[data-panel="data"] .settingsBack');
        await p.waitForSelector(".settingsGroups:not([hidden])");
        await p.setViewportSize({ width: 320, height: 420 });
        const offset = await p.evaluate(() => {
          const drawer = document.querySelector("dialog");
          drawer.scrollTop = 220;
          return drawer.scrollTop;
        });
        assert(offset > 0);
        await p.reload();
        await p.waitForFunction(
          (top) => document.querySelector("dialog").scrollTop === top,
          offset,
        );
        await p.setViewportSize({ width: 320, height: 844 });
        await p.click("#close");
      }
      if (width <= 1060) {
        await p.waitForSelector("#orb");
        assert(
          await p.evaluate(
            () =>
              document.querySelector("#orb").getBoundingClientRect().bottom <=
              document.querySelector("#chat").getBoundingClientRect().top,
          ),
        );
      }
      if (width === 1440) {
        assert.equal(
          await p.evaluate(() =>
            sessionLabel({
              automatic: 1,
              title: "请帮我整理一份周会纪要，按照以下步骤来",
            }),
          ),
          "周会纪要 · 整理",
        );
        for (const text of ["[test] 临时记录", "时间安排"]) {
          await p.click("#new");
          await p.fill("#chat textarea", text);
          await p.click("#send");
          await p.waitForSelector("#new:enabled");
        }
        await p.click("#cleanTests");
        await p.getByText("仅选测试对话", { exact: false }).click();
        assert.equal(
          await p.locator(".archiveChoices input:checked").count(),
          1,
        );
        await p.click("#close");
        await p.locator(".sessionItem button:last-child").first().click();
        await p.fill("article input", "我的命名");
        await p.getByText("重命名", { exact: true }).click();
        await p.locator("nav").getByText("我的命名").waitFor();
        await p.fill("#searchSessions", "临时记录");
        await p.waitForTimeout(300);
        assert.equal(await p.locator(".sessionItem").count(), 1);
        await p.click("#library");
        await p.fill("[name=title]", "项目纪要");
        await p.fill("[name=prompt]", "整理会议记录");
        await p.click(".controls .primary");
        await p.getByText("编辑正文", { exact: true }).click();
        await p.waitForSelector("[name=body]");
        await p.reload();
        await p.waitForSelector("[name=body]");
        assert.equal(await p.inputValue("[name=body]"), "整理会议记录");
        await p.click("#close");
      }
      console.log(width, "OK");
      await p.close();
    }
  } finally {
    await browser.close();
    server.kill();
  }
})().catch((e) => {
  console.error(e);
  server.kill();
  process.exitCode = 1;
});
