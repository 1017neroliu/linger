import json


import maintenance
import recall
from jobs import Jobs
from memory import index
from storage import Store, atomic


def test_upgrade_and_recovery(tmp_path, monkeypatch):
    store = Store(tmp_path)
    monkeypatch.setattr(index, "BATCH", 2)
    for text in ["first", "second", "third", "fourth"]:
        store.add(1, "user", text)
    index.reset(store)
    assert index.batch(store)
    assert store.db.execute("select cursor from recall_state").fetchone()[0] == 2
    store.db.close()
    store = Store(tmp_path)
    db = store.db
    db.execute("UPDATE messages SET content='changed' WHERE id=1")
    db.execute("UPDATE messages SET content='latest' WHERE id=1")
    db.execute("DELETE FROM messages WHERE id=3")
    store.add(2, "user", "fifth")
    assert not recall.search(store, "first third changed")
    assert {r["text"] for r in recall.search(store, "latest second fourth fifth")} == {
        "latest",
        "second",
        "fourth",
        "fifth",
    }
    statements = []
    db.set_trace_callback(statements.append)
    assert recall.search(store, "latest")
    db.set_trace_callback(None)
    assert not any(
        q.upper().startswith(("INSERT", "DELETE", "UPDATE")) or "ORDER BY id DESC" in q
        for q in statements
    )
    assert not store.rows("SELECT * FROM recall_queue")
    assert not store.rows("SELECT * FROM sqlite_temp_master WHERE name='lookup'")
    store.db.close()


def test_reconcile_and_revoke(tmp_path, monkeypatch):
    store = Store(tmp_path)
    path = store.memory / "2023-01-01.md"
    atomic(path, "winter\n[已过期] stale\n过期【截至 2000-01-01】")
    assert recall.search(store, "winter")
    assert not recall.search(store, "stale 过期")
    path.write_text("summer")
    assert not recall.search(store, "winter")
    atomic(path, "autumn")
    assert recall.search(store, "autumn")
    path.unlink()
    path.symlink_to(tmp_path / "vault.key")
    assert not recall.search(store, "autumn")
    store.add(1, "user", "hidden")
    store.add(2, "user", "project_only")
    store.db.execute("INSERT INTO pi_sessions VALUES(2,'demo','demo')")
    store.add(3, "assistant", "assistant_only")
    store.add(4, "user", "/command_only")
    hidden = recall.search(store, "hidden")[0]
    store.db.execute("INSERT INTO excluded VALUES(?)", (hidden["digest"],))
    assert not store.rows("SELECT * FROM recall_docs WHERE digest=?", hidden["digest"])
    for mode in ("legacy", "indexed"):
        monkeypatch.setenv("LINGER_RECALL", mode)
        assert not recall.search(
            store, "hidden project_only assistant_only command_only"
        )
    index.reset(store)
    assert not recall.search(store, "hidden")
    store.db.close()


def test_archive_without_derived_tables(tmp_path):
    store = Store(tmp_path / "source")
    Jobs(store)
    store.add(1, "user", "remember_this")
    store.add(1, "user", "forget_this")
    hit = recall.search(store, "forget_this")[0]
    store.db.execute("INSERT INTO excluded VALUES(?)", (hit["digest"],))
    pw = "synthetic-index-test"
    blob = maintenance.export(store, pw)
    doc = json.loads(maintenance.vault(pw, blob[8:24]).decrypt(blob[24:]))
    assert not any(k.startswith("recall_") for k in doc["data"])
    store.db.close()
    maintenance.restore(blob, pw, tmp_path / "target")
    restored = Store(tmp_path / "target")
    assert recall.search(restored, "remember_this")
    assert not recall.search(restored, "forget_this")
    restored.db.close()


def test_keyword_baseline(tmp_path):
    store = Store(tmp_path)
    for i in range(20):
        store.add(1, "user", f"方案 key_{i} 百科记录")
        store.add(2, "user", f"旧版 old_{i}")
        store.add(3, "user", f"项目内部 private_{i}")
        store.db.execute(
            "INSERT INTO excluded VALUES(?)",
            (recall.signature(f"会话 2 · 消息 {3*i+2}", f"旧版 old_{i}"),),
        )
    store.db.execute("INSERT INTO pi_sessions VALUES(3,'demo','demo')")
    atomic(
        store.memory / "2023-02-01.md",
        "\n".join(f"上月 archive_{i}" for i in range(20)),
    )
    atomic(store.memory / "MEMORY.md", "\n".join(f"新版 new_{i}" for i in range(20)))
    for i in range(20):
        for key in ["key", "archive", "new", "private", "old", "unknown"]:
            query = f"{key}_{i}"
            rows = recall.search(store, query)
            assert rows == recall.legacy_search(store, query)
            assert bool(rows) == (key in ("key", "archive", "new"))
    store.db.close()


