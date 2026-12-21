"""只从已读取的文章中选图，本地缩略图不保留原始文件及其元数据。"""

import asyncio
import base64
import hashlib
import io
import re
from urllib.parse import urljoin, urlsplit

from PIL import Image, ImageOps

import tools


class Article(str):
    def __new__(cls, text, images):
        obj = super().__new__(cls, text)
        obj.images = images
        return obj


def image_urls(doc, origin):
    candidates = []
    for tag in doc.select(
        'meta[property="og:image"],meta[name="twitter:image"],article img,.post_content img,.trout-region-content img,.article-content img,#paragraph img'
    ):
        raw = (
            tag.get("content")
            or tag.get("data-src")
            or tag.get("data-original")
            or tag.get("src")
        )
        if not raw:
            continue
        try:
            url = urljoin(origin, raw.strip())
            parsed = urlsplit(url)
            if (
                parsed.scheme != "https"
                or not parsed.hostname
                or parsed.username is not None
                or parsed.port not in (443, None)
            ):
                continue
        except ValueError:
            continue
        if re.search(
            r"logo|avatar|favicon|qrcode|pixel|banner|sprite|placeholder|\.svg$",
            parsed.path,
            re.I,
        ):
            continue
        if url not in candidates:
            candidates.append(url)
        if len(candidates) == 2:
            break
    return candidates


def thumbnail(data):
    with Image.open(io.BytesIO(data), formats=["JPEG", "PNG", "WEBP"]) as image:
        w, h = image.size
        if w * h > 12_000_000 or min(w, h) < 160 or not 0.5 <= w / h <= 3:
            return None
        image.thumbnail((640, 400))
        clean = ImageOps.exif_transpose(image).convert("RGB")
        out = io.BytesIO()
        clean.save(out, format="JPEG", quality=80)
        return base64.b64encode(out.getvalue()).decode("ascii")


def cache_key(url):
    return "cover:" + hashlib.sha256(url.encode()).hexdigest()


def prune(store):
    keep = {
        cache_key(r["url"])
        for r in store.rows(
            "SELECT url FROM discovery_cards WHERE status='active' ORDER BY id DESC LIMIT 90"
        )
        if r["url"]
    }
    for row in store.rows("SELECT key FROM discovery_state WHERE key LIKE 'cover:%'"):
        if row["key"] not in keep:
            store.db.execute("DELETE FROM discovery_state WHERE key=?", (row["key"],))


async def collect(store, urls, pages):
    gate = asyncio.Semaphore(3)

    async def save(url):
        async with gate:
            for src in getattr(pages.get(url), "images", []):
                try:
                    data = await asyncio.wait_for(
                        asyncio.to_thread(tools.webpage, src, image=True), 8
                    )
                    value = await asyncio.to_thread(thumbnail, data)
                except (
                    ValueError,
                    OSError,
                    SyntaxError,
                    asyncio.TimeoutError,
                    Image.DecompressionBombError,
                ):
                    continue
                if value:
                    store.db.execute(
                        "INSERT OR REPLACE INTO discovery_state VALUES(?,?)",
                        (cache_key(url), value),
                    )
                    break

    await asyncio.gather(*(save(url) for url in urls))
