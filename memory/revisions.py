"""本机记忆更正和遗忘，审批绑定到实际更改及关联证据。"""

import re
import sqlite3

from memory.personal import CHANGE, CONCEPTS, KIN, UNSAFE, extract, lookup, subjects
from recall import signature


def change_request(text: str):
    """只接受明确的改写动作。自由格式和不明确的属性留给用户核对。"""
    if (
        text.startswith("/")
        or UNSAFE.search(text)
        or re.search(r"[?？]|不要|不必|不用|别忘|能否|是否|如果|吗[。！]?$", text)
    ):
        return None
    forget = re.fullmatch(
        r"(?:请|麻烦)?(?:你)?(?:帮我)?(?:忘记|忘掉|删除)(?:关于)?(.{2,55}?)(?:的记忆|的记录|这件事)?[。！]?",
        text,
    )
    if (
        forget
        and subjects(forget[1])
        and not re.search(
            "文件|对话|提醒|任务|目录|工作区|工作流|工作表|目标文件", forget[1]
        )
    ):
        return forget[1], ""
    if not (
        CHANGE.search(text)
        and re.search("帮我更新|请更新|请更正|帮我改|帮我记住|更新记忆", text)
    ):
        return None
    # 只将源句中明确给出的主体和新值写入，不把否定的旧值当作当前属性。
    role = "|".join(CONCEPTS[k] for k in sorted(KIN))
    update = re.search(
        rf"({role})(?:现在|目前)?(?:已经)?(?:不(?:再)?(?:当|做|是).{{1,20}}?了?[，,])?(?:改做|转行做|改当|职业改为|现在是|从事)([\w· ]{{1,24}}?)(?:了)?[，,。；;]",
        text,
    )
    if update:
        return update[1] + "的职业", update[1] + "目前从事的工作是" + update[2]
    return None


def change_plan(store, query: str, replacement: str) -> dict:
    rows = lookup(store, query, exhaustive=True)
    # 多条事实共用一个段落时只移除目标子句。审批展示完整差异。
    changes = []
    related = []
    for row in rows:
        old = row["text"]
        selected = extract(query, [row])
        if not selected:
            continue
        if row.get("mid"):
            related.append((row["source"], row["digest"]))
            continue
        new = old
        for part in selected:
            new = new.replace(part, "", 1)
        new = re.sub(r"([，。；,;])[,，。；;]+", r"\1", new).strip(" ，,。；;")
        if new != old:
            changes.append((row["source"], old, new))
    return dict(changes=changes, related=related, replacement=replacement)


def apply_change(store, plan: dict) -> None:
    from memory import index, forget
    from storage import atomic

    notes = store.notes(archive=True)
    updates = {}
    for source, old, new in plan["changes"]:
        name, num = source.rsplit(":", 1)
        lines = updates.setdefault(name, notes[name].splitlines(keepends=True))
        pos = int(num) - 1
        if lines[pos].rstrip("\r\n") != old:
            raise ValueError("资料已变化，请重新核对")
        lines[pos] = new + "\n" if new else "\n"
    if plan["replacement"]:
        lines = updates.setdefault(
            "USER.md", notes["USER.md"].splitlines(keepends=True)
        )
        lines.append(
            ("\n" if lines and not lines[-1].endswith("\n") else "")
            + plan["replacement"]
            + "\n"
        )
    for name, lines in updates.items():
        path = store.memory / name
        if (
            path.read_text(encoding="utf8") != notes[name]
            or len("".join(lines)) > 12000
        ):
            raise ValueError("记忆版本或容量已变化，未更新")
    written = []
    try:
        with store.db as db:
            db.execute("BEGIN IMMEDIATE")
            for name, lines in updates.items():
                path = store.memory / name
                atomic(path, "".join(lines))
                written.append(name)
                if path.read_text(encoding="utf8") != "".join(lines):
                    raise ValueError("更新回读失败")
            for label, digest in plan["related"]:
                sid, mid = map(int, re.findall(r"\d+", label))
                forget.exclude_source(store, digest, mid=mid, sid=sid)
            for source, old, _ in plan["changes"]:
                forget.exclude_source(
                    store,
                    signature(source, old),
                    file=source.rsplit(":", 1)[0],
                    body=old,
                    replaced=bool(plan["replacement"]),
                )
    except Exception:
        for name in written:
            atomic(store.memory / name, notes[name])
        raise
    try:
        index.files(store)
    except (sqlite3.Error, OSError):
        store.index_warning = "原文已更新，索引待重试"


def replace_note(store, name, before, after):
    """手册按文件更新。行号移动交给锚点迁移，只有消失的正文失效。"""
    from memory import forget, index
    from storage import atomic
    from studio import retire

    path = store.memory / name
    live = set(after.splitlines())
    written = False
    try:
        with store.db as db:
            db.execute("BEGIN IMMEDIATE")
            if name == "MEMORY.md":
                retire(store, before, after)
            store.exclude_replaced(before, after)
            for number, line in enumerate(before.splitlines(), 1):
                if line.strip() and line not in live:
                    forget.exclude_source(
                        store,
                        signature(f"{name}:{number}", line),
                        file=name,
                        body=line,
                        replaced=True,
                    )
            atomic(path, after)
            written = True
            store.audit(None, name, "手动编辑")
    except Exception:
        if written:
            atomic(path, before)
        raise
    try:
        index.files(store)
    except (sqlite3.Error, OSError):
        store.index_warning = "原文已更新，索引待重试"
