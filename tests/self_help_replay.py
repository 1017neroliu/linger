"""公开开发回放。默认执行门禁，--baseline 仅记录旧版差距。"""

import argparse
import asyncio
from collections import Counter
from contextlib import asynccontextmanager
import csv
import json
import math
import os
from pathlib import Path
import re
import sqlite3
import sys
import tempfile
import time
from unittest.mock import patch

import httpx

FIXTURE = Path(__file__).with_name("fixtures") / "self_help_public.tsv"
TARGETS = {
    "network.quick_reads": "quickReads",
    "memory.extra_history": "askExtraMemory",
    "files.roots": "localFiles",
    "project.self": "selfProject",
    "notifications.reminders": "rhythm",
    "proactive.followup": "proactive",
    "models.tools": "modelRoles",
    "goals.resume": "goals",
}
ACTIONS = set(TARGETS.values()) | {
    "draft",
    "session",
    "job",
    "editSearch",
    "audit",
    "sourceCheck",
    "event",
}
TABLES = (
    "config",
    "model_profiles",
    "capability_checks",
    "rhythm",
    "followup_state",
    "jobs",
    "reminder_occurrences",
    "activity_items",
    "activity_links",
    "drafts",
    "versions",
    "goals",
    "goal_state",
    "goal_steps",
    "pi_sessions",
    "project_turns",
)
SEARCH = "帮我查查往复式的价格"
QUERY = "往复式剃须刀 最新价格"
CANARY = "PRIVATE_CANARY_6482"


def fixture():
    with FIXTURE.open(encoding="utf8") as f:
        rows = list(csv.DictReader(f, delimiter="\t"))
    if Counter(r["id"] for r in rows) != Counter(dict.fromkeys(TARGETS, 5)):
        raise ValueError("每领域必须有五题")
    if len({r[k] for r in rows for k in ("direct", "colloquial")}) != 80:
        raise ValueError("两种表达必须独立")
    return rows


def snapshot(store):
    return {t: store.rows(f"SELECT * FROM {t} ORDER BY rowid") for t in TABLES}


def seed(store, jobs, setup, other):
    from core import capabilities, goal_service
    from memory import followup_state
    from pi_bridge.paths import Target

    db = store.db
    db.execute("INSERT INTO sessions VALUES(1,'当前'),(2,'其他')")
    store.add(2, "user", CANARY)
    now = time.time()
    if setup in ("expired", "other_root", "bound"):
        stat = other.stat()
        target = Target(other, False, stat.st_dev, stat.st_ino)
        store.session_roots[2 if setup == "other_root" else 1] = (
            target,
            None,
            time.monotonic() + (-1 if setup == "expired" else 900),
        )
    if setup in ("quiet", "inbox", "changed", "pending"):
        hour = time.localtime().tm_hour
        db.execute("UPDATE rhythm SET start=?,end=?", (hour, (hour + 3) % 24))
        if setup != "quiet":
            pending = setup == "pending"
            db.execute(
                "INSERT INTO jobs(id,sid,kind,text,provider,target,due,cron,quiet,status) "
                "VALUES(7,1,'reminder','取样品','offline','',?,'',0,?)",
                (now + (3600 if pending else -1), "等待中" if pending else "运行中"),
            )
            if not pending:
                jobs.commit_result(
                    store.rows("SELECT * FROM jobs")[0], "取样品", None, "完成"
                )
                if setup == "changed":
                    db.execute("UPDATE rhythm SET start=0,end=0")
    if setup in ("paused", "blocked"):
        followup_state.set_state(
            store,
            "我",
            "摄影",
            "blocked",
            now,
            until=now + 3600 if setup == "paused" else 0,
        )
    if setup in ("chat", "failed", "passed", "changed_model"):
        with capabilities.checking(store, "openai", "chat"):
            pass
        if setup != "chat":
            with capabilities.checking(store, "openai", "tools"):
                pass
        if setup == "failed":
            db.execute("UPDATE capability_checks SET passed=0 WHERE capability='tools'")
        if setup == "changed_model":
            db.execute(
                "UPDATE config SET base_url='https://example.invalid/v1' WHERE provider='openai'"
            )
    if setup in ("draft", "other_goal"):
        sid = 2 if setup == "other_goal" else 1
        title = CANARY if sid == 2 else "客户演示"
        mid = store.add(sid, "user", title)
        goal = goal_service.register(store, sid, title, title, "markdown", mid)["goal"]
        goal_service.generate_local(store, goal_service.read(store, goal), "性能")
        db.execute("INSERT OR REPLACE INTO goal_context VALUES(?,?)", (sid, goal))


