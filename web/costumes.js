// 历史参数头像的只读渲染与导出。
const costumePack = (() => {
  const styles = { fairy: "Q 版仙侠", flat: "简约扁平", pixel: "像素风" };
  const skin = {
    pale: "#fff5ed",
    peach: "#ffdfcc",
    tan: "#e9b397",
    brown: "#bb816d",
  };
  const star = "M0 -9Q1 -1 8 0Q1 1 0 9Q-1 1 -8 0Q-1 -1 0 -9Z";
  function draw(c, scope = "stage", icon = false) {
    const extra = (key) => c.extras?.includes(key);
    const pixel = c.style === "pixel",
      flat = c.style === "flat";
    const irisColor = c.iris || "#5386cc",
      capeColor = c.capeColor || c.cloth;
    const { hair, cloth, trim } = c,
      skinTone = skin[c.skin],
      winter = c.cape === "winter",
      fairy = c.style === "fairy";
    if (
      ![hair, cloth, trim, irisColor, capeColor].every((v) =>
        /^#[a-f0-9]{6}$/i.test(v),
      ) ||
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
      `<linearGradient id="${scope}-${id}" x2="0" y2="1"><stop stop-color="${flat || pixel ? b : a}"/><stop offset="1" stop-color="${b}"/></linearGradient>`;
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
    const eye = `<g transform="scale(${0.79 + c.eyes * 0.074})"><g class="eyelids blink"><path fill="#fff" d="M-19 -5Q-16 -23 0 -22Q18 -22 19 -3C24 25 -20 30 -19 -5Z"/><g class="eyeball gaze" stroke="none">${c.style === "pixel" ? `<rect x="-12" y="-18" width="24" height="35" fill="${irisColor}"/><path fill="#b7e7ff" d="M-11 8H11V16H-11Z"/><path fill="white" d="M-9 -14H0V-5H-9Z"/>` : iris}</g></g><path class="lid-line" d="M-20 -3C-18 -29 14 -29 20 -6" fill="none" stroke="#403957" stroke-width="4.2"/><path class="lash" d="M-17 -12L-23 -16M-14 -17L-17 -22" stroke="#403957" stroke-width="3.3"/></g>`;
    const ears = extra("cat")
      ? both(
          () =>
            `<path fill="${hair}" d="M47 83 Q37 38 54 9 Q84 17 105 48Z"/><path fill="${trim}" stroke="none" d="M54 60 Q47 40 57 21 L86 46Z"/><path d="M54 46L59 39 63 49 68 43 75 53" fill="none" stroke="#fff"/>`,
        )
      : "";
    const glasses = extra("glasses")
      ? `<g fill="none" stroke="#433956" stroke-width="3.4">${both(() => `<circle cx="106" cy="136" r="26"/><path d="M81 128L65 122"/><path stroke="white" stroke-width="2" d="M85 129Q90 117 98 116"/>`)}<path d="M132 134Q140 129 148 134"/></g>`
      : "";
    const wreath = extra("wreath")
      ? Array.from(
          { length: 9 },
          (_, i) =>
            `<g transform="translate(${60 + i * 20} ${33 + 2 * (i - 4) ** 2}) scale(.6)"><path d="M-4 1Q-38 0 -28 -22Q-9 -20 -4 1" fill="#65a991"/>${flower}</g>`,
        ).join("")
      : "";
    const bow = extra("bow")
      ? `<g transform="translate(180 39) rotate(16)">${ribbon}</g>`
      : "";
    const scarf = extra("scarf")
      ? `<g fill="${trim}"><path d="M158 199Q192 207 213 248L185 257 154 207Z"/><path d="M80 182Q140 206 200 182L199 204Q140 228 81 204Z"/><path fill="none" stroke="#fff" stroke-width="4" d="M84 197Q138 218 196 197M184 248L206 241"/></g>`
      : "";
    const wings = extra("wings")
      ? both(
          () =>
            `<g class="wing" fill="#effaff" stroke="#a5bee2"><path d="M97 217Q39 190 13 151Q-1 187 32 202Q-3 186 18 214Q26 225 44 226Q11 230 42 246Q74 254 97 217Z"/><path fill="none" d="M29 183Q45 207 77 216M33 212L69 224M48 235L68 230"/></g>`,
        )
      : "";
    const back = both(
      () =>
        `<path class="locks" fill="${paint("hair")}" d="${
          {
            long: "M59 99Q29 124 46 177Q59 202 31 213Q37 220 48 219Q51 238 26 251Q99 263 107 174L96 103Z",
            short: "M59 99Q35 157 59 184Q75 201 99 184L94 106Z",
            twins:
              "M61 73C0 50 42 181 14 202Q30 221 45 198C82 177 46 126 77 91Z",
            bun: "M92 56C89 -7 7 27 42 84Q62 106 92 77Z",
          }[c.length]
        }"/>`,
    );
    const fringe = pixel
      ? `<g class="hair-front" fill="${hair}"><path d="M44 148V73H54V56H68V44H90V32H117V22H163V32H190V44H212V56H226V73H236V148H219V116H205V91H192V104H170V91H155V78H140V98H116V107H95V96H80V119H62V148Z"/><path fill="#fff" opacity=".65" stroke="none" d="M74 63H91V52H127V60H101V69H74ZM171 52H189V62H171Z"/></g>`
      : `<g class="hair-front" fill="${paint("hair")}">
    ${both(() => `<g class="locks"><path d="M59 94Q32 150 68 189L68 175Q77 188 87 186Q65 159 79 98Z"/><path d="M61 127Q55 152 67 167" stroke="#fff" opacity=".8" fill="none"/></g>`)}
    <path d="M51 119C42 79 78 24 137 28C125 15 143 7 155 19Q143 17 145 28C220 25 243 93 225 130Q205 119 194 91Q198 106 208 113Q176 111 159 72Q155 102 126 111Q134 101 134 84C119 104 97 110 77 110Q88 101 91 90Q64 112 51 119Z"/>
    <path fill="none" stroke-width="1.6" opacity=".55" d="M131 41Q128 77 101 94M162 43Q172 77 190 91M113 43Q90 57 81 77M184 49Q203 61 210 87"/>
    <path fill="#fff" stroke="none" opacity=".74" d="M73 77Q92 43 125 46L108 57 110 50Q89 61 84 75ZM167 47Q194 49 204 75L191 65 193 72Z"/>
    <path fill="none" stroke="#fff" stroke-width="4" d="M120 58l-3 6m9 -8l-2 5m47 6l2 4"/></g>`;
    const head = `<g class="head">
    <path fill="${paint("hair")}" d="M52 151C19 57 85 26 138 26C212 19 257 89 227 157L201 180H78Z"/>
    ${ears}${fairy && c.length !== "bun" ? both(() => `<path fill="${paint("hair")}" d="M52 100C12 69 51 22 84 48Q100 59 95 74Z"/><path d="M45 77Q40 52 69 48M52 87Q45 65 69 54" stroke="#fff" opacity=".64" fill="none"/>`) : ""}
    ${both(() => `<ellipse cx="63" cy="147" rx="14" ry="15" fill="${skinTone}"/><path stroke="#dda9ad" d="M56 146Q60 137 66 150" fill="none"/>`)}
    <path fill="${skinTone}" d="M60 125C61 68 98 59 140 59C209 58 222 101 220 140C219 168 186 191 140 191C92 191 57 164 60 125Z"/>
    <g stroke="none">${both(() => `<ellipse class="cheek" cx="86" cy="157" rx="14" ry="7" fill="#ff9cae" opacity=".46"/><path stroke="#eaa0aa" stroke-width="1.6" d="M80 156l-2 3m7 -3l-2 3m7 -3l-2 3"/>`)}</g>
    <g class="eyes"><g transform="translate(106 134)">${eye}</g><g transform="translate(174 134) scale(-1 1)">${eye}</g></g>
    ${both(() => `<path class="brow" d="M96 104Q105 99 115 103" fill="none" stroke="#877189" stroke-width="2.4"/>`)}
    <g class="mouth"><path class="lips" d="M133 163Q140 171 147 163" fill="#e5929d" stroke="#99576c" stroke-width="2.3"/></g>
    ${fringe}
    ${glasses}<g class="accessories">${bow}${wreath}${c.accessory !== "none" ? both(() => `<g transform="translate(57 81) rotate(-16)"><g class="tie">${ornament}</g></g><g class="pendant"><path d="M50 99Q38 123 48 144" stroke="#d2a08e" fill="none"/><circle cx="46" cy="140" r="4" fill="#fff6ce"/><path fill="${trim}" d="M48 145Q37 161 48 162Q59 161 48 145Z"/></g>`) : ""}</g>
    ${icon && !extra("phones") ? "" : `<g class="prop phones" opacity="${extra("phones") ? 1 : 0}"><path d="M44 129C24 -6 256 -6 236 129" fill="none" stroke="#4c507b" stroke-width="12"/><path d="M44 129C24 -6 256 -6 236 129" fill="none" stroke="#ddedff" stroke-width="7"/>${both(() => `<rect x="28" y="112" width="32" height="55" rx="15" fill="#66658e"/><rect x="22" y="116" width="28" height="45" rx="13" fill="${paint("rose")}"/>${glint(36, 138, 1.2)}`)}<path d="M236 152Q232 178 187 178" stroke="#635b84" fill="none" stroke-width="4"/><rect x="174" y="173" width="22" height="11" rx="5" fill="#64668d"/></g><path class="sweat" opacity="0" d="M204 92Q181 125 204 125Q225 125 204 92Z" fill="#90d2ed" stroke="white"/>`}
    </g>`;
    const cloak = `<g class="cloak hem"><path fill="${capeColor}" d="M96 187C62 190 84 256 33 258Q39 277 68 272Q104 291 140 256Q180 291 212 272Q241 277 247 258C196 256 218 190 184 187Z"/>${both(() => `<path d="M49 260Q84 256 95 217Q88 258 103 269Q61 276 49 260Z" fill="#fff" opacity=".56" stroke="none"/>${glint(75, 257, 1.1)}`)}</g>`;
    const robe = `<path fill="#fffdf6" d="M104 192Q116 230 81 268Q140 295 199 268Q164 230 176 192Z"/>
    ${both(() => `<path fill="${paint("ice")}" d="M97 201Q109 228 80 260Q104 271 122 270L140 209Z"/><path d="M98 258Q116 251 116 225" stroke="white" stroke-width="4" fill="none"/><path fill="${paint("rose")}" d="M139 215Q123 241 126 278L139 270 141 219Z"/>`)}
    ${winter ? both(() => `<path fill="#fffdf5" d="M141 194Q92 171 83 187Q70 187 74 201Q70 212 88 214Q95 226 107 220Q122 234 142 214Z"/><path fill="none" stroke="#e8dbea" d="M87 205q2 8 13 5m6 4q6 7 12 0"/>`) : `<path fill="${paint("rose")}" d="M96 185L140 225L184 185Z"/>`}
    <g transform="translate(140 212)">${jewel}</g>`;
    const dress =
      c.outfit === "coat"
        ? `<path fill="${cloth}" d="M91 184H189L197 266H83Z"/><path fill="${trim}" d="M91 193L133 227V270H146V227L189 193Z"/>${[228, 243, 258].map((y) => `<circle cx="140" cy="${y}" r="4" fill="#fff5ac"/>`).join("")}`
        : c.outfit === "sailor"
          ? `<path fill="${cloth}" d="M98 184H182L173 239H107Z"/><path d="M95 188L140 223 185 188" fill="none" stroke="#fff" stroke-width="9"/><path fill="${trim}" d="M104 234H176L201 268Q140 286 79 268Z"/><g transform="translate(140 216) scale(.68)">${ribbon}</g>`
          : robe;
    const arms = both(
      (
        side,
      ) => `<g class="arm arm-${side} ${side}"><g class="sleeve"><path fill="${paint("ice")}" d="M78 204C78 184 109 182 110 204L115 242Q96 252 73 242Z"/><path stroke="none" fill="#fff" opacity=".65" d="M84 211L90 233L80 234Z"/><path d="M76 231Q94 239 113 231" stroke="${trim}" stroke-width="4" fill="none"/>
    <path class="extension" fill="${paint("ice")}" d="M75 235L73 264Q94 272 115 264L113 235Z"/><g class="hand"><path fill="${skinTone}" d="M82 245Q74 268 93 271Q108 272 107 260Q119 251 108 249L104 245Z"/><rect x="73" y="237" width="42" height="14" rx="7" fill="#fffaf4"/>${glint(94, 244, 0.63, trim)}</g></g></g>`,
    );
    const props = `<g class="prop keys" opacity="${extra("keys") ? 1 : 0}"><path fill="#7584aa" d="M66 238H214L232 271Q233 279 224 280H56Q47 279 48 271Z"/><path fill="#e9f1ff" d="M67 233H213L232 268Q233 273 224 273H56Q47 273 48 268Z"/>${[0, 1, 2].map((row) => Array.from({ length: 9 }, (_, i) => `<rect x="${140 + (i - 4) * (16 + row) - 6}" y="${239 + row * 10}" width="13" height="7" rx="2" fill="${(row + i) % 5 ? "#a6bfdf" : trim}" stroke="none"/>`).join("")).join("")}</g>
    <g class="prop book" opacity="0">${both(() => `<path fill="${cloth}" d="M61 211L140 224V286L64 271Z"/><path fill="#fffbef" d="M68 206Q107 202 140 223V278Q109 260 69 263Z"/><path fill="none" stroke="#c5bad0" d="M81 220Q101 220 125 230M81 230Q101 230 125 240M81 240Q101 240 125 250"/>`)}<path class="page" fill="#f3e9f4" d="M140 222Q168 204 212 206L209 260Q170 260 140 278Z"/></g>
    `;
    const heart = `<path class="love" opacity="0" fill="${paint("rose")}" stroke="#be7790" d="M140 238C83 202 122 181 140 201C158 181 197 202 140 238Z"/>`;
    return `<svg xmlns="http://www.w3.org/2000/svg" viewBox="${icon ? "2 -22 276 276" : "-6 -8 292 310"}" width="${icon ? 256 : 280}" height="${icon ? 256 : 300}" class="doll ${c.style}" shape-rendering="${pixel ? "crispEdges" : "geometricPrecision"}" aria-hidden="true" stroke="#645a7c" stroke-linejoin="round" stroke-linecap="round" stroke-width="2.1">
    <defs>${gradient("hair", hair, flat || pixel ? hair : hair + "e6")}${gradient("rose", "#fff3ef", trim)}${gradient("ice", "#f4fbff", cloth)}${gradient("iris", "#302747", irisColor)}</defs>
    ${
      icon
        ? `<g class="hair-back">${c.length === "bun" ? back : ""}</g>${head}`
        : `<ellipse cx="140" cy="280" rx="83" ry="9" stroke="none" fill="#434870" opacity=".18"/>
    <g class="body breath"><g class="lean">
    ${wings}<g class="hair-back">${back}</g>
    ${c.cape === "plain" ? "" : cloak}${dress}${head}${scarf}${props}${arms}${heart}</g></g>`
    }</svg>`;
  }
  const avatar = (c) =>
    designArt.is(c)
      ? designArt.avatar(c)
      : "data:image/svg+xml;charset=utf-8," +
        encodeURIComponent(draw(c, "icon", false));
  async function png(c) {
    const image = new Image();
    image.src = avatar(c);
    await image.decode();
    const canvas = document.createElement("canvas");
    canvas.width = canvas.height = 256;
    canvas.getContext("2d").drawImage(image, 0, 0);
    return canvas.toDataURL().split(",")[1];
  }
  return { styles, draw, avatar, png };
})();
