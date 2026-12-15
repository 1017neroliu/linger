import hashlib
import math
import re
from collections import Counter
from datetime import datetime


def terms(text):
    for word in re.findall(r"[a-z0-9_]+|[\u3400-\u9fff]+", text.lower()):
        if word.isascii():
            yield word
        else:
            yield from word
            yield from (word[i : i + 2] for i in range(len(word) - 1))


def vector(tokens):
    # 本地字符 n-gram 稀疏向量，避免把记忆发往外部嵌入服务。
    counts = Counter(tokens)
    norm = math.sqrt(sum(v * v for v in counts.values())) or 1
    return {k: v / norm for k, v in counts.items()}


def sources(store):
    from studio import expired

    for path in store.memory.glob("*.md"):
        if path.is_symlink() or not path.is_file():
            continue
        if not re.fullmatch(r"(USER|MEMORY|\d{4}-\d{2}-\d{2})\.md", path.name):
            continue
        for i, line in enumerate(path.read_text(encoding="utf8").splitlines(), 1):
            if line.strip() and not line.startswith("[已过期]") and not expired(line):
                yield f"{path.name}:{i}", store.clean(line), datetime.fromtimestamp(
                    path.stat().st_mtime
                ).isoformat(timespec="minutes")
    for m in store.rows(
        "SELECT id,sid,content,created FROM messages LEFT JOIN message_time USING(id) WHERE role='user' AND content NOT LIKE '/%' ORDER BY id DESC"
    ):
        yield f"会话 {m['sid']} · 消息 {m['id']}", store.clean(m["content"]), m[
            "created"
        ] or "早期消息"


def signature(source, text):
    return hashlib.sha256((source + "\n" + text).encode()).hexdigest()


def search(store, query):
    tokens = list(terms(query))[:64]
    if not tokens:
        return []
    q = vector(tokens)
    # 每次从当前源构建临时索引，删除、纠正无需同步持久化副本。
    db = store.db
    db.execute("CREATE VIRTUAL TABLE IF NOT EXISTS temp.lookup USING fts5(words)")
    db.execute("DELETE FROM temp.lookup")
    docs = {}
    hidden = {r["digest"] for r in store.rows("SELECT digest FROM excluded")}
    for source, text, date in sources(store):
        key = signature(source, text)
        if key in hidden:
            continue
        words = list(terms(text))
        idx = db.execute(
            "INSERT INTO temp.lookup(words) VALUES(?)", (" ".join(words),)
        ).lastrowid
        docs[idx] = dict(source=source, text=text, date=date, digest=key)
    hits = []
    for idx, rank in db.execute(
        "SELECT rowid,bm25(lookup) FROM temp.lookup WHERE lookup MATCH ? ORDER BY rank LIMIT 80",
        (" OR ".join(f'"{w}"' for w in q),),
    ):
        doc = docs[idx]
        v = vector(terms(doc["text"]))
        score = sum(n * v.get(w, 0) for w, n in q.items()) - rank / (1 - rank)
        hits.append((score, doc))
    db.execute("DELETE FROM temp.lookup")
    return [d for _, d in sorted(hits, key=lambda x: -x[0])[:8]]
