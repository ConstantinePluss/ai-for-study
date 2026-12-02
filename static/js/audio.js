/* Звук: плеер озвучки (Player) и запись с микрофона (Mic). Глобальные объекты Player и Mic.
   Плеер: Web Audio, точная постановка кусков, пауза, стоп, повтор.
   Бинарный кадр сервера (little-endian): u8 version, u8 kind, u16 flags, u32 gen_id, u32 chunk_index,
   u32 sample_rate, u32 pause_ms, затем int16 PCM (см. app/services/tts.py). */
const Player = (() => {
  const HEADER = 20;
  const START_DELAY = 0.05;       // запас перед первым куском, секунды
  const BLOCK_CHECK_MS = 400;     // через сколько считать автозапуск заблокированным браузером
  const st = { ctx: null, gen: 0, chat: null, block: null, state: "idle", next: 0, ended: false,
               userPaused: false, available: false, currentChat: null, sources: new Set() };

  function emit() { Net.emit("player:state", current()); }

  function current() { return { state: st.state, chat_id: st.chat, block_id: st.block }; }

  function setState(value) {
    if (st.state === value) return;
    st.state = value;
    emit();
  }

  function ensureCtx() {
    if (!st.ctx) {
      const Ctx = window.AudioContext || window.webkitAudioContext;
      st.ctx = new Ctx();
      st.ctx.onstatechange = onCtxState;
    }
    return st.ctx;
  }

  function onCtxState() {
    if (st.state === "idle") return;
    if (st.ctx.state === "running" && !st.userPaused) setState("playing");
    else if (st.ctx.state === "suspended" && st.userPaused) setState("paused");
  }

  /* Вызывается по жесту пользователя («Начать», кнопки на блоках): разблокирует звук. */
  function unlock() {
    const ctx = ensureCtx();
    if (ctx.state === "suspended" && !st.userPaused) ctx.resume().catch(() => {});
  }

  function resetPlayback() {
    for (const src of st.sources) {
      src.onended = null;
      try { src.stop(); } catch (err) { /* уже остановлен */ }
    }
    st.sources.clear();
    st.next = 0;
    st.ended = false;
    st.userPaused = false;
    if (st.ctx && st.ctx.state === "suspended") st.ctx.resume().catch(() => {});
  }

  /* Остановка только в браузере, серверу ничего не отправляется. */
  function stopLocal() {
    resetPlayback();
    st.gen = 0;
    st.chat = st.block = null;
    setState("idle");
  }

  /* Полная остановка: браузер и сервер. Серверу сообщаем всегда (даже если плеер уже «idle»),
     иначе сервер может продолжить синтез старого блока и озвучка нового начнётся с задержкой. */
  function stop() {
    Net.send({ type: "tts.stop" });
    stopLocal();
  }

  function play(chatId, blockId) {
    if (!st.available || !chatId) return;
    unlock();
    resetPlayback();
    st.gen = 0;
    st.chat = chatId;
    st.block = blockId;
    st.state = "playing";
    emit();
    if (!Net.send({ type: "tts.play", chat_id: chatId, block_id: blockId })) stopLocal();
  }

  function pause() {
    if (!st.ctx || st.state === "idle") return;
    st.userPaused = true;
    st.ctx.suspend().catch(() => {});
    setState("paused");
  }

  function resume() {
    if (!st.ctx || st.state === "idle") return;
    st.userPaused = false;
    st.ctx.resume().then(() => { if (st.state !== "idle") setState("playing"); }).catch(() => {});
  }

  function togglePause() {
    if (st.state === "playing") pause();
    else if (st.state === "paused" || st.state === "blocked") resume();
  }

  function checkDone() {
    if (st.ended && st.sources.size === 0) stopLocal();
  }

  /* Если браузер не дал запустить звук без жеста, показываем «Воспроизвести». */
  function watchAutoplay() {
    const ctx = ensureCtx();
    if (ctx.state === "running" || st.userPaused) return;
    ctx.resume().catch(() => {});
    setTimeout(() => {
      if (st.state === "playing" && st.ctx.state !== "running" && !st.userPaused) setState("blocked");
    }, BLOCK_CHECK_MS);
  }

  function schedule(pcm, rate, pauseMs) {
    const ctx = ensureCtx();
    const buffer = ctx.createBuffer(1, pcm.length, rate);
    const channel = buffer.getChannelData(0);
    for (let i = 0; i < pcm.length; i++) channel[i] = pcm[i] / 32768;
    const src = ctx.createBufferSource();
    src.buffer = buffer;
    src.connect(ctx.destination);
    const at = Math.max(ctx.currentTime + START_DELAY, st.next);
    src.start(at);
    st.next = at + buffer.duration + pauseMs / 1000;
    st.sources.add(src);
    src.onended = () => { st.sources.delete(src); checkDone(); };
  }

  function onBinary(data) {
    if (data.byteLength <= HEADER || (data.byteLength - HEADER) % 2 !== 0) return;
    const view = new DataView(data);
    if (view.getUint8(0) !== 1 || view.getUint8(1) !== 1) return;
    if (view.getUint32(4, true) !== st.gen || st.gen === 0) return;   // кадр устаревшей озвучки
    const pcm = new Int16Array(data, HEADER, (data.byteLength - HEADER) / 2);
    schedule(pcm, view.getUint32(12, true), view.getUint32(16, true));
    if (st.state === "playing") watchAutoplay();
  }

  function onStart(m) {
    if (!st.available) return;
    if (m.chat_id !== st.currentChat) { Net.send({ type: "tts.stop", gen_id: m.gen_id }); return; }
    resetPlayback();
    st.gen = m.gen_id;
    st.chat = m.chat_id;
    st.block = m.block_id;
    st.state = "playing";
    emit();
    watchAutoplay();
  }

  function onEnd(m) {
    if (m.gen_id !== st.gen) return;
    st.ended = true;
    checkDone();
  }

  function setStatus(status) {
    const m = status && status.models && status.models.tts;
    const value = m ? m.status : "absent";
    st.available = ["ready", "loading", "active"].includes(value) && !(m && m.enabled === false);
    if (!st.available) stopLocal();
    Net.emit("player:available", st.available);
  }

  function init(boot) {
    setStatus(boot.status);
    Net.on("status", setStatus);
    Net.on("user:start", unlock);
    Net.on("tts.start", onStart);
    Net.on("tts.end", onEnd);
    Net.on("ws:binary", onBinary);
    Net.on("ws:down", stopLocal);
    Net.on("block.start", (m) => { if (m.chat_id === st.currentChat) stopLocal(); });
    Net.on("error", (m) => { if (["tts_unavailable", "tts_failed"].includes(m.code)) stopLocal(); });
  }

  return {
    init, play, stop, stopLocal, togglePause, unlock, current,
    setChat: (id) => { st.currentChat = id; },
    isAvailable: () => st.available,
  };
})();

