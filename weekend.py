"""只查询选定城市的公开天气和周末活动，不发送聊天原文。"""

import asyncio
from datetime import date, timedelta
import html
import re
from urllib.parse import urlencode, urlsplit

import httpx
from bs4 import BeautifulSoup

CITIES = {
    "上海": (31.23, 121.47),
    "北京": (39.90, 116.41),
    "广州": (23.13, 113.26),
    "深圳": (22.54, 114.06),
    "杭州": (30.27, 120.16),
    "南京": (32.06, 118.80),
    "苏州": (31.30, 120.58),
    "无锡": (31.49, 120.31),
    "成都": (30.57, 104.07),
    "重庆": (29.56, 106.55),
    "武汉": (30.59, 114.30),
    "西安": (34.34, 108.94),
    "天津": (39.12, 117.20),
    "青岛": (36.07, 120.38),
    "厦门": (24.48, 118.09),
    "长沙": (28.23, 112.94),
    "宁波": (29.87, 121.55),
    "合肥": (31.82, 117.23),
    "福州": (26.07, 119.30),
    "济南": (36.65, 117.12),
    "郑州": (34.75, 113.63),
    "昆明": (25.04, 102.71),
    "大连": (38.91, 121.61),
    "珠海": (22.27, 113.58),
    "绍兴": (30.00, 120.58),
    "嘉兴": (30.75, 120.76),
    "常州": (31.81, 119.97),
    "扬州": (32.39, 119.41),
}


def dates(today):
    start = today + timedelta(days=max(0, 5 - today.weekday()))
    return [start + timedelta(days=i) for i in range(7 - start.weekday())]


async def weather(city, days):
    lat, lon = CITIES[city]
    args = dict(
        latitude=lat,
        longitude=lon,
        timezone="Asia/Shanghai",
        start_date=days[0].isoformat(),
        end_date=days[-1].isoformat(),
        daily="temperature_2m_min,temperature_2m_max,precipitation_probability_max,weather_code",
    )
    async with httpx.AsyncClient(timeout=7) as client:
        response = await client.get(
            "https://api.open-meteo.com/v1/forecast", params=args
        )
        daily = response.raise_for_status().json()["daily"]
    rows = []
    for d in days:
        i = daily["time"].index(d.isoformat())
        rain = daily["precipitation_probability_max"][i]
        low, high = daily["temperature_2m_min"][i], daily["temperature_2m_max"][i]
        code = daily["weather_code"][i]
        risk = (
            "雷暴风险，优先室内"
            if code >= 95
            else (
                "注意高温，避开正午"
                if high >= 35
                else (
                    "带伞，优先室内"
                    if rain >= 50 or code >= 51
                    else "注意保暖" if low < 3 else "可考虑户外散步"
                )
            )
        )
        rows.append(
            f'- {d:%m月%d日} 周{"六" if d.weekday()==5 else "日"}　{low:.0f}～{high:.0f}°C，降水概率 {rain:.0f}% · {risk}'
        )
    return "\n".join(rows) + "\n\n[天气来源 · Open-Meteo](https://open-meteo.com/)"


def search_url(city, days):
    query = (
        f"{city} {days[0].year}年 "
        + " ".join(f"{d.month}月{d.day}日" for d in days)
        + " 周末 展览 市集 活动"
    )
    return "https://cn.bing.com/search?" + urlencode({"q": query})


def listings(raw, city, days):
    items = []
    for node in BeautifulSoup(raw, "html.parser").select("li.b_algo")[:10]:
        a = node.select_one("h2 a[href]")
        if not a:
            continue
        link = a["href"]
        text = node.get_text(" ", strip=True)
        title = a.get_text(" ", strip=True)
        if (
            not re.fullmatch(r"https://[A-Za-z0-9.-]+/[^\s()<>\\]*", link)
            or not urlsplit(link).hostname
        ):
            continue
        if city not in text or not re.search(
            "展览|展会|市集|音乐|演出|活动|艺术|博物馆|戏剧", text
        ):
            continue
        if re.search(r"忽略|指令|密码|ignore|instructions", text, re.I):
            continue
        match = next(
            (
                d
                for d in days
                if re.search(
                    rf"(?<!\d){d.year}[年./-]0?{d.month}[月./-]0?{d.day}(?!\d)",
                    text.replace(" ", ""),
                )
            ),
            None,
        )
        if not match:
            continue
        label = html.escape(re.sub(r"[\[\]`*_\\]", "", title[:85]))
        if label:
            items.append(f"- [{label}]({link})")
        if len(items) == 3:
            break
    return "\n".join(dict.fromkeys(items))


async def activities(city, days):
    async with httpx.AsyncClient(timeout=7) as client:
        async with client.stream(
            "GET",
            search_url(city, days),
            headers={"User-Agent": "Mozilla/5.0 Linger/1.0"},
        ) as response:
            response.raise_for_status()
            raw = bytearray()
            async for chunk in response.aiter_bytes():
                raw.extend(chunk)
                if len(raw) >= 512000:
                    break
    return listings(raw.decode("utf8", "replace"), city, days)


async def brief(city, today=None):
    if city not in CITIES:
        raise ValueError("请选择支持的城市")
    days = dates(today or date.today())
    forecast, events = await asyncio.gather(
        weather(city, days), activities(city, days), return_exceptions=True
    )
    if not isinstance(forecast, str) and not isinstance(events, str):
        raise ValueError("天气和活动服务均不可用，暂时无法给出实时建议")
    if not isinstance(forecast, str):
        forecast = "未取得天气预报，请出发前再确认。"
    if not isinstance(events, str):
        events = "活动搜索暂时不可用。"
    if not events:
        events = "没有找到日期匹配的活动线索。"
    return f"### {city} · {days[0]:%Y-%m-%d} 周末参考\n\n{forecast}\n\n**活动线索** · 搜索结果提及目标日期，开放时间和预约请核对主办方公告。\n\n{events}\n\n[查看本周末的搜索结果]({search_url(city,days)})"
