"""按预算取近期消息，历史优先句通过部分索引定位，不复制消息正文。"""

import re
from recall import terms

PRIORITY = "决定|待办|约定|承诺|必须|记住|未完成|偏好|截止"
FILTER = " OR ".join(f"instr(content,'{word}')>0" for word in PRIORITY.split("|"))
SCHEMA = f"""
CREATE INDEX IF NOT EXISTS recall_decisions ON messages(sid,id)
 WHERE role IN ('user','assistant') AND ({FILTER});
CREATE TABLE IF NOT EXISTS recall_sizes(sid INTEGER PRIMARY KEY, total INTEGER NOT NULL);
CREATE TRIGGER IF NOT EXISTS recall_length_insert AFTER INSERT ON messages WHEN new.role IN ('user','assistant') BEGIN
 UPDATE recall_sizes SET total=total+length(new.content) WHERE sid=new.sid;
END;
CREATE TRIGGER IF NOT EXISTS recall_length_delete AFTER DELETE ON messages WHEN old.role IN ('user','assistant') BEGIN
 UPDATE recall_sizes SET total=total-length(old.content) WHERE sid=old.sid;
END;
CREATE TRIGGER IF NOT EXISTS recall_length_update AFTER UPDATE ON messages BEGIN
 UPDATE recall_sizes SET total=total-length(old.content) WHERE sid=old.sid AND old.role IN ('user','assistant');
 UPDATE recall_sizes SET total=total+length(new.content) WHERE sid=new.sid AND new.role IN ('user','assistant');
END;
"""


def total(store, sid):
    row = store.db.execute(
        "SELECT total FROM recall_sizes WHERE sid=?", (sid,)
    ).fetchone()
    if row:
        return row[0]
    store.db.execute(
        "INSERT OR IGNORE INTO recall_sizes SELECT ?,coalesce(sum(length(content)),0) FROM messages WHERE sid=? AND role IN ('user','assistant')",
        (sid, sid),
    )
    return store.db.execute(
        "SELECT total FROM recall_sizes WHERE sid=?", (sid,)
    ).fetchone()[0]


def build(store, sid, limit):
    size = total(store, sid)
    filtering = store.db.execute(
        "SELECT EXISTS(SELECT 1 FROM excluded) OR EXISTS(SELECT 1 FROM preferences WHERE source GLOB 'm*')"
    ).fetchone()[0]
    capacity = limit if size <= limit else limit - min(2500, max(500, size - limit))
    recent = []
    cursor = store.db.execute(
        "SELECT id,role,content FROM messages WHERE sid=? AND role IN ('user','assistant') ORDER BY id DESC",
        (sid,),
    )
    earlier = []
    for row in cursor:
        if filtering and not visible(store, sid, row):
            continue
        body = row["content"]
        if row["role"] == "user":
            notes = store.attachment_notes(row["id"])
            if notes:
                if not recent:
                    capacity = max(capacity, min(len(body), limit))
                room = (capacity - len(body) - 1) // len(notes) - 1
                if room > 0:
                    body += "\n\n" + "\n".join(n[:room] for n in notes)
        if len(body) > capacity and recent or not capacity:
            earlier.append(row)
            break
        if len(body) > capacity:
            earlier.append(dict(id=row["id"], content=body[:-capacity]))
            body = body[-capacity:]
        capacity -= len(body)
        recent.append(dict(role=row["role"], content=store.clean(body)))
        if earlier:
            break
    recent.reverse()
    if not earlier:
        return "", recent
    cutoff = earlier[0]["id"]
    earlier.extend(
        store.rows(
            f"SELECT id,role,content FROM messages WHERE sid=? AND id<? AND role IN ('user','assistant') AND ({FILTER}) ORDER BY id DESC LIMIT 32",
            sid,
            cutoff,
        )
    )
    earlier.extend(
        store.rows(
            "SELECT id,role,content FROM messages WHERE sid=? AND id<? AND role IN ('user','assistant') ORDER BY id DESC LIMIT 12",
            sid,
            cutoff,
        )
    )
    important = []
    other = []
    seen = set()
    for item in earlier:
        if item["id"] in seen or (
            filtering and "role" in item.keys() and not visible(store, sid, item)
        ):
            continue
        seen.add(item["id"])
        for line in re.split(r"[。！？\n]", item["content"]):
            if line.strip():
                bucket = important if re.search(PRIORITY, line) else other
                bucket.append(f"#{item['id']} {line[:240]}")
    room = limit - sum(len(m["content"]) for m in recent)
    return (
        store.clean(
            ("\n".join(important + other) or "早期内容已压缩")[: min(room, 3000)]
        ),
        recent,
    )


def select_notes(notes, question):
    """在本来允许使用的三份记忆内优先保留题目相关项，保留短文原样。"""
    from memory.personal import subjects, matches

    wanted = subjects(question)
    words = set(terms(question))
    result = {}
    for name, body in notes.items():
        if len(body) <= 2000:
            result[name] = body
            continue
        lines = body.splitlines()
        ranked = sorted(
            enumerate(lines),
            key=lambda pair: (
                bool(wanted and matches(wanted, pair[1])),
                sum(len(w) ** 2 for w in words.intersection(terms(pair[1]))),
                bool(re.search(PRIORITY, pair[1])),
                pair[0],
            ),
            reverse=True,
        )
        selected = []
        remaining = 2000
        for i, line in ranked:
            if remaining <= 0:
                break
            value = line[:remaining]
            selected.append((i, value))
            remaining -= len(value) + 1
        result[name] = "\n".join(line for _, line in sorted(selected))
    return result


def visible(store, sid, row):
    """原对话可查看。组装模型上下文时同步跳过被排除的发言及其直接回复。"""
    from recall import signature

    origin = row
    if row["role"] != "user":
        origin = store.db.execute(
            "SELECT id,role,content FROM messages WHERE sid=? AND id<? AND (role='user' OR (role='notice' AND content='[已删除]')) ORDER BY id DESC LIMIT 1",
            (sid, row["id"]),
        ).fetchone()
        if not origin:
            return True
        if origin["role"] == "notice":
            return origin["content"] != "[已删除]"
    # 已登记的风格规则只按当前场景和版本装配，原始指令及回执不能绕过例外或停用。
    if store.db.execute(
        "SELECT 1 FROM preferences WHERE source=?", (f"m{origin['id']}",)
    ).fetchone():
        return False
    key = signature(f"会话 {sid} · 消息 {origin['id']}", origin["content"])
    return not store.db.execute(
        "SELECT 1 FROM excluded WHERE digest=?", (key,)
    ).fetchone()
