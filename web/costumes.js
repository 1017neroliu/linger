// 可编辑部件只接受本地枚举和颜色。预留逐状态的序列帧清单。
const costumePack = (() => {
  const styles = { fairy: "Q 版仙侠", flat: "简约扁平", pixel: "像素风" };
  const frames = {
    idle: [],
    warming: [],
    thinking: [],
    typing: [],
    listening: [],
    working: [],
    waiting: [],
    notifying: [],
    error: [],
    done: [],
  };
  const colors = {
    粉蓝: "#f6aeca",
    粉: "#ffa7c9",
    蓝: "#709ce3",
    白: "#f2f5ff",
    银: "#bdcce7",
    紫: "#ac8bda",
    红: "#e36570",
    橙: "#ef935c",
    黄: "#ffda70",
    金: "#efbe68",
    绿: "#75bd98",
    青: "#70c7c4",
    黑: "#283145",
    棕: "#895944",
    灰: "#8793aa",
  };
  function preset(style) {
    const fairy = style === "fairy",
      pixel = style === "pixel";
    return {
      style,
      eyes: fairy ? 2 : 1,
      skin: fairy ? "pale" : "peach",
      cape: fairy ? "mist" : "plain",
      hair: fairy ? "#aec9ed" : pixel ? "#40566d" : "#3c3844",
      cloth: fairy ? "#94c5ed" : pixel ? "#de9265" : "#85c3ab",
      trim: fairy ? "#f6aeca" : "#ffce78",
      accessory: fairy ? "flower" : "star",
      length: fairy ? "long" : "short",
    };
  }
  function revise(base, text) {
    const style = /像素/.test(text)
      ? "pixel"
      : /仙侠|古风|[Qq]版/.test(text)
        ? "fairy"
        : /扁平|简约/.test(text)
          ? "flat"
          : null;
    const c = style && style !== base.style ? preset(style) : { ...base };
    if (/大眼|眼[睛眸]*.{0,4}大/.test(text)) c.eyes = Math.min(4, c.eyes + 1);
    if (/小眼|眼[睛眸]*.{0,4}小/.test(text)) c.eyes = Math.max(0, c.eyes - 1);
    if (/白皮|白皙|肤色.{0,3}白|皮肤.{0,3}白/.test(text)) c.skin = "pale";
    if (/小麦|健康肤/.test(text)) c.skin = "tan";
    if (/深肤|棕皮/.test(text)) c.skin = "brown";
    if (/自然肤|桃色肤/.test(text)) c.skin = "peach";
    if (/冬|毛绒|毛领|雪/.test(text)) c.cape = "winter";
    else if (/仙气|薄纱|轻纱|飘逸/.test(text)) c.cape = "mist";
    else if (/普通|去掉斗篷|不要斗篷|夏装/.test(text)) c.cape = "plain";
    if (/长发/.test(text)) c.length = "long";
    if (/短发/.test(text)) c.length = "short";
    if (/蝴蝶结|发饰|发带/.test(text)) c.accessory = "bow";
    if (/花朵|花饰|发簪/.test(text)) c.accessory = "flower";
    if (/星星|星形/.test(text)) c.accessory = "star";
    if (/(?:不要|去掉|摘掉|无).{0,2}(发饰|蝴蝶结|花饰|星星)/.test(text))
      c.accessory = "none";
    for (const clause of text.split(/[，,。；、和\s]+/)) {
      const color =
        colors[clause.match(/粉蓝|[粉蓝白银紫红橙黄金绿青黑棕灰]/)?.[0]];
      if (!color || /皮|肤/.test(clause)) continue;
      if (/发饰|发带|蝴蝶结|花饰|发簪|星星/.test(clause)) c.trim = color;
      else if (/发/.test(clause)) c.hair = color;
      else c.cloth = color;
    }
    return c;
  }
  const skin = {
    pale: "#fff5ed",
    peach: "#ffdfcc",
    tan: "#e9b397",
    brown: "#bb816d",
  };
  const star = "M0 -9Q1 -1 8 0Q1 1 0 9Q-1 1 -8 0Q-1 -1 0 -9Z";
  const winterLook = () => ({
    ...preset("fairy"),
    cape: "winter",
    accessory: "bow",
    eyes: 3,
  });
  function draw(c, scope = "stage", icon = false) {
    const { hair, cloth, trim } = c,
      skinTone = skin[c.skin],
      winter = c.cape === "winter",
      fairy = c.style === "fairy";
    if (
      ![hair, cloth, trim].every((v) => /^#[a-f0-9]{6}$/.test(v)) ||
      !skinTone ||
      !Number.isInteger(c.eyes) ||
      !/^[a-z]+$/.test(scope)
    )
      throw Error("形象参数无效");
    const both = (f) =>
      f("left") +
      `<g transform="translate(280 0) scale(-1 1)">${f("right")}</g>`;
    const paint = (id) => `url(#${scope}-${id})`;
    const gradient = (id, a, b) =>
      `<linearGradient id="${scope}-${id}" x2="0" y2="1"><stop stop-color="${a}"/><stop offset="1" stop-color="${b}"/></linearGradient>`;
    const glint = (x, y, s, color = "#fff") =>
      `<path transform="translate(${x} ${y}) scale(${s})" fill="${color}" stroke="none" d="${star}"/>`;
    const jewel = `<path fill="#fff4cf" stroke="#bc8c75" stroke-width="1.4" d="M0 -10L8 0 0 10 -8 0Z"/><path fill="#79bddd" stroke="none" d="M0 -6L4 0 0 6 -4 0Z"/>`;
    const ribbon = `<path fill="${trim}" d="M-3 1C-15 2 -20 16 -32 20L-23 22 -24 29Q-4 20 3 4Z"/><path fill="${cloth}" d="M1 4Q2 20 17 28L16 19 24 17Q11 13 6 1Z"/><path fill="${paint("rose")}" d="M0 0Q-34 -26 -27 3Q-25 20 0 4Z"/><path fill="${paint("ice")}" d="M0 2Q21 -30 24 -12Q31 14 0 5Z"/><path stroke="#fff" fill="none" d="M-20 0L-6 2M7 -1L17 -8"/>${jewel}`;
    const flower =
      Array.from(
        { length: 5 },
        (_, i) =>
          `<ellipse transform="rotate(${72 * i})" cy="-10" rx="6.5" ry="10" fill="${paint("rose")}"/>`,
      ).join("") + jewel;
    const ornament = {
      bow: ribbon,
      flower,
      star: glint(0, 0, 2.3, trim) + jewel,
      none: "",
    }[c.accessory];
    const iris = `<ellipse cy="1" rx="15.2" ry="19.6" fill="${paint("iris")}" stroke="#484267"/><ellipse cy="-2" rx="9.4" ry="13.4" fill="#353158"/><path d="M-11 10Q0 22 11 10" stroke="#a3e8f6" stroke-width="3" fill="none"/><circle cx="-6" cy="-8" r="5.8" fill="white"/><circle cx="7" cy="-4" r="2.7" fill="#fff"/>${glint(4, 9, 0.55)}<circle cx="-7" cy="9" r="1.7" fill="#fff"/>`;
    const eye = `<g transform="scale(${0.79 + c.eyes * 0.074})"><g class="eyelids blink"><path fill="#fff" d="M-19 -5Q-16 -23 0 -22Q18 -22 19 -3C24 25 -20 30 -19 -5Z"/><g class="eyeball gaze" stroke="none">${c.style === "pixel" ? '<rect x="-12" y="-18" width="24" height="35" rx="3" fill="#484967"/><path fill="#b7e7ff" d="M-11 8H11V16H-11Z"/><path fill="white" d="M-9 -14H0V-5H-9Z"/>' : iris}</g></g><path class="lid-line" d="M-20 -3C-18 -29 14 -29 20 -6" fill="none" stroke="#403957" stroke-width="4.2"/><path class="lash" d="M-17 -12L-23 -16M-14 -17L-17 -22" stroke="#403957" stroke-width="3.3"/></g>`;
    const head = `<g class="head">
    <path fill="${paint("hair")}" d="M52 151C19 57 85 26 138 26C212 19 257 89 227 157L201 180H78Z"/>
    ${fairy ? both(() => `<path fill="${paint("hair")}" d="M52 100C12 69 51 22 84 48Q100 59 95 74Z"/><path d="M45 77Q40 52 69 48M52 87Q45 65 69 54" stroke="#fff" opacity=".64" fill="none"/>`) : ""}
    ${both(() => `<ellipse cx="63" cy="147" rx="14" ry="15" fill="${skinTone}"/><path stroke="#dda9ad" d="M56 146Q60 137 66 150" fill="none"/>`)}
    <path fill="${skinTone}" d="M60 125C61 68 98 59 140 59C209 58 222 101 220 140C219 168 186 191 140 191C92 191 57 164 60 125Z"/>
    <g stroke="none">${both(() => `<ellipse class="cheek" cx="86" cy="157" rx="14" ry="7" fill="#ff9cae" opacity=".46"/><path stroke="#eaa0aa" stroke-width="1.6" d="M80 156l-2 3m7 -3l-2 3m7 -3l-2 3"/>`)}</g>
    <g class="eyes"><g transform="translate(106 134)">${eye}</g><g transform="translate(174 134) scale(-1 1)">${eye}</g></g>
    ${both(() => `<path class="brow" d="M96 104Q105 99 115 103" fill="none" stroke="#877189" stroke-width="2.4"/>`)}
    <g class="mouth"><path class="lips" d="M133 163Q140 171 147 163" fill="#e5929d" stroke="#99576c" stroke-width="2.3"/></g>
    <g class="hair-front" fill="${paint("hair")}">
    ${both(() => `<g class="locks"><path d="M59 94Q32 150 68 189L68 175Q77 188 87 186Q65 159 79 98Z"/><path d="M61 127Q55 152 67 167" stroke="#fff" opacity=".8" fill="none"/></g>`)}
    <path d="M51 119C42 79 78 24 137 28C125 15 143 7 155 19Q143 17 145 28C220 25 243 93 225 130Q205 119 194 91Q198 106 208 113Q176 111 159 72Q155 102 126 111Q134 101 134 84C119 104 97 110 77 110Q88 101 91 90Q64 112 51 119Z"/>
    <path fill="none" stroke-width="1.6" opacity=".55" d="M131 41Q128 77 101 94M162 43Q172 77 190 91M113 43Q90 57 81 77M184 49Q203 61 210 87"/>
    <path fill="#fff" stroke="none" opacity=".74" d="M73 77Q92 43 125 46L108 57 110 50Q89 61 84 75ZM167 47Q194 49 204 75L191 65 193 72Z"/>
    <path fill="none" stroke="#fff" stroke-width="4" d="M120 58l-3 6m9 -8l-2 5m47 6l2 4"/></g>
    <g class="accessories">${c.accessory !== "none" ? both(() => `<g transform="translate(57 81) rotate(-16)"><g class="tie">${ornament}</g></g><g class="pendant"><path d="M50 99Q38 123 48 144" stroke="#d2a08e" fill="none"/><circle cx="46" cy="140" r="4" fill="#fff6ce"/><path fill="${trim}" d="M48 145Q37 161 48 162Q59 161 48 145Z"/></g>`) : ""}</g>
    ${icon ? "" : `<g class="prop phones" opacity="0"><path d="M44 129C24 -6 256 -6 236 129" fill="none" stroke="#4c507b" stroke-width="12"/><path d="M44 129C24 -6 256 -6 236 129" fill="none" stroke="#ddedff" stroke-width="7"/>${both(() => `<rect x="28" y="112" width="32" height="55" rx="15" fill="#66658e"/><rect x="22" y="116" width="28" height="45" rx="13" fill="${paint("rose")}"/>${glint(36, 138, 1.2)}`)}<path d="M236 152Q232 178 187 178" stroke="#635b84" fill="none" stroke-width="4"/><rect x="174" y="173" width="22" height="11" rx="5" fill="#64668d"/></g><path class="sweat" opacity="0" d="M204 92Q181 125 204 125Q225 125 204 92Z" fill="#90d2ed" stroke="white"/>`}
    </g>`;
    const cloak = `<g class="cloak hem"><path fill="${paint("ice")}" d="M96 187C62 190 84 256 33 258Q39 277 68 272Q104 291 140 256Q180 291 212 272Q241 277 247 258C196 256 218 190 184 187Z"/>${both(() => `<path d="M49 260Q84 256 95 217Q88 258 103 269Q61 276 49 260Z" fill="#fff" opacity=".56" stroke="none"/>${glint(75, 257, 1.1)}`)}</g>`;
    const dress = `<path fill="#fffdf6" d="M104 192Q116 230 81 268Q140 295 199 268Q164 230 176 192Z"/>
    ${both(() => `<path fill="${paint("ice")}" d="M97 201Q109 228 80 260Q104 271 122 270L140 209Z"/><path d="M98 258Q116 251 116 225" stroke="white" stroke-width="4" fill="none"/><path fill="${paint("rose")}" d="M139 215Q123 241 126 278L139 270 141 219Z"/>`)}
    ${winter ? both(() => `<path fill="#fffdf5" d="M141 194Q92 171 83 187Q70 187 74 201Q70 212 88 214Q95 226 107 220Q122 234 142 214Z"/><path fill="none" stroke="#e8dbea" d="M87 205q2 8 13 5m6 4q6 7 12 0"/>`) : `<path fill="${paint("rose")}" d="M96 185L140 225L184 185Z"/>`}
    <g transform="translate(140 212)">${jewel}</g>`;
    const arms = both(
      (
        side,
      ) => `<g class="arm arm-${side} ${side}"><g class="sleeve"><path fill="${paint("ice")}" d="M78 204C78 184 109 182 110 204L115 242Q96 252 73 242Z"/><path stroke="none" fill="#fff" opacity=".65" d="M84 211L90 233L80 234Z"/><path d="M76 231Q94 239 113 231" stroke="${trim}" stroke-width="4" fill="none"/>
    <path class="extension" fill="${paint("ice")}" d="M75 235L73 264Q94 272 115 264L113 235Z"/><g class="hand"><path fill="${skinTone}" d="M82 245Q74 268 93 271Q108 272 107 260Q119 251 108 249L104 245Z"/><rect x="73" y="237" width="42" height="14" rx="7" fill="#fffaf4"/>${glint(94, 244, 0.63, trim)}</g></g></g>`,
    );
    const props = `<g class="prop keys" opacity="0"><path fill="#7584aa" d="M66 238H214L232 271Q233 279 224 280H56Q47 279 48 271Z"/><path fill="#e9f1ff" d="M67 233H213L232 268Q233 273 224 273H56Q47 273 48 268Z"/>${[0, 1, 2].map((row) => Array.from({ length: 9 }, (_, i) => `<rect x="${140 + (i - 4) * (16 + row) - 6}" y="${239 + row * 10}" width="13" height="7" rx="2" fill="${(row + i) % 5 ? "#a6bfdf" : trim}" stroke="none"/>`).join("")).join("")}</g>
    <g class="prop book" opacity="0">${both(() => `<path fill="${cloth}" d="M61 211L140 224V286L64 271Z"/><path fill="#fffbef" d="M68 206Q107 202 140 223V278Q109 260 69 263Z"/><path fill="none" stroke="#c5bad0" d="M81 220Q101 220 125 230M81 230Q101 230 125 240M81 240Q101 240 125 250"/>`)}<path class="page" fill="#f3e9f4" d="M140 222Q168 204 212 206L209 260Q170 260 140 278Z"/></g>
    `;
    const heart = `<path class="love" opacity="0" fill="${paint("rose")}" stroke="#be7790" d="M140 238C83 202 122 181 140 201C158 181 197 202 140 238Z"/>`;
    return `<svg xmlns="http://www.w3.org/2000/svg" viewBox="${icon ? "31 6 218 218" : "0 0 280 300"}" width="${icon ? 256 : 280}" height="${icon ? 256 : 300}" class="doll" aria-hidden="true" stroke="#645a7c" stroke-linejoin="round" stroke-linecap="round" stroke-width="2.1">
    <defs>${gradient("hair", hair, "#e5dafa")}${gradient("rose", "#fff3ef", trim)}${gradient("ice", "#f4fbff", cloth)}${gradient("iris", "#403960", "#86b7ef")}</defs>
    ${
      icon
        ? head
        : `<ellipse cx="140" cy="280" rx="83" ry="9" stroke="none" fill="#434870" opacity=".18"/>
    <g class="body breath"><g class="lean">
    <g class="hair-back">${both(() => `<path class="locks" fill="${paint("hair")}" d="${c.length === "long" ? "M59 99Q29 124 46 177Q59 202 31 213Q37 220 48 219Q51 238 26 251Q99 263 107 174L96 103Z" : "M59 99Q35 157 59 184Q75 201 99 184L94 106Z"}"/>`)}</g>
    ${c.cape === "plain" ? "" : cloak}${dress}${head}${props}${arms}${heart}</g></g>`
    }</svg>`;
  }
  const avatar = (c) =>
    "data:image/svg+xml;charset=utf-8," +
    encodeURIComponent(draw(c, "icon", true));
  async function png(c) {
    const image = new Image();
    image.src = avatar(c);
    await image.decode();
    const canvas = document.createElement("canvas");
    canvas.width = canvas.height = 256;
    canvas.getContext("2d").drawImage(image, 0, 0);
    return canvas.toDataURL().split(",")[1];
  }
  async function palette(png, base) {
    const img = new Image();
    img.src = "data:image/png;base64," + png;
    await img.decode();
    const canvas = document.createElement("canvas");
    canvas.width = canvas.height = 8;
    const ctx = canvas.getContext("2d");
    ctx.fillStyle = "#e1edff";
    ctx.fillRect(0, 0, 8, 8);
    ctx.drawImage(img, 0, 0, 8, 8);
    function sample(x, y) {
      return (
        "#" +
        Array.from(ctx.getImageData(x, y, 1, 1).data.slice(0, 3), (v) =>
          Math.round(134 + v * 0.46)
            .toString(16)
            .padStart(2, "0"),
        ).join("")
      );
    }
    return {
      ...base,
      hair: sample(4, 1),
      cloth: sample(4, 6),
      trim: sample(6, 2),
    };
  }
  return {
    styles,
    frames,
    preset,
    winterLook,
    revise,
    draw,
    avatar,
    png,
    palette,
  };
})();
