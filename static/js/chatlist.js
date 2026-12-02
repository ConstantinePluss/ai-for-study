/* Список чатов в боковой панели: поиск, переименование, удаление. Глобальный объект ChatList. */
const ChatList = (() => {
  const t = (key, params) => I18n.t(key, params);
  let chats = [];
  let opts = null;
  let listEl = null;
  let searchEl = null;
  let timer = null;

  async function load() {
    try {
      const data = await Net.api("GET", `/api/chats?q=${encodeURIComponent(searchEl.value.trim())}`);
      chats = data.chats;
      render();
    } catch (err) { Net.logClient("warning", `chat list: ${err.message}`, "chatlist.js"); }
  }

  function toolButton(label, title, handler) {
    const btn = document.createElement("button");
    btn.textContent = label;
    btn.title = title;
    btn.onclick = (e) => { e.stopPropagation(); handler(); };
    return btn;
  }

  async function rename(chat) {
    const name = prompt(t("chats.rename_prompt"), chat.title);
    if (!name || !name.trim()) return;
    try { await Net.api("PATCH", `/api/chats/${chat.id}`, { title: name.trim() }); } catch (err) { return; }
    load();
  }

  async function remove(chat) {
    if (!confirm(t("chats.delete_confirm", { title: chat.title }))) return;
    try { await Net.api("DELETE", `/api/chats/${chat.id}`); } catch (err) { return; }
    if (chat.id === opts.getCurrent()) opts.onDeleted();
    load();
  }

  function render() {
    listEl.replaceChildren();
    if (!chats.length) {
      const li = document.createElement("li");
      li.className = "empty-note";
      li.textContent = t("chats.empty");
      listEl.append(li);
      return;
    }
    for (const chat of chats) {
      const li = document.createElement("li");
      li.className = "chat-item" + (chat.id === opts.getCurrent() ? " active" : "");
      const title = document.createElement("span");
      title.className = "title";
      title.textContent = chat.title;
      const tools = document.createElement("span");
      tools.className = "tools";
      tools.append(toolButton("✎", t("chats.rename"), () => rename(chat)),
                   toolButton("🗑", t("chats.delete"), () => remove(chat)));
      li.append(title, tools);
      li.onclick = () => { opts.onOpen(chat.id); document.getElementById("sidebar").classList.remove("open"); };
      listEl.append(li);
    }
  }

  function init(options) {
    opts = options;
    listEl = document.getElementById("chat-list");
    searchEl = document.getElementById("chat-search");
    searchEl.addEventListener("input", () => { clearTimeout(timer); timer = setTimeout(load, 250); });
  }

  return { init, load, render };
})();
