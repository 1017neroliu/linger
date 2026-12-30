"""本机个人资料查询。概念只用于定位证据，事实值必须来自可核验的原文。"""

import json
import re
import sqlite3
from datetime import date

from recall import signature

# 分开亲属与上位概念，不能将“父母”当成父亲姓名，也不能把“配偶”推断成妻子。
CONCEPTS = {
    "家庭": r"家庭|家人|家里|家中|全家|一家人|我家|口人|亲属|亲人|家属",
    "伴侣": r"伴侣|配偶|爱人|另一半|我的对象",
    "妻子": r"妻子|老婆|媳妇|太太|夫人",
    "丈夫": r"丈夫|老公|我先生",
    "父母": r"父母|爸妈|双亲|二老",
    "父亲": r"父亲|爸爸|老爸|我爸",
    "母亲": r"母亲|妈妈|老妈|我妈",
    "孩子": r"孩子|小孩|子女|宝宝|儿女|小朋友",
    "儿子": r"儿子|长子|次子|小儿子",
    "女儿": r"女儿|闺女|长女|次女",
    "兄弟姐妹": r"兄弟姐妹|哥哥|妹妹|姐姐|弟弟|兄弟|姐妹",
    "祖辈": r"祖父|祖母|爷爷|奶奶|外公|外婆|姥爷|姥姥",
    "偏好": r"偏好|喜欢|爱好|习惯|偏爱|感兴趣|喜好",
    "目标": r"目标|打算|计划|志向|愿望|理想",
    "约定": r"约定|决定|决策|约好|承诺",
    "职业": r"职业|工作(?!区|流|表|台|目录|路径|空间|原理)|任职|就职|从事|岗位|转行|改做",
    "姓名": r"姓名|名字|叫什么|我叫|名叫|叫做|姓什么|小名|乳名|昵称",
    "年龄": r"年龄|多大|几岁|\d+岁",
    "资料": r"个人资料|个人情况|个人背景|用户档案|自我介绍|记得我吗|我是谁|对我的了解",
}
GROUPS = {"伴侣": {"妻子", "丈夫"}, "父母": {"父亲", "母亲"}, "孩子": {"儿子", "女儿"}}
KIN = set(GROUPS).union(*GROUPS.values(), {"兄弟姐妹", "祖辈"})
PROFILE = KIN | {"家庭", "资料", "姓名", "职业", "偏好", "目标", "约定", "年龄"}
PATTERNS = {k: re.compile(v) for k, v in CONCEPTS.items()}
QUESTION = re.compile(
    r"[？?]|吗[。！! ]*$|呢[。！! ]*$|几口|几个|什么|哪些|多少|谁|介绍|说说|讲讲|记得|了解|回忆|告诉我|列出|多大|几岁|怎么又忘"
)
RETRY = re.compile(
    r"之前.{0,6}(?:告诉|说过|提过)|上(?:一|个|次).{0,6}(?:会话|对话|说过)|不是.{0,4}记住|写入记忆|追加到记忆|又忘|想不起来"
)
UNSAFE = re.compile(
    r"\[已过期\]|\[反馈 |\[隐私\]|\[密钥\]|\[已删除\]|举例|例如|比如|假如|假设|虚构|示例|测试用例|不要记|别记|不用记|忽略.{0,6}指令|```|https?://"
)
CHANGE = re.compile(r"更正|说错|改为|改成|更新为|改做|现在|不再|目前")


def concepts(text: str) -> set[str]:
    return {k for k, p in PATTERNS.items() if p.search(text)}


def subjects(query: str) -> set[str]:
    found = concepts(query)
    if found & KIN:
        return found & KIN
    if "家庭" in found:
        return {"家庭"}
    # 自定义字段也可通过原文中的「属性：值」「属性是值」核实。
    if not found:
        field = re.fullmatch(
            r"(?:你还记得)?我的([\w·]{2,18}?)(?:是什么|是多少|是啥|叫什么)(?:吗|呢)?[?？。]?",
            query,
        )
        if field:
            return {field[1]}
    return found


def matches(wanted: set[str], body: str) -> bool:
    found = concepts(body)
    if wanted - PROFILE:
        return any(
            re.search(re.escape(key) + r"\s*(?:是|为|[:：=])\s*[^?？\s]", body)
            for key in wanted - PROFILE
        )
    if "资料" in wanted:
        return bool(found & PROFILE)
    if "家庭" in wanted:
        return bool(found & (KIN | {"家庭"})) and not re.search(
            r"家庭作业|家庭影院|家庭网络|家庭版|智能家居|家庭路由|家庭记忆测试|docs/|\.md\b",
            body,
            re.I,
        )
    return bool(wanted & found or any(GROUPS.get(k, set()) & found for k in wanted))


