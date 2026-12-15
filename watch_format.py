"""把公开网页的静态结构转换成受限 Markdown，不复制网页提供的链接或脚本。"""

import re
from urllib.parse import urlsplit

from bs4 import Comment, NavigableString

MAX_CHARS = 12000


def clean(text):
    return " ".join(text.split())


def escape(text):
    return re.sub(r"([\\`*_{}\[\]<>#|~])", r"\\\1", clean(text))


def label(tag):
    return escape(tag.get_text(" ", strip=True))


def rankings(root):
    blocks = []
    for heading in root.select("h2"):
        section = heading.find_parent("section")
        if not section:
            continue
        rows = []
        for node in section.select(
            "[data-hot-word], [data-news-title-text], [data-topic-title], [data-channel-title-text]"
        ):
            title = label(node)
            if not title:
                continue
            item = node.find_parent("li")
            rank = item.get("data-hot-rank") if item else None
            if rank == "0":
                rows.append("**置顶**　" + title + "\n")
            else:
                rows.append(
                    f"{rank}. {title}" if rank and rank.isdigit() else "- " + title
                )
        if rows:
            blocks.append("### " + label(heading) + "\n\n" + "\n".join(rows))
    return "\n\n".join(blocks)


def table(tag):
    rows = []
    for tr in tag.select("tr"):
        cells = tr.find_all(["th", "td"], recursive=False)
        if cells:
            rows.append([label(c) for c in cells[:30]])
        if len(rows) >= 150:
            break
    if not rows:
        return ""
    width = max(map(len, rows))
    if not tag.select_one("tr th"):
        rows.insert(0, [f"列 {n+1}" for n in range(width)])
    rows.insert(1, ["---"] * width)
    return "\n".join(
        "| " + " | ".join(r + [""] * (width - len(r))) + " |" for r in rows
    )


def blocks(node):
    if isinstance(node, Comment):
        return ""
    if isinstance(node, NavigableString):
        return str(node)
    name = node.name
    if name == "table":
        return "\n\n" + table(node) + "\n\n"
    if name in ("h1", "h2", "h3", "h4", "h5", "h6"):
        return "\n\n" + "#" * min(int(name[1]) + 1, 5) + " " + label(node) + "\n\n"
    if name in ("ul", "ol"):
        items = node.find_all("li", recursive=False)
        return (
            "\n\n"
            + "\n".join(
                (f"{i}. " if name == "ol" else "- ") + label(li)
                for i, li in enumerate(items, 1)
                if label(li)
            )
            + "\n\n"
        )
    if name == "br":
        return "\n"
    if name in (
        "p",
        "blockquote",
        "pre",
        "dt",
        "dd",
        "figcaption",
        "li",
    ) and not node.find("br"):
        return "\n\n" + label(node) + "\n\n"
    parts = []
    inline = []

    def flush():
        text = escape(" ".join(inline))
        if text:
            parts.append(text)
        inline.clear()

    for child in node.children:
        if isinstance(child, Comment):
            continue
        if isinstance(child, NavigableString):
            inline.append(str(child))
        elif child.name == "a" and child.find(["h1", "h2", "h3", "h4", "p", "div"]):
            flush()
            parts.append(blocks(child))
        elif child.name in (
            "span",
            "a",
            "em",
            "strong",
            "i",
            "b",
            "time",
            "small",
            "code",
            "label",
            "mark",
            "sup",
            "sub",
        ):
            inline.append(child.get_text(" ", strip=True))
        else:
            flush()
            part = blocks(child).strip()
            if part:
                parts.append(part)
    flush()
    return "\n\n".join(parts)


def format_page(doc, url, selector):
    root = doc.select_one(selector)
    if not root:
        raise ValueError("未匹配到关注元素，保留原基线")
    legacy = root.get_text(" ", strip=True)[:1200]
    if selector.strip().lower() == "body":
        root = root.select_one("main,[role=main]") or root
        for el in root.select(
            "nav,footer,header:not(article header),aside,[role=navigation]"
        ):
            el.decompose()
    for el in root.select(
        "script,style,noscript,svg,template,[hidden],[aria-hidden=true]"
    ):
        el.decompose()
    text = ""
    if urlsplit(url).hostname == "top.baidu.com" and selector.strip().lower() in (
        "body",
        "main",
    ):
        text = rankings(root)
    if not text:
        text = blocks(root).strip()
    if not text:
        raise ValueError("关注区域为空，保留原基线")
    if len(text) > MAX_CHARS:
        end = text.rfind("\n", MAX_CHARS // 2, MAX_CHARS)
        text = (
            text[: end if end > 0 else MAX_CHARS] + "\n\n（内容已截断，请缩小关注区域）"
        )
    return text, legacy
