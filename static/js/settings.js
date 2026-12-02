/* Настройки: имя, язык, голос и тембр озвучки, автоотправка, API-ключ, диагностика, выход.
   Окно знакомства (имя и язык) при первом запуске. Глобальный объект Settings. */
const Settings = (() => {
  const $ = (id) => document.getElementById(id);
  const t = (key, params) => I18n.t(key, params);
  let data = null;
  let languages = [];
  let tts = { voices: [], pitch_limit: 6 };
  let pitchTimer = null;

  function fillSelects() {
    $("set-language").replaceChildren(...languageOptions());
  }

  const LANG_NAMES = { ru: "Русский", en: "English", de: "Deutsch", fr: "Français", bg: "Български", es: "Español", it: "Italiano" };
  function languageOptions() {
    return languages.map((code) => new Option(LANG_NAMES[code] || code.toUpperCase(), code));
  }

  /* Язык по умолчанию для первого запуска: язык браузера, если поддерживается, иначе язык из настроек. */
  function guessLanguage() {
    const code = (navigator.language || "").slice(0, 2).toLowerCase();
    return languages.includes(code) ? code : data.language;
  }

  async function applyLanguage(lang) {
    await I18n.load(lang).catch(() => {});
    if ($("settings-dialog").open) { fillSelects(); fillVoiceSelects(); render(); }
  }

  function fillVoiceSelects() {
    $("set-voice-gender").replaceChildren(new Option(t("settings.gender_f"), "F"), new Option(t("settings.gender_m"), "M"));
    $("set-voice-number").replaceChildren(...Array.from({ length: 5 }, (_, i) => new Option(t("settings.voice_n", { n: i + 1 }), String(i + 1))));
    const pitch = $("set-pitch");
    pitch.min = -tts.pitch_limit;
    pitch.max = tts.pitch_limit;
  }

  function renderVoice() {
    const voice = tts.voices.includes(data.voice) ? data.voice : tts.voices[0];
    $("set-voice-gender").value = voice[0];
    $("set-voice-number").value = voice.slice(1);
    $("set-pitch").value = data.pitch;
    $("pitch-value").textContent = (data.pitch > 0 ? "+" : "") + Number(data.pitch).toFixed(1);
  }

  function welcomeText() {
    return data.name ? t("chat.welcome_name", { name: data.name }) : t("chat.welcome");
  }

  function refreshWelcome() {
    const node = document.querySelector("#messages .welcome");
    if (node) node.textContent = welcomeText();
  }

  function renderKey() {
    const key = data.api_key;
    $("key-status").textContent = key.managed ? t("settings.key_managed")
      : key.configured ? t("settings.key_ok") : t("settings.key_none");
    $("key-form").hidden = key.managed;
    $("key-delete").hidden = key.managed || !key.configured;
    $("key-test").disabled = !key.configured;
  }

  /* Управление озвучкой и распознаванием: загрузить, включить или отключить компонент. */
  const SPEECH = { tts: { flag: "tts_enabled", off: "settings.tts_off", on: "settings.tts_on" },
                   asr: { flag: "asr_enabled", off: "settings.asr_off", on: "settings.asr_on" } };
  let modelStatus = null;

  function renderModels() {
    for (const kind of ["tts", "asr"]) {
      const info = modelStatus && modelStatus.models[kind];
      const btn = $(`${kind}-btn`);
      const pbtn = $(`${kind}-path`);
      const text = $(`${kind}-state`);
      if (!info) { btn.hidden = true; pbtn.hidden = true; text.textContent = ""; continue; }
      const anyBusy = ["tts", "asr"].some((k) => ["downloading"].includes(modelStatus.models[k].status));
      pbtn.hidden = false;
      pbtn.textContent = t("settings.models_path");
      pbtn.disabled = info.status === "downloading";
      pbtn.onclick = () => pickPath(kind);
      btn.hidden = false;
      btn.disabled = false;
      const cfg = SPEECH[kind];
      const busy = ["downloading", "loading"].includes(info.status);
      const missing = ["absent", "broken", "error"].includes(info.status);
      if (busy) {
        text.textContent = t("settings.model_state_busy") + (info.message && info.status === "downloading" ? ` ${info.message}` : "");
        if (info.status === "downloading") {
          btn.textContent = t("settings.models_stop");
          btn.onclick = async () => {
            btn.disabled = true;
            try { Startup.apply(await Net.api("POST", `/api/models/${kind}/stop`)); } catch (err) { $("key-result").textContent = err.message; }
          };
        } else {
          btn.textContent = t("settings.models_busy");
          btn.disabled = true;
          btn.onclick = null;
        }
      } else if (missing && anyBusy) {          // одновременно качается только одна модель
        text.textContent = t("settings.model_state_absent");
        btn.textContent = t("settings.models_wait");
        btn.disabled = true;
        btn.onclick = null;
      } else if (missing) {
        text.textContent = t(info.status === "error" ? "settings.model_state_error" : "settings.model_state_absent");
        btn.textContent = t(info.partial ? "settings.models_resume" : "settings.models_download");
        btn.onclick = () => downloadModels(kind);
      } else {
        const on = data[cfg.flag] !== false;
        text.textContent = t(on ? "settings.model_state_ready" : "settings.model_state_off");
        btn.textContent = t(on ? cfg.off : cfg.on);
        btn.onclick = async () => {
          if (await save({ [cfg.flag]: !on })) Startup.refresh();
        };
      }
    }
  }

  /* Встроенный обзор папок: запасной вариант, если системное окно не открылось. */
  function browseFolder() {
    return new Promise((resolve) => {
      const dlg = document.createElement("dialog");
      dlg.className = "fs-dialog";
      const title = document.createElement("div");
      title.className = "fs-path";
      const list = document.createElement("ul");
      list.className = "fs-list";
      const row = document.createElement("div");
      row.className = "row";
      const up = document.createElement("button"), pick = document.createElement("button"), cancel = document.createElement("button");
      up.textContent = t("settings.fs_up");
      pick.textContent = t("settings.fs_select");
      pick.className = "primary";
      cancel.textContent = t("settings.fs_cancel");
      row.append(up, pick, cancel);
      dlg.append(title, list, row);
      document.body.append(dlg);
      let current = "", parent = null;
      const done = (value) => { dlg.close(); dlg.remove(); resolve(value); };
      async function load(path) {
        try {
          const res = await Net.api("GET", `/api/fs/list?path=${encodeURIComponent(path)}`);
          current = res.path; parent = res.parent;
          title.textContent = current || t("settings.fs_drives");
          list.replaceChildren(...res.dirs.map((d) => {
            const li = document.createElement("li");
            li.textContent = "📁 " + d.name;
            li.onclick = () => load(d.path);
            return li;
          }));
          up.disabled = parent === null;
          pick.disabled = !current;
        } catch (err) { title.textContent = err.message; }
      }
      up.onclick = () => load(parent || "");
      pick.onclick = () => done(current);
      cancel.onclick = () => done("");
      dlg.addEventListener("cancel", () => done(""));
      dlg.showModal();
      load("");
    });
  }

  async function pickPath(kind) {
    try {
      const res = await Net.api("POST", "/api/models/pick-folder");
      const path = res.unavailable ? await browseFolder() : res.path;
      if (!path) return;
      Startup.apply(await Net.api("POST", `/api/models/${kind}/path`, { path }));
      Startup.refresh();
    } catch (err) { $("key-result").textContent = err.message; }
  }

  async function downloadModels(kind) {
    try {
      data[SPEECH[kind].flag] = true;
      Startup.apply(await Net.api("POST", `/api/models/${kind}/download`));
      Startup.refresh();
    } catch (err) { $("key-result").textContent = err.message; }
  }

  function renderReasoning() {
    const on = data.reasoning_enabled;
    $("set-reasoning").checked = on;
    document.querySelectorAll("#set-effort button").forEach((btn) => {   // выключено: кнопки неактивны и без выделения
      const chosen = on && btn.dataset.effort === data.reasoning_effort;
      btn.disabled = !on;
      btn.classList.toggle("active", chosen);
      btn.setAttribute("aria-pressed", String(chosen));
    });
  }

  function render() {
    renderModels();
    renderReasoning();
    $("set-language").value = data.language;
    $("set-auto-send").checked = data.auto_send_asr;
    $("set-auto-speak").checked = data.auto_speak;
    if (document.activeElement !== $("set-name")) $("set-name").value = data.name;
    renderVoice();
    renderKey();
  }

  async function save(patch) {
    try {
      data = await Net.api("PUT", "/api/settings", patch);
      render();
      refreshWelcome();
      return true;
    } catch (err) { $("key-result").textContent = err.message; return false; }
  }

  function saveVoice() {
    save({ voice: `${$("set-voice-gender").value}${$("set-voice-number").value}` });
  }

  /* Окно знакомства при первом запуске: имя обязательно, закрыть без них нельзя (Esc блокируется). */
  function askName() {
    const dialog = $("name-dialog");
    const input = $("name-input");
    const lang = $("name-language");
    const error = $("name-error");
    lang.replaceChildren(...languageOptions());
    lang.value = data.name ? data.language : guessLanguage();
    lang.onchange = () => I18n.load(lang.value).catch(() => {});   // окно сразу переключается на выбранный язык
    if (lang.value !== data.language) I18n.load(lang.value).catch(() => {});
    input.value = data.name || "";
    error.textContent = "";
    dialog.oncancel = (e) => e.preventDefault();
    const submit = async () => {
      const name = input.value.trim();
      if (!name) { error.textContent = t("name.empty"); input.focus(); return; }
      if (await save({ name, language: lang.value })) { await I18n.load(lang.value).catch(() => {}); refreshWelcome(); dialog.close(); }
      else error.textContent = $("key-result").textContent;
    };
    $("name-save").onclick = submit;
    input.onkeydown = (e) => { if (e.key === "Enter") submit(); };
    if (!dialog.open) dialog.showModal();
    input.focus();
  }

  async function keyAction(action) {
    const result = $("key-result");
    result.textContent = "";
    try {
      if (action === "save") {
        const key = $("key-input").value.trim();
        if (!key) return;
        data.api_key = await Net.api("POST", "/api/settings/api-key", { key });
        $("key-input").value = "";
        result.textContent = t("settings.key_saved");
      } else if (action === "delete") {
        data.api_key = await Net.api("DELETE", "/api/settings/api-key");
        result.textContent = t("settings.key_deleted");
      } else {
        $("key-test").disabled = true;
        const res = await Net.api("POST", "/api/settings/api-key/test");
        result.textContent = res.ok ? t("settings.key_good") : res.message;
      }
    } catch (err) { result.textContent = err.message; }
    renderKey();
  }

  async function showDiagnostics() {
    try {
      const status = await Net.api("GET", "/api/status");
      const head = [`version: ${status.version}`, `connections: ${status.connections}`];
      const rows = Startup.rows(status).map((r) => `${r.name}: ${r.text}${r.detail ? `\n  ${r.detail}` : ""}`);
      $("diag").textContent = [...head, ...rows].join("\n");
    } catch (err) { $("diag").textContent = err.message; }
  }

  async function quit() {
    try { await Net.api("POST", "/api/shutdown"); } catch (err) { /* сервер уже закрывается */ }
    document.body.innerHTML = `<p style="margin:40vh auto;text-align:center">${t("closed")}</p>`;
  }

  function open() {
    Net.api("GET", "/api/status").then((s) => { modelStatus = s; renderModels(); }).catch(() => {});
    fillSelects();
    fillVoiceSelects();
    render();
    $("key-result").textContent = "";
    showDiagnostics();
    const dialog = $("settings-dialog");
    if (!dialog.open) dialog.showModal();
  }

  function init(boot) {
    data = boot.settings;
    languages = boot.languages;
    tts = boot.tts;
    $("btn-settings").onclick = open;
    $("settings-close").onclick = () => $("settings-dialog").close();
    $("set-language").onchange = async (e) => { if (await save({ language: e.target.value })) applyLanguage(e.target.value); };
    $("set-name").onchange = (e) => {
      const name = e.target.value.trim();
      if (name) save({ name }); else e.target.value = data.name;   // пустое имя не сохраняем
    };
    $("set-voice-gender").onchange = saveVoice;
    $("set-voice-number").onchange = saveVoice;
    $("set-pitch").oninput = (e) => {   // значение показываем сразу, на сервер отправляем после паузы
      $("pitch-value").textContent = (e.target.value > 0 ? "+" : "") + Number(e.target.value).toFixed(1);
      clearTimeout(pitchTimer);
      pitchTimer = setTimeout(() => save({ pitch: Number(e.target.value) }), 300);
    };
    $("pitch-reset").onclick = () => save({ pitch: tts.default_pitch });
    $("set-reasoning").onchange = (e) => save({ reasoning_enabled: e.target.checked });
    document.querySelectorAll("#set-effort button").forEach((btn) => {
      btn.onclick = () => save({ reasoning_effort: btn.dataset.effort });
    });
    $("set-auto-send").onchange = (e) => save({ auto_send_asr: e.target.checked });
    $("set-auto-speak").onchange = (e) => save({ auto_speak: e.target.checked });
    $("key-save").onclick = () => keyAction("save");
    $("key-delete").onclick = () => keyAction("delete");
    $("key-test").onclick = () => keyAction("test");
    $("btn-logs").onclick = () => Net.api("POST", "/api/open-logs").catch(() => {});
    $("btn-quit").onclick = quit;
    modelStatus = boot.status;
    Net.on("status", (s) => { modelStatus = s; if ($("settings-dialog").open) renderModels(); });
  }

  return { init, open, askName, welcomeText, needsName: () => !data.name, autoSend: () => data.auto_send_asr };
})();
