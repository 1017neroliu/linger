// 定制只复用主输入框，预览指令不写入聊天历史，也不发给模型。
const chatLook = (() => {
  const trigger = $("#chatLook"),
    box = $("#dresser"),
    placeholder = input.placeholder;
  const names = {
    natural: "自然待机",
    stand: "站立",
    listen: "戴耳机",
    desk: "耳机 + 键盘",
    keys: "键盘",
    original: "原色",
    jade: "青玉",
    rose: "樱粉",
    violet: "紫藤",
    blue: "雾蓝",
    normal: "正常",
    soft: "轻柔",
    quick: "轻快",
  };
  let draft = null,
    base,
    raf,
    sequence = 0,
    saving = false;
  const reduced = matchMedia("(prefers-reduced-motion: reduce)");
  function close() {
    if (!draft) return;
    draft = null;
    sequence++;
    cancelAnimationFrame(raf);
    trigger.setAttribute("aria-pressed", "false");
    input.placeholder = placeholder;
    box.classList.remove("chat-fitting");
  }
  function parse(text) {
    const patch = {};
    if (/恢复默认|默认形象|还原默认/.test(text))
      return { ...snowPortrait.defaults };
    for (const clause of text.split(/[，。；、,;\n]/)) {
      const color = clause.match(
        /紫藤|紫色?|雾蓝|蓝色?|青玉|薄荷绿|绿色?|樱粉|粉色?|原色|原来[的]?颜色/,
      );
      if (color)
        patch.color = /紫/.test(color[0])
          ? "violet"
          : /蓝/.test(color[0])
            ? "blue"
            : /绿|青/.test(color[0])
              ? "jade"
              : /粉/.test(color[0])
                ? "rose"
                : "original";
      if (/自然待机|偶尔伸懒腰|左右看/.test(clause)) patch.idle = "natural";
      if (/站着|站立|站好|别乱动|不要伸懒腰/.test(clause)) patch.idle = "stand";
      const ear = /耳机/.test(clause),
        keys = /键盘|打字/.test(clause);
      const remove = /(摘|去掉|不要|不戴|不用|取下|关掉).{0,3}耳机/.test(
        clause,
      );
      if (
        /平时|空闲|待机/.test(clause) &&
        ear &&
        !/回复|聊天|对话|打字/.test(clause)
      )
        patch.idle = remove ? "stand" : "listen";
      else if (remove || /只.{0,2}(敲键盘|打字)/.test(clause))
        patch.reply = "keys";
      else if (ear && /不敲|不用键盘|不要键盘/.test(clause))
        patch.reply = "listen";
      else if (ear && keys) patch.reply = "desk";
      else if (ear) patch.reply = /只戴|不敲/.test(clause) ? "listen" : "desk";
      else if (
        keys &&
        /敲|切换|回复/.test(clause) &&
        !/快|慢|轻柔/.test(clause)
      )
        patch.reply = "keys";
      if (/轻柔|慢点|慢一|轻一点|温柔/.test(clause)) patch.pace = "soft";
      if (/轻快|快点|快一|活泼/.test(clause)) patch.pace = "quick";
      if (/正常速度|正常节奏/.test(clause)) patch.pace = "normal";
    }
    return patch;
  }
  async function confirmLook() {
    if (saving || !draft) return;
    const p = portrait.profile();
    if (base !== p) {
      $("#fitNote").textContent = "形象已改变，请取消后重新试穿。";
      return;
    }
    saving = true;
    try {
      await portrait.select(undefined, draft);
      input.focus();
    } catch (e) {
      if ($("#fitNote")) $("#fitNote").textContent = e.message;
    } finally {
      saving = false;
    }
  }
  function render(note = "") {
    const token = ++sequence;
    cancelAnimationFrame(raf);
    box.replaceChildren();
    const heading = add(box, "div", "", "lookHeading");
    add(heading, "strong", "试穿形象");
    add(heading, "small", "本机预览 · 不发送给模型");
    const row = add(box, "div", "", "fitPair");
    const slots = [
      "平时 · " + names[draft.idle],
      "回复 · " + names[draft.reply],
    ].map((label) => {
      const el = add(row, "div", "");
      add(el, "span", label);
      return el;
    });
    add(
      box,
      "small",
      note ||
        `${names[draft.color]} · ${names[draft.pace]}节奏。继续在聊天框描述，或点选下面的搭配。`,
    ).id = "fitNote";
    const choices = add(box, "div", "", "styleChoices");
    for (const text of [
      "平时站立，回复戴耳机敲键盘",
      "只敲键盘",
      "自然待机",
      "青玉",
      "紫藤",
      "樱粉",
      "雾蓝",
      "原色",
      "轻柔",
      "轻快",
    ])
      action(choices, text, () => command(text));
    const buttons = add(box, "div", "", "lookButtons");
    const ok = action(buttons, "确认应用", confirmLook, true);
    ok.disabled = true;
    action(buttons, "取消", () => {
      portrait.dismiss();
      input.focus();
    });
    if (base.previous != null)
      action(buttons, "回退上一版", () => portrait.select());
    action(buttons, "改发型和服饰", () => {
      portrait.dismiss();
      portrait.assemble("");
    });
    snowPortrait
      .preview(draft)
      .then(({ images, desk }) => {
        if (token !== sequence) return;
        slots[0].prepend(images[draft.idle === "listen" ? 5 : 0]);
        slots[1].prepend(
          draft.reply === "listen" ? images[5].cloneNode() : desk.output,
        );
        if (draft.reply === "listen" && images[5].tagName === "CANVAS")
          slots[1].firstChild.getContext("2d").drawImage(images[5], 0, 0);
        ok.disabled = false;
        const start = performance.now();
        let last = -Infinity;
        function play(t) {
          if (token !== sequence || draft.reply === "listen") return;
          if (
            reduced.matches ||
            document.body.classList.contains("still") ||
            t - start > 5000
          ) {
            desk.paint(0, false);
            return;
          }
          if (t - last > { soft: 230, normal: 145, quick: 96 }[draft.pace]) {
            desk.pulse(t);
            last = t;
          }
          desk.paint(t, true);
          raf = requestAnimationFrame(play);
        }
        raf = requestAnimationFrame(play);
        scroll();
      })
      .catch(() => {
        if (token === sequence)
          $("#fitNote").textContent = "素材加载失败，请刷新后重试。";
      });
    scroll();
    input.focus();
  }
  function begin() {
    if (!portrait.profile() || controller) return false;
    portrait.dismiss();
    base = portrait.profile();
    draft = { ...(base.stage || snowPortrait.defaults) };
    box.hidden = false;
    box.dataset.author = base.name;
    box.classList.add("chat-fitting");
    trigger.setAttribute("aria-pressed", "true");
    input.placeholder = "例如：平时站着，聊天时戴耳机敲键盘；衣服换成紫藤色";
    return true;
  }
  function command(text) {
    if (!text || (text.startsWith("/") && !/^\/形象/.test(text))) return false;
    // 普通聊天只识别短而明确的换装请求，描述、教程和购物问题交给对话模型。
    if (!draft && (text.length > 180 || text.includes("\n"))) return false;
    const explicit =
      /^(?:\/形象|定制动作|修改动作|试穿形象|设置形象|换个造型|换个形象|给你换个造型|定制形象)/.test(
        text,
      );
    const related =
      /耳机|敲键盘|待机|站立|站着|自然待机|青玉|雾蓝|紫藤|樱粉|原色|打字节奏/.test(
        text,
      );
    const looks =
      /长发|短发|发饰|头发|眼睛|肤色|衣服|裙子|斗篷|蝴蝶结|像素风|扁平|古风|仙侠|[紫粉蓝绿]色/.test(
        text,
      );
    const request =
      /^(?:灵儿[，, ]*)?(?:请|我希望你|我想让你|希望你|让你|帮我|给你|把你|你|以后|平时|空闲|待机|回复时|聊天时|对话时|对话的时候|聊天的时候|正常时|正常是|正常站|戴上?耳机|摘下耳机|只敲键盘|换成|换上|穿上|修改形象|换形象|换头像|改形象)/.test(
        text,
      );
    const unrelated =
      /为什么|如何|怎么|有什么|推荐|写一|解释|购买|买|教程|分析|文章|代码|方案|搜索|帮我找|比较|区别|翻译|介绍|画一|生成|[？?]/.test(
        text,
      );
    if (!draft && !explicit && (!request || unrelated || (!related && !looks)))
      return false;
    if (
      !draft &&
      !explicit &&
      !related &&
      /^(修改形象|换形象|换头像|改形象)/.test(text)
    )
      return false;
    if (saving) return true;
    if (!draft && !begin()) return false;
    if (/^(?:取消|退出|算了|不改了)$/.test(text)) {
      portrait.dismiss();
      return true;
    }
    if (/^(?:确认应用|就这样|应用|确认|保存形象)$/.test(text)) {
      if (!$("#dresser .primary")?.disabled) confirmLook();
      return true;
    }
    if (
      /头发|长发|短发|发饰|肤色|眼睛|斗篷|蝴蝶结|像素风|扁平|古风|仙侠/.test(
        text,
      )
    ) {
      portrait.dismiss();
      return portrait.assemble(text);
    }
    const patch = parse(text);
    Object.assign(draft, patch);
    render(
      Object.keys(patch).length
        ? ""
        : "没识别出要改的部件。试试「雾蓝色，敲键盘慢一点」。输入「取消」返回聊天。",
    );
    return true;
  }
  trigger.onclick = () => {
    if (draft) portrait.dismiss();
    else if (begin()) render();
    input.focus();
  };
  input.addEventListener("keydown", (e) => {
    if (draft && e.key === "Escape") portrait.dismiss();
  });
  return { close, command, opened: () => !!draft };
})();