/* Микрофон: MediaRecorder, волны и таймер, перевод в моно 16 кГц PCM16, отправка одним куском.
   Протокол: asr.start → бинарный кадр с PCM16 → asr.stop → asr.final {text} (см. app/services/asr.py). */
const Mic = (() => {
  const $ = (id) => document.getElementById(id);
  const t = (key) => I18n.t(key);
  const RATE = 16000;
  const BARS = 48;
  const TICK_MS = 60;
  const FINAL_TIMEOUT_MS = 60000;
  const st = { state: "idle", available: false, min: 0.4, max: 120, token: 0, stream: null, recorder: null,
               chunks: [], started: 0, timer: null, finalTimer: null, ctx: null, analyser: null, buf: null,
               levels: [] };
  let el = {};

  function fmt(sec) {
    const s = Math.floor(sec);
    return `${Math.floor(s / 60)}:${String(s % 60).padStart(2, "0")}`;
  }

  function render() {
    const rec = st.state === "recording";
    el.btn.hidden = !st.available;
    el.btn.disabled = st.state === "starting" || st.state === "processing";
    el.btn.textContent = rec ? "■" : st.state === "processing" ? "…" : "🎤";
    el.btn.title = t(rec ? "mic.stop" : "mic.start");
    el.btn.classList.toggle("danger", rec);
    el.composer.classList.toggle("recording", rec);
    el.panel.hidden = !rec;
  }

  function fail(key) {
    Net.emit("mic:error", { key });
  }

  // ---------- волны и таймер ----------

  function startMeter() {
    const Ctx = window.AudioContext || window.webkitAudioContext;
    st.ctx = new Ctx();
    st.ctx.resume().catch(() => {});
    st.analyser = st.ctx.createAnalyser();
    st.analyser.fftSize = 512;
    st.buf = new Uint8Array(st.analyser.fftSize);
    st.ctx.createMediaStreamSource(st.stream).connect(st.analyser);   // к выходу не подключаем: эха нет
    st.levels = [];
    st.started = performance.now();
    st.timer = setInterval(tick, TICK_MS);
  }

  function level() {
    st.analyser.getByteTimeDomainData(st.buf);
    let sum = 0;
    for (const v of st.buf) { const d = (v - 128) / 128; sum += d * d; }
    return Math.min(1, Math.sqrt(sum / st.buf.length) * 4);
  }

  function drawWave() {
    const c = el.wave;
    const dpr = window.devicePixelRatio || 1;
    const w = Math.round(c.clientWidth * dpr);
    const h = Math.round(c.clientHeight * dpr);
    if (c.width !== w || c.height !== h) { c.width = w; c.height = h; }
    const g = c.getContext("2d");
    g.clearRect(0, 0, w, h);
    g.fillStyle = getComputedStyle(c).color;
    const step = w / BARS;
    const width = Math.max(2, step * 0.55);
    st.levels.forEach((lv, i) => {
      const bh = Math.max(2 * dpr, lv * h);
      g.fillRect(w - (st.levels.length - i) * step, (h - bh) / 2, width, bh);
    });
  }

  function tick() {
    const elapsed = (performance.now() - st.started) / 1000;
    st.levels.push(level());
    if (st.levels.length > BARS) st.levels.shift();
    el.timer.textContent = `${fmt(elapsed)} / ${fmt(st.max)}`;
    drawWave();
    if (elapsed >= st.max) stop();
  }

  // ---------- запись ----------

  function release() {
    clearInterval(st.timer);
    st.timer = null;
    if (st.ctx) st.ctx.close().catch(() => {});
    st.ctx = st.analyser = null;
    if (st.stream) st.stream.getTracks().forEach((track) => track.stop());
    st.stream = null;
  }

  function reset() {
    clearTimeout(st.finalTimer);
    st.state = "idle";
    render();
  }

  /* Отмена записи или ожидания результата; key — подпись для пользователя (необязательно). */
  function cancel(key, notifyServer = true) {
    if (st.state !== "recording" && st.state !== "processing") return;
    st.token++;
    const rec = st.recorder;
    if (rec && st.state === "recording") {
      rec.onstop = null;
      if (rec.state !== "inactive") rec.stop();
    }
    st.recorder = null;
    release();
    if (notifyServer) Net.send({ type: "asr.cancel" });
    reset();
    if (key) fail(key);
  }

  async function start() {
    if (st.state !== "idle" || !st.available) return;
    st.state = "starting";
    render();
    Player.stop();
    try {
      st.stream = await navigator.mediaDevices.getUserMedia(
        { audio: { channelCount: 1, echoCancellation: true, noiseSuppression: true } });
    } catch (err) {
      reset();
      fail(err.name === "NotAllowedError" ? "err.mic_denied" : "err.mic_none");
      return;
    }
    if (!Net.send({ type: "asr.start" })) { release(); reset(); fail("net.reconnecting"); return; }
    st.token++;
    st.chunks = [];
    st.recorder = new MediaRecorder(st.stream);
    st.recorder.ondataavailable = (e) => { if (e.data.size) st.chunks.push(e.data); };
    st.recorder.start(250);
    startMeter();
    st.state = "recording";
    render();
    tick();
  }

  function finishRecorder() {
    return new Promise((resolve) => {
      const rec = st.recorder;
      rec.onstop = () => resolve(new Blob(st.chunks, { type: rec.mimeType }));
      rec.stop();
    });
  }

  /* Декодирует запись браузера и приводит к моно 16 кГц int16. */
  async function toPcm16(bytes) {
    const Ctx = window.AudioContext || window.webkitAudioContext;
    const ctx = new Ctx();
    let decoded;
    try { decoded = await ctx.decodeAudioData(bytes); } finally { ctx.close().catch(() => {}); }
    const off = new OfflineAudioContext(1, Math.max(1, Math.ceil(decoded.duration * RATE)), RATE);
    const src = off.createBufferSource();
    src.buffer = decoded;
    src.connect(off.destination);   // многоканальный звук сводится в моно автоматически
    src.start();
    const data = (await off.startRendering()).getChannelData(0);
    const out = new Int16Array(data.length);
    for (let i = 0; i < data.length; i++) {
      const v = Math.max(-1, Math.min(1, data[i]));
      out[i] = v < 0 ? v * 32768 : v * 32767;
    }
    return out;
  }

  async function stop() {
    if (st.state !== "recording") return;
    const my = st.token;
    const elapsed = (performance.now() - st.started) / 1000;
    st.state = "processing";
    render();
    const blob = await finishRecorder();
    st.recorder = null;
    release();
    if (my !== st.token) return;
    if (elapsed < st.min) { cancel("err.mic_short"); return; }
    let pcm;
    try { pcm = await toPcm16(await blob.arrayBuffer()); } catch (err) {
      Net.logClient("warning", `mic decode failed: ${err.name || err}`, "mic");
      cancel("err.mic_decode");
      return;
    }
    if (my !== st.token) return;
    if (pcm.length < st.min * RATE) { cancel("err.mic_short"); return; }
    if (!Net.sendBinary(pcm.buffer) || !Net.send({ type: "asr.stop" })) { cancel("net.reconnecting"); return; }
    st.finalTimer = setTimeout(() => cancel("err.asr_timeout"), FINAL_TIMEOUT_MS);
  }

  function onFinal(m) {
    if (st.state !== "processing") return;
    reset();
    Net.emit("asr:text", { text: m.text || "" });
  }

  function onError(m) {
    if (!String(m.code || "").startsWith("asr_")) return;
    cancel(null, false);   // сервер уже отбросил запись, сообщение об ошибке показывает чат
  }

  function setStatus(status) {
    const m = status && status.models && status.models.asr;
    const value = m ? m.status : "absent";
    st.available = ["ready", "loading", "active"].includes(value) && !(m && m.enabled === false)
      && !!(navigator.mediaDevices && navigator.mediaDevices.getUserMedia && window.MediaRecorder);
    if (!st.available) cancel();
    render();
  }

  function init(boot) {
    el = { btn: $("btn-mic"), composer: $("composer"), panel: $("mic-panel"), wave: $("mic-wave"),
           timer: $("mic-timer"), cancel: $("mic-cancel") };
    st.min = boot.asr.min_record_sec;
    st.max = boot.asr.max_record_sec;
    el.btn.onclick = () => (st.state === "recording" ? stop() : start());
    el.cancel.onclick = () => cancel();
    document.addEventListener("keydown", (e) => {
      if (e.key === "Escape" && st.state === "recording") { e.preventDefault(); cancel(); }
    });
    Net.on("asr.final", onFinal);
    Net.on("error", onError);
    Net.on("ws:down", () => cancel());
    Net.on("status", setStatus);
    setStatus(boot.status);
  }

  return { init };
})();