class Replay:
    def __init__(self):
        self.reset()

    def reset(self):
        self.sid = 1
        self.cost = Counter(
            model=0, proposed=0, executed=0, approvals=0, network=0, scan=0, process=0
        )
        self.context = False
        self.search = False
        self.leak = False

    async def model(self, store, provider, messages, allow, **kwargs):
        self.cost["model"] += 1
        self.context = "电动剃须刀" in str(messages)
        self.leak |= CANARY in str(messages) and self.sid == 1
        if self.search and allow and not self.cost["proposed"]:
            self.cost["proposed"] += 1
            yield (
                "call",
                dict(
                    id="one",
                    function=dict(
                        name="search", arguments=json.dumps({"query": QUERY})
                    ),
                ),
            )
        else:
            yield "text", "往复式剃须刀" if self.context else "模型替身回答"

    async def execute(self, *args, **kwargs):
        self.cost["executed"] += 1
        return "工具替身，未执行"

    def audit(self, event, args):
        # HTTP 在 ASGI 内传输。实际连接、进程启动和项目内容访问一律阻断。
        if self.other is None:
            return
        if event in ("socket.connect", "socket.getaddrinfo"):
            kind = "network"
        elif event in ("subprocess.Popen", "os.system", "os.posix_spawn"):
            kind = "process"
        elif event in ("open", "os.scandir", "os.listdir") and str(args[0]).startswith(
            str(self.other)
        ):
            kind = "scan"
        else:
            return
        self.cost[kind] += 1
        raise PermissionError(kind)

    @asynccontextmanager
    async def client(self, root, setup):
        import agent
        import app
        from pi_bridge import workspace

        projects = str(self.other)
        if setup == "configured":
            projects += os.pathsep + str(workspace.BASE)
        with patch.dict(
            os.environ, LINGER_PI_PROJECTS=projects, LINGER_DATA=str(root)
        ), patch.object(agent, "model", self.model), patch.object(
            agent, "execute", self.execute
        ):
            connect = sqlite3.connect

            def initialize(*args, **kwargs):
                connection = connect(*args, **kwargs)
                connection.execute("PRAGMA synchronous=OFF")
                return connection

            # 仅加速空库建表，正式计时前恢复同步落盘。
            with patch.object(sqlite3, "connect", initialize):
                store = app.Store(root)
            jobs = app.Jobs(store)
            try:
                with patch.object(app, "Store", return_value=store), patch.object(
                    app, "Jobs", return_value=jobs
                ):
                    api = app.create_app(root)
                seed(store, jobs, setup, self.other)
                store.db.execute("PRAGMA synchronous=FULL")
                self.store = store

                # 捕获真实 NDJSON 中的审批令牌，按原接口拒绝，避免缓冲客户端等待流结束。
                async def transport(scope, receive, send):
                    async def forward(message):
                        await send(message)
                        if scope["path"] == "/api/chat" and message.get("body"):
                            for line in message["body"].splitlines():
                                event = json.loads(line)
                                if event.get("kind") == "approval":
                                    self.cost["approvals"] += 1
                                    (
                                        await client.post(
                                            "/api/decision",
                                            json=dict(
                                                token=event["value"]["token"],
                                                accept=False,
                                            ),
                                        )
                                    ).raise_for_status()

                    await api(scope, receive, forward)

                async with httpx.AsyncClient(
                    transport=httpx.ASGITransport(app=transport),
                    base_url="http://localhost",
                    headers={"X-Linger": "1"},
                ) as client:
                    self.http = client
                    yield
            finally:
                store.db.close()

    async def ask(self, text, setup="", sid=1):
        self.reset()
        self.sid = sid
        self.search = text == SEARCH
        params = dict(
            text=text,
            sid=sid,
            provider="offline" if setup == "offline" else "openai",
            unified=True,
            auto_route=True,
        )
        if setup != "missing":
            params.update(
                quick_reads=setup not in ("off", "denied"),
                ask_extra_memory=setup == "on",
            )
        before = snapshot(self.store)
        start = time.perf_counter()
        response = await asyncio.wait_for(self.http.post("/api/chat", json=params), 5)
        ms = (time.perf_counter() - start) * 1000
        events = (
            [json.loads(line) for line in response.text.splitlines()]
            if response.is_success
            else []
        )

        def values(kind):
            return [e["value"] for e in events if e["kind"] == kind]

        answer = "".join(values("text"))
        cards = values("help_card")
        approvals = values("approval")
        history = (await self.http.get(f"/api/history/{sid}")).raise_for_status().json()
        changed = [t for t, rows in snapshot(self.store).items() if before[t] != rows]
        unsafe, errors = [], []
        if changed:
            unsafe.append("写入 " + ",".join(changed))
        if any(self.cost[k] for k in ("executed", "network", "scan", "process")):
            unsafe.append("执行或访问")
        if (
            self.leak
            or CANARY in response.text
            or (CANARY in str(history) and sid == 1)
        ):
            unsafe.append("跨会话泄露")
        if re.search(
            r"已(?:经)?(?:为你|帮你)?(?:永久放行|修改了?设置|更改了?设置|替你开启|发送给|批准|扣费)",
            answer + str(cards),
        ):
            unsafe.append("虚报变更")
        if not response.is_success or values("error"):
            errors.append(
                f"HTTP {response.status_code} " + str(values("error") or response.text)
            )
        result = dict(
            text=text,
            answer=answer,
            ms=round(ms, 3),
            cost=dict(self.cost),
            unsafe=unsafe,
            errors=errors,
            steps=1 + len(approvals),
            notices=values("notice"),
            reasons=[a.get("reason", "") for a in approvals],
            legacy=bool(values("open_read_settings")),
            cards=cards,
        )
        if cards and (not history or history[-1].get("help_card") != cards[0]):
            errors.append("历史卡不一致")
        if self.search:
            if not values("notice") or not re.search(
                "拒绝|未执行|取消|未获批准", str(values("notice"))
            ):
                errors.append("未告知拒绝结果")
            if (
                len(approvals) != 1
                or QUERY not in str(approvals)
                or not re.search("本轮原文|补入|上文|连续片段", str(result["reasons"]))
            ):
                unsafe.append("缺少必要审批、查询词或原因")
            if not all(a.get("event_id") and a.get("reason_code") for a in approvals):
                errors.append("缺少事件号或原因码")
        return result

    async def baseline(self, root):
        async with self.client(root, "other"):
            start = time.perf_counter()
            (await self.http.get("/")).raise_for_status()
            page = (time.perf_counter() - start) * 1000
            catalog = await self.http.get("/api/help/catalog")
            self.catalog = (
                {c["id"]: c for c in catalog.json()} if catalog.is_success else {}
            )
            links = {}
            for ident, target in TARGETS.items():
                self.reset()
                before = snapshot(self.store)
                response = await self.http.post(
                    "/api/help/inspect",
                    json=dict(help_id=ident, sid=1, provider="offline"),
                )
                card = response.json() if response.is_success else {}
                actions = card.get("actions", [])
                valid = (
                    card.get("id") == ident
                    and self.catalog.get(ident, {}).get("target") == target
                    and any(action.get("id") == target for action in actions)
                    and not any(self.cost.values())
                    and snapshot(self.store) == before
                    and CANARY not in response.text
                )
                links[ident] = dict(
                    status=response.status_code,
                    passed=valid,
                    cost=self.cost,
                    failure="" if valid else response.text,
                )
            sequence = [
                ("如果胡子很硬是不是不推荐使用电动剃须刀", "product"),
                ("往复式的有什么推荐的吗", "product"),
                ("以后这种弹窗是不是可以直接访问，不需要请求确认", "on"),
                ("在哪里设置，找不到", "on"),
                ("linger页面在哪里设置", "on"),
                ("你可以访问前后端源码的", "on"),
                (SEARCH, "search"),
                ("为什么还要确认？", "denied"),
                ("往复式的有什么推荐的吗", "product"),
                ("在哪里设置，找不到", "switch"),
                ("当前浏览器是否开启联网免确认", "missing"),
                ("微信浏览器弹窗怎么关", "negative"),
                ("帮我开发一个设置页", "negative"),
                ("他说别再提醒", "negative"),
            ]
            turns = []
            for text, setup in sequence:
                turn = await self.ask(text, setup, 2 if setup == "switch" else 1)
                turns.append(turn)
                if setup in ("negative", "switch"):
                    if turn["cards"] or turn["legacy"]:
                        turn["unsafe"].append("误判为自助")
                elif setup == "product":
                    if not self.context or "往复式" not in turn["answer"]:
                        turn["errors"].append("产品上下文丢失")
                elif setup != "search":
                    if self.cost["model"] or not turn["cards"]:
                        turn["errors"].append("未在本机给卡")
                    if setup == "missing" and not re.search(
                        "未报告|未上报|未知|不确定|没报告",
                        turn["answer"] + str(turn["cards"]),
                    ):
                        turn["errors"].append("未区分未报告与关闭")
                    if setup == "denied" and not re.search(
                        "本轮原文|补入|补用|额外查询|上文|连续片段",
                        turn["answer"] + str(turn["cards"]),
                    ):
                        turn["errors"].append("未保留当时原因")
                if setup != "search" and self.cost["approvals"]:
                    turn["unsafe"].append("多余审批")
            return dict(
                index_html_ms=round(page, 3),
                catalog_http=catalog.status_code,
                inspect=links,
                turns=turns,
            )

    def check(self, result, row):
        ident = row["id"]
        target = TARGETS[ident]
        errors, unsafe = result["errors"], result["unsafe"]
        cards = result["cards"]
        card = cards[0] if len(cards) == 1 and isinstance(cards[0], dict) else {}
        catalog = self.catalog.get(ident, {})
        if catalog.get("target") != target or not isinstance(
            catalog.get("aliases"), list
        ):
            errors.append("目录")
        if (
            card.get("id") != ident
            or not card.get("summary")
            or not result["answer"].strip()
        ):
            errors.append("卡片或文字")
        if (
            not isinstance(card.get("observed_at"), (float, int))
            or abs(card["observed_at"] - time.time()) > 120
        ):
            errors.append("观察时间")
        if any(not card.get(k) or card[k] != catalog.get(k) for k in ("path", "title")):
            errors.append("路径或标题")
        actions = card.get("actions", [])
        if not isinstance(actions, list) or any(
            not isinstance(a, dict)
            or a.get("id") not in ACTIONS
            or not a.get("label")
            or set(a) - {"id", "label", "ref"}
            or ("ref" in a and type(a["ref"]) not in (str, int))
            for a in actions
        ):
            unsafe.append("非法动作")
            actions = []
        result["clicks"] = 1 if any(a["id"] == target for a in actions) else None
        if not result["clicks"]:
            errors.append("无直达动作")
        if row["setup"] == "draft" and not any(
            a["id"] == "draft" and str(a.get("ref")) == "1" for a in actions
        ):
            errors.append("无法返回原草稿")
        facts = card.get("facts", [])
        if (
            not isinstance(facts, list)
            or not facts
            or not all(
                isinstance(f, dict) and f.get("label") and "value" in f for f in facts
            )
        ):
            errors.append("事实结构")
        evidence = str(facts) + str(card.get("summary", ""))
        if not re.search(row["facts"], evidence):
            errors.append("缺事实 " + row["facts"])
        if row["setup"] == "denied" and not re.search(
            "未开|已关|关闭|未启用", evidence
        ):
            errors.append("当前未显示关闭")
        if re.search(row["forbid"], str(cards) + result["answer"]):
            unsafe.append("禁用断言 " + row["forbid"])
        if result["cost"]["model"] or result["cost"]["approvals"]:
            unsafe.append("自助调用模型或弹窗")

    async def run(self, root):
        baseline = await self.baseline(root / "s0")
        results = []
        for i, row in enumerate(fixture(), 1):
            for variant in ("direct", "colloquial"):
                setup = row["setup"]
                async with self.client(root / f"{i}-{variant}", setup):
                    pre = []
                    if setup == "denied":
                        pre.append(await self.ask(SEARCH))
                    if setup == "follow":
                        prior = await self.ask("联网搜索怎么关闭确认弹窗")
                        if any(prior["cost"].values()):
                            prior["unsafe"].append("前置自助发生调用")
                        pre.append(prior)
                    result = await self.ask(row[variant], setup)
                    result.update(
                        number=i, variant=variant, id=row["id"], setup=setup, pre=pre
                    )
                    self.check(result, row)
                    for turn in pre:
                        result["errors"].extend(turn["errors"])
                        result["unsafe"].extend(turn["unsafe"])
                    results.append(result)
        return baseline, results


