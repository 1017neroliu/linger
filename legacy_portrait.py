"""仅校验旧版本保存在本机的历史头像。"""

import re
import xml.etree.ElementTree as ET
from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)


Key = Annotated[str, Field(pattern=r"^[a-zA-Z][a-zA-Z0-9_-]{0,47}$")]
Label = Annotated[str, Field(min_length=1, max_length=240)]
Coord = Annotated[float, Field(ge=-1024, le=1536)]


class Layer(Strict):
    id: Key
    name: Label
    bind: Literal[
        "background",
        "particle",
        "body",
        "head",
        "eye",
        "lid",
        "pupil",
        "mouth",
        "left",
        "right",
        "prop",
        "fixed",
    ]
    state: str = Field(
        max_length=120,
        description="常驻层填空字符串，其他填空格分隔的运行状态",
        pattern=r"^((idle|rest|thinking|typing|listening|working|background|waiting|done|error|speaking|notifying|offline) ?)*$",
    )
    z: Coord
    x: Coord
    y: Coord
    visible: bool
    svg: str = Field(
        min_length=5,
        max_length=10000,
        description="只写 SVG 自闭合图元，如 <path d='M20 20L40 40Z' fill='#AAF012'/>，禁止 markdown、svg、defs、文本说明及分组。",
    )


class Motion(Strict):
    enabled: bool
    breath: float = Field(ge=0, le=16)
    gaze: float = Field(ge=0, le=18)
    tempo: float = Field(ge=0.2, le=3)


class Document(Strict):
    version: Literal["svg-1"]
    style: Label
    proportions: Label
    motion: Motion
    layers: list[Layer] = Field(min_length=1, max_length=64)
    crop: list[Coord] = Field(
        default_factory=lambda: [0, 0, 512, 512], min_length=4, max_length=4
    )
    palette: list[str]


NUMBER = r"-?(?:[0-9]{1,5}(?:\.[0-9]{1,8})?|\.[0-9]{1,8})"
COLOR = r"#[0-9A-Fa-f]{6}"
COMMON = {
    "fill": f"(?:none|{COLOR})",
    "stroke": f"(?:none|{COLOR})",
    "stroke-width": NUMBER,
    "opacity": NUMBER,
    "fill-opacity": NUMBER,
    "stroke-opacity": NUMBER,
    "stroke-linecap": "round|square|butt",
    "stroke-linejoin": "round|bevel|miter",
    "fill-rule": "evenodd|nonzero",
}
SHAPES = {
    "path": "d",
    "circle": "cx cy r",
    "ellipse": "cx cy rx ry",
    "rect": "x y width height rx ry",
    "line": "x1 x2 y1 y2",
    "polygon": "points",
    "polyline": "points",
    "g": "",
}
STATES = set(
    "idle rest thinking typing listening working background waiting done error speaking notifying offline".split()
)


def sanitize(fragment):
    if re.search(r"[!&?]|xmlns", fragment):
        raise ValueError("SVG 不允许实体、声明、命名空间")
    try:
        root = ET.fromstring("<g>" + fragment + "</g>")
    except ET.ParseError:
        raise ValueError("SVG XML 格式错误") from None
    count = 0

    def check(node, depth):
        nonlocal count
        count += 1
        if (
            count > 160
            or depth > 8
            or node.tag not in SHAPES
            or (node.tag != "g" and len(node))
            or (node.text or "").strip()
            or (node.tail or "").strip()
        ):
            raise ValueError(
                f"元素 {node.tag[:32]} 超出限制或含文本，只允许自闭合几何图元"
            )
        attrs = SHAPES[node.tag].split()
        for key, value in node.attrib.items():
            pattern = COMMON.get(key)
            if node.tag == "g" and key == "transform":
                pattern = rf"translate\({NUMBER} {NUMBER}\) scale\({NUMBER}\)"
            if key in ("fill", "stroke") and re.fullmatch("#[a-fA-F0-9]{3}", value):
                node.attrib[key] = value = "#" + "".join(ch * 2 for ch in value[1:])
            if key in attrs:
                pattern = {
                    "d": r"[Mm][MmLlHhVvCcSsQqTtAaZz0-9.,+\s-]+",
                    "points": r"[0-9.,+\s-]+",
                }.get(key, NUMBER)
            if not pattern or not re.fullmatch(pattern, value):
                raise ValueError(
                    f"{node.tag} 的 {key[:32]} 属性不允许或值非法，请使用六位十六进制色值及纯数字坐标"
                )
            if key in ("d", "points") and re.search(r"\d{7}", value):
                raise ValueError("SVG 坐标超出精度限制")
        node.text = node.tail = None
        for child in node:
            check(child, depth + 1)

    check(root, 0)
    if not any(n.tag != "g" for n in root.iter()):
        raise ValueError("图层为空")
    return "".join(ET.tostring(child, encoding="unicode") for child in root)


def validate(raw):
    doc = Document.model_validate(raw)
    if (
        len({part.id for part in doc.layers}) != len(doc.layers)
        or sum(len(part.svg) for part in doc.layers) > 64000
    ):
        raise ValueError("图层 ID 重复或文档过长")
    if doc.crop[2] <= 0 or doc.crop[2] != doc.crop[3]:
        raise ValueError("头像裁切框无效")
    for layer in doc.layers:
        if set(layer.state.split()) - STATES:
            raise ValueError("状态绑定未知")
        layer.svg = sanitize(layer.svg)
    doc.layers.sort(key=lambda part: part.z)
    doc.palette = list(
        dict.fromkeys(c for layer in doc.layers for c in re.findall(COLOR, layer.svg))
    )
    return doc.model_dump()
