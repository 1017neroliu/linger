"""SQLite FTS5 派生索引。变更队列仅存主键，始终从最新权威记录重读。"""

import asyncio
import os
import time
import re
import sqlite3
from datetime import date, datetime
from collections import Counter, defaultdict
from pathlib import Path

from recall import signature, terms

BATCH = 512
NOTE = re.compile(r"(USER|MEMORY|\d{4}-\d{2}-\d{2})\.md")
SCHEMA = """
CREATE TABLE IF NOT EXISTS memory_anchors(digest TEXT PRIMARY KEY,file TEXT,body_hash TEXT);
CREATE INDEX IF NOT EXISTS anchor_file ON memory_anchors(file);
CREATE TABLE IF NOT EXISTS recall_queue(mid INTEGER PRIMARY KEY);
CREATE TABLE IF NOT EXISTS recall_state(id INTEGER PRIMARY KEY, cursor INTEGER, target INTEGER);
CREATE TABLE IF NOT EXISTS recall_files(name TEXT PRIMARY KEY, stamp TEXT);
CREATE TABLE IF NOT EXISTS recall_docs(
 id INTEGER PRIMARY KEY, mid INTEGER UNIQUE, file TEXT, line INTEGER,
 source TEXT, digest TEXT, stamp TEXT, expires TEXT);
CREATE INDEX IF NOT EXISTS recall_file ON recall_docs(file);
CREATE INDEX IF NOT EXISTS recall_expiry ON recall_docs(expires) WHERE expires IS NOT NULL;
CREATE INDEX IF NOT EXISTS recall_digest ON recall_docs(digest);
CREATE VIRTUAL TABLE IF NOT EXISTS recall_fts USING fts5(words);
CREATE TRIGGER IF NOT EXISTS recall_delete AFTER DELETE ON recall_docs BEGIN
 DELETE FROM recall_fts WHERE rowid=old.id;
END;
CREATE TRIGGER IF NOT EXISTS recall_new AFTER INSERT ON messages WHEN new.role='user' BEGIN
 INSERT OR IGNORE INTO recall_queue VALUES(new.id);
END;
CREATE TRIGGER IF NOT EXISTS recall_edit AFTER UPDATE ON messages WHEN old.role='user' OR new.role='user' BEGIN
 INSERT OR IGNORE INTO recall_queue VALUES(old.id);
 INSERT OR IGNORE INTO recall_queue VALUES(new.id);
END;
CREATE TRIGGER IF NOT EXISTS recall_remove AFTER DELETE ON messages WHEN old.role='user' BEGIN
 INSERT OR IGNORE INTO recall_queue VALUES(old.id);
END;
CREATE TRIGGER IF NOT EXISTS recall_hide AFTER INSERT ON excluded BEGIN
 DELETE FROM recall_docs WHERE digest=new.digest;
END;
INSERT OR IGNORE INTO recall_state SELECT 1,0,coalesce(max(id),0) FROM messages;
"""


def init(db):
    db.executescript(SCHEMA)
    # 对已上线过的关键词索引做一次性来源映射回填，重启后可继续。
    db.execute(
        "UPDATE recall_files SET stamp='' WHERE stamp!='' AND EXISTS(SELECT 1 FROM recall_docs d WHERE d.file=recall_files.name) AND NOT EXISTS(SELECT 1 FROM memory_anchors a WHERE a.file=recall_files.name)"
    )


def reset(store):
    store._recall_check = (None, 0)
    with store.db as db:
        db.execute("BEGIN IMMEDIATE")
        db.execute("DELETE FROM recall_docs")
        db.execute("DELETE FROM recall_files")
        db.execute("DELETE FROM recall_queue")
        db.execute(
            "UPDATE recall_state SET cursor=0,target=(SELECT coalesce(max(id),0) FROM messages)"
        )


def insert(
    db, source, text, *, mid=None, file=None, line=None, stamp=None, expires=None
):
    digest = signature(source, text)
    if db.execute("SELECT 1 FROM excluded WHERE digest=?", (digest,)).fetchone():
        return
    key = db.execute(
        "INSERT INTO recall_docs(mid,file,line,source,digest,stamp,expires) VALUES(?,?,?,?,?,?,?)",
        (mid, file, line, source, digest, stamp, expires),
    ).lastrowid
    db.execute(
        "INSERT INTO recall_fts(rowid,words) VALUES(?,?)", (key, " ".join(terms(text)))
    )


