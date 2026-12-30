import asyncio
import hashlib
import html
import re
import time
from datetime import date, datetime

from bs4 import BeautifulSoup

from core import goal_service
import host_metrics
import weekend
from storage import atomic, now
from tools import webpage
from watch_format import format_page


def init(store):
    store.db.executescript(
        """
    CREATE TABLE IF NOT EXISTS host_watches(job INTEGER PRIMARY KEY,cpu INTEGER,memory INTEGER,disk INTEGER,metrics TEXT,sampled TEXT);
    CREATE TABLE IF NOT EXISTS watch_layout(job INTEGER PRIMARY KEY,checked TEXT,previous TEXT);
    CREATE TABLE IF NOT EXISTS watches(job INTEGER PRIMARY KEY,url TEXT,selector TEXT,start INTEGER,end INTEGER,baseline TEXT);
    CREATE TABLE IF NOT EXISTS goals(id INTEGER PRIMARY KEY,sid INTEGER,title TEXT,plan TEXT,done INTEGER DEFAULT 0);
    CREATE TABLE IF NOT EXISTS drafts(id INTEGER PRIMARY KEY,sid INTEGER,title TEXT,format TEXT,goal INTEGER);
    CREATE TABLE IF NOT EXISTS versions(draft INTEGER,revision INTEGER,body TEXT,feedback TEXT,stamp TEXT,PRIMARY KEY(draft,revision));
    CREATE TABLE IF NOT EXISTS writing(job INTEGER PRIMARY KEY,draft INTEGER,revision INTEGER,feedback TEXT);
    CREATE TABLE IF NOT EXISTS ideas(digest TEXT PRIMARY KEY,until REAL,job INTEGER);
    CREATE TABLE IF NOT EXISTS reviews(id INTEGER PRIMARY KEY,stamp TEXT,before TEXT,after TEXT,undone INTEGER DEFAULT 0);
    CREATE TABLE IF NOT EXISTS retired(digest TEXT PRIMARY KEY);
    """ + goal_service.SCHEMA
    )


def digest(text):
    return hashlib.sha256(text.strip().encode()).hexdigest()


def ideas(store):
    hidden = {
        r["digest"]
        for r in store.rows("SELECT digest FROM ideas WHERE until>?", time.time())
    }
    result = []
    from memory.personal import visible_notes
    for name, text in visible_notes(store, store.notes()).items():
        for line in text.splitlines():
            line = line.strip().lstrip("- ").split(" 〔来源")[0]
            if expired(line):
                continue
            if not 2 <= len(line) <= 350 or line.startswith(("#", "过期", "[已过期]")):
                continue
            key = digest(line)
            if key in hidden:
                continue
            hidden.add(key)
            result.append(
                dict(
                    key=key,
                    source=name,
                    text=line,
                    task=f"围绕以下记录，提出一个今天就能完成的小行动，给出步骤和完成标准。记录仅供参考：{line}",
                )
            )
    return result[:8]


def expired(line):
    match = re.search(r"【截至 (\d{4}-\d{2}-\d{2})】", line)
    if not match:
        return False
    try:
        return date.fromisoformat(match[1]) < date.today()
    except ValueError:
        return False


