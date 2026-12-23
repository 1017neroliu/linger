import asyncio
import agent
import discovery
from core import workflows, report_sources as sources
from jobs import Jobs
from storage import Store

URLS = [
    "https://a.example.org/page",
    "https://b.example.org/page",
    "https://c.example.org/page",
]


def research(s):
    return workflows.create(
        s,
        workflows.Plan(
            goal="测试课题",
            urls=URLS,
            provider="ollama",
            target=s.target("ollama"),
            days=21,
        ),
    )


async def advance(jobs, ident, seq):
    jobs.store.db.execute(
        "UPDATE workflow_steps SET due=0 WHERE flow=? AND seq=?", (ident, seq)
    )
    jobs.tick()
    await jobs.running[-ident]
    await asyncio.sleep(0)


def test_evidence_transaction(tmp_path, monkeypatch):
    s = Store(tmp_path)
    jobs = Jobs(s)
    ident = research(s)
    draft = s.rows("SELECT draft FROM workflows")[0]["draft"]
    calls = []

    async def fetch(url):
        calls.append(url)
        return url + "材料" * 50 + ("变化" if len(calls) > 3 and url == URLS[0] else "")

    async def model(*args):
        yield "text", "研究内容" * 20 + " ".join(URLS[:2]) + " " + URLS[2] + "2"

    monkeypatch.setattr(discovery, "fetch_page", fetch)
    monkeypatch.setattr(agent, "model", model)

    async def check():
        await advance(jobs, ident, 1)
        await advance(jobs, ident, 2)
        second, first = sources.versions(s, draft)
        rows = {r["source"]: r for r in first["inputs"]}
        assert rows[URLS[0]]["changed"] and not rows[URLS[1]]["changed"]
        assert rows[URLS[0]]["mentioned"] and not rows[URLS[2]]["mentioned"]
        assert len(second["inputs"]) == 4 and second["inputs"][-1][
            "source"
        ] == sources.resource(draft, 1)
        assert len(calls) == 6 and len(sources.visible(s, source=URLS[0])) == 2
        assert "材料" not in str(first["inputs"])

        def fail(*args):
            raise ValueError("记录失败")

        monkeypatch.setattr(sources, "record", fail)
        await advance(jobs, ident, 3)
        assert len(sources.versions(s, draft)) == 2
        assert s.rows("SELECT state FROM workflows")[0]["state"] == "待核"
        s.db.execute("DELETE FROM report_inputs")
        assert "inputs" not in sources.versions(s, draft)[0]

    asyncio.run(check())
    s.db.close()


def seed(s):
    import studio

    for seq in range(1, 4):
        flow = research(s)
        w = s.rows("SELECT * FROM workflows WHERE id=?", flow)[0]
        studio.save_version(s, w["draft"], 0, "报告 " + URLS[0], "持续研究")
        sources.record(
            s.db,
            w,
            1,
            1,
            URLS[0],
            {URLS[0]: "旧" if seq < 3 else "新"},
            {URLS[0]: seq},
            [],
        )


def test_reviews(tmp_path, monkeypatch):
    from fastapi import HTTPException
    import pytest

    s = Store(tmp_path)
    Jobs(s)
    seed(s)
    (first,) = sources.reviews(s)
    assert len(first["affected"]) == 2

    def act(card, action):
        return sources.decide(
            s, sources.Review(key=card["key"], snapshot=card["snapshot"], action=action)
        )

    act(first, "稍后")
    with pytest.raises(HTTPException):
        act(first, "忽略")
    future = sources.time.time() + 3601
    monkeypatch.setattr(sources.time, "time", lambda: future)
    assert sources.reviews(s)[0]["state"] == "待核对"
    for action in ["忽略", "恢复", "已核对", "恢复"]:
        assert act(sources.reviews(s)[0], action)["receipt"]
    before = sources.reviews(s)[0]
    s.db.execute("UPDATE workflows SET state='取消' WHERE id=1")
    with pytest.raises(HTTPException):
        act(before, "忽略")
    assert len(sources.reviews(s)[0]["affected"]) == 1
    s.db.execute(
        "INSERT INTO session_flags(sid,archived) SELECT sid,1 FROM workflows WHERE id=3"
    )
    assert not sources.reviews(s)
    assert len(s.rows("SELECT * FROM activity_items")) == 3
    s.db.close()
