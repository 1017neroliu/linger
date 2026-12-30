import asyncio
from datetime import datetime, timedelta
import time

import pytest

import agent
from core import agenda, conversation
import jobs
from jobs import Job, Jobs
from storage import Store


def test_clarify_move_and_restart(tmp_path):
    s = Store(tmp_path)
    s.db.execute("INSERT INTO sessions VALUES(1,'交稿')")
    queue = Jobs(s)

    async def turn(text, approve=None):
        run = agent.Run(s, 1, queue)
        run.unified = True
        s.add(1, "user", text)
        task = asyncio.create_task(run.start("offline", text))
        cards = []
        while (event := await asyncio.wait_for(run.queue.get(), 3)) is not None:
            if event["kind"] == "approval":
                card = event["value"]
                cards.append(card)
                assert "星期" in str(card["args"]) and "UTC" in str(card["args"])
                run.pending[card["token"]].set_result(approve)
        await task
        assert len(cards) == int(approve is not None)
        return run.answer

    assert "请补充" in asyncio.run(turn("周五提醒交稿"))
    assert "请补充" in asyncio.run(turn("改下周三"))
    assert not s.rows("SELECT * FROM jobs")
    assert "已安排" in asyncio.run(turn("九点半", True))
    old = s.rows("SELECT * FROM jobs")[0]
    old_day = datetime.fromtimestamp(old["due"])
    assert old_day.weekday() == 2 and old_day.hour == 9 and old_day.minute == 30
    asyncio.run(turn("改下周五", False))
    assert s.rows("SELECT * FROM jobs") == [old]
    assert "改到" in asyncio.run(turn("提醒 #1 改到下周五", True))
    s.db.close()
    s = Store(tmp_path)
    Jobs(s)
    assert not agenda.query(s, old_day.date())["reminders"]
    rows = agenda.query(s, old_day.date() + timedelta(days=2))["reminders"]
    assert len(rows) == 1 and rows[0]["text"] == "交稿" and rows[0]["id"] == old["id"]
    assert len(s.rows("SELECT * FROM action_receipts")) == 2
    s.db.close()


def test_local_day_dst_limit_and_status(tmp_path, monkeypatch):
    try:
        with monkeypatch.context() as mp:
            mp.setenv("TZ", "America/New_York")
            time.tzset()
            s = Store(tmp_path)
            Jobs(s)
            fixed = datetime(2030, 3, 9)
            s.db.execute(
                "INSERT INTO jobs(kind,text,due,cron,status) VALUES('reminder','检查',?,'0 * * * *','等待中')",
                (fixed.timestamp(),),
            )
            spring = datetime(2030, 3, 10).date()
            fall = datetime(2030, 11, 3).date()
            assert len(agenda.query(s, spring)["reminders"]) == 23
            assert len(agenda.query(s, fall)["reminders"]) == 24
            with pytest.raises(ValueError, match="夏令时"):
                conversation.setting("明天2:30提醒我检查", fixed)
            with pytest.raises(ValueError, match="夏令时"):
                conversation.setting("2030-11-03 01:30提醒我检查", fixed)
            subset = agenda.query(s, spring, 3)
            assert (
                len(subset["reminders"]) == 3 and "04:00" in subset["agenda_notes"][0]
            )
            for status in ["暂停", "已取消", "中断"]:
                s.db.execute("UPDATE jobs SET status=?", (status,))
                assert not agenda.query(s, spring)["reminders"]
            s.db.close()
    finally:
        time.tzset()


def test_legacy_upgrade_and_unknown_due(tmp_path):
    s = Store(tmp_path)
    queue = Jobs(s)
    ident = queue.create(Job(kind="reminder", text="旧提醒"))["id"]
    s.db.execute("UPDATE jobs SET status='完成',due=NULL,runs=1")
    item = s.notify(1, "提醒", "旧提醒", "旧提醒")
    s.db.execute(
        "INSERT INTO activity_links(item,job,runs) VALUES(?,?,1)", (item, ident)
    )
    s.db.executescript("DROP TABLE reminder_occurrences;DROP TABLE agenda_migrations;")
    s.db.close()
    for _ in range(2):
        s = Store(tmp_path)
        Jobs(s)
        today = datetime.now().date()
        assert "原定时间未知" in agenda.describe(s, today)
        rows = agenda.query(s, today)["reminders"]
        assert len(rows) == 1 and rows[0]["due"] is None
        assert s.rows("SELECT * FROM agenda_migrations") == [dict(version=1)]
        assert not s.rows("SELECT * FROM reminder_occurrences")
        s.db.close()


