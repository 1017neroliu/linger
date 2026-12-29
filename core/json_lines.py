"""按当前会话读取 JSON Lines 附件，兼容早期仅存二进制的上传记录。"""

import json
import re
import stat
from pathlib import Path

EXTENSIONS = {"jsonl", "ndjson"}
MAX_BYTES = 10 * 1024 * 1024


def supported(name: str) -> bool:
    return Path(name).suffix[1:].lower() in EXTENSIONS


def decode(raw: bytes) -> str:
    if b"\0" in raw:
        raise ValueError("JSONL 包含二进制数据，请上传 UTF-8 文本")
    try:
        return raw.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise ValueError("JSONL 需要 UTF-8 编码，请转换编码后重试") from exc


def recent(store, sid: int):
    # 只查本会话最新一批附件，不按文件名跨会话搜索，也不读取工作区同名文件。
    return store.rows(
        """SELECT a.id,a.name,a.stored,a.size,a.kind,m.mid
        FROM attachments a JOIN message_attachments m ON a.id=m.aid WHERE a.sid=? AND m.mid=(
          SELECT max(u.id) FROM messages u WHERE u.sid=? AND u.role='user'
          AND EXISTS(SELECT 1 FROM message_attachments link WHERE link.mid=u.id)) ORDER BY a.id""",
        sid,
        sid,
    )


def refers_to(rows, text):
    return any(
        supported(r["name"])
        and re.search(r"(?<![/\\])" + re.escape(r["name"]), text, re.I)
        for r in rows
    )


def preview(store, row, limit):
    return summary(read(store, row), limit)


def read(store, row):
    name = row["stored"]
    if not re.fullmatch(r"[0-9a-f]{32}\.bin", name):
        raise ValueError("附件存储标识无效")
    path = store.attachment_path(name)
    try:
        info = path.lstat()
        if (
            store.attachment_dir.is_symlink()
            or not stat.S_ISREG(info.st_mode)
            or info.st_nlink != 1
            or info.st_size != row["size"]
            or info.st_size > MAX_BYTES
        ):
            raise ValueError("附件已变化或超过 10 MiB，请重新上传")
        return decode(path.read_bytes())
    except OSError as exc:
        raise ValueError("原始 JSONL 附件已不可用，请重新上传") from exc


def summary(body: str, limit: int = 5000) -> str:
    fields = []
    values = []
    bad = []
    count = invalid = size = 0

    def reject(value):
        raise ValueError("非标准 JSON 数值")

    for n, line in enumerate(body.split("\n"), 1):
        if not line.strip():
            continue
        try:
            value = json.loads(line, parse_constant=reject)
        except (ValueError, RecursionError):
            invalid += 1
            if len(bad) < 5:
                bad.append(str(n))
            continue
        count += 1
        if isinstance(value, dict) and len(fields) < 20:
            for key in value:
                if key not in fields and key.isprintable() and len(key) <= 64:
                    fields.append(key)
                if len(fields) >= 20:
                    break
        if size < limit:
            text = line.rstrip("\r")
            if size + len(text) + 1 <= limit:
                values.append(text)
                size += len(text) + 1
            elif not values:
                values.append(text[:limit])
                size = limit
            else:
                size = limit
    report = f"{count} 条有效 JSON 记录"
    if not body.strip():
        return "附件为空，没有可读取的记录。"
    if invalid:
        report += (
            f'，{invalid} 行格式错误（第 {"、".join(bad)} 行'
            + ("等" if invalid > len(bad) else "")
            + "）"
        )
    if fields:
        report += "\n\n顶层字段示例：" + "、".join(fields)[:300]
    if count > len(values) or size == limit:
        report += "\n\n仅展示开头片段，统计覆盖全文件。"
    if values:
        raw = "\n".join(values)
        fence = "`" * max(
            3, 1 + max((len(m[0]) for m in re.finditer("`+", raw)), default=0)
        )
        report += f"\n\n{fence}jsonl\n{raw}\n{fence}"
    return report


def intent(store, sid, text, attached, offline):
    if not attached and not re.search(
        r"附件|上传|这个文件|刚才的文件|这里写了什么|jsonl|ndjson|^/读取 ", text, re.I
    ):
        return []
    rows = recent(store, sid)
    if not rows or not all(supported(r["name"]) for r in rows):
        return []
    named = [r for r in rows if r["name"].casefold() in text.casefold()]
    if (
        not attached
        and not named
        and (text.startswith("/") or re.search(r"\.(?:jsonl|ndjson)\b", text, re.I))
    ):
        return []
    if (
        re.search(
            r"^(?:/读取 |(?:帮我|请)?(?:查看|读取|读一下|看看|预览|显示|打开|读下))|多少(?:条|行)|有哪些字段|这里写了什么",
            text,
        )
        or (named and text.strip().casefold() == named[0]["name"].casefold())
        or not text
        or (offline and not text.startswith("/"))
    ):
        if offline or not re.search(
            "分析|总结|解释|翻译|对比|提取|概括|生成|转换|统计", text
        ):
            return named or rows
    return []