def curate(store, *, manual=False, detailed=False):
    notes = store.notes(archive=True)
    before = notes["MEMORY.md"]
    existing = {
        line.split(" 〔来源")[0].strip().lstrip("- ") for line in before.splitlines()
    }
    retired = {r["digest"] for r in store.rows("SELECT digest FROM retired")}
    lines = []
    counts = dict(matched=0, duplicate=0, retired=0, expired=0, private=0)

    def result(status):
        if not detailed:
            return status
        return dict(status=status, added=lines, **counts)

    from memory.personal import file_rows
    hidden = {r[0] for r in store.db.execute("SELECT digest FROM excluded")}
    for filename, body in notes.items():
        diary = filename[0].isdigit() and filename[:10] <= date.today().isoformat()
        if not diary and not (manual and filename == "USER.md"):
            continue
        for record in file_rows(store, {filename: body}, hidden):
            line = record["text"]
            match = re.match(
                r"^[-* ]*(?:记住|决定|偏好|长期|待办)\s*[：:]\s*(.+)$", line.strip()
            )
            if not match:
                continue
            counts["matched"] += 1
            value = line.strip().lstrip("-* ")
            if expired(line):
                counts["expired"] += 1
            elif "[隐私]" in value or "[密钥]" in value:
                counts["private"] += 1
            elif value in existing:
                counts["duplicate"] += 1
            elif digest(value) in retired:
                counts["retired"] += 1
            else:
                existing.add(value)
                lines.append(f"- {value} 〔来源 {filename}〕")

    updated = []
    marked = 0
    for line in before.splitlines(keepends=True):
        if expired(line) and not line.startswith("[已过期]"):
            line = "[已过期] " + line
            marked += 1
        updated.append(line)
    if not lines and not marked:
        return result("没有新增条目")
    after = (
        "".join(updated)
        + ("" if not lines or not before or before.endswith("\n") else "\n")
        + "".join(x + "\n" for x in lines)
    )
    if len(after) > 12000:
        raise ValueError("长期记忆已满，请先整理")
    if (store.memory / "MEMORY.md").read_text() != before:
        raise ValueError("原文包含已掩码内容，取消覆盖")
    store.db.execute(
        "INSERT INTO reviews(stamp,before,after) VALUES(?,?,?)", (now(), before, after)
    )
    atomic(store.memory / "MEMORY.md", after)
    status = f"新增 {len(lines)} 条，标记过期 {marked} 条"
    store.audit(None, "整理记忆", status)
    return result(status)


def undo(store, ident):
    row = store.db.execute(
        "SELECT * FROM reviews WHERE id=? AND undone=0", (ident,)
    ).fetchone()
    path = store.memory / "MEMORY.md"
    if not row or path.is_symlink() or path.read_text() != row["after"]:
        raise ValueError("记忆已有其他改动，无法安全回滚")
    retire(store, row["after"], row["before"])
    atomic(path, row["before"])
    store.db.execute("UPDATE reviews SET undone=1 WHERE id=?", (ident,))
    store.audit(None, "整理记忆", "已回滚")


def retire(store, before, after):
    for line in set(before.splitlines()) - set(after.splitlines()):
        if " 〔来源" in line:
            store.db.execute(
                "INSERT OR IGNORE INTO retired VALUES(?)",
                (digest(line.split(" 〔来源")[0].lstrip("- ")),),
            )


def watch_value(url, selector):
    doc = BeautifulSoup(webpage(url, raw=True), "html.parser")
    return format_page(doc, url, selector)


async def inspect_watch(store, j):
    w = store.rows("SELECT * FROM watches WHERE job=?", j["id"])[0]
    hour = datetime.now().hour
    if (hour - w["start"]) % 24 < (w["end"] - w["start"]) % 24:
        return None
    if w["url"]:
        result, legacy = await asyncio.wait_for(
            asyncio.to_thread(watch_value, w["url"], w["selector"]), 18
        )
        j["legacy"] = store.clean(legacy)
    elif w["selector"].startswith("@weekend:"):
        result = await weekend.brief(w["selector"].split(":", 1)[1])
    elif w["selector"] == "@host":
        limits = store.db.execute(
            "SELECT * FROM host_watches WHERE job=?", (j["id"],)
        ).fetchone()
        j["metrics"] = await host_metrics.sample()
        result = host_metrics.describe(j["metrics"], limits)
    elif w["selector"] == "@calendar":
        items = store.rows(
            "SELECT text,due FROM jobs WHERE kind='reminder' AND status='等待中' AND due BETWEEN ? AND ? ORDER BY due LIMIT 20",
            time.time(),
            time.time() + 86400,
        )
        result = (
            "；".join(
                f"{datetime.fromtimestamp(item['due']):%m-%d %H:%M} {item['text'][:60]}"
                for item in items
            )
            or "未来24小时无提醒"
        )
    else:
        items = store.rows(
            "SELECT id,status FROM jobs WHERE kind IN ('agent','reminder') ORDER BY id DESC LIMIT 20"
        )
        result = "、".join(f"#{i['id']} {i['status']}" for i in items) or "暂无任务"
    return store.clean(result)


