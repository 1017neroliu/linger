import asyncio
import pytest
from jobs import Jobs, Job
from storage import Store


def running(store, jobs, **values):
    ident = jobs.create(Job(kind="reminder", text="测试", **values))["id"]
    store.db.execute("UPDATE jobs SET status='运行中' WHERE id=?", (ident,))
    return store.rows("SELECT * FROM jobs WHERE id=?", ident)[0]


def test_link_interruption_and_restart(tmp_path, monkeypatch):
    s = Store(tmp_path)
    jobs = Jobs(s)
    j = running(s, jobs)

    def fail(*args):
        assert s.db.in_transaction
        raise RuntimeError("关联中断")

    monkeypatch.setattr(jobs, "link", fail)
    with pytest.raises(RuntimeError):
        asyncio.run(jobs.execute(j))
    assert not s.rows("SELECT * FROM activity_items")
    assert s.rows("SELECT status,runs FROM jobs") == [dict(status="运行中", runs=0)]
    s.db.close()
    s = Store(tmp_path)
    Jobs(s)
    Jobs(s)
    assert s.rows(
        "SELECT job,kind FROM activity_items a JOIN activity_links l ON a.id=l.item"
    ) == [dict(job=j["id"], kind="任务中断")]
    s.db.close()


def test_runs_and_failure(tmp_path):
    s = Store(tmp_path)
    jobs = Jobs(s)
    j = running(s, jobs, quiet=True)
    jobs.commit_result(j, "甲", 0, "等待中")
    for i, text in [(1, "甲"), (2, "乙")]:
        s.db.execute("UPDATE jobs SET status='运行中'")
        jobs.commit_result(j, "过期", 0, "等待中")
        jobs.commit_result(dict(j, runs=i, result="甲"), text, 0, "等待中")
    assert s.rows("SELECT runs FROM activity_links ORDER BY item") == [
        {"runs": 1},
        {"runs": 3},
    ]
    k = running(s, jobs)
    s.db.execute("INSERT INTO writing VALUES(?,999,0,'')", (k["id"],))
    asyncio.run(jobs.execute(k))
    assert s.rows(
        "SELECT job,kind FROM activity_items a JOIN activity_links l ON a.id=l.item WHERE job=?",
        k["id"],
    ) == [dict(job=k["id"], kind="执行失败")]
    s.db.close()


def test_watch_failed_atomic(tmp_path, monkeypatch):
    s = Store(tmp_path)
    jobs = Jobs(s)
    j = running(s, jobs, cron="* * * * *")
    j["kind"] = "watch"

    async def fail(job):
        raise ValueError("模拟巡检失败")

    monkeypatch.setattr(jobs, "answer", fail)
    asyncio.run(jobs.execute(j))
    assert s.rows(
        "SELECT j.status,l.runs,a.kind FROM jobs j JOIN activity_links l ON j.id=l.job JOIN activity_items a ON l.item=a.id"
    ) == [dict(status="等待中", runs=1, kind="巡检失败")]
    s.db.close()