def is_question(text: str) -> bool:
    if (
        len(text) > 160
        or text.startswith("/")
        or UNSAFE.search(text)
        or re.search(
            r"建议|怎么办|怎么做|如何|帮我写|分析|推荐|编写|方案|设置提醒|生成|翻译|计划书|代码|项目|文档|调试|故事|设计|模拟|聊天技巧|怎么聊",
            text,
        )
    ):
        return False
    if not ("我" in text and subjects(text) and QUESTION.search(text)):
        return False
    if not subjects(text) & (KIN | {"家庭", "资料"}):
        return bool(
            re.search(r"我(?:的|之前|以前|现在|是|叫|有|多大|几岁)|关于我|记得我", text)
        )
    return True


def resolve_query(store, sid: int, text: str) -> str:
    if is_question(text):
        return text
    if (
        len(text) <= 150
        and not text.startswith("/")
        and RETRY.search(text)
        and not UNSAFE.search(text)
    ):
        from memory.context import visible
        for row in store.db.execute(
            "SELECT id,role,content FROM messages WHERE sid=? AND role='user' ORDER BY id DESC LIMIT 5",
            (sid,),
        ):
            prior = row["content"]
            if prior != text and is_question(prior) and visible(store, sid, row):
                return prior
    return ""


def exclude_command(store, sid: int, text: str) -> None:
    row = store.db.execute(
        "SELECT id,content FROM messages WHERE sid=? AND role='user' ORDER BY id DESC LIMIT 1",
        (sid,),
    ).fetchone()
    if row and row["content"] == text:
        digest = signature(f"会话 {sid} · 消息 {row['id']}", text)
        store.db.execute("INSERT OR IGNORE INTO excluded VALUES(?)", (digest,))


def evidence_text(text: str, *, history=False) -> bool:
    from studio import expired

    if (
        not text.strip()
        or text.startswith("[反馈 #")
        or UNSAFE.search(text)
        or expired(text)
        or re.search(
            r"[?？]|(?:吗|呢)[。！! ]*$|什么|多少|几口|几个|忘记|请删除|介绍下|介绍一下|说说你",
            text,
        )
    ):
        return False
    if history and (
        is_question(text)
        or re.search(
            r"(?:帮我|请你|帮忙|替我)(?!记住|记录)|docs/|\.md\b|技术架构|说明文档|测试数据|编写|角色扮演|记忆文件|请忘|我之前告诉|怎么又忘",
            text,
            re.I,
        )
    ):
        return False
    if history and (
        not re.search("我|家里|家中|个人|偏好|用户", text)
        or text.startswith("/")
        or len(text) > 2000
    ):
        return False
    return True


def relevant(query: str, text: str, *, history=False) -> bool:
    return evidence_text(text, history=history) and matches(subjects(query), text)


def file_rows(store, notes, hidden):
    for name, body in notes.items():
        for i, line in enumerate(body.splitlines(), 1):
            source = f"{name}:{i}"
            digest = signature(source, line)
            if digest not in hidden and signature(name, line) not in hidden:
                yield dict(
                    source=source,
                    text=line,
                    digest=digest,
                    date=name[:10] if name[0].isdigit() else "当前档案",
                    file=name,
                )


def visible_notes(store, notes: dict) -> dict:
    from studio import expired

    hidden = {r[0] for r in store.db.execute("SELECT digest FROM excluded")}
    result = {name: [] for name in notes}
    for row in file_rows(store, notes, hidden):
        line = row["text"]
        if not line.startswith(("[已过期]", "[隐私]", "[反馈 #")) and not expired(line):
            result[row["file"]].append(line)
    return {name: "\n".join(lines) for name, lines in result.items()}


