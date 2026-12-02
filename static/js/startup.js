/* Экран запуска: статус компонентов, повторная проверка, кнопка «Начать». Глобальный объект Startup. */
const Startup = (() => {
  const $ = (id) => document.getElementById(id);
  const t = (key, params) => I18n.t(key, params);

  function llmRow(llm) {
    if (!llm.model) return { name: t("model.llm"), status: "absent", text: t("llm.no_model") };
    if (!llm.key) return { name: t("model.llm"), status: "absent", text: t("llm.no_key") };
    return { name: t("model.llm"), status: "ready", text: t("llm.ok") };
  }

  /* Единый список строк для экрана запуска и диагностики. */
  function rows(status) {
    const list = ["asr", "tts"].map((kind) => {
      const m = status.models[kind];
      const off = m.enabled === false;
      return { kind, name: t(`model.${kind}`), status: m.status, text: off ? t("status.disabled") : t(`status.${m.status}`),
               detail: off ? "" : m.message,
               download: m.download, partial: m.partial };
    });
    list.push(llmRow(status.llm));
    return list;
  }

  const BUSY = ["downloading", "loading"];
  let timer = null;

  /* Пока идёт загрузка или подготовка моделей, обновляем статусы раз в секунду (и после «Начать»:
     кнопки микрофона и озвучки включаются по событию status). */
  function watch(status) {
    const busy = ["asr", "tts"].some((k) => BUSY.includes(status.models[k].status));
    if (busy && !timer) timer = setInterval(poll, 1000);
    if (!busy && timer) { clearInterval(timer); timer = null; }
  }

  async function poll() {
    try { render(await Net.api("GET", "/api/status")); } catch (err) { /* связь вернётся: ждём следующего раза */ }
  }

  function progressBar(download) {
    const bar = document.createElement("progress");
    bar.max = 100;
    if (download.phase === "downloading" && download.total) bar.value = Math.round(download.done * 100 / download.total);
    return bar;
  }

  function render(status) {
    Net.emit("status", status);
    const ul = $("model-status");
    ul.replaceChildren();
    const anyDownloading = ["asr", "tts"].some((k) => status.models[k].status === "downloading");
    for (const row of rows(status)) {
      const li = document.createElement("li");
      const name = document.createElement("span");
      name.textContent = row.name;
      const st = document.createElement("span");
      st.className = `st ${row.status}`;
      st.textContent = row.text;
      li.append(name, st);
      if (row.download) li.append(progressBar(row.download));
      if (row.kind && row.status === "downloading") {
        const stop = document.createElement("button");
        stop.className = "dl-btn";
        stop.textContent = t("settings.models_stop");
        stop.onclick = () => stopDownload(row.kind, stop);
        li.append(stop);
      }
      if (row.kind && ["absent", "broken"].includes(row.status) && row.text !== t("status.disabled")) {
        const btn = document.createElement("button");
        btn.className = "dl-btn";
        if (anyDownloading) { btn.textContent = t("settings.models_wait"); btn.disabled = true; }
        else { btn.textContent = t(row.partial ? "settings.models_resume" : "settings.models_download"); btn.onclick = () => download(row.kind, btn); }
        li.append(btn);
      }
      if (row.detail) {
        const detail = document.createElement("span");
        detail.className = "detail";
        detail.textContent = row.detail;
        li.append(detail);
      }
      ul.append(li);
    }
    ul.hidden = false;
    const speechOk = ["asr", "tts"].every((k) => ["ready", "loading", "active"].includes(status.models[k].status));
    $("voice-note").hidden = speechOk;
    watch(status);
  }

  async function stopDownload(kind, btn) {
    btn.disabled = true;
    try { render(await Net.api("POST", `/api/models/${kind}/stop`)); } catch (err) { $("startup-text").textContent = err.message; }
  }

  async function download(kind, btn) {
    btn.disabled = true;
    try { render(await Net.api("POST", `/api/models/${kind}/download`)); } catch (err) { $("startup-text").textContent = err.message; }
  }

  async function recheck() {
    $("btn-recheck").disabled = true;
    try { render(await Net.api("POST", "/api/models/recheck")); } catch (err) { $("startup-text").textContent = err.message; }
    $("btn-recheck").disabled = false;
  }

  /* Показывает проверку компонентов и ждёт нажатия «Начать» (оно же разблокирует звук). */
  function show(status, onBegin) {
    $("startup-text").textContent = t("start.title");
    render(status);
    $("btn-recheck").hidden = true;
    $("btn-begin").hidden = false;
    $("btn-recheck").onclick = recheck;
    $("btn-begin").onclick = () => {
      $("startup").hidden = true;
      Net.emit("user:start");
      onBegin();
    };
    $("btn-begin").focus();
  }

  return { show, rows, apply: render, refresh: poll };
})();