def test_offline_repeat_failure_then_next_period(tmp_path, monkeypatch):
    s = Store(tmp_path)
    queue = Jobs(s)
    calls = []

    async def offline(*args):
        calls.append(1)
        if len(calls) == 1:
            raise ConnectionError("模拟断网")
        yield "text", "已恢复"

    monkeypatch.setattr(jobs, "model", offline)
    queue.create(
        Job(kind="agent", text="分析", provider="ollama", cron="0 8 * * *", quiet=True)
    )

    async def tick():
        queue.tick()
        await asyncio.gather(*queue.running.values())

    s.db.execute("UPDATE jobs SET due=0")
    asyncio.run(tick())
    row = s.rows("SELECT * FROM jobs")[0]
    assert (
        row["status"] == "等待中"
        and row["due"] > time.time()
        and "不自动重试" in row["result"]
    )
    assert s.rows("SELECT kind FROM activity_items") == [dict(kind="分析失败")]
    asyncio.run(tick())
    assert len(calls) == 1
    s.db.execute("UPDATE jobs SET due=1")
    asyncio.run(tick())
    assert s.rows("SELECT status,result,runs FROM jobs") == [
        dict(status="等待中", result="已恢复", runs=2)
    ]
    s.db.execute("UPDATE jobs SET due=2,target='模型已变化'")
    asyncio.run(tick())
    row = s.rows("SELECT * FROM jobs")[0]
    assert row["status"] == "已暂停"
    assert "计划已暂停" in row["result"] and row["due"] is None and len(calls) == 2
    s.db.close()


def test_duplicate_cursor_and_late_restart(tmp_path):
    s = Store(tmp_path)
    queue = Jobs(s)
    queue.create(Job(kind="reminder", text="补发", cron="* * * * *"))
    missed = time.time() - 90000

    async def tick():
        queue.tick()
        await asyncio.gather(*queue.running.values())

    for _ in range(2):
        s.db.execute("UPDATE jobs SET due=?,quiet=1", (missed,))
        s.db.close()
        s = Store(tmp_path)
        queue = Jobs(s)
        asyncio.run(tick())
    items = s.rows("SELECT * FROM activity_items")
    assert (
        len(items) == 1
        and agenda.display(missed) in items[0]["content"]
        and "补发一次" in items[0]["content"]
    )
    assert s.rows("SELECT runs FROM jobs") == [dict(runs=1)]
    items = agenda.query(s, datetime.fromtimestamp(missed).date())["reminders"]
    assert (
        len(items) == 1 and items[0]["due"] == missed and items[0]["fired_at"] > missed
    )
    s.db.close()


def test_occurrence_backup_and_read_rollback(tmp_path):
    import maintenance

    s = Store(tmp_path / "original")
    queue = Jobs(s)
    queue.create(Job(kind="reminder", text="回退核验"))

    async def tick():
        queue.tick()
        await asyncio.gather(*queue.running.values())

    asyncio.run(tick())
    before = s.rows("SELECT * FROM reminder_occurrences")
    assert len(before) == 1
    password = "agenda-temporary-test"
    backup = maintenance.export(s, password)
    s.db.close()
    maintenance.restore(backup, password, tmp_path / "restored")
    s = Store(tmp_path / "restored")
    queue = Jobs(s)
    asyncio.run(tick())
    # 只回放旧读路径，保留已入箱事实，再切回新查询。
    assert not s.rows(
        "SELECT * FROM jobs WHERE kind='reminder' AND date(due,'unixepoch','localtime')=date('now','localtime')"
    )
    day = datetime.fromtimestamp(before[0]["scheduled_at"]).date()
    rows = agenda.query(s, day)["reminders"]
    assert len(rows) == 1 and rows[0]["activity_id"] == before[0]["activity_id"]
    assert s.rows("SELECT * FROM reminder_occurrences") == before
    assert len(s.rows("SELECT * FROM activity_links")) == 1
    assert s.db.execute("PRAGMA integrity_check").fetchone()[0] == "ok"
    s.db.close()
