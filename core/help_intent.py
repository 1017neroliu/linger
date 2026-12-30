"""只识别本机使用帮助，不把讨论、引用或访问请求当作授权。"""

import re
from core import affordances as a

FOLLOW = re.compile(
    r"(?:那|这个|这项|刚才的|它|具体|我)?(?:linger|灵儿)?(?:页面|网页|里|上)?(?:在哪里|哪里|在哪|在哪儿|怎么|如何)(?:设置|打开|开|关|改|关闭|开启|找|操作|调整|弄)(?:呢|啊|呀|[，,]?找不到)?|(?:我)?找不到(?:这个)?(?:开关|设置|入口)?|(?:那|现在|这个)?(?:开了吗|关了吗|开启了吗|怎么改|能关吗|你能改吗|帮我打开|帮我关掉)"
)
WHY = re.compile(
    r"(?:为什么|怎么|为啥|咋|怎么回事|干嘛|怎么又|为甚么|原因|怎么了|能不能|可不可以|可以|是不是|如何|哪里|在哪|找不到|开启了|开着|关了|开了|设置|状态|权限|支持|是否|有没有|能否|能不能|没法|不了|失败|不能|不行|无法|看不到|没收到|没提醒|没响|开关|还要|没弹|吗$|呢$)"
)
EVENT = re.compile(
    r"弹窗|弹框|审批|授权|确认|同意|批准|点允许|放行|刚才.{0,6}(?:操作|执行|请求)"
)
SOURCE = re.compile(
    r"(?:你|灵儿|linger)(?:是)?(?:可以|能|有权限)(?:直接)?(?:访问|查看|读取|看)(?:你自己|自己的|linger的)?(?:前后端|前端和后端)?源代?码(?:的|吗|吧|啊)?"
)


def classify(text: str, previous: str = "", has_event: bool = False) -> str:
    v = re.sub(r"\s+", "", text.lower()).rstrip("。！？!?")
    if (
        not v
        or len(v) > 140
        or re.search(
            "怎么训练|如何训练|模型训练|怎么设计|如何设计|怎么写|帮我写|怎么实现|怎么开发|哪里需要改|怎么修改|怎么优化|怎么改进|润色|改写|翻译|总结这",
            v,
        )
        or re.search(
            r'[/「」“”"`]|^(?:如果|假如|比如|他说|她说|举例|假设|转述)|微信|支付宝|手机系统|操作系统|浏览器.*(?:通知|权限|弹窗)|帮我(?:开发|编写|设计|实现|搜索|联网)|请(?:检查|修改|分析|阅读|修复).*代码',
            v,
        )
    ):
        return ""
    if v in ("那继续吧", "继续刚才的事", "回到刚才的任务", "接着刚才的", "继续原任务"):
        return previous
    if re.fullmatch(
        r"(?:请|帮我)?(?:打开|查看|查找|搜索)?(?:功能目录|使用说明|功能帮助|设置入口)",
        v,
    ):
        return "catalog"
    if (
        re.search("(?:免打扰|不要打扰|勿扰模式)", v)
        and re.search("设置|在哪里|怎么开|怎么关", v)
        and not re.search("提醒|跟进|话题|通知", v)
    ):
        return "quiet_choice"
    if SOURCE.fullmatch(v):
        return a.PROJECT
    if re.search(
        "(?:检查|看看|分析|读一下|修改|修复|开发|实现|定位|排查).*(?:项目|源码|源代码|代码|前后端)",
        v,
    ):
        return ""
    if FOLLOW.fullmatch(v):
        return previous
    # 只有明确请求帮助才允许使用目录别名。共享别名需要先选择意图。
    match = re.fullmatch(
        r"(?:请问|请|帮我)?(?:打开|查看)?(.{2,24}?)(?:在哪(?:里|儿)?设置|怎么设置|设置在哪(?:里|儿)?|在哪里|入口在哪|怎么开启|怎么关闭)",
        v,
    )
    if match:
        hits = [
            e.id
            for e in a.ENTRIES
            if match[1] in (e.title.lower(), *(alias.lower() for alias in e.aliases))
        ]
        if len(hits) == 1:
            return hits[0]
    if re.fullmatch(
        r"(?:灵儿|linger|你)?(?:自己)?(?:有什么功能|有哪些功能|能做什么|能干什么|功能列表|使用帮助|功能入口)",
        v,
    ):
        return "catalog"
    if re.search(
        r"之前|上次|刚才|找回|打开|继续|接着|恢复|哪|进度|卡在|丢了", v
    ) and re.search("草稿|初稿|成果|目标进度|目标卡|上次的目标|目标到哪", v):
        return a.GOALS
    if re.search("(?:上次|上回).{0,6}(?:到哪|做到哪)|目标.{0,6}还缺|初稿.{0,5}还缺", v):
        return a.GOALS
    if re.fullmatch(
        "(?:帮我|请)?(?:开启|关闭|打开|关掉|查看|设置)?(?:公开网页与查询|联网|搜索|网页)?免确认",
        v,
    ):
        return a.NETWORK
    if not WHY.search(v) and not re.search(
        "免确认|自动授权|怎么还|还在|又提|为何|为啥|没通知|没提醒|没法|没看到|没动静|在哪儿|在哪里|什么位置|开没开|还剩|过了没|结果|到什么时候|到了没|来源是什么|范围是什么|会把|去哪儿|发给|传给|会发|会传|看不见|能看|能读|能访问|是开|在哪改",
        v,
    ):
        return ""
    if re.search(
        r"源码|源代码|自身项目|本版本实现|自己.{0,6}(?:代码|项目)|(?:linger|灵儿|你的).{0,6}(?:前端|后端|项目目录|代码|项目根)|前后端",
        v,
    ):
        return a.PROJECT
    if re.search(
        "记忆|历史资料|历史分享|额外历史|旧对话|聊天记录|历史对话|过去的对话", v
    ) and re.search("云|分享|发|传|提供|模型|额外|隐私|设置|权限|开关|询问", v):
        return a.MEMORY
    if re.search(
        "模型|调用工具|工具调用|工具测试|用不了工具|工具.{0,4}测|工具不能|聊天.{0,8}工具|工具.{0,8}聊天",
        v,
    ) and not re.search("免确认|弹窗|自动授权", v):
        return a.MODELS
    if re.search(
        "目录|文件夹|文件权限|文件授权|我的文件|本机文件|本地文件|工作区|读不了文件|打不开文件|找不到文件|看不到文件",
        v,
    ) and not re.search(r"具体文件|读取这个|打开这个|帮我找|帮我读|\.\w+", v):
        return a.FILES
    if re.search(
        "主动建议|主动推荐|建议回看|跟进|又提|还提|还在提|又在提|一直提|停止推荐|屏蔽|还在推荐",
        v,
    ):
        return a.FOLLOWUP
    if re.search("提醒|通知|静默|免打扰|静音|闹钟|没响", v) and not re.search(
        "^(?:请|帮我)?(?:今天|明天|后天|每天|.{0,12}点|.{0,12}分钟后)提醒我.{1,}|帮我设置|设个提醒|取消提醒|提醒列表|有什么提醒|哪些提醒",
        v,
    ):
        return a.REMINDERS
    if (
        EVENT.search(v)
        and (
            has_event
            or re.search("搜|联网|访问|网页|浏览|工具|弹窗|自动授权|免确认", v)
        )
    ) or re.search("搜索权限|公开网页|联网设置|联网开关", v):
        return a.NETWORK
    return ""
