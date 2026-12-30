import asyncio
import sqlite3

import pytest
from app import create_app
from core import migrations
from storage import Store
import runtime


def test_monitor(tmp_path):
    async def run():
        app = create_app(tmp_path)
        async with app.router.lifespan_context(app):
            await asyncio.sleep(0.15)
            workers = app.state.workers
            assert workers["scheduler"]["last_success"]
            assert workers["index"]["last_success"]
            assert (
                workers["recovery"]["stop_order"] < workers["scheduler"]["stop_order"]
            )
            with pytest.raises(RuntimeError):
                runtime.owner(tmp_path)
        assert all(w["state"] in ("停止", "未启用", "降级") for w in workers.values())
        runtime.owner(tmp_path).close()

    asyncio.run(run())


def test_upgrade_rollback(tmp_path, monkeypatch):
    db = sqlite3.connect(tmp_path / "linger.sqlite", isolation_level=None)
    db.execute("CREATE TABLE sessions(id INTEGER PRIMARY KEY,title TEXT)")
    db.execute("INSERT INTO sessions VALUES(1,'旧资料')")
    db.close()
    for _ in range(2):
        s = Store(tmp_path)
        assert s.rows("SELECT title FROM sessions")[0]["title"] == "旧资料"
        assert len(s.rows("SELECT * FROM linger_migrations")) == len(migrations.STEPS)
        s.db.close()
    monkeypatch.setitem(
        migrations.STEPS, 999, ("CREATE TABLE tmp_rollback(id)", "invalid sql")
    )
    with pytest.raises(sqlite3.Error):
        migrations.upgrade(
            db := sqlite3.connect(tmp_path / "linger.sqlite", isolation_level=None)
        )
    assert not db.execute(
        "SELECT 1 FROM sqlite_master WHERE name='tmp_rollback'"
    ).fetchone()
    db.close()


def test_private_snapshot(tmp_path):
    from core.private_snapshot import copy_private

    src, dest, restored = [tmp_path / d for d in ["src", "backup", "restore"]]
    store = Store(src)
    store.db.execute("INSERT INTO sessions VALUES(1,'试用前')")
    (store.memory / "a").write_text("本机资料")
    store.db.close()
    copy_private(src, dest)
    copy_private(dest, restored)
    with pytest.raises(FileExistsError):
        copy_private(dest, src)
    s = Store(restored)
    assert s.rows("SELECT title FROM sessions")[0]["title"] == "试用前"
    assert (s.memory / "a").read_text() == "本机资料"
    s.db.close()
