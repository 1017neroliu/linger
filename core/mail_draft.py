"""离线邮件只在对话中展示，绝不接触发送接口或收件地址。"""

import re

from memory.context import visible

REQUEST = re.compile(
    r"(?:请|麻烦)?(?:你)?(?:帮我|替我|给我)?(?:写|拟)(?:一)?(?:封)?(?:信|邮件|电子邮件)[，, ]*(?:先别发|别发|不要发送|先别发送|别寄|不要寄|只要草稿)(?:[，, ]*(?:主题是|关于)(.{1,160}))?[。！!]*"
)
REVISE = re.compile(r"(?:再来(?:一)?版|改写一版|换一版|重新写一版|再写一版)[。！!]*")
ACCEPT = re.compile(
    r"(?:就|选|用)?第([一二三四五六七八九1-9])(?:版|份)(?:好|吧|不错|就行)?[。！!]*"
)


def handle(store, sid, mid, text):
    match = REQUEST.fullmatch(text)
    if match:
        subject = (match[1] or "待补充事项").rstrip("。！!")
        return f"邮件草稿 v1 · 未发送\n主题：{subject}\n\n您好，\n\n想和您确认一下「{subject}」的具体安排。方便时请告知您的意见和可行时间，我再据此整理后续事项。\n\n谢谢！\n[署名]"
    chosen = ACCEPT.fullmatch(text)
    if not (chosen or REVISE.fullmatch(text)):
        return None
    rows = store.rows(
        """SELECT id,role,content FROM messages WHERE sid=? AND id<?
        AND role IN ('assistant','user','error','partial') ORDER BY id DESC LIMIT 20""",
        sid,
        mid,
    )
    versions = {}
    for row in rows:
        if not visible(store, sid, row):
            return None
        if row["role"] == "user":
            if REQUEST.fullmatch(row["content"]):
                break
            if not REVISE.fullmatch(row["content"]):
                return None
        else:
            draft = re.match(
                r"邮件草稿 v([1-9]) · 未发送\n主题：([^\n]+)\n", row["content"]
            )
            if not draft:
                return None
            versions[int(draft[1])] = row["content"]
    else:
        return None
    if not versions:
        return None
    if chosen:
        version = (
            int(chosen[1])
            if chosen[1].isdigit()
            else "零一二三四五六七八九".index(chosen[1])
        )
        return versions.get(version, "未找到这一版，未发送。")
    n = max(versions) + 1
    if n > 3:
        return "已有三个版本，未发送。请补充想调整的内容。"
    subject = versions[1].splitlines()[1][3:]
    body = (
        f"关于「{subject}」，您看如何安排比较合适？烦请回复可行时间，谢谢。"
        if n == 2
        else f"就「{subject}」一事，想请您协助确认两点。\n1. 目前的安排是否合适？\n2. 您希望何时继续沟通？\n\n感谢您的时间。"
    )
    return f"邮件草稿 v{n} · 未发送\n主题：{subject}\n\n您好，\n\n{body}\n\n[署名]"