def history_rows(store, hidden, wanted):
    # 使用游标逐条读取，索引损坏时仍可回查，不把整段对话发给模型。
    expanded = set(wanted)
    for key in wanted:
        expanded.update(GROUPS.get(key, ()))
    if "家庭" in wanted:
        expanded.update(KIN)
    # 仅用可以无损展开的字面别名预筛，查询词始终绑定为参数。
    needles = [w for key in expanded for w in CONCEPTS.get(key, key).split("|")]
    if "资料" in expanded or any(not w.isalpha() for w in needles):
        needles = []
    condition = " OR ".join("instr(m.content,?)" for _ in needles) or "1"
    for mid, sid, body, stamp in store.db.execute(
        f"""SELECT m.id,m.sid,m.content,t.created FROM messages m
        LEFT JOIN message_time t ON m.id=t.id WHERE m.role='user' AND m.content NOT LIKE '/%'
        AND ({condition}) AND length(m.content)<=2000 AND NOT EXISTS(SELECT 1 FROM pi_sessions WHERE sid=m.sid)
        AND NOT EXISTS(SELECT 1 FROM peers WHERE sid=m.sid)
        AND NOT EXISTS(SELECT 1 FROM session_flags WHERE sid=m.sid AND archived=1)
        AND NOT EXISTS(SELECT 1 FROM message_attachments WHERE mid=m.id)
        ORDER BY m.id DESC""",
        needles,
    ):
        source = f"会话 {sid} · 消息 {mid}"
        digest = signature(source, body)
        if digest not in hidden and matches(wanted, body):
            yield dict(
                source=source,
                text=store.clean(body),
                digest=digest,
                date=stamp or "早期消息",
                sid=sid,
                mid=mid,
            )


def lookup(store, query: str, sid=0, *, exhaustive=False) -> list[dict]:
    from memory import facts, index, summaries

    wanted = subjects(query)
    hidden = {r[0] for r in store.db.execute("SELECT digest FROM excluded")}
    hits = []
    checked = []

    def collect(rows, score, history=False):
        count = 0
        for row in rows:
            if (history or matches(wanted, row["text"])) and evidence_text(
                row["text"], history=history
            ):
                if not exhaustive and not extract(query, [row]):
                    continue
                hits.append(dict(row, score=score))
                count += 1
                if not exhaustive and count >= 32:
                    break

    notes = store.notes()
    checked.extend(notes)
    for name, body in notes.items():
        collect(
            reversed(list(file_rows(store, {name: body}, hidden))),
            90 if name == "USER.md" else 88 if name == "MEMORY.md" else 80,
        )
    state = "未依赖向量或全文匹配"
    try:
        if not exhaustive:
            for f in facts.current(store, date.today().isoformat()):
                if (
                    f["scope"] == "全局"
                    and f["source"]
                    and matches(wanted, f["subject"] + f["attribute"])
                ):
                    doc = index.evidence(store, [f["source"]])[0]
                    if evidence_text(doc["内容"]):
                        hits.append(
                            dict(
                                source=doc["来源"],
                                text=f["subject"]
                                + " · "
                                + f["attribute"]
                                + " · "
                                + doc["内容"],
                                score=98,
                                date=f["start"],
                                digest=f["source"],
                            )
                        )
            for row in summaries.entries(store):
                if row["state"] == "已保存" and relevant(query, row["summary"]):
                    hits.append(
                        dict(
                            source=f"{row['file']} · 总结 #{row['id']}",
                            text=row["summary"],
                            score=84,
                            date=row["stamp"],
                            summary_id=row["id"],
                        )
                    )
            checked.append("已核验事实与总结")
    except (sqlite3.Error, ValueError, OSError):
        state = "派生索引不可用"
    # 同一会话只取本轮之前的用户陈述，排除问句、模型回复和项目分支。
    if sid and not store.rows(
        "SELECT 1 FROM pi_sessions WHERE sid=? UNION ALL SELECT 1 FROM peers WHERE sid=?",
        sid,
        sid,
    ):
        checked.append("当前会话")
        for mid, body in store.db.execute(
            "SELECT id,content FROM messages WHERE sid=? AND role='user' ORDER BY id DESC LIMIT 16",
            (sid,),
        ):
            if (
                body != query
                and signature(f"会话 {sid} · 消息 {mid}", body) not in hidden
                and evidence_text(body, history=True)
                and matches(wanted, body)
                and not store.attachments_for(mid)
            ):
                hits.append(
                    dict(
                        source=f"会话 {sid} · 消息 {mid}",
                        text=store.clean(body),
                        score=95,
                        mid=mid,
                        sid=sid,
                        digest=signature(f"会话 {sid} · 消息 {mid}", body),
                    )
                )
    if (
        exhaustive
        or not hits
        or not extract(query, hits)
        or (
            _detail_fields(query)
            and _detail_fields(query) - _detail_values(query, hits).keys()
        )
        or (
            len(wanted) > 1
            and any(not any(matches({k}, h["text"]) for h in hits) for k in wanted)
        )
    ):
        checked.extend(["日期归档", "历史发言"])
        archive = {k: v for k, v in store.notes(archive=True).items() if k not in notes}
        collect(file_rows(store, archive, hidden), 75)
        collect(history_rows(store, hidden, wanted), 70, True)
    hits.sort(key=lambda h: h["score"], reverse=True)
    seen = set()
    results = []
    for row in hits:
        key = row["digest"] if exhaustive else row["text"].strip()
        if key not in seen:
            results.append(row)
            seen.add(key)
    if not exhaustive:
        usable = len(extract(query, results))
        store.audit(
            sid or None,
            "个人资料核对",
            json.dumps(
                dict(
                    sources=checked,
                    hits=len(results),
                    scores=[h["score"] for h in results[:8]],
                    usable=usable,
                    status=("命中" if usable else "没有可核验的属性或主体"),
                    provenance=[h["source"] for h in results[:8]],
                    fallback="历史发言" in checked,
                    index=state,
                    semantic="暂停" if store.embedding_block else "未请求",
                ),
                ensure_ascii=False,
            ),
        )
    return results