def test_context_versions_and_priority(tmp_path):
    from memory.context import select_notes

    s = Store(tmp_path)
    first = s.add(1, "user", "决定：坚持离线。")
    for _ in range(120):
        s.add(1, "assistant", "闲聊" * 100)
    assert "坚持离线" in s.context(1)[0]
    total = s.context_info(1)["total"]
    s.db.execute("DELETE FROM messages WHERE id=?", (first,))
    assert "坚持离线" not in s.context(1)[0]
    assert s.context_info(1)["total"] == total - len("决定：坚持离线。")
    chosen = select_notes({"USER.md": "喜欢薄荷\n" + "别的话题\n" * 600}, "薄荷")
    assert "喜欢薄荷" in chosen["USER.md"] and len(chosen["USER.md"]) <= 2000
    s.db.close()


def test_semantic_candidates_and_exclusion(tmp_path):
    import asyncio
    import pytest

    np = pytest.importorskip("numpy")
    from memory import semantic

    class Encoder:
        version = "test"

        def encode(self, lines):
            return np.asarray(
                [
                    [1, 0] if "茶" in line or "饮品" in line else [0, 1]
                    for line in lines
                ],
                dtype="float32",
            )

    store = Store(tmp_path)
    store.add(1, "user", "绿茶")
    assert not recall.search(store, "饮品")
    store.encoder = Encoder()
    asyncio.run(semantic.fill(store, store.encoder))
    hit = recall.search(store, "饮品")[0]
    assert hit["text"] == "绿茶"
    store.db.execute("INSERT INTO excluded VALUES(?)", (hit["digest"],))
    assert not store.rows("SELECT doc FROM recall_embeddings")
    assert not recall.search(store, "饮品")
    store.db.close()


def test_temporal_fact_conflict_and_revocation(tmp_path):
    import asyncio
    from test_stage3 import scenario

    store = Store(tmp_path)
    store.add(1, "user", "SQLite")
    store.add(2, "user", "PostgreSQL")
    first, second = (
        recall.search(store, x)[0]["digest"] for x in ["SQLite", "PostgreSQL"]
    )

    async def check(client, get, post, wait):
        body = dict(
            subject="灵儿",
            attribute="数据库",
            scope="A",
            start="2024-05-01",
            source=first,
        )
        await post("facts", **body)
        old = (await get("facts?when=2024-05-10"))[0]
        body.update(start="2024-06-01", source=second)
        assert (await client.post("facts", json=body)).status_code == 409
        await post("facts", previous=old["id"], **body)
        assert (await get("facts?when=2024-05-11"))[0]["内容"] == "SQLite"
        assert (await get("facts"))[0]["内容"] == "PostgreSQL"
        await post("exclude", digest=second)
        assert not await get("facts")

    asyncio.run(scenario(tmp_path, check))
    store.db.close()


def test_fact_model_scope_and_approval(tmp_path, monkeypatch):
    import agent
    from test_acceptance import run_chat

    s = Store(tmp_path)
    for value, when in [("SQLite", "2024-01-01"), ("PostgreSQL", "2024-06-01")]:
        s.add(1, "user", value)
        key = recall.search(s, value)[0]["digest"]
        s.db.execute(
            "INSERT INTO memory_facts(subject,attribute,scope,start,source,importance) VALUES('项目','数据库','青山',?,?,4)",
            (when, key),
        )
    prompts = []

    async def fake(store, provider, messages, allow):
        prompts.append(messages[0]["content"])
        yield "text", "收到"

    monkeypatch.setattr(agent, "model", fake)
    run_chat(s, 2, "青山数据库现在用什么", "openai", False)
    run_chat(s, 3, "青山数据库现在用什么", "openai", True)
    run_chat(s, 4, "青山数据库在2024-02-01用什么", "ollama")
    run_chat(s, 5, "另一个项目数据库呢", "ollama")
    assert "PostgreSQL" not in prompts[0]
    assert "PostgreSQL" in prompts[1] and "SQLite" not in prompts[1]
    assert "SQLite" in prompts[2] and "PostgreSQL" not in prompts[2]
    assert "SQLite" not in prompts[3] and "PostgreSQL" not in prompts[3]
    s.db.close()


def test_confirmed_forget_and_older_backup(tmp_path):
    import asyncio
    from test_stage3 import scenario
    from discovery import init

    root = tmp_path / "original"
    store = Store(root)
    Jobs(store)
    init(store)
    store.db.execute("INSERT INTO sessions VALUES(1,'归档代号winter')")
    store.add(1, "user", "归档代号winter")
    hit = recall.search(store, "winter")[0]
    password = "test-memory-ledger"
    old = maintenance.export(store, password)

    async def check(client, get, post, wait):
        preview = await post("memory/preview", digest=hit["digest"])
        assert recall.search(store, "winter")
        await post("memory/forget", token=preview["token"])
        assert (
            await client.post("memory/forget", json={"token": preview["token"]})
        ).status_code == 409
        assert not recall.search(store, "winter")
        assert not store.context(1)[1]

    asyncio.run(scenario(root, check))
    ledger = store.db.execute("SELECT digest,mid,sid FROM memory_removed").fetchall()
    assert len(ledger) == 1
    store.db.close()
    maintenance.restore(old, password, tmp_path / "restored", ledger=ledger)
    restored = Store(tmp_path / "restored")
    assert not recall.search(restored, "winter")
    assert not restored.context(1)[1]
    restored.db.close()
