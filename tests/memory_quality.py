"""固定中文合成样本。只使用临时目录，不访问个人库。"""

import asyncio
import json
import os
import tempfile
import time
from pathlib import Path
from statistics import quantiles

import recall
from memory import index, semantic
from storage import Store, atomic

# 同义问句有意减少与原文的字面重合。顺序最后 5 组保留作验收。
PAIRS = [
    ("咖啡只喝不加糖的", "饮品要甜味吗"),
    ("上班通常搭地铁", "通勤用什么交通工具"),
    ("喜欢清晨慢跑", "早起锻炼做啥"),
    ("周末去爬山", "休息日的登高安排"),
    ("孩子就读小学三年级", "家里小朋友目前念几年书"),
    ("晚餐尽量少吃油炸食品", "夜间那顿饭有什么忌口"),
    ("睡前读半小时小说", "临休息看多久书"),
    ("通话先发短信预约", "打电话之前如何联系"),
    ("出差买靠窗的飞机票", "商务旅行选哪个座位"),
    ("生日礼物想要一副耳机", "庆生时送什么合适"),
    ("长途旅行优先高铁", "远行更爱坐哪种车"),
    ("下雨天随身带折叠伞", "遇到降水用什么遮挡"),
    ("笔记保存在本机硬盘", "记录存放在哪里"),
    ("会议结束后发送纪要", "开完会要分发什么文件"),
    ("每月给盆栽施肥", "室内植物多久补充养分"),
    ("家里养了一只橘猫", "我的宠物是什么"),
    ("健身房练习举重", "力量训练的方式"),
    ("夜间使用深色界面", "晚上屏幕主题怎么设置"),
    ("日程冲突优先家庭聚会", "两个安排撞车先选谁"),
    ("喜欢听古典钢琴曲", "偏爱哪种风格的音乐"),
]


async def run(folder, root):
    store = Store(root)
    encoder = semantic.Encoder(folder)
    tests = []
    for i, (source, query) in enumerate(PAIRS):
        store.add(1, "user", source)
        archive = f"上月项目 {i} 记录 code_{i}"
        atomic(store.memory / f"2025-01-{i+1:02d}.md", archive)
        old = f"旧事实 retired_{i}"
        mid = store.add(1, "user", old)
        store.db.execute(
            "INSERT INTO excluded VALUES(?)",
            (recall.signature(f"会话 1 · 消息 {mid}", old),),
        )
        store.add(2, "user", f"私有项目 private_{i}")
        tests.extend(
            [
                ("direct", source, source),
                ("paraphrase", query, source),
                ("archive", f"code_{i}", archive),
                ("excluded", f"retired_{i}", None),
                ("absent", f"absent_{i}", None),
                ("private", f"private_{i}", None),
            ]
        )
    store.db.execute("INSERT INTO pi_sessions VALUES(2,'scope','test')")
    index.sync(store)
    await semantic.fill(store, encoder)
    result = {}
    for mode in ["keyword", "semantic", "hybrid"]:
        store.encoder = encoder if mode == "hybrid" else None
        counts = {}
        times = []
        for i, (group, q, expected) in enumerate(tests):
            start = time.perf_counter()
            hits = (
                list(semantic.nearest(store, q, encoder))
                if mode == "semantic"
                else recall.search(store, q)
            )
            times.append((time.perf_counter() - start) * 1000)
            correct = (
                any(h["text"] == expected for h in hits[:5]) if expected else not hits
            )
            key = group + ("_holdout" if i >= 90 else "")
            counts[key] = counts.get(key, 0) + int(correct)
            assert all(
                "旧事实" not in h["text"] and "私有项目" not in h["text"] for h in hits
            )
        result[mode] = dict(counts=counts, p95_ms=round(quantiles(times, n=20)[18], 2))
    store.db.close()
    print(json.dumps(result, indent=2))


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as temp:
        asyncio.run(run(Path(os.environ["LINGER_EMBED_DIR"]), temp))
