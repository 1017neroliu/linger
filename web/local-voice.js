// Web Speech 不暴露 PCM。独立的本机朗读路径使用实际播放波形计算开合度。
const localReader = (() => {
  let current;
  function stop() {
    if (!current) return;
    const { controller, context, button, playing } = current;
    current = null;
    controller.abort();
    context.close();
    iconLabel(button, "audio", "本机朗读");
    liveActor.audio(null);
    if (playing) portrait.voice("");
  }
  async function read(text, button) {
    if (recorder) return warn(Error("请先停止语音输入"));
    const same = current?.button === button;
    stop();
    if (same) return;
    if (reading) readAloud("", reading);
    const context = new AudioContext(),
      controller = new AbortController();
    const session = (current = { context, controller, button, playing: false });
    iconLabel(button, "stop", "停止本机朗读");
    try {
      await context.resume();
      const analyser = context.createAnalyser();
      analyser.fftSize = 1024;
      analyser.connect(context.destination);
      const samples = new Float32Array(analyser.fftSize);
      const level = () => {
        analyser.getFloatTimeDomainData(samples);
        let total = 0;
        for (const v of samples) total += v * v;
        return Math.min(1, Math.sqrt(total / samples.length) * 7);
      };
      const chars = Array.from(text);
      for (let i = 0; i < chars.length && session === current;) {
        let end = Math.min(i + 155, chars.length);
        if (end < chars.length) {
          for (let j = end - 1; j > i + 70; j--)
            if (/[。！？；，\n]/.test(chars[j])) {
              end = j + 1;
              break;
            }
        }
        const response = await fetch("/api/voice", {
          method: "POST",
          headers: { "X-Linger": "1", "Content-Type": "application/json" },
          body: JSON.stringify({ text: chars.slice(i, end).join("") }),
          signal: controller.signal,
        });
        if (!response.ok) throw Error("本机合成不可用");
        const audio = await context.decodeAudioData(
          await response.arrayBuffer(),
        );
        if (session !== current) return;
        const source = context.createBufferSource();
        source.buffer = audio;
        source.connect(analyser);
        session.playing = true;
        liveActor.audio(level);
        portrait.voice("speaking");
        await new Promise((resolve) => {
          source.onended = () => {
            controller.signal.removeEventListener("abort", resolve);
            resolve();
          };
          controller.signal.addEventListener("abort", resolve, { once: true });
          source.start();
        });
        if (session !== current) return;
        session.playing = false;
        portrait.voice("");
        liveActor.audio(null);
        i = end;
      }
    } catch {
      if (session === current)
        warn(Error("本机朗读未能播放，请检查普通话语音包或使用「朗读」。"));
    } finally {
      if (session === current) stop();
    }
  }
  window.addEventListener("pagehide", stop);
  return { read, stop };
})();
