"""本机可选的头像定位与中文朗读。只处理当前头像，不存储识别结果。"""

import asyncio
import base64
import sys
from pathlib import Path
from typing import Literal

from fastapi import HTTPException, Response
from pydantic import BaseModel, Field

from identity import read_profile
from storage import atomic

BASE = Path(__file__).parent


class Speech(BaseModel):
    text: str = Field(min_length=1, max_length=160)


class Reset(BaseModel):
    reset: Literal[True]


class Anchors(BaseModel):
    left: tuple[float, float]
    right: tuple[float, float]
    mouth: tuple[float, float]

    def valid(self):
        return (
            all(0 <= v <= 256 for pt in (self.left, self.right, self.mouth) for v in pt)
            and 18 <= self.right[0] - self.left[0] <= 200
            and self.mouth[1] > min(self.left[1], self.right[1]) + 8
        )


def locate(data):
    try:
        import cv2
        import numpy as np
    except ImportError:
        return None
    try:
        image = cv2.imdecode(np.frombuffer(data, np.uint8), cv2.IMREAD_COLOR)
        if image is None or image.shape[:2] != (256, 256):
            return None
        detector = cv2.FaceDetectorYN.create(
            str(BASE / "assets/yunet/face_detection_yunet_2023mar.onnx"),
            "",
            (256, 256),
            0.62,
        )
        _, faces = detector.detect(image)
        if faces is None or len(faces) != 1:
            return None
        points = faces[0, 4:14].reshape(5, 2)
        result = Anchors(
            left=points[0], right=points[1], mouth=points[3:5].mean(axis=0)
        )
        return result if result.valid() else None
    except (cv2.error, ValueError):
        return None


def routes(app, store):
    lock = asyncio.Semaphore(2)
    folder = store.workspace / "avatars"

    def current(key):
        if (
            folder.is_symlink()
            or not key
            or key != read_profile(store).avatar
            or len(key) != 16
            or any(c not in "abcdef0123456789" for c in key)
        ):
            raise HTTPException(409, "当前头像已变化")
        return folder / (key + ".points")

    @app.get("/api/rig/{key}")
    async def rig(key: str):
        file = current(key)
        if file.is_file() and not file.is_symlink() and file.stat().st_size < 1024:
            try:
                points = Anchors.model_validate_json(file.read_text())
                if points.valid():
                    return dict(points=points, source="manual")
            except ValueError:
                pass
        image = folder / (key + ".b64")
        if image.is_symlink() or not image.is_file() or image.stat().st_size > 400000:
            raise HTTPException(400, "无法读取图片")
        try:
            data = base64.b64decode(image.read_bytes(), validate=True)
        except ValueError:
            raise HTTPException(400, "图片编码无效") from None
        if data[:24] != b"\x89PNG\r\n\x1a\n\0\0\0\rIHDR\0\0\1\0\0\0\1\0":
            raise HTTPException(400, "无法识别图片尺寸")
        async with lock:
            return dict(points=await asyncio.to_thread(locate, data), source="auto")

    @app.post("/api/rig/{key}")
    async def bind(key: str, points: Anchors | Reset):
        file = current(key)
        if isinstance(points, Reset):
            file.unlink(missing_ok=True)
        elif points.valid():
            atomic(file, points.model_dump_json())
        else:
            raise HTTPException(400, "请按画面左眼、右眼、嘴巴的顺序标记")
        store.audit(
            None, "头像动作校准", "恢复自动" if isinstance(points, Reset) else "手动"
        )
        return True

    @app.post("/api/voice")
    async def voice(request: Speech):
        async with lock:
            proc = await asyncio.create_subprocess_exec(
                sys.executable,
                "-I",
                str(BASE / "local_voice.py"),
                stdin=asyncio.subprocess.PIPE,
                stdout=asyncio.subprocess.PIPE,
                stderr=asyncio.subprocess.DEVNULL,
            )
            try:
                audio, _ = await asyncio.wait_for(
                    proc.communicate(request.text.encode()), 8
                )
            except asyncio.TimeoutError:
                raise HTTPException(504, "本机合成超时") from None
            finally:
                if proc.returncode is None:
                    proc.kill()
                    await proc.wait()
            if proc.returncode or not audio.startswith(b"RIFF"):
                raise HTTPException(503, "本机普通话语音不可用，请使用系统朗读")
            return Response(audio, media_type="audio/wav")
