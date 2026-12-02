/* Старт приложения, вкладки, перевод интерфейса. Глобальный объект I18n. */
const I18n = (() => {
  let dict = {};
  function t(key, params) {
    const text = dict[key] ?? key;
    return params ? text.replace(/\{(\w+)\}/g, (m, name) => (name in params ? params[name] : m)) : text;
  }
  async function load(lang) {
    const resp = await fetch(`i18n/${lang}.json`);
    dict = await resp.json();
    document.documentElement.lang = lang;
    document.querySelectorAll("[data-i18n]").forEach((n) => { n.textContent = t(n.dataset.i18n); });
    document.querySelectorAll("[data-i18n-placeholder]").forEach((n) => { n.placeholder = t(n.dataset.i18nPlaceholder); });
    document.querySelectorAll("[data-i18n-title]").forEach((n) => { n.title = t(n.dataset.i18nTitle); });
  }
  return { t, load };
})();

(() => {
  const $ = (id) => document.getElementById(id);
  let firstConnect = true;

  function showTab(name) {
    document.querySelectorAll(".tab").forEach((b) => b.classList.toggle("active", b.dataset.tab === name));
    document.querySelectorAll(".view").forEach((v) => { v.hidden = v.id !== `view-${name}`; });
    $("sidebar").dataset.view = name;
  }

  function fail(key) {
    $("startup-text").textContent = I18n.t(key);
  }

  /* Язык для экранов ошибок, когда настройки недоступны: язык браузера, если есть перевод. */
  function fallbackLang() {
    const code = (navigator.language || "").slice(0, 2).toLowerCase();
    return ["ru", "en", "de", "fr", "bg", "es", "it"].includes(code) ? code : "ru";
  }

  async function start() {
    if (!Net.token) { await I18n.load(fallbackLang()); fail("start.no_token"); return; }
    let boot;
    try {
      boot = await Net.api("GET", "/api/bootstrap");
    } catch (err) { await I18n.load(fallbackLang()); fail("start.failed"); return; }
    await I18n.load(boot.settings.language);   // сразу язык пользователя, без промежуточного русского
    Net.setPingInterval(boot.ping_interval_sec);
    Settings.init(boot);
    Player.init(boot);
    Mic.init(boot);
    Chat.init(boot);
    document.querySelectorAll(".tab").forEach((b) => { b.onclick = () => showTab(b.dataset.tab); });
    $("btn-sidebar").onclick = () => $("sidebar").classList.toggle("open");

    Net.on("ws:up", () => {
      $("banner").hidden = true;
      if (firstConnect) {
        firstConnect = false;
        Startup.show(boot.status, () => { if (Settings.needsName()) Settings.askName(); });
      } else {
        Chat.resync();
      }
    });
    Net.on("ws:down", () => { if (!firstConnect) $("banner").hidden = false; });
    Net.on("session:expired", () => {
      $("banner").textContent = I18n.t("net.expired");
      $("banner").hidden = false;
      if (firstConnect) $("startup-text").textContent = I18n.t("net.expired");
    });
    Net.connect();
  }

  start();
})();
