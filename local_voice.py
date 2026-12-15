"""单次离线语音合成子进程。标准输入只接受普通文本，不启用 SSML。"""

import ctypes as ct
import io
import sys
import wave


def synthesize(text: bytes) -> bytes:
    lib = ct.CDLL("libespeak-ng.so.1")
    rate = lib.espeak_Initialize(2, 0, None, 0)  # AUDIO_OUTPUT_SYNCHRONOUS
    if rate <= 0 or lib.espeak_SetVoiceByName(b"cmn"):
        raise RuntimeError("未安装普通话语音包")
    data = bytearray()

    @ct.CFUNCTYPE(ct.c_int, ct.c_void_p, ct.c_int, ct.c_void_p)
    def collect(pcm, count, events):
        if pcm and count:
            data.extend(ct.string_at(pcm, count * 2))
        return int(len(data) > 8_000_000)

    lib.espeak_SetSynthCallback(collect)
    lib.espeak_Synth.argtypes = [
        ct.c_char_p,
        ct.c_size_t,
        ct.c_uint,
        ct.c_int,
        ct.c_uint,
        ct.c_uint,
        ct.c_void_p,
        ct.c_void_p,
    ]
    if (
        lib.espeak_Synth(text, len(text) + 1, 0, 1, 0, 1, None, None)
        or not data
        or len(data) > 8_000_000
    ):
        raise RuntimeError("合成失败")
    output = io.BytesIO()
    with wave.open(output, "wb") as wav:
        wav.setparams((1, 2, rate, 0, "NONE", ""))
        wav.writeframes(data)
    return output.getvalue()


if __name__ == "__main__":
    sys.stdout.buffer.write(synthesize(sys.stdin.buffer.read(1024)))
