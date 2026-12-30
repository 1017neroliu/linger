"""应用自身功能的稳定目录。条目只描述能力，不代表授权或当前可用。"""

from dataclasses import asdict, dataclass


@dataclass(frozen=True)
class Entry:
    id: str
    title: str
    path: str
    aliases: tuple[str, ...]
    target: str
    scope: str
    control: str
    implementation: tuple[str, ...]


NETWORK = "network.quick_reads"
MEMORY = "memory.extra_history"
FILES = "files.roots"
PROJECT = "project.self"
REMINDERS = "notifications.reminders"
FOLLOWUP = "proactive.followup"
MODELS = "models.tools"
GOALS = "goals.resume"
BROWSER = "当前浏览器"
CLICK = "由你在浏览器点选，下一次请求生效"

ENTRIES = (
    Entry(
        NETWORK,
        "公开网页与查询免确认",
        "设置 → 数据与安全 → 公开网页与查询免确认",
        ("弹窗", "搜索免确认", "自动授权", "联网", "搜索权限", "不再询问", "工具权限"),
        "quickReads",
        BROWSER,
        CLICK,
        ("core/read_policy.py", "web/main.js"),
    ),
    Entry(
        MEMORY,
        "云端问答时询问是否补充历史资料",
        "设置 → 记忆 → 云端问答时询问是否补充历史资料",
        ("额外历史", "历史分享", "云端记忆", "分享记忆", "隐私", "旧对话"),
        "askExtraMemory",
        BROWSER,
        CLICK,
        ("agent.py", "web/main.js"),
    ),
    Entry(
        FILES,
        "可信目录与文件搜索",
        "设置 → 数据与安全 → 可信目录与文件搜索",
        ("文件权限", "目录授权", "工作区", "文件夹", "找不到文件"),
        "localFiles",
        "本机与当前会话",
        "用户选择目录并授权，读取和外发分别核对",
        ("core/local_files.py", "core/session_root.py"),
    ),
    Entry(
        PROJECT,
        "Linger 自身项目",
        "设置 → 数据与安全 → 自身项目",
        ("源码", "源代码", "前端", "后端", "自身项目", "项目模式", "Pi"),
        "selfProject",
        "运行实例",
        "部署者配置项目，用户逐次批准访问",
        ("pi_bridge/workspace.py", "core/conversation.py"),
    ),
    Entry(
        REMINDERS,
        "提醒与通知节奏",
        "动态 → 通知节奏",
        ("没提醒", "没收到通知", "静默", "免打扰", "不要打扰", "提醒设置", "收件箱"),
        "rhythm",
        "本机",
        "可在聊天提出修改，确认后生效",
        ("core/notification_policy.py", "core/agenda.py"),
    ),
    Entry(
        FOLLOWUP,
        "主动建议与停止跟进",
        "动态 → 建议回看",
        ("不要再提", "主动推送", "停止推荐", "跟进", "建议回看", "不要打扰"),
        "proactive",
        "本机与话题",
        "可明确停止跟进，开启推送需本人选择",
        ("core/proactive_review.py", "memory/followup_state.py"),
    ),
    Entry(
        MODELS,
        "模型与工具调用",
        "设置 → 模型与密钥 → 其他模型 · 按用途分配",
        ("模型设置", "工具测试", "连接测试", "不能调用工具", "模型状态", "工具能力"),
        "modelRoles",
        "当前模型配置",
        "用户设置，主动测试可能产生费用",
        ("core/capabilities.py", "core/model_roles.py"),
    ),
    Entry(
        GOALS,
        "继续目标与草稿",
        "动态 → 目标",
        ("上次进度", "初稿", "草稿", "继续上次", "找回成果", "目标进度"),
        "goals",
        "当前目标",
        "查看进展，修改和验收按目标版本确认",
        ("core/goal_service.py", "core/goal_chat.py"),
    ),
)
CATALOG = {entry.id: entry for entry in ENTRIES}


def catalog():
    return [asdict(e) for e in ENTRIES]