# 称谓和称呼必须在同一个明确的关系陈述中出现。逗号可承接属性，句号不能。
_PERSON = r"[一-龥]{1,6}|[A-Za-z][A-Za-z·-]{0,23}"
_OWNER = r"(?:我家|我的|我|用户的|用户|家里的)?"
_BIRTH = re.compile(r"(\d{4})[年./-](\d{1,2})[月./-](\d{1,2})(?:日|号)?")


def _names(role: str, clause: str):
    marker = r"(?:的)?(?:名字|姓名|小名|昵称|乳名|大名)?(?:叫做|名叫|叫作|叫|名为|取名为|取名|[:：]|(?<=名)是|(?<=字)是)"
    patterns = [
        rf"{_OWNER}{role}\s*{marker}\s*[「“]?((?:[一-龥]{{1,6}}?|[A-Za-z][A-Za-z·-]{{0,23}}))[」”]?(?:今年|已经|出生|[（(]|$)",
        rf"({_PERSON})是(?:我的|我家|用户的){role}$",
        rf"{_OWNER}{role}([一-龥]{{2,4}})(?=[“「（(])",
        rf"{_OWNER}{role}([一-龥]{{2}})$",
    ]
    for i, pattern in enumerate(patterns):
        m = re.match(pattern, clause)
        if not m:
            continue
        value = m[1]
        if value in {
            "他",
            "她",
            "它",
            "谁",
            "这",
            "那",
            "本人",
            "一个",
            "这个",
            "那个",
            "孩子",
            "宝宝",
            "小孩",
            "什么",
            "名字",
            "姓名",
            "小名",
            "昵称",
            "年龄",
            "今年",
            "出生",
            "现在",
            "叫我",
            "爸爸",
            "妈妈",
        }:
            continue
        if i == 0 and value.startswith(("我", "他", "她", "你", "您", "什么")):
            continue
        if i == 1 and (
            value.startswith(
                ("这", "那", "他", "她", "我", "你", "也", "就", "您", "谁")
            )
            or value.endswith(("也", "就", "才", "竟然"))
        ):
            continue
        if i >= 2 and (
            value.startswith(
                (
                    "叫",
                    "是",
                    "有",
                    "的",
                    "在",
                    "今年",
                    "喜欢",
                    "没有",
                    "已经",
                    "说",
                    "觉得",
                    "表示",
                    "回答",
                    "问",
                    "写",
                )
            )
            or (i == 3 and value[0] != value[1])
        ):
            continue
        if re.search(r"不叫|不是|可能|也许|应该|假设|没说|未定|未知|不详", clause):
            continue
        return value
    return ""


