/* Сеть: REST с токеном, WebSocket с переподключением, простая шина событий. Глобальный объект Net. */
const Net = (() => {
  const token = new URLSearchParams(location.search).get("t") || "";
  const listeners = {};
  let ws = null;
  let pingTimer = null;
  let lastPong = 0;
  let retry = 0;
  let pingEvery = 5000;
  let lastTick = 0;
  let opened = false;   // текущая попытка подключения дошла до onopen
  let expired = false;  // сервер перезапущен: токен этой вкладки больше не действует

  function on(type, fn) { (listeners[type] ||= []).push(fn); }
  function emit(type, data) { (listeners[type] || []).forEach((fn) => fn(data)); }

  async function api(method, path, body) {
    const opts = { method, headers: { "X-Token": token } };
    if (body instanceof FormData) {
      opts.body = body;
    } else if (body !== undefined) {
      opts.headers["Content-Type"] = "application/json";
      opts.body = JSON.stringify(body);
    }
    const resp = await fetch(path, opts);
    if (!resp.ok) {
      let detail = "";
      try { detail = (await resp.json()).detail || ""; } catch (err) { /* тела нет */ }
      const error = new Error(detail || `HTTP ${resp.status}`);
      error.status = resp.status;
      throw error;
    }
    return resp.status === 204 ? null : resp.json();
  }

  function send(payload) {
    if (!ws || ws.readyState !== WebSocket.OPEN) return false;
    ws.send(JSON.stringify(payload));
    return true;
  }

  function sendBinary(data) {
    if (!ws || ws.readyState !== WebSocket.OPEN) return false;
    ws.send(data);
    return true;
  }

  function stopPing() { clearInterval(pingTimer); pingTimer = null; }

  function connect() {
    opened = false;
    ws = new WebSocket(`ws://${location.host}/ws?t=${encodeURIComponent(token)}`);
    ws.binaryType = "arraybuffer";
    ws.onopen = () => {
      retry = 0;
      opened = true;
      lastPong = lastTick = Date.now();
      send({ type: "client.hello", version: 1 });
      stopPing();
      pingTimer = setInterval(() => {
        const now = Date.now();
        // Фоновую вкладку браузер «усыпляет»: таймер срабатывает раз в минуту. Это не обрыв связи,
        // поэтому после паузы заново ждём pong, а не закрываем соединение.
        const throttled = now - lastTick > pingEvery * 2.5;
        lastTick = now;
        if (throttled) lastPong = now;
        else if (now - lastPong > pingEvery * 3) { ws.close(); return; }
        send({ type: "ping" });
      }, pingEvery);
      emit("ws:up");
    };
    ws.onmessage = (event) => {
      if (typeof event.data !== "string") { emit("ws:binary", event.data); return; }
      let msg;
      try { msg = JSON.parse(event.data); } catch (err) { return; }
      if (msg.type === "pong") { lastPong = Date.now(); return; }
      emit(msg.type, msg);
    };
    ws.onclose = () => {
      stopPing();
      emit("ws:down");
      reconnectLater();
    };
  }

  /* Если соединение не открылось, проверяем, не устарел ли токен (сервер перезапускали):
     в этом случае переподключаться бесполезно, и вкладка просит открыть приложение заново. */
  async function reconnectLater() {
    if (expired) return;
    if (!opened) {
      try {
        const resp = await fetch("/api/status", { headers: { "X-Token": token }, cache: "no-store" });
        if (resp.status === 401 || resp.status === 403) {
          expired = true;
          emit("session:expired");
          return;
        }
      } catch (err) { /* сервер недоступен: пробуем позже */ }
    }
    setTimeout(connect, Math.min(500 * 2 ** retry++, 10000));
  }

  function logClient(level, message, source) {
    api("POST", "/api/log", { level, message: String(message).slice(0, 900), source: source || "" })
      .catch(() => {});
  }

  window.addEventListener("error", (e) => logClient("error", e.message, `${e.filename}:${e.lineno}`));
  window.addEventListener("unhandledrejection", (e) => logClient("error", e.reason, "promise"));

  return {
    token, on, emit, api, send, sendBinary, connect, logClient,
    setPingInterval: (sec) => { pingEvery = sec * 1000; },
    uploadUrl: (id) => `/api/uploads/${id}?t=${encodeURIComponent(token)}`,
  };
})();
