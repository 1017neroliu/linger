import asyncio
import json
import pytest
import legacy_portrait as legacy
from test_stage3 import scenario
from storage import Store


def test_legacy_only(tmp_path):
    async def check(c, get, post, wait):
        store = Store(tmp_path)
        old = "c0000000000000001"
        (store.memory / "character.json").write_text(
            json.dumps({old: {"style": "pixel"}})
        )
        await post("profile", avatar=old)
        assert (await get("profile"))["costumes"][old]["style"] == "pixel"
        assert (await c.post("character/interpret", json={})).status_code in (404, 405)

    asyncio.run(scenario(tmp_path, check))


def test_history_validation():
    for source in [
        "<svg/>",
        '<path onload="x"/>',
        '<g style="color:red"/>',
        '<rect fill="url(x)"/>',
        "<foreignObject/>",
        '<use href="#abc"/>',
        "<!DOCTYPE x>",
        '<circle r="NaN"/>',
        '<path d="M1 2" id="a"/>',
    ]:
        with pytest.raises(ValueError):
            legacy.sanitize(source)
