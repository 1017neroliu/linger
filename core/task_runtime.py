"""在已有对话内按任务分流。子任务不继承历史、工具或写入权限。"""

import asyncio
import json
import re
import time
from collections import Counter
import budget


def decide(text):
    if re.search(
        r"不要(?:联网|搜索|拆解|派发)|不用(?:联网|搜索)|仅回答|如何创建子|什么是子",
        text,
    ):
        return "直接回答", "用户限制或咨询"
    if re.search(r"临时工具|去重并统计|统计词频", text) and "\n" in text:
        return "临时工具", "有可在本机处理的内联数据"
    if re.match(
        r"^(?:请|帮我|麻烦)?(?:联网搜索|上网查|搜索最新|查一下最新|帮我搜索|搜一下)",
        text,
    ):
        return "先搜索", "需要外部资料"
    if re.search("派.*子.?[Aa]gent|创建子.?[Aa]gent|并行分析|分别评估|分头研究", text):
        return "派发子任务", "独立分析后由主模型复核"
    if re.search("先.+(?:再|然后)|拆解任务|拆成步骤|分步骤", text):
        return "拆解任务", "有前后依赖的步骤"
    return "直接回答", "无明确多步依赖"


def temporary(text):
    spec, body = text.split("\n", 1)
    lines = [line.strip() for line in body.splitlines() if line.strip()]
    if "词频" in spec:
        words = re.findall(r"[\w]+", body.casefold())
        result = Counter(words).most_common(100)
        return json.dumps(result, ensure_ascii=False)
    if "去重" in spec:
        unique = list(dict.fromkeys(lines))
        return f"共 {len(lines)} 行，去重后 {len(unique)} 行\n" + "\n".join(unique)
    raise ValueError("仅支持按行去重和空格分词计数")


async def perform(run, text):
    import agent

    kind, reason = decide(text)
    store = run.store

    def trace(stage, detail):
        store.audit(run.sid, f"{run.trace_id} · {stage}", store.clean(detail))

    trace(kind, reason)
    if kind == "直接回答":
        return None
    if kind == "临时工具":
        try:
            value = temporary(text)
        except ValueError as exc:
            trace("降级", str(exc))
            return None
        trace("本地计算", "无文件、网络和模型权限，使用后释放")
        return dict(步骤=kind, 结果=value[:4000])
    if kind == "先搜索":
        query = re.sub(
            "^(?:请|帮我|麻烦)?(?:联网搜索|上网查|搜索|查一下|搜一下)[，, ]*", "", text
        ).strip()[:160]
        if not query:
            return None
        result = await run.tool("search", dict(query=query))
        trace("搜索", "已收到实际检索结果" if result else "检索无结果")
        return dict(步骤=kind, 搜索词=query, 结果=result[:3000])
    if kind == "拆解任务":
        steps = [s.strip() for s in re.split("然后|接着|再|；|\\n", text) if s.strip()][
            :4
        ]
        if len(steps) < 2:
            return None
        trace("拆解", f"{len(steps)} 个顺序步骤")
        return dict(步骤=steps, 说明="仅为待完成计划，不代表执行结果")
    # 一次任务共用预算作用域，两个上下文分别限制响应与等待时间。
    limit = budget.config(store)["task"]
    if limit and limit < 1200:
        trace("降级", "任务预算较小，跳过子任务")
        return None
    start = time.monotonic()
    target = store.target(run.provider)

    async def worker(role):
        messages = [
            dict(
                role="system",
                content=role
                + "，仅依据所给问题输出分析与不确定点，不调用工具或声称已经执行。",
            ),
            dict(role="user", content=text[:1600]),
        ]
        chunks = []
        async for event, value in agent.model(
            store, run.provider, messages, False, max_tokens=384
        ):
            if event == "call":
                raise ValueError("子任务越权")
            if event == "text":
                chunks.append(value)
            if sum(map(len, chunks)) > 2400:
                raise ValueError("子任务输出超限")
        answer = store.clean("".join(chunks).strip())
        if not answer:
            raise ValueError("子任务无结果")
        return answer

    async def bounded(role):
        try:
            value = await asyncio.wait_for(worker(role), 35)
            trace(role, f"待复核 · {len(value)} 字")
            return value
        except (asyncio.TimeoutError, ValueError, TypeError):
            trace(role, "未完成，交由主模型处理")
            return None

    run.send("state", "并行核对方案和风险")
    roles = ["分析可行方案与前提", "独立审查风险与反例"]
    results = await asyncio.gather(*(bounded(r) for r in roles))
    if store.target(run.provider) != target:
        raise ValueError("执行模型发生变化，已停止")
    trace(
        "主模型复核",
        f"收到 {sum(bool(r) for r in results)}/2 份 · {time.monotonic()-start:.1f} 秒",
    )
    return dict(
        子任务=dict(zip(roles, results)),
        说明="缺失项未完成。逐项复核依据和冲突，仅交付核对后的结论。",
    )