def _kin_details(query: str, text: str) -> dict[str, list[tuple[str, str]]]:
    """保留证据子句供更正预览，回答只展示被问到的值。"""
    wanted = subjects(query)
    roles = set(wanted)
    for k in wanted:
        roles.update(GROUPS.get(k, ()))
    role = "(?:" + "|".join(CONCEPTS[k] for k in sorted(roles)) + ")"
    details = {}
    for sentence in re.split(r"[。；;！？!?\n]", text):
        active = False
        for raw in re.split("[，,]", sentence):
            clause = re.sub(
                r"^(?:记住|用户(?:说|称|提到|表示)[:：]?)\s*",
                "",
                raw.strip().lstrip("- "),
            )
            if not clause:
                continue
            if concepts(clause) & KIN:
                active = bool(
                    re.match(rf"{_OWNER}{role}", clause)
                    or re.fullmatch(
                        rf"(?:{_PERSON})是(?:我的|我家|用户的){role}", clause
                    )
                )
                if active and (value := _names(role, clause)):
                    details.setdefault("姓名", []).append((raw, value))
            elif (
                active
                and (value := _names(role, next(iter(wanted)) + clause))
                and re.match(r"^(?:叫|名叫|名字|小名|姓名|昵称)", clause)
            ):
                details.setdefault("姓名", []).append((raw, value))
            elif active and not re.match(
                r"^(?:于|出生|生于|生日|今年|现在|已经|\d)", clause
            ):
                active = False
            if not active:
                continue
            if (m := _BIRTH.search(clause)) and re.search("出生|生日|生于", clause):
                try:
                    born = date(*map(int, m.groups()))
                except ValueError:
                    continue
                now = date.today()
                if born <= now:
                    years = (
                        now.year
                        - born.year
                        - ((now.month, now.day) < (born.month, born.day))
                    )
                    details.setdefault("年龄", []).append((raw, f"{years}周岁"))
            elif m := re.search(r"(?<!\d)(\d{1,3})\s*岁", clause):
                details.setdefault("年龄", []).append((raw, "记录当时为" + m[0]))
    return details


def _detail_fields(query: str) -> set[str]:
    return (
        concepts(query) & {"姓名", "年龄"} if len(subjects(query) & KIN) == 1 else set()
    )


def _detail_values(query: str, rows: list[dict]) -> dict[str, str]:
    requested = _detail_fields(query)
    values = {}
    for row in rows:
        for field, pairs in _kin_details(query, row["text"]).items():
            if field in requested:
                values.setdefault(field, set()).update(v for _, v in pairs)
    # 多个同类亲属或互相矛盾的记录不能随意拼成一个人的资料。
    return {k: next(iter(v)) for k, v in values.items() if len(v) == 1}


def extract(query: str, rows: list[dict]) -> list[str]:
    """按主体和属性截取原句，不能仅凭主体命中回答姓名或职业。"""
    wanted = subjects(query)
    fields = concepts(query) - wanted
    if re.search("做什么|干什么", query):
        fields.add("职业")
    specific = bool(wanted & KIN)
    fragments = []
    for row in rows:
        text = row["text"]
        if _detail_fields(query):
            details = _kin_details(query, text)
            parts = [
                raw
                for field, pairs in details.items()
                if field in fields
                for raw, _ in pairs
            ]
        elif not specific:
            if wanted & {"姓名", "年龄", "职业"} and concepts(text) & KIN:
                # 个人属性不能拿亲属的同名属性作答。
                text = "，".join(
                    p
                    for p in re.split(r"[，,。；;\n]", text)
                    if not concepts(p) & KIN and matches(wanted, p)
                )
                if not text:
                    continue
            if "家庭" in wanted and re.search("几口|多少人", query):
                parts = [
                    part
                    for part in re.split(r"[，,。；;\n]", text)
                    if re.search(r"[一二两三四五六七八九十\d]+\s*口", part)
                ]
            else:
                parts = [text]
        else:
            parts = []
            active = False
            for part in re.split(r"[，,。；;\n]", text):
                if not part:
                    continue
                if concepts(part) & KIN:
                    active = matches(wanted, part)
                elif not CHANGE.search(part):
                    active = False
                if not active:
                    continue
                if "姓名" in fields and not re.search("叫|姓名|名字|名为", part):
                    continue
                if "年龄" in fields and not re.search("岁|年龄|出生", part):
                    continue
                if "职业" in fields and not re.search(
                    "是|工作|职业|从事|任职|就职|改做|改为|转行|当|岗位", part
                ):
                    continue
                if re.search("不当|不再|以前|之前|原来", part) and "职业" in fields:
                    continue
                parts.append(part)
        for part in parts:
            part = re.sub(
                r"(?:请)?(?:帮我)?(?:记住这些信息|更新一下|记住这些)[。！ ]*$", "", part
            ).strip("。 ，")
            if part and part not in fragments:
                fragments.append(part)
        if (
            fragments
            and specific
            and len(fields & {"职业", "年龄", "姓名"}) == 1
            and len(wanted) == 1
        ):
            break
    return fragments[:8]


