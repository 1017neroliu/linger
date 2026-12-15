import asyncio
import base64
import struct
import zlib

from fastapi.testclient import TestClient
from starlette.websockets import WebSocketDisconnect
import pytest

from app import create_app
import maintenance
from storage import Store
from test_stage3 import scenario


def picture():
    def chunk(key, data):
        return (
            struct.pack(">I", len(data))
            + key
            + data
            + struct.pack(">I", zlib.crc32(key + data))
        )

    data = (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", struct.pack(">IIBBBBB", 256, 256, 8, 0, 0, 0, 0))
        + chunk(b"IDAT", zlib.compress(bytes(257 * 256)))
        + chunk(b"IEND", b"")
    )
    return dict(
        png=base64.b64encode(data).decode(),
        costume=dict(
            style="flat",
            cape="winter",
            eyes=2,
            skin="peach",
            hair="#345678",
            trim="#ffeedd",
            cloth="#abcdef",
            accessory="star",
            length="long",
        ),
    )


def test_look_restore(tmp_path):
    src = tmp_path / "original"

    async def check(c, get, post, wait):
        await post("profile", name="小叶", address="朋友", tone="轻松", followups=False)
        await post("profile/skip")
        assert (await get("profile"))["profile"]["welcomed"]
        first = (await post("profile/look", expected="", picture=picture()))["profile"][
            "avatar"
        ]
        assert (
            await c.post("profile/look", json=dict(expected="", picture=picture()))
        ).status_code == 409
        invalid = picture()
        invalid["costume"]["cloth"] = "invalid"
        assert (
            await c.post("profile/look", json=dict(expected=first, picture=invalid))
        ).status_code == 422
        second = (await post("profile/look", expected=first, picture=picture()))[
            "profile"
        ]["avatar"]
        result = await post("profile/look", expected=second)
        p = result["profile"]
        assert (
            p["avatar"] == first
            and p["previous"] == second
            and len(result["pictures"]) == 2
        )
        assert p["name"] == "小叶" and not p["followups"] and p["address"] == "朋友"
        await post(
            "profile", **{**p, "backdrop": second, "reduced": True, "particles": False}
        )
        assert (await c.post(f"pictures/{second}/delete", json={})).status_code == 409

    asyncio.run(scenario(src, check))
    store = Store(src)
    password = "portrait-test-backup"
    maintenance.restore(
        maintenance.export(store, password), password, tmp_path / "restored"
    )
    store.db.close()

    async def restored(c, get, post, wait):
        info = await get("profile")
        p = info["profile"]
        assert p["reduced"] and not p["particles"] and p["backdrop"] == p["previous"]
        assert info["costumes"][p["avatar"]] == picture()["costume"]
        assert info["pictures"][p["avatar"]] == picture()["png"]

    asyncio.run(scenario(tmp_path / "restored", restored))


def test_websocket_presence(tmp_path):
    # SQLite 与请求处理必须在同一线程中运行。
    app = None

    async def serve(scope, receive, send):
        nonlocal app
        if app is None:
            app = create_app(tmp_path)
        await app(scope, receive, send)

    with TestClient(
        serve, base_url="http://localhost", headers={"X-Linger": "1"}
    ) as client:
        ws = "ws://localhost/api/presence"
        for origin in ["http://other.invalid", "https://localhost", ""]:
            with pytest.raises(WebSocketDisconnect), client.websocket_connect(
                ws, headers={"origin": origin}
            ):
                pass
        with client.websocket_connect(
            ws, headers={"origin": "http://localhost"}
        ) as socket:
            assert socket.receive_json() == {"state": "idle", "tool": ""}
            client.post(
                "/api/chat", json=dict(text="/时间", provider="offline")
            ).raise_for_status()
            events = [socket.receive_json() for _ in range(5)]
            assert [e["state"] for e in events] == [
                "warming",
                "thinking",
                "working",
                "typing",
                "done",
            ]
            assert events[2]["tool"] == "time" and all(
                set(e) == {"state", "tool"} for e in events
            )


def test_stage_preferences(tmp_path):
    async def check(c, get, post, wait):
        p = (await get("profile"))["profile"]
        assert p["stage"]["reply"] == "desk"
        edit = dict(
            expected="",
            revision=0,
            stage=dict(idle="stand", color="jade", pace="soft", reply="keys"),
        )
        assert (
            await c.post("profile/look", json={**edit, "stage": {"color": "bad"}})
        ).status_code == 422
        updated = (await post("profile/look", **edit))["profile"]
        assert updated["stage"] == edit["stage"]
        assert updated["previous"] == "" and updated["look_revision"] == 1
        assert (await c.post("profile/look", json=edit)).status_code == 409
        restored = (await post("profile/look", expected="", revision=1))["profile"]
        assert restored["stage"] == p["stage"] and restored["look_revision"] == 2
        assert not (await get("profile"))["pictures"]

    asyncio.run(scenario(tmp_path, check))
