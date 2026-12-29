"""固定资料对照。执行真实候选校验与本机重排，外部模型、检索、原文使用合成样例。"""

import asyncio
from datetime import date, timedelta
import json
import os
from pathlib import Path
import tempfile
from unittest.mock import patch

import discovery
from memory.semantic import Encoder
from storage import Store

# 每组两个来源都命中主题。分别以两种顺序执行，消除输入位置带来的偏差。
CASES = [
    (
        "天文摄影",
        "我正在练习天文摄影，星轨堆栈总是断线",
        "天文摄影作品展征稿提醒",
        "天文摄影星轨断线的堆栈修复方法",
    ),
    (
        "数据库",
        "我们正在排查数据库的并发锁等待",
        "数据库入门书籍出版资讯",
        "数据库事务锁等待与并发阻塞定位",
    ),
    (
        "面包",
        "最近在练习面包发酵，冬天面团总是发不起来",
        "面包店门头装修和招牌设计",
        "低温环境中面包面团如何发酵",
    ),
    (
        "徒步",
        "我打算带新手去徒步，想找平缓省力的短线",
        "高海拔徒步重装穿越经验",
        "适合新手的低坡度短途徒步路线",
    ),
    (
        "录音",
        "我想学习录音时如何去除房间混响",
        "录音棚招聘启事",
        "家庭录音吸音布置与混响处理",
    ),
]


async def rank(root, encoder, topic, quote, first, second):
    store = Store(root)
    discovery.init(store)
    store.encoder = encoder
    yesterday = (date.today() - timedelta(days=1)).isoformat()
    mid = store.add(1, "user", quote)
    store.db.execute("UPDATE message_time SET created=? WHERE id=?", (yesterday, mid))
    evidence = [dict(mid=mid, sid=1, quote=quote, source="合成发言")]
    store.db.execute(
        "INSERT INTO discovery_interests(topic,kind,level,score,evidence,last_seen) VALUES(?,'domain','high',2,?,?)",
        (topic, json.dumps(evidence), yesterday),
    )
    titles = [first, second]
    pages = {f"https://example.org/{i}": title for i, title in enumerate(titles)}

    async def search(store, provider, query, limit):
        assert topic in query and quote not in query
        return [dict(url=url, title=title) for url, title in pages.items()]

    async def read(url):
        return pages[url] + "。这是用于本机排序验证的固定来源，不是真实资讯。"

    async def model(store, provider, system, payload, name, schema):
        assert name == "cards"
        return dict(
            cards=[
                dict(
                    interest=topic,
                    quote=quote,
                    kind="idea",
                    source_index=i,
                    title=t,
                    summary=t,
                )
                for i, t in enumerate(titles)
            ]
        )

    try:
        with patch.object(discovery, "search_web", search), patch.object(
            discovery, "fetch_page", read
        ), patch.object(discovery, "ask_model", model):
            cfg = dict(discovery.config(store), provider="duckduckgo", daily_cards=1)
            discovery.state_set(store, "content_mode", "personal")
            result = await discovery.build_cards(
                store, cfg, "ollama", dict(attempted=0, pages=0)
            )
            assert result["generated"] == 1
            (selected,) = store.rows("SELECT title,reason FROM discovery_cards")
            assert "1 天前" in selected["reason"]
            return selected["title"]
    finally:
        store.db.close()


async def main():
    encoder = Encoder(Path(os.environ["LINGER_EMBED_DIR"]))
    results = []
    with tempfile.TemporaryDirectory() as tmp:
        for i, case in enumerate(CASES):
            for order, titles in enumerate((case[2:], case[2:][::-1])):
                base = Path(tmp) / f"{i}-{order}"
                baseline = await rank(base / "baseline", None, *case[:2], *titles)
                choice = await rank(base / "encoder", encoder, *case[:2], *titles)
                results.append(
                    dict(
                        question=case[1],
                        titles=titles,
                        expected=case[3],
                        baseline=baseline,
                        selected=choice,
                    )
                )
    print(
        json.dumps(
            dict(
                version=encoder.version,
                cases=results,
                baseline=sum(r["baseline"] == r["expected"] for r in results),
                matched=sum(r["selected"] == r["expected"] for r in results),
            ),
            ensure_ascii=False,
            indent=2,
        )
    )


if __name__ == "__main__":
    asyncio.run(main())
