"""只准备草案，不代替用户联系他人或创建日程。"""


def prepare(topic: str, goal: bool, due: str) -> list[dict]:
    choices = []

    def add(kind, text, score, reason):
        choices.append(dict(kind=kind, text=text, score=score, reason=reason))

    if due and goal:
        add(
            "跟进提醒",
            f"你提过 {due} 要处理「{topic}」。还有哪些材料或时间需要确认？",
            0.96,
            "已到原话提及的日期",
        )
    if topic.endswith("找工作"):
        who = topic[:-3]
        if who and who != "我":
            add(
                "沟通话术",
                f"跟{who}聊求职，可以先问意愿，别急着给建议。「最近想找什么方向？如果你愿意，我可以陪你看看简历。」",
                0.92,
                "提到了他人的求职进展",
            )
        add(
            "跟进问询",
            "求职方向和城市定下来了吗？可以先确认这两项，再筛选岗位。",
            0.85,
            "求职条件有待确认",
        )
        add(
            "下一步",
            "选两份目标岗位描述，标出共同要求，再找一段经历说明自己怎么做过。",
            0.83,
            "准备求职材料",
        )
    elif "面试" in topic:
        add(
            "下一步",
            "面试前可以选一个项目，用一分钟讲清遇到的问题、你的判断和实际结果。",
            0.87,
            "对话提到面试准备",
        )
    elif goal:
        if any(
            word in topic for word in ("沟通", "客户", "汇报", "会议", "开会", "讨论")
        ):
            add(
                "沟通话术",
                f"关于「{topic}」，可以先对齐预期。「这次最需要定下来的是哪件事？我先把可选方案列一下。」",
                0.86,
                "明确的沟通任务",
            )
        add(
            "跟进问询",
            f"「{topic}」这件事，你希望先看到什么结果？",
            0.81,
            "原话中有明确计划",
        )
        add(
            "下一步",
            f"给「{topic}」选一个十分钟内能完成的小步骤，先试一次再决定后续安排。",
            0.78,
            "计划可拆分",
        )
    return choices
