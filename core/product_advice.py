"""选购建议只提供可编辑草稿。拒绝联网后只使用同一会话仍可见的候选。"""

import re

from core.turn_request import general_recommendation
from memory.context import visible


# 仅提取短型号，不把用户描述、预算或整段回复带入搜索框。
MODEL = re.compile(r'(?<![\w@./+-])[A-Za-z]{1,6}-?\d{2,5}[A-Za-z]{0,3}(?![\w@./+-])', re.ASCII)


def models(answer):
    return list(dict.fromkeys(MODEL.findall(answer)))[:5]


def price_query(answer):
    names = models(answer)
    return f'{names[0]} 最新价格' if names else '最新价格'


def offline_answer(store, sid, mid, text):
    if mid and re.search(r'价格|多少钱|比价|报价|现价|哪款|推荐', text):
        rows = store.rows(
            "SELECT id,role,content FROM messages WHERE sid=? AND id<? "
            "AND role IN ('user','assistant','partial','notice') ORDER BY id DESC LIMIT 2",
            sid, mid,
        )
        if (len(rows) == 2 and rows[0]['role'] == 'assistant' and rows[1]['role'] == 'user'
                and general_recommendation(rows[1]['content'])
                and all(visible(store, sid, row) for row in rows)):
            names = models(store.clean(rows[0]['content']))
            candidates = '、'.join(names) if names else '上一条建议中的候选'
            return (f'已离线继续，未查询实时价格。可以保留{candidates}，先按使用需求筛选，'
                    '再比较耗材、保修和长期使用成本。需要比价时，编辑型号后手动发送搜索。')
    return ('已拒绝这次联网请求，离线无法核实网页或实时信息。'
            '你可以贴出需要比较的选项或资料，或编辑查询词后手动发送搜索。')