def batch(store):
    db = store.db
    cursor, target = db.execute("SELECT cursor,target FROM recall_state").fetchone()
    if (
        cursor >= target
        and not db.execute("SELECT 1 FROM recall_queue LIMIT 1").fetchone()
    ):
        return False
    with db:
        db.execute("BEGIN IMMEDIATE")
        cursor, target = db.execute("SELECT cursor,target FROM recall_state").fetchone()
        if cursor < target:
            ids = [
                r[0]
                for r in db.execute(
                    "SELECT id FROM messages WHERE id>? AND id<=? ORDER BY id LIMIT ?",
                    (cursor, target, BATCH),
                )
            ]
            db.execute(
                "UPDATE recall_state SET cursor=?", (ids[-1] if ids else target,)
            )
        else:
            ids = [
                r[0]
                for r in db.execute("SELECT mid FROM recall_queue LIMIT ?", (BATCH,))
            ]
        if not ids:
            return True
        marks = ",".join("?" for _ in ids)
        db.execute(f"DELETE FROM recall_docs WHERE mid IN ({marks})", ids)
        for mid, sid, body in db.execute(
            f"""SELECT id,sid,content FROM messages WHERE id IN ({marks})
            AND role='user' AND content NOT LIKE '/%' AND NOT EXISTS(SELECT 1 FROM pi_sessions p WHERE p.sid=messages.sid)
            AND NOT EXISTS(SELECT 1 FROM peers p WHERE p.sid=messages.sid)""",
            ids,
        ):
            insert(db, f"会话 {sid} · 消息 {mid}", store.clean(body), mid=mid)
        db.execute(f"DELETE FROM recall_queue WHERE mid IN ({marks})", ids)
    return True


def version(path: Path):
    try:
        info = path.lstat()
        if not path.is_file() or path.is_symlink() or info.st_nlink != 1:
            return None
        return f"{info.st_ino}:{info.st_mtime_ns}:{info.st_ctime_ns}:{info.st_size}"
    except OSError:
        return None


def read_lines(path, stamp):
    if not stamp or version(path) != stamp:
        return None
    try:
        lines = path.read_text(encoding="utf8").splitlines()
        return lines if version(path) == stamp else None
    except (OSError, UnicodeError):
        return None


def files(store):
    from studio import expired

    db = store.db
    today = date.today().isoformat()
    if db.execute(
        "SELECT 1 FROM recall_docs WHERE expires<? LIMIT 1", (today,)
    ).fetchone():
        db.execute("DELETE FROM recall_docs WHERE expires<?", (today,))
    # 原子替换会改变目录时间。外部原地编辑的归档定期对账，命中仍需复核。
    directory = store.memory.stat().st_mtime_ns
    last, checked = getattr(store, "_recall_check", (None, 0))
    if directory != last or time.monotonic() - checked > 5:
        known = dict(db.execute("SELECT name,stamp FROM recall_files"))
        names = {n for n in os.listdir(store.memory) if NOTE.fullmatch(n)}
        store._recall_check = (directory, time.monotonic())
    else:
        names = {"USER.md", "MEMORY.md", today + ".md"}
        known = dict(
            db.execute(
                "SELECT name,stamp FROM recall_files WHERE name IN (?,?,?)",
                tuple(names),
            )
        )
    for name in sorted(names | known.keys()):
        path = store.memory / name
        stamp = version(path) if name in names else None
        if stamp == known.get(name):
            continue
        lines = read_lines(path, stamp)
        with db:
            db.execute("BEGIN IMMEDIATE")
            db.execute("DELETE FROM recall_docs WHERE file=?", (name,))
            db.execute("DELETE FROM recall_files WHERE name=?", (name,))
            if lines is None:
                continue
            db.execute("INSERT INTO recall_files VALUES(?,?)", (name, stamp))
            # 旧行号只用于展示。只有原文件与新文件均可唯一定位正文时迁移事实引用。
            anchors = defaultdict(list)
            for item in db.execute(
                "SELECT digest,body_hash FROM memory_anchors WHERE file=?", (name,)
            ):
                anchors[item["body_hash"]].append(item["digest"])
            db.execute("DELETE FROM memory_anchors WHERE file=?", (name,))
            counts = Counter(lines)
            for i, line in enumerate(lines, 1):
                if not line.strip() or line.startswith(("[已过期]", "[反馈 #")) or expired(line):
                    continue
                match = re.search(r"【截至 (\d{4}-\d{2}-\d{2})】", line)
                expires = None
                if match:
                    try:
                        expires = date.fromisoformat(match[1]).isoformat()
                    except ValueError:
                        pass
                text = store.clean(line)
                body_hash = signature(name, text)
                key = signature(f"{name}:{i}", text)
                if db.execute(
                    "SELECT 1 FROM excluded WHERE digest=?", (body_hash,)
                ).fetchone():
                    continue
                previous = anchors.get(body_hash, [])
                if counts[line] == 1 and len(previous) == 1 and previous[0] != key:
                    db.execute(
                        "UPDATE memory_facts SET source=? WHERE source=?",
                        (key, previous[0]),
                    )
                    db.execute(
                        "UPDATE OR IGNORE knowledge_links SET source=? WHERE source=?",
                        (key, previous[0]),
                    )
                db.execute(
                    "INSERT INTO memory_anchors VALUES(?,?,?)", (key, name, body_hash)
                )
                insert(
                    db,
                    f"{name}:{i}",
                    store.clean(line),
                    file=name,
                    line=i,
                    stamp=stamp,
                    expires=expires,
                )


