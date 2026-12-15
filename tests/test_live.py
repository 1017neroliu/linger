import asyncio
import io
import wave
from ctypes.util import find_library

import pytest

from test_portrait import picture
from test_stage3 import scenario


def test_calibration_bound_to_active_picture(tmp_path):
    async def check(client, get, post, wait):
        pic = picture()
        pic.pop("costume")
        key = await post("pictures", **pic)
        path = "rig/" + key
        assert (await client.get(path)).status_code == 409
        await post("profile", avatar=key, tracking=False, reactions=False)
        assert (await get(path))["points"] is None
        anchors = dict(left=[78, 120], right=[160, 120], mouth=[115, 173])
        for changes in [
            dict(left=[165, 120]),
            dict(mouth=[120, 12]),
            dict(right=[299, 122]),
        ]:
            assert (
                await client.post(path, json={**anchors, **changes})
            ).status_code == 400
        await post(path, **anchors)
        assert await get(path) == dict(source="manual", points=anchors)
        await post(path, reset=True)
        assert (await get(path))["points"] is None
        await post(path, **anchors)
        await post("profile", avatar="")
        await post("pictures/" + key + "/delete")
        assert not (tmp_path / "workspace" / "avatars" / (key + ".points")).exists()

    asyncio.run(scenario(tmp_path, check))


@pytest.mark.skipif(not find_library("espeak-ng"), reason="未安装本机中文语音库")
def test_voice_wave(tmp_path):
    async def check(client, get, post, wait):
        assert (
            await client.post("voice", json={"text": "好" * 161})
        ).status_code == 422
        result = await client.post("voice", json={"text": "你好，今天天气怎么样？"})
        assert result.headers["content-type"] == "audio/wav"
        with wave.open(io.BytesIO(result.content)) as wav:
            assert wav.getnchannels() == 1 and wav.getsampwidth() == 2
            assert wav.getnframes() > wav.getframerate() and any(
                wav.readframes(wav.getnframes())
            )
        assert not (await get("home"))["sessions"]

    asyncio.run(scenario(tmp_path, check))