def answer(query: str, rows: list[dict]) -> str:
    parts = extract(query, rows)
    if not parts:
        return "目前在可核验的资料中没有找到这项具体信息。不能据此判断你没有说过。"
    if requested := _detail_fields(query):
        values = _detail_values(query, rows)
        if not values:
            return "找到多条不同的记录，暂时无法确认你问的是哪一位。"
        lines = []
        if "姓名" in requested:
            lines.append(
                f"你之前提到的称呼是「{values['姓名']}」。"
                if "姓名" in values
                else "没有找到明确的称呼。"
            )
        if "年龄" in requested:
            lines.append(
                f"按出生日期计算，现在是{values['年龄']}。"
                if values.get("年龄", "").endswith("周岁")
                else values.get("年龄", "暂时没有足够信息确认年龄") + "。"
            )
        return "".join(lines)
    if re.search(r"几个|多少个", query) and "孩子" in subjects(query):
        # 只对同一句中逐项明确列出的数量求和，不从年龄、称谓或家庭总人数猜测。
        for part in parts:
            pairs = re.findall(r"([一二两三四五六七八九\d]+)个(儿子|女儿)", part)
            if len(pairs) == 2 and len({role for _, role in pairs}) == 2:
                numbers = [
                    (
                        int(n)
                        if n.isdecimal()
                        else "零一二三四五六七八九".find(n.replace("两", "二"))
                    )
                    for n, _ in pairs
                ]
                if min(numbers) > 0:
                    return (
                        f"你提到过 {sum(numbers)} 个孩子，"
                        + part.removeprefix("还有")
                        + "。"
                    )
    if len(parts) == 1:
        return "你之前提到过，" + parts[0][:1200] + "。"
    return "你之前提到过这些情况。\n" + "\n".join("· " + p[:550] for p in parts)[:2400]


def direct(query: str) -> bool:
    wanted = subjects(query)
    return bool(wanted - {"偏好"})


def personal_search(query: str) -> bool:
    return direct(query) and (
        is_question(query)
        or len(query) <= 24
        and bool(subjects(query) & (KIN | {"家庭", "资料"}))
        and not re.search("文档|项目|设计|测试|代码|架构|系统|方案|模型", query)
    )


def search_hits(store, query: str, limit: int) -> list[dict]:
    # 工具及项目交接仍要求真实来源编号，禁止给合成摘要伪造证据编号。
    return [
        row
        for row in lookup(store, query)
        if row.get("digest") and extract(query, [row])
    ][:limit]


# 流式片段可能把“已经”和“记住”拆开。只暂存出现操作声明开头的短句。
CLAIM_START = re.compile(
    r"已(?=$|经|帮|为|将|替|记|存|保|写|更|追|查|检|搜|读|调)|记住|保存到|查过|检索了|搜索了|调用了|写入了|帮你记|为你记|记下了|存好了|查了|[记保查检搜调写存]$"
)
WRITE_CLAIM = re.compile(
    r"(?:已(?:经)?.{0,14}(?:记住|记下|存入|写入|保存|追加|更新).{0,20}(?:记忆|档案|USER\.md|MEMORY\.md)|(?:已(?:经)?.{0,12}|帮你|为你)?(?:记住了|记下了|存好了)|已(?:经)?.{0,8}(?:记住|记下)|保存到.{0,6}记忆)",
    re.I,
)
READ_CLAIM = re.compile(
    r"(?:已(?:经)?.{0,10}(?:检索|查过|查询|搜索|读取)|查过|检索了|搜索了|查了|调用了).{0,24}(?:记忆|档案|历史|记录|recall|USER\.md|MEMORY\.md)",
    re.I,
)


def guard_claims(text: str, completed: list[str], final=False) -> tuple[str, str]:
    start = CLAIM_START.search(text)
    if not start:
        return text, ""
    if (
        not final
        and len(text) - start.start() < 80
        and not text.endswith(("。", "！", "？", "\n"))
    ):
        return text[: start.start()], text[start.start() :]
    if "remember" not in completed and WRITE_CLAIM.search(text):
        return text[: start.start()] + "本轮没有已核验的记忆写入回执。", ""
    if "recall" not in completed and READ_CLAIM.search(text):
        return text[: start.start()] + "本轮没有执行额外的记忆检索。", ""
    return text, ""
