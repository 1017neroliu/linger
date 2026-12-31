"""Linger 的状态机目录。

这里记录跨模块共享的生命周期名称和主要转换。它是只读的开发与诊断契约，
不替换现有数据库中的历史状态值，也不改变现有 API 事件格式。
"""

from __future__ import annotations

from copy import deepcopy
from typing import Any


MACHINES: tuple[dict[str, Any], ...] = (
    {
        "id": "conversation",
        "scope": "backend + web",
        "states": [
            "created",
            "thinking",
            "working",
            "waiting",
            "retrying",
            "done",
            "error",
            "cancelled",
        ],
        "transitions": [
            ["created", "thinking"],
            ["thinking", "working"],
            ["thinking", "waiting"],
            ["thinking", "cancelled"],
            ["working", "cancelled"],
            ["working", "waiting"],
            ["waiting", "working"],
            ["working", "retrying"],
            ["retrying", "working"],
            ["thinking", "done"],
            ["working", "done"],
            ["waiting", "cancelled"],
            ["thinking", "error"],
            ["working", "error"],
        ],
        "source": "agent.Run.send(state)",
    },
    {
        "id": "job",
        "scope": "backend",
        "states": [
            "waiting",
            "running",
            "paused",
            "completed",
            "failed",
            "interrupted",
            "cancelled",
        ],
        "transitions": [
            ["waiting", "running"],
            ["running", "waiting"],
            ["running", "completed"],
            ["running", "failed"],
            ["running", "interrupted"],
            ["running", "paused"],
            ["waiting", "cancelled"],
            ["running", "cancelled"],
            ["paused", "waiting"],
        ],
        "source": "jobs.py status",
    },
    {
        "id": "decision",
        "scope": "backend + web",
        "states": [
            "pending",
            "approved",
            "rejected",
            "expired",
            "cancelled",
            "executing",
            "completed",
            "failed",
        ],
        "transitions": [
            ["pending", "approved"],
            ["pending", "rejected"],
            ["pending", "expired"],
            ["pending", "cancelled"],
            ["approved", "executing"],
            ["executing", "completed"],
            ["executing", "failed"],
        ],
        "source": "core.decision_events",
    },
    {
        "id": "memory_candidate",
        "scope": "backend + settings UI",
        "states": ["queued", "processing", "candidate", "saved", "rejected", "failed"],
        "transitions": [
            ["queued", "processing"],
            ["processing", "candidate"],
            ["processing", "failed"],
            ["candidate", "saved"],
            ["candidate", "rejected"],
            ["failed", "queued"],
        ],
        "source": "memory.candidates state",
    },
    {
        "id": "discovery",
        "scope": "backend + discovery UI",
        "states": [
            "disabled",
            "ready",
            "running",
            "limited",
            "completed",
            "failed",
            "stopped",
        ],
        "transitions": [
            ["disabled", "ready"],
            ["ready", "running"],
            ["running", "completed"],
            ["running", "limited"],
            ["running", "failed"],
            ["running", "stopped"],
            ["completed", "running"],
        ],
        "source": "discovery.Discovery + /api/discovery",
    },
    {
        "id": "goal",
        "scope": "backend + studio UI",
        "states": [
            "recorded",
            "confirming",
            "running",
            "blocked",
            "awaiting_review",
            "completed",
            "cancelled",
        ],
        "transitions": [
            ["recorded", "confirming"],
            ["confirming", "running"],
            ["running", "blocked"],
            ["running", "awaiting_review"],
            ["awaiting_review", "completed"],
            ["blocked", "running"],
            ["recorded", "cancelled"],
            ["running", "cancelled"],
        ],
        "source": "core.goal_service",
    },
    {
        "id": "workspace",
        "scope": "web",
        "states": ["chat", "drawer", "page", "subview"],
        "transitions": [
            ["chat", "drawer"],
            ["chat", "page"],
            ["drawer", "chat"],
            ["drawer", "page"],
            ["page", "chat"],
            ["page", "subview"],
            ["subview", "page"],
        ],
        "source": "web/workspace.js hash + dialog + inboxView",
    },
)


def catalog() -> list[dict[str, Any]]:
    """返回可序列化的状态机目录副本。"""
    return deepcopy(list(MACHINES))


RUN_PHASES = {
    "未完成": "error",
    "思考中": "thinking",
    "工作中": "working",
    "等待确认": "waiting",
    "连接异常，重试中": "retrying",
    "未收到选项，正在重试一次": "retrying",
    "正在复核草稿": "working",
    "已完成": "done",
    "部分完成": "done",
    "已取消": "cancelled",
    "未获批准": "cancelled",
}


def normalize_run_phase(value: str) -> str:
    """把用户可见的旧状态文案归一为稳定的诊断阶段名。"""
    return RUN_PHASES.get(value, "working" if value else "created")