def finish_watch(store, j, result):
    w = store.rows("SELECT * FROM watches WHERE job=?", j["id"])[0]
    if result is None:
        return
    if "metrics" in j:
        return host_metrics.finish(store, j, result)
    same = result == w["baseline"]
    if not w["url"] and w["selector"].startswith("@weekend:"):
        store.db.execute(
            "INSERT INTO watch_layout(job,checked) VALUES(?,?) ON CONFLICT(job) DO UPDATE SET checked=excluded.checked",
            (j["id"], now()),
        )
        if not same:
            store.db.execute(
                "UPDATE watches SET baseline=? WHERE job=?", (result, j["id"])
            )
            return store.notify(
                j["sid"],
                "巡检",
                j["text"],
                f"你关注的周末安排有新消息，出发前可以看看。\n\n{result}",
            )
        return
    if w["url"]:
        # 首次升级仍以旧算法核对，避免仅因排版调整产生通知。
        formatted = store.rows("SELECT job FROM watch_layout WHERE job=?", j["id"])
        if not formatted and j.get("legacy") == w["baseline"]:
            same = True
        store.db.execute(
            "INSERT INTO watch_layout(job,checked) VALUES(?,?) ON CONFLICT(job) DO UPDATE SET checked=excluded.checked",
            (j["id"], now()),
        )
        if not same and w["baseline"] is not None:
            store.db.execute(
                "UPDATE watch_layout SET previous=? WHERE job=?",
                (w["baseline"], j["id"]),
            )
    if same and result == w["baseline"]:
        return
    store.db.execute("UPDATE watches SET baseline=? WHERE job=?", (result, j["id"]))
    if not same and w["baseline"] is not None:
        return store.notify(
            j["sid"],
            "巡检",
            j["text"],
            f"{now()} · 定时巡检发现「{j['text']}」有变化\n原值：{w['baseline']}\n新值：{result}\n来源：{w['url'] or ('未来24小时提醒' if w['selector']=='@calendar' else '本机任务中心')}",
        )


def save_version(store, draft, revision, body, feedback):
    row = store.db.execute("SELECT * FROM drafts WHERE id=?", (draft,)).fetchone()
    current = store.db.execute(
        "SELECT coalesce(max(revision),0) FROM versions WHERE draft=?", (draft,)
    ).fetchone()[0]
    if not row or current != revision:
        raise ValueError("产物版本已变化，请重新打开")
    if not body.strip() or len(body) > 30000 or store.clean(body) != body:
        raise ValueError("产物为空、过长或含敏感内容")
    version = current + 1
    store.db.execute(
        "INSERT INTO versions VALUES(?,?,?,?,?)",
        (draft, version, body, feedback, now()),
    )
    if row["goal"]:
        goal_service.saved(store, row["goal"], draft, version)
    item = store.notify(
        row["sid"], "目标进展" if row["goal"] else "产物更新", row["title"], body, draft
    )
    store.audit(row["sid"], f"产物 #{draft}", f"保存 v{version}")
    return item


def finish_draft(store, j, body):
    pending = store.db.execute(
        "SELECT * FROM writing WHERE job=?", (j["id"],)
    ).fetchone()
    if not pending:
        return None
    goal_service.validate_job(store, j)
    return save_version(
        store, pending["draft"], pending["revision"], body, pending["feedback"]
    )


def export(row):
    if row["format"] == "md":
        return row["body"]
    title = html.escape(row["title"])
    lines = [html.escape(x) for x in row["body"].splitlines() if x.strip()]
    content = "".join(
        (
            f'<p><label><input type="checkbox"> {x}</label></p>'
            if row["format"] == "check"
            else f"<p>{x}</p>"
        )
        for x in lines
    )
    return f'<!doctype html><html lang="zh-CN"><meta charset="utf-8"><meta name="viewport" content="width=device-width"><title>{title}</title><style>body{{max-width:44em;margin:8vh auto;padding:1em;color:#203d36;background:#fcfbf7;font:18px/1.8 system-ui}}label:has(:checked){{text-decoration:line-through;opacity:.6}}</style><h1>{title}</h1>{content}</html>'


def from_chat(store, sid, title, format, body):
    if not store.db.in_transaction:
        with store.db:
            store.db.execute("BEGIN IMMEDIATE")
            return from_chat(store, sid, title, format, body)
    draft = store.db.execute(
        "INSERT INTO drafts(sid,title,format) VALUES(?,?,?)", (sid, title, format)
    ).lastrowid
    save_version(store, draft, 0, body, "对话生成")
    return f"已保存产物 #{draft}，可在工作台预览与导出"