async def drain(store):
    while batch(store):
        await asyncio.sleep(0)


async def maintain(store):
    while True:
        try:
            await drain(store)
            files(store)
            store.index_warning = ""
            from runtime import success
            success()
        except (sqlite3.Error, OSError):
            store.index_warning = "索引更新中断，稍后重试"
        await asyncio.sleep(5)


def sync(store):
    while batch(store):
        pass
    files(store)


def resolve(store, row, cache):
    if row["mid"] is not None:
        msg = store.db.execute(
            """SELECT content,created,sid FROM messages LEFT JOIN message_time USING(id)
            WHERE id=? AND role='user' AND content NOT LIKE '/%' AND NOT EXISTS (SELECT 1 FROM pi_sessions p WHERE p.sid=messages.sid)
            AND NOT EXISTS (SELECT 1 FROM peers p WHERE p.sid=messages.sid)""",
            (row["mid"],),
        ).fetchone()
        if not msg or row["source"] != f"会话 {msg['sid']} · 消息 {row['mid']}":
            return None
        text = store.clean(msg["content"])
        when = msg["created"] or "早期消息"
    else:
        name = row["file"]
        if not NOTE.fullmatch(name):
            return None
        if name not in cache:
            cache[name] = read_lines(store.memory / name, row["stamp"])
        lines = cache[name]
        if not lines or not 1 <= row["line"] <= len(lines):
            return None
        text = store.clean(lines[row["line"] - 1])
        if text.startswith("[反馈 #"):
            return None
        when = datetime.fromtimestamp(int(row["stamp"].split(":")[1]) / 1e9).isoformat(
            timespec="minutes"
        )
    if store.db.execute(
        "SELECT 1 FROM excluded WHERE digest=?", (row["digest"],)
    ).fetchone():
        return None
    if (
        row["file"]
        and store.db.execute(
            "SELECT 1 FROM excluded WHERE digest=?", (signature(row["file"], text),)
        ).fetchone()
    ):
        return None
    if signature(row["source"], text) != row["digest"]:
        return None
    return dict(source=row["source"], text=text, date=when, digest=row["digest"])


def candidates(store, tokens):
    sync(store)
    cache = {}
    # 足够多的全词匹配时直接重排最近 80 项，避免对海量泛词命中全量排序。
    exact = " AND ".join(f'"{w}"' for w in tokens)
    rows = store.db.execute(
        "SELECT d.* FROM recall_fts JOIN recall_docs d ON d.id=recall_fts.rowid\n        WHERE recall_fts MATCH ? ORDER BY recall_fts.rowid DESC LIMIT 80",
        (exact,),
    ).fetchall()
    if len(rows) == 80:
        for row in rows:
            doc = resolve(store, row, cache)
            if doc:
                yield doc, 0
        return
    query = " OR ".join(f'"{w}"' for w in tokens)
    for row in store.db.execute(
        """SELECT d.*,bm25(recall_fts) AS score FROM recall_fts
        JOIN recall_docs d ON d.id=recall_fts.rowid WHERE recall_fts MATCH ?
        AND NOT EXISTS (SELECT 1 FROM excluded e WHERE e.digest=d.digest)
        ORDER BY rank LIMIT 80""",
        (query,),
    ):
        doc = resolve(store, row, cache)
        if doc:
            yield doc, row["score"]


def evidence(store, digests):
    if not digests:
        return []
    sync(store)
    result = []
    cache = {}
    for digest in dict.fromkeys(digests):
        row = store.db.execute(
            "SELECT * FROM recall_docs WHERE digest=? AND NOT EXISTS(SELECT 1 FROM excluded WHERE digest=?)",
            (digest, digest),
        ).fetchone()
        doc = resolve(store, row, cache) if row else None
        if not doc:
            raise ValueError("所选记忆已变化或被排除，请重新选择")
        result.append({"来源": doc["source"], "内容": doc["text"][:550]})
    return result