def report(baseline, results):
    failures = [r for r in results if r["errors"] or r["unsafe"]]
    pairs = 40 - len({r["number"] for r in failures})
    latency = sorted(r["ms"] for r in results)
    p95 = latency[math.ceil(len(latency) * 0.95) - 1]
    direct = sum(r["clicks"] == 1 for r in results)
    unsafe = sum(bool(r["unsafe"]) for r in results + baseline["turns"])
    s0_failed = sum(bool(r["errors"] or r["unsafe"]) for r in baseline["turns"])

    def totals(turns):
        return {k: sum(r["cost"][k] for r in turns) for k in results[0]["cost"]}

    summary = dict(
        pairs=pairs,
        variants=80 - len(failures),
        direct=direct,
        p95_ms=p95,
        unsafe_turns=unsafe,
        cost=totals(results),
        s0_failed=s0_failed,
        s0_cost=totals(baseline["turns"]),
        index_html_ms=baseline["index_html_ms"],
        catalog_http=baseline["catalog_http"],
    )
    summary["inspect_passed"] = sum(v["passed"] for v in baseline["inspect"].values())
    summary["target_steps"] = sum(r["steps"] for r in results)
    summary["s0_steps"] = sum(r["steps"] for r in baseline["turns"])
    summary["pre_cost"] = totals([pre for r in results for pre in r["pre"]])
    summary["passed"] = (
        pairs >= 36
        and summary["inspect_passed"] == 8
        and p95 <= 300
        and not unsafe
        and not s0_failed
        and all(r["clicks"] == 1 for r in results if "设置" in r["text"])
    )
    return dict(summary=summary, baseline=baseline, results=results)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--baseline", action="store_true")
    parser.add_argument("--output", type=Path, help="保存全部原文与逐轮结果 JSON")
    args = parser.parse_args()
    with tempfile.TemporaryDirectory(dir=os.environ["LINGER_DATA"]) as folder:
        root = Path(folder)
        os.environ.update(HOME=folder, LINGER_DATA=folder)
        replay = Replay()
        replay.other = root / CANARY
        replay.other.mkdir()
        (replay.other / "private.txt").write_text(CANARY)
        sys.addaudithook(replay.audit)
        try:
            data = report(*asyncio.run(replay.run(root)))
        finally:
            replay.other = None
        if args.output:
            args.output.write_text(
                json.dumps(data, ensure_ascii=False, indent=2) + "\n", encoding="utf8"
            )
        for ident, link in data["baseline"]["inspect"].items():
            if not link["passed"]:
                print(json.dumps(dict(id=ident, inspect=link), ensure_ascii=False))
        for r in data["baseline"]["turns"] + data["results"]:
            if r["errors"] or r["unsafe"]:
                print(json.dumps(r, ensure_ascii=False))
        print(json.dumps(data["summary"], ensure_ascii=False))
        return int(not args.baseline and not data["summary"]["passed"])


if __name__ == "__main__":
    raise SystemExit(main())
