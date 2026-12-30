"""仅处理单行文本的 Python 表达式。进程外执行，固定语法和资源上限。"""

import ast
import asyncio
import json

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from core.session_root import approve
from core import decision_events
from identity import address_field, read_profile


class Example(BaseModel):
    model_config = ConfigDict(extra="forbid")
    source: str = Field(min_length=1, max_length=100)
    expected: str = Field(max_length=200)


class Transform(BaseModel):
    model_config = ConfigDict(extra="forbid")
    expression: str = Field(min_length=1, max_length=500)
    examples: list[Example] = Field(min_length=2, max_length=4)


METHODS = (
    "strip",
    "lstrip",
    "rstrip",
    "split",
    "rsplit",
    "join",
    "lower",
    "upper",
    "replace",
    "removeprefix",
    "removesuffix",
    "startswith",
    "endswith",
    "partition",
    "rpartition",
    "casefold",
    "title",
    "capitalize",
    "zfill",
)
ALLOWED = (
    ast.Expression,
    ast.Name,
    ast.Load,
    ast.Constant,
    ast.Call,
    ast.Attribute,
    ast.Subscript,
    ast.Slice,
    ast.BinOp,
    ast.Add,
    ast.UnaryOp,
    ast.USub,
    ast.IfExp,
    ast.Compare,
    ast.Eq,
    ast.NotEq,
    ast.In,
    ast.NotIn,
    ast.List,
    ast.Tuple,
)


def validate(tool):
    try:
        tree = ast.parse(tool.expression, mode="eval")
    except (SyntaxError, ValueError, RecursionError) as exc:
        raise ValueError("生成的文本表达式语法无效") from exc
    nodes = list(ast.walk(tree))
    if len(nodes) > 80 or not any(
        isinstance(n, ast.Name) and n.id == "line" for n in nodes
    ):
        raise ValueError("工具必须使用 line 且不超过 80 个语法节点")
    for node in nodes:
        if not isinstance(node, ALLOWED):
            raise ValueError("工具包含未允许的表达式")
        if isinstance(node, ast.Name) and node.id != "line":
            raise ValueError("仅允许使用当前输入行")
        if isinstance(node, ast.Call) and not isinstance(node.func, ast.Attribute):
            raise ValueError("不允许调用外部函数")
        if isinstance(node, ast.Attribute) and node.attr not in METHODS:
            raise ValueError("不支持该文本方法")
        if isinstance(node, ast.Constant) and not (
            isinstance(node.value, str)
            or isinstance(node.value, int)
            and not isinstance(node.value, bool)
            and abs(node.value) <= 1000
        ):
            raise ValueError("仅支持文本和有限的整数下标")
    if len({case.source for case in tool.examples}) != len(tool.examples):
        raise ValueError("示例输入不能重复")


# 此程序只在独立断网沙箱内启动。源表达式通过标准输入传递，不拼接到命令。
DRIVER = """import json,sys
expr,rows=json.load(sys.stdin)
code=compile(expr,'<text-tool>','eval')
out=[]
size=0
for line in rows:
    value=eval(code,{'__builtins__':{}},{'line':line})
    if type(value) is not str or any(c in value for c in ('\\n','\\r','\\x00')):
        sys.exit(2)
    size+=len(value)+1
    if size>12001: sys.exit(3)
    out.append(value)
print(json.dumps(out,ensure_ascii=False))"""


async def sandbox(tool, rows):
    validate(tool)
    cmd = [
        "/usr/bin/bwrap",
        "--die-with-parent",
        "--new-session",
        "--unshare-all",
        "--clearenv",
        "--setenv",
        "LANG",
        "C.UTF-8",
        "--ro-bind",
        "/usr/bin/python3",
        "/usr/bin/python3",
        "--ro-bind",
        "/usr/lib",
        "/usr/lib",
        "--symlink",
        "usr/lib",
        "/lib",
        "--symlink",
        "usr/lib64",
        "/lib64",
        "--ro-bind",
        "/usr/lib64",
        "/usr/lib64",
        "--chdir",
        "/",
        "--remount-ro",
        "/",
        "/usr/bin/python3",
        "-I",
        "-S",
        "-B",
        "-c",
        DRIVER,
    ]
    try:
        proc = await asyncio.create_subprocess_exec(
            "/usr/bin/prlimit",
            "--as=134217728",
            "--cpu=2",
            "--fsize=0",
            "--core=0",
            "--",
            *cmd,
            env={"PATH": "/usr/bin:/bin"},
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.DEVNULL,
        )
    except OSError as exc:
        raise ValueError("隔离环境不可用，未执行文本工具") from exc
    try:
        data = json.dumps([tool.expression, rows]).encode()
        output, _ = await asyncio.wait_for(proc.communicate(data), 5)
    except asyncio.TimeoutError as exc:
        raise ValueError("文本工具超时，已停止") from exc
    finally:
        if proc.returncode is None:
            proc.kill()
            await proc.wait()
    if proc.returncode or len(output) > 128000:
        raise ValueError("隔离运行失败，请核对输入、表达式和资源限制")
    return json.loads(output)


async def generate(run, instruction):
    import agent

    if run.kind == "offline":
        raise ValueError("生成表达式需要先选择模型")
    prompt = (
        "生成逐行文本工具，只返回 JSON。expression 是使用 line 的单个 Python 表达式，输出一行字符串。"
        "仅允许字符串、整数、下标、切片、连接、条件表达式和这些方法："
        + ", ".join(METHODS)
        + "。examples 给出至少两组不同的合成输入和预期输出，不包含个人资料。\n"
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
                name="text_transform", strict=True, schema=Transform.model_json_schema()
            ),
        ),
        max_tokens=500,
    ):
        if kind == "call":
            raise ValueError("生成工具时禁止调用其他工具")
        if kind == "text":
            chunks.append(value)
    try:
        return Transform.model_validate_json("".join(chunks))
    except ValidationError as exc:
        raise ValueError("模型未返回有效表达式及样例") from exc


@decision_events.tracked
async def execute(run, tool, body):
    validate(tool)
    if run.store.clean(tool.model_dump_json()) != tool.model_dump_json():
        raise ValueError("表达式或测试含敏感信息")
    checked = await sandbox(tool, [c.source for c in tool.examples])
    if checked != [c.expected for c in tool.examples]:
        raise ValueError("示例测试未通过，未处理输入，未保存技能")
    await approve(
        run,
        "run_transform",
        {
            "表达式": tool.expression,
            "已通过示例": tool.model_dump()["examples"],
            "权限": "本次逐行处理，断网、只读沙箱，无项目或用户目录。CPU 2 秒，内存 128 MiB。",
            "输入行数": len(body.splitlines()),
        },
    )
    if run.skill:
        row = run.store.db.execute(
            "SELECT * FROM skills WHERE name=?", (run.skill["name"],)
        ).fetchone()
        if row != run.skill:
            raise ValueError("技能已停用或版本已变化")
    decision_events.start("run_transform")
    result = await sandbox(tool, body.splitlines())
    run.store.audit(
        run.sid, "隔离文本工具", f"样例通过 {len(checked)} 项 · 已处理 {len(result)} 行"
    )
    return "\n".join(result)
