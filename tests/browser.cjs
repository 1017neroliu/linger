const { chromium } = require("playwright-core"),
  assert = require("node:assert/strict");
const { spawn } = require("node:child_process"),
  fs = require("node:fs"),
  os = require("node:os"),
  path = require("node:path");
const dir = fs.mkdtempSync(path.join(os.tmpdir(), "linger-test-"));
const server = spawn("./run.sh", [], {
  env: { ...process.env, PORT: "18765", LINGER_DATA: dir },
  stdio: "inherit",
});
(async () => {
  const browser = await chromium.launch({ channel: "chrome", headless: true });
  try {
    const page = await browser.newPage({
      viewport: { width: 1280, height: 800 },
    });
    await page.addInitScript(() => {
      window.addEventListener("linger-state", (e) =>
        queueMicrotask(() => {
          if (document.querySelector("#companion")?.dataset.state === e.detail)
            sessionStorage.setItem("seen-" + e.detail, "1");
        }),
      );
    });
    const errors = [];
    page.on("pageerror", (e) => errors.push(String(e)));
    page.setDefaultTimeout(4500);
    for (let i = 0; i < 30; i++) {
      if (server.exitCode !== null) throw Error("test server failed");
      if (await page.goto("http://127.0.0.1:18765").catch(() => null)) break;
      await page.waitForTimeout(100);
    }
    await page.waitForSelector("#examples button");
    await page.evaluate(() => api("rhythm", { start: 0, end: 0, cap: 3 }));
    assert.equal(await page.inputValue("#theme"), "studio");
    for (const id of ["ink", "armor", "geek"]) {
      await page.fill("#chat textarea", "未发送的草稿");
      await page.click("#preferences");
      await page.selectOption("#theme", id);
      await page.click("#close");
      assert.equal(await page.inputValue("#chat textarea"), "未发送的草稿");
      await page.reload();
      await page.waitForSelector("#examples button");
      assert.equal(await page.inputValue("#theme"), id);
      await page.waitForSelector(".reactor.custom img", { state: "attached" });
      assert.equal(
        await page.getAttribute(".reactor img", "src"),
        "http://127.0.0.1:18765/linger-v11/01-idle.png",
      );
      await page.setViewportSize({ width: 320, height: 568 });
      assert.ok(
        await page.evaluate(() =>
          ["body", "header", "section", "#chat"].every((sel) => {
            const el = document.querySelector(sel);
            return el.scrollWidth <= el.clientWidth;
          }),
        ),
      );
      await page.setViewportSize({ width: 1280, height: 800 });
    }
    await page.screenshot({ path: "/tmp/linger-screen.png" });
    const send = async (text) => {
      await page.fill("#chat textarea", text);
      await page.click("#send");
    };
    const done = async () =>
      page.waitForSelector("#new:enabled", { state: "attached" });
    const approve = async (text, accept = true) => {
      await send(text);
      await page.click(
        accept ? "#approval .primary" : "#approval button:first-of-type",
      );
      await done();
    };
    await approve("/记住 推荐餐厅先报价格");
    await page.click("#new");
    await send("/记忆");
    await done();
    assert.match(await page.innerText(".assistant"), /先报价格/);
    await approve("/写入 demo.md 第一版");
    await approve("/写入 demo.md 第二版");
    await approve("/写入 demo.md 第三版", false);
    const content = () =>
      fs.readFileSync(path.join(dir, "workspace", "demo.md"), "utf8");
    assert.equal(content(), "第二版");
    await send("/写入 demo.md 停止");
    await page.waitForSelector("#approval button");
    await page.click("#send");
    await done();
    await page.waitForTimeout(300);
    assert.equal(content(), "第二版");
    await send("/命令 rm");
    await done();
    assert.match(await page.innerText("#log"), /已拦截/);
    await page.click("#preferences");
    await page.click('[data-settings-group="data"]');
    await page.click("#audit");
    await page.waitForSelector("article .row");
    assert.match(await page.innerText("article"), /demo.md/);
    await page.click("#close");
    await page.click("#preferences");
    await page.click('[data-settings-group="memory"]');
    await page.click("#memory");
    await page.fill("article textarea", "测试档案");
    await page.click("article .primary");
    await page.waitForSelector("dialog", { state: "hidden" });
    await page.click("#preferences");
    await page.click('[data-settings-group="models"]');
    await page.click("#config");
    await page.selectOption("article select", "openai");
    await page.fill("[name=key]", "sk-synthetic-123456789");
    await page.click("article .primary");
    await page.waitForSelector("dialog", { state: "hidden" });
    await page.goto("http://127.0.0.1:18765/");
    await page.waitForSelector("nav button");
    await page.click("nav button");
    await page.waitForSelector(".assistant");
    assert.match(await page.innerText("#log"), /已停止生成/);
    await page.click("#preferences");
    await page.click('[data-settings-group="models"]');
    await page.click("#config");
    assert.match(await page.innerText("#fingerprint"), /SHA-256/);
    assert.equal(await page.inputValue("[name=key]"), "");
    await page.click("#close");
    await page.click("#new");
    await page.setViewportSize({ width: 375, height: 740 });
    await page.click("#menu");
    await page.click("#preferences");
    await page.click('[data-settings-group="memory"]');
    await page.click("#memory");
    assert.equal(await page.inputValue("article textarea"), "测试档案");
    await page.click("#close");
    assert.equal(
      await page.evaluate(() => document.documentElement.scrollWidth),
      375,
    );
    await page.click("#menu");
    await page.click("#preferences");
    await page.click('[data-settings-group="memory"]');
    await page.click("#lookup");
    await page.fill("article input:visible", "餐厅");
    await page.click("article .primary");
    await page.waitForSelector("article .row");
    assert.match(await page.innerText("article"), /长期记忆/);
    await page.click("#close");
    await page.click("#menu");
    await page.click("#inbox");
    await page.locator("#inboxView").getByText("任务中心").click();
    await page.click("article .primary");
    await page.fill("#schedule textarea", "会议准备");
    await page.selectOption("[name=plan]", "now");
    await page.click("#schedule .primary");
    await page.waitForSelector("#taskRows .row");
    await page.click("#close");
    await page.waitForSelector("#orb.unread", { state: "attached" });
    assert.equal(await page.locator("#log .delivery").count(), 0);
    await page.click("#menu");
    await page.click("#inbox");
    await page.getByText("会议准备", { exact: true }).first().waitFor();
    await page.click("#inboxView .feedHead button:last-child");
    await page.click("#menu");
    await page.click("#preferences");
    await page.click('[data-settings-group="connections"]');
    await page.click("#tools");
    await page.getByText("接入时间服务").click();
    await page.getByText("get_current_time", { exact: true }).click();
    await page.locator("details[open] button").click();
    await page.click("#send");
    await page.click("#approval .primary");
    await done();
    assert.match(await page.innerText("#log"), /Asia\/Shanghai/);
    await page.click("#menu");
    await page.click("#library");
    const tab = async (title) =>
      page.locator(".switches").getByText(title, { exact: true }).click();

    await page.fill("[name=title]", "验收清单");
    await page.fill("[name=prompt]", "第一稿");
    await page.selectOption("[name=format]", "check");
    await page.click(".controls .primary");
    await page.getByText("编辑正文", { exact: true }).click();
    await page.fill("[name=body]", "第二稿");
    await page.getByText("另存为新版本").click();
    await page.getByText("第二稿", { exact: true }).first().waitFor();
    await page.check(".preview input");
    const download = page.waitForEvent("download");
    await page.locator("dialog").getByText("导出此版本").click();
    const item = await download;
    assert.match(fs.readFileSync(await item.path(), "utf8"), /第二稿/);
    await tab("历史版本");
    assert.equal(await page.locator(".draftPane .sheet").count(), 2);
    await page
      .locator(".draftPane .sheet")
      .last()
      .getByText("预览此版")
      .click();
    assert.match(await page.innerText(".preview"), /第一稿/);
    await tab("提交修改意见");
    await page.waitForSelector("textarea[name=feedback]");
    assert.equal(await page.isDisabled(".draftPane button.primary"), true);
    await page.getByText("返回产物").click();
    await page.click("#close");
    await page.click("#menu");
    await page.click("#preferences");
    await page.click('[data-settings-group="models"]');
    await page.click("#budget");
    await page.click(".controls details summary");
    const oldBudget = await page.waitForSelector("[name=daily]");
    await page.fill("[name=daily]", "1");
    await page.click(".controls .primary");
    await oldBudget.waitForElementState("hidden");
    await page.waitForFunction(
      () => document.querySelector("[name=daily]")?.value === "1",
    );
    await page.click("#close");
    await page.click("#menu");
    await page.click("#inbox");
    await tab("关系");
    await page.fill("[name=person]", "小李");
    await page.fill("[name=link]", "加入");
    await page.fill("[name=other]", "读书会");
    await page.click(".controls .primary");
    await page.locator(".sheet").waitFor();
    assert.match(await page.innerText(".sheet"), /读书会/);
    assert.equal(
      await page.evaluate(
        () =>
          document.querySelector("dialog").scrollWidth <=
          document.querySelector("dialog").clientWidth,
      ),
      true,
    );
    await page.click("#close");
    await page.click("#menu");
    await page.click("#new");
    const markdown =
      "### 报告\n\n**重点**\n\n---\n\n| 一 | 二 | 三 | 四 | 五 | 六 |\n| --- | --- | --- | --- | --- | --- |\n| A | B | C | D | E | F |\n\n```js\nconst a=1;\n```\n\n<img src=x onerror=alert(1)>\n\n[危险](javascript:alert(1))";
    await approve("/写入 预览.md " + markdown);
    await approve("/读取 预览.md");
    const reply = page.locator("#log .assistant").last();
    assert.equal(await reply.locator("table td").count(), 6);
    assert.equal(await reply.locator("img,script,a").count(), 0);
    assert.equal(await reply.locator("h3,strong,hr,pre code").count(), 4);
    const saving = page.waitForEvent("download");
    await reply.getByText("导出 Markdown").click();
    assert.equal(
      fs.readFileSync(await (await saving).path(), "utf8"),
      "路径存在（文件）：预览.md\n" + markdown,
    );
    await reply.getByText("保存为产物并编辑").click();
    await page.getByText("保存并打开").click();
    await page.fill("[name=body]", markdown + "\n\n段落。".repeat(100));
    await page.getByText("另存为新版本").click();
    await page.waitForSelector(".preview table");
    assert.equal(
      await page.evaluate(() => {
        const d = document.querySelector("dialog");
        d.scrollTop = d.scrollHeight;
        const bar = document.querySelector(".draftBar").getBoundingClientRect();
        return (
          d.scrollWidth <= d.clientWidth &&
          bar.top >= 0 &&
          bar.bottom < innerHeight
        );
      }),
      true,
    );
    await page.click("#close");
    await page.click("#menu");
    await page.click("#library");
    await page.waitForSelector(".sheet");
    await page.click("#close");
    await page.goto("http://127.0.0.1:18765/");
    await page.click("#menu");
    await page.waitForSelector("nav button");
    await page.locator("nav button").first().click();
    await page.waitForSelector(".assistant table");
    assert.equal(await page.locator("#log .delivery").count(), 0);
    assert.equal(
      await page.evaluate(() => document.documentElement.scrollWidth),
      375,
    );
    await page.evaluate(() => {
      const before =
        "### 榜单\n\n1. 旧条目\n2. 第二名\n\n### 报价\n\n| 产品 | 价格 |\n| --- | --- |\n| 商品 | 10 |";
      const after = before.replace("旧条目", "新条目");
      message(
        "delivery",
        `2026-12-15T10:00:00+08:00 · 定时巡检发现「榜单」有变化\n原值：${before}\n新值：${after}\n来源：https://example.com/`,
      );
      modal("巡检");
      watchCard(panel, {
        text: "榜单",
        url: "https://example.com/",
        baseline: after,
        previous: before,
        checked: new Date().toISOString(),
      });
    });
    assert.equal(await page.locator(".watchIndex button").count(), 2);
    await page.locator(".watchIndex button").last().click();
    assert.equal(await page.locator(".watchCard>.watchBody table").count(), 1);
    assert.equal(await page.locator(".watchCard>.watchBody ol li").count(), 2);
    assert.equal(
      await page.evaluate(
        () =>
          document.querySelector("dialog").scrollWidth <=
          document.querySelector("dialog").clientWidth,
      ),
      true,
    );
    await page.click("#close");
    assert.match(await page.innerText(".watchNotice .added"), /新条目/);
    assert.doesNotMatch(await page.innerText(".watchNotice .added"), /第二名/);
    assert.match(await page.innerText(".watchNotice .removed"), /旧条目/);
    await page.click("#menu");
    await page.click("#inbox");
    await tab("巡检");
    await page.selectOption("[name=source]", "host");
    await page.fill("[name=title]", "资源采样");
    await page.click(".controls details summary");
    await page.fill("[name=start]", "0");
    await page.fill("[name=end]", "0");
    await page.click(".controls .primary");
    await page.waitForSelector(".hostCard progress", { timeout: 8000 });
    assert.equal(await page.locator(".hostCard progress").count(), 3);
    assert.equal(
      await page.evaluate(
        () =>
          document.querySelector("dialog").scrollWidth <=
          document.querySelector("dialog").clientWidth,
      ),
      true,
    );
    await page.click("#close");
    await page.click("#menu");
    await page.click("#preferences");
    await page.click('[data-settings-group="memory"]');
    await page.click("#memory");
    await page.fill("article textarea", "长期：学习人工智能 Agent 技术");
    await page.click("article .primary");
    await page.waitForSelector("dialog", { state: "hidden" });
    await page.click("#menu");
    await page.click("#preferences");
    await page.click('[data-settings-group="memory"]');
    await page.click("#organize");
    await page.getByText("立即整理", { exact: true }).click();
    await page.getByText("新增 1 条，标记过期 0 条", { exact: true }).waitFor();
    assert.match(await page.innerText("#reviewStatus"), /来源 用户档案/);
    await page.getByText("立即整理", { exact: true }).click();
    await page.getByText("没有新增条目", { exact: true }).waitFor();
    assert.match(await page.innerText("#reviewStatus"), /已存在 1 条/);
    await page.getByText("查看长期记忆", { exact: true }).click();
    await page.waitForSelector("article textarea");
    assert.equal(await page.inputValue("article select"), "MEMORY.md");
    assert.match(
      await page.inputValue("article textarea"),
      /学习人工智能 Agent 技术/,
    );
    await page.click("#close");
    await page.click("#menu");
    await page.click("#preferences");
    await page.click('[data-settings-group="connections"]');
    await page.click("#extensions");
    await page.fill(".extensions [name=name]", "周报助手");
    await page.fill(".extensions [name=phrase]", "周报");
    await page.fill(".extensions [name=body]", "1. 对照目标\n2. 核对结果");
    await page.click(".extensions form .primary");
    await page.getByText("周报助手 · v1").waitFor();
    await page.click("#close");
    await send("我的周报");
    await done();
    await page
      .locator("#log .assistant")
      .last()
      .getByText("将这些步骤保存为技能")
      .click();
    assert.match(await page.inputValue(".extensions textarea"), /核对结果/);
    await page
      .locator(".extensions .results")
      .getByText("停用", { exact: true })
      .click();
    await page.getByText("周报助手 · v2").waitFor();
    await tab("私聊渠道");
    await page.getByText("Telegram", { exact: true }).waitFor();
    await page
      .locator(".extensions [name=token]")
      .first()
      .fill("123456:xxxxxxxxxxxxxxxxxxxxxxx");
    await page.locator(".extensions form .primary").first().click();
    await page.getByText("生成配对码", { exact: true }).click();
    await page.getByText(/linger-pair /).waitFor();
    await tab("Google 服务");
    await page.getByText("Google OAuth").waitFor();
    assert.equal(await page.locator(".extensions input:checked").count(), 0);
    await page.click("#up");
    await page.waitForSelector('[data-panel="connections"]:not([hidden])');
    await page.click('[data-panel="connections"] .settingsBack');
    await page.click('[data-settings-group="data"]');
    await page.click("#migration");
    await page.getByText("运行安全检查").click();
    await page.waitForSelector(".extensions .controls .sheet");
    assert.ok(
      await page.evaluate(
        () =>
          document.querySelector("dialog").scrollWidth <=
          document.querySelector("dialog").clientWidth,
      ),
    );
    await page.click("#close");
    let requests = 0;
    await page.route("**/api/chat", async (route) => {
      requests++;
      await page.waitForTimeout(1200);
      const events = [
        ["sid", 8],
        ["text", "## 未完成的章节"],
        ["error", "本轮已达到 900 秒执行时限，已停止"],
        ["state", "空闲"],
      ];
      await route.fulfill({
        contentType: "application/x-ndjson",
        body: events
          .map(([kind, value]) => JSON.stringify({ kind, value }) + "\n")
          .join(""),
      });
    });
    await send("学习agent 技术");
    await page.getByText(/等待回复 · /).waitFor();
    await done();
    await page.waitForSelector(".partial h2");
    await page.getByText("将原问题填回输入框").last().click();
    assert.equal(await page.inputValue("#chat textarea"), "学习agent 技术");
    assert.equal(requests, 1);
    await page.click("#menu");
    await page.waitForSelector("#companion[data-state=error]");
    await page.waitForSelector("#companion[data-state=idle]");
    assert.equal(await page.innerText("#status"), "待机");
    await page.click("#companion");
    await page.getByText("本机服务正常").waitFor();
    await page.fill("[name=name]", "小叶");
    await page.uncheck("#identityForm input[type=checkbox]");
    await page.getByText("保存形象与称呼").click();
    await page.waitForSelector("body.still #face img", { state: "attached" });
    await page.reload();
    await page.waitForSelector("body.still #face img", { state: "attached" });
    assert.equal(await page.textContent("#brandName"), "小叶");
    const custom = await page.getAttribute("#face img", "src");
    for (const theme of ["ink", "armor", "geek"]) {
      await page.click("#menu");
      await page.click("#preferences");
      await page.selectOption("#theme", theme);
      await page.click("#close");
      assert.equal(await page.getAttribute(".reactor img", "src"), custom);
    }
    await page.click("#shortcuts");
    await page
      .locator("article")
      .getByText("查看记忆", { exact: true })
      .click();
    assert.equal(await page.inputValue("#chat textarea"), "/记忆");
    for (const state of [
      "warming",
      "working",
      "waiting",
      "thinking",
      "error",
      "done",
      "notifying",
    ])
      assert.equal(
        await page.evaluate((k) => sessionStorage.getItem("seen-" + k), state),
        "1",
        state,
      );
    assert.deepEqual(errors, []);
    console.log("browser OK");
  } finally {
    await browser.close();
  }
})()
  .catch((e) => {
    console.error(e);
    process.exitCode = 1;
  })
  .finally(() => {
    server.kill();
    server.on("exit", () => fs.rmSync(dir, { recursive: true, force: true }));
  });
