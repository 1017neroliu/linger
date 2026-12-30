"""临时文本工具只组合固定算子，不运行生成代码，不保存输入样本。"""

import asyncio
from collections import Counter
import json
import re
import time
from typing import Literal

from fastapi import HTTPException
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from core.session_root import approve
from core import decision_events
import skills


class Pipeline(BaseModel):
    model_config = ConfigDict(extra="forbid")
    steps: list[
        Literal[
            "去空行", "去空格", "去重", "排序", "倒序", "大写", "小写", "计数", "词频"
        ]
    ] = Field(min_length=1, max_length=6)

    def apply(self, text):
        rows = text.splitlines()
        for step in self.steps:
            if step == "去空行":
                rows = [r for r in rows if r.strip()]
            elif step == "去空格":
                rows = [r.strip() for r in rows]
            elif step == "去重":
                rows = list(dict.fromkeys(rows))
            elif step == "排序":
                rows.sort()
            elif step == "倒序":
                rows.reverse()
            elif step == "大写":
                rows = [r.upper() for r in rows]
            elif step == "小写":
                rows = [r.lower() for r in rows]
            elif step == "计数":
                rows = [str(len(rows))]
            elif step == "词频":
                counts = Counter(re.findall(r"[\w]+", "\n".join(rows).casefold()))
                rows = [f"{w}\t{n}" for w, n in counts.most_common(100)]
        result = "\n".join(rows)
        if len(result) > 12000:
            raise ValueError("处理结果超过 12000 字，请缩小输入")
        return result


async def generate(run, instruction):
    import agent
    from identity import address_field, read_profile

    if run.kind == "offline":
        raise ValueError("自动生成需要选择聊天模型，也可以直接指定处理顺序")
    prompt = (
        "根据要求组合文本处理步骤。只输出符合结构的 JSON。输入按行处理，去空格指去除首尾空白，计数指行数。不支持时拒绝，不要生成代码。\n"
        + address_field(run.store, read_profile(run.store))
    )
    chunks = []
    async for kind, value in agent.model(
        run.store,
        run.provider,
        [dict(role="system", content=prompt), dict(role="user", content=instruction)],
        False,
        response_format=dict(
            type="json_schema",
            json_schema=dict(
                name="pipeline", strict=True, schema=Pipeline.model_json_schema()
            ),
        ),
        max_tokens=128,
    ):
        if kind == "call":
            raise ValueError("临时工具不能调用其他工具")
        if kind == "text":
            chunks.append(value)
    return Pipeline.model_validate_json("".join(chunks))


async def process(run, text):
    from core.improvement_signals import record
    from agent import Declined

    started = time.monotonic()
    run.recipe = None
    try:
        answer = await _process(run, text)
    except Declined:
        raise
    except (ValueError, asyncio.TimeoutError):
        record(run, run.recipe, False, started)
        raise
    record(run, run.recipe, True, started)
    return answer


@decision_events.tracked
async def _process(run, text):
    from agent import Declined
    from core import tool_forge

    header, _, body = text.partition("\n")
    if not body.strip():
        raise ValueError("请在指令下一行提供待处理的文本")
    command, spec = header.split(maxsplit=1)
    save = None
    transform = None
    try:
        if command == "/运行技能":
            row = run.store.db.execute(
                "SELECT * FROM skills WHERE name=? AND enabled=1 AND phrase=?",
                (spec, "/运行技能 " + spec),
            ).fetchone()
            if not row:
                raise ValueError("未找到已启用的文本处理技能")
            recipe = row["body"].splitlines()[0]
            if recipe.startswith("transform-v1 "):
                transform = tool_forge.Transform.model_validate_json(
                    recipe.removeprefix("transform-v1 ")
                )
            else:
                pipeline = Pipeline.model_validate_json(recipe)
            run.skill = row
        else:
            request, sep, save = spec.partition("保存为技能")
            save = save.strip()
            if sep and not re.fullmatch(r"[\w-]{1,40}", save):
                raise ValueError("请指定有效的技能名称")
            if request.startswith("生成表达式 "):
                transform = await asyncio.wait_for(
                    tool_forge.generate(
                        run, request.removeprefix("生成表达式 ").strip()
                    ),
                    35,
                )
            elif request.startswith("自动生成 "):
                pipeline = await asyncio.wait_for(
                    generate(run, request[5:].strip()), 35
                )
            else:
                pipeline = Pipeline(steps=re.split(r"[、，,|→\s]+", request.strip()))
    except ValidationError as exc:
        raise ValueError(
            "仅允许一至六步：去空行、去空格、去重、排序、倒序、大写、小写、计数、词频"
        ) from exc
    if transform:
        run.recipe = "transform-v1 " + transform.model_dump_json()
        result = run.store.clean(await tool_forge.execute(run, transform, body))
        steps = transform.expression
        expected = [c.expected for c in transform.examples]
        description = (
            "transform-v1 "
            + transform.model_dump_json()
            + "\n仅限逐行文本，运行前测试和确认。禁止联网、项目和用户文件访问。"
        )
    else:
        run.recipe = pipeline.model_dump_json()
        result = run.store.clean(pipeline.apply(body))
        steps = " → ".join(pipeline.steps)
        if save or command == "/临时工具":
            sample = " b\nA\nA\n\n"
            expected = pipeline.apply(sample)
            recipe = pipeline.model_dump_json()
            if Pipeline.model_validate_json(recipe).apply(sample) != expected:
                raise ValueError("技能回读测试失败")
            description = (
                recipe
                + "\n仅处理本次输入的文本，无文件和联网权限。\n示例输入 "
                + json.dumps(sample)
                + "\n示例输出 "
                + json.dumps(expected, ensure_ascii=False)
            )
    if not run.skill:
        run.recipe = description
    output = f'处理步骤：{steps}\n\n{result or "（空结果）"}'
    if save:
        item = skills.Skill(name=save, phrase="/运行技能 " + save, body=description)
        try:
            await approve(
                run,
                "save_pipeline",
                {
                    "名称": save,
                    "调用方式": item.phrase,
                    "步骤": steps,
                    "示例结果": expected,
                    "范围": "仅保存方法与合成示例，不保存本次输入。",
                },
            )
            decision_events.start("save_pipeline")
            skills.save_skill(run.store, item, tested=True)
            output += "\n\n已保存并启用。下次发送 " + item.phrase + " 并换行输入文本。"
        except Declined:
            output += "\n\n已放弃保存技能。"
        except HTTPException as exc:
            decision_events.finish("save_pipeline", "failed")
            output += "\n\n未保存技能。" + exc.detail
    return output
