/* Чат: список чатов, сообщения, потоковые блоки, кнопки диалога, вложения. Глобальный объект Chat. */
const Chat = (() => {
  const $ = (id) => document.getElementById(id);
  const t = (key, params) => I18n.t(key, params);
  const state = { current: null, awaiting: "none", plan: null, vision: false,
                  attachments: [], mode: "learn", busy: new Set(), blocks: {}, stick: true, sending: false };
  let el = {};
  let statusEl = null;   // пузырь «ИИ думает»: анимация и подпись, пока сервер работает

  // ---------- вспомогательное ----------

  function scrollDown(force) {
    if (force || state.stick) el.messages.scrollTop = el.messages.scrollHeight;
  }

  function onScroll() {
    const m = el.messages;
    state.stick = m.scrollHeight - m.scrollTop - m.clientHeight < 80;
    el.toBottom.hidden = state.stick;
  }

  function isBusy() { return state.current !== null && state.busy.has(state.current); }

  function clearMessages(withWelcome) {
    el.messages.replaceChildren();
    statusEl = null;
    state.blocks = {};
    SpeakBar.clear();
    if (withWelcome) {
      const w = document.createElement("div");
      w.className = "welcome";
      w.textContent = Settings.welcomeText();
      el.messages.append(w);
    }
  }

  function addNote(kind, text) {
    const div = document.createElement("div");
    div.className = `msg ${kind}`;
    div.textContent = text;
    el.messages.append(div);
    scrollDown();
    return div;
  }

  /* Статус ожидания: три прыгающие точки и подпись. key — ключ перевода status.* */
  function showStatus(key) {
    if (!statusEl) {
      statusEl = document.createElement("div");
      statusEl.className = "msg status";
      statusEl.setAttribute("role", "status");
      const dots = document.createElement("span");
      dots.className = "dots";
      dots.append(document.createElement("i"), document.createElement("i"), document.createElement("i"));
      const label = document.createElement("span");
      label.className = "label";
      statusEl.append(dots, label);
    }
    statusEl.querySelector(".label").textContent = t(key);
    el.messages.querySelector(".welcome")?.remove();
    el.messages.append(statusEl);   // append переносит пузырь в конец, если он уже в ленте
    scrollDown();
  }

  function hideStatus() {
    statusEl?.remove();
    statusEl = null;
  }

  function addUser(msg) {
    const div = document.createElement("div");
    div.className = "msg user";
    for (const id of msg.attachments || []) {
      const holder = document.createElement("div");
      holder.className = "att-holder";
      div.append(holder);
      Net.api("GET", `/api/uploads/${id}/info`).then((info) => {
        if (info.kind === "image") {
          const img = document.createElement("img");
          img.className = "shot";
          img.src = Net.uploadUrl(id);
          img.alt = "";
          holder.append(img);
        } else holder.append(fileCard(info));
      }).catch(() => holder.remove());
    }
    div.append(document.createTextNode(msg.text || ""));
    el.messages.append(div);
  }

  function createAssistant(kind) {
    const div = document.createElement("div");
    div.className = "msg assistant" + (kind === "task" ? " task" : "");
    const body = document.createElement("div");
    body.className = "md";
    div.append(body);
    el.messages.append(div);
    return { div, body, raw: "", queued: false };
  }

  function renderBlock(block) {
    block.queued = false;
    block.div.classList.remove("waiting");
    block.body.innerHTML = Md.render(block.raw);
    scrollDown();
  }

  function addSaved(msg) {
    if (msg.service) return;
    if (msg.role === "user") { addUser(msg); return; }
    const block = createAssistant(msg.kind);
    block.raw = msg.text || "";
    block.body.innerHTML = Md.render(block.raw);
    if (msg.interrupted) {
      const note = document.createElement("div");
      note.className = "interrupted";
      note.textContent = t("chat.interrupted");
      block.div.append(note);
    }
    SpeakBar.add(block, msg.id);
  }

  // ---------- план, кнопки, поле ввода ----------

  function renderPlan() {
    const plan = state.plan;
    el.plan.hidden = !plan;
    if (!plan) return;
    const steps = plan.steps.map((s) => (typeof s === "string" ? s : s.title));
    const done = plan.done || 0;
    const details = document.createElement("details");
    details.open = !!el.plan.querySelector("details")?.open;   // раскрытость сохраняется при обновлении плана
    const summary = document.createElement("summary");
    summary.textContent = `${t("chat.plan")}: ${Math.min(done, steps.length)}/${steps.length}`;
    const list = document.createElement("ol");
    steps.forEach((title, i) => {
      const li = document.createElement("li");
      li.textContent = title;
      if (i < done) li.className = "done";
      else if (plan.closed) li.className = "skipped";
      else if (i === done) li.className = "current";
      list.append(li);
    });
    details.append(summary, list);
    el.plan.replaceChildren(details);
  }

  function addAction(labelKey, handler) {
    const btn = document.createElement("button");
    btn.textContent = t(labelKey);
    btn.onclick = handler;
    el.actions.append(btn);
    return btn;
  }

  function renderControls() {
    const busy = isBusy();
    el.send.hidden = busy;
    el.stop.hidden = !busy;
    el.actions.replaceChildren();
    const a = state.awaiting;
    if (!busy && (a === "next" || a === "question")) {
      addAction("chat.next_yes", () => requestNext()).classList.add("primary");
      if (a === "next") addAction("chat.next_no", () => requestQuestion());
      addAction("chat.next_done", () => requestFinish());
    }
    el.actions.hidden = !el.actions.children.length;
    const key = state.mode === "chat" ? "chat.placeholder_chat" : a === "answer" ? "chat.placeholder_answer" : a === "question" ? "chat.placeholder_question"
      : "chat.placeholder";
    el.input.placeholder = t(key);
  }

  function setMode(mode) {
    state.mode = mode === "chat" ? "chat" : "learn";
    document.querySelectorAll("#mode-switch button").forEach((b) => b.classList.toggle("active", b.dataset.mode === state.mode));
    renderControls();
  }

  function setAwaiting(value) {
    state.awaiting = value || "none";
    renderControls();
  }

  async function refreshPlan() {
    if (!state.current) return;
    try {
      const chat = await Net.api("GET", `/api/chats/${state.current}`);
      state.plan = chat.plan;
      renderPlan();
    } catch (err) { /* не критично */ }
  }

  // ---------- действия ----------

  function sendWs(payload) {
    if (!Net.send(payload)) {
      addNote("error", t("net.reconnecting"));
      return false;
    }
    return true;
  }

  function requestNext() {
    if (!state.current) return;
    Player.stop();   // до отправки: иначе запоздавший tts.stop убьёт озвучку нового блока
    if (!sendWs({ type: "chat.next", chat_id: state.current })) return;
    state.busy.add(state.current);
    state.sending = true;
    state.stick = true;
    renderControls();
    showStatus("status.write");
  }

  function requestFinish() {
    if (!state.current) return;
    sendWs({ type: "chat.finish", chat_id: state.current });
  }

  function requestQuestion() {
    sendWs({ type: "chat.question_mode", chat_id: state.current });
    el.input.focus();
  }

  async function sendText() {
    const text = el.input.value.trim();
    const ids = state.attachments.map((a) => a.id);
    if ((!text && !ids.length) || isBusy()) return;
    if (!state.current) {
      try {
        const chat = await Net.api("POST", "/api/chats", {});
        setCurrent(chat.id);
        clearMessages(false);
        await ChatList.load();
      } catch (err) { addNote("error", err.message); return; }
    }
    Player.stop();   // до отправки: иначе запоздавший tts.stop убьёт озвучку нового блока
    if (!sendWs({ type: "chat.send", chat_id: state.current, text, attachments: ids, mode: state.mode })) return;
    state.busy.add(state.current);
    state.sending = true;
    el.input.value = "";
    state.attachments = [];
    renderAttachments();
    autosize();
    state.stick = true;
    renderControls();
    showStatus("status.think");
  }

  function autosize() {
    el.input.style.height = "auto";
    el.input.style.height = `${Math.min(el.input.scrollHeight, 160)}px`;
  }

  // ---------- вложения ----------

  const FILE_ICONS = { pdf: "PDF", docx: "DOC", txt: "TXT" };

  function fileSize(n) {
    return n < 1024 * 1024 ? `${Math.max(1, Math.round(n / 1024))} КБ` : `${(n / 1024 / 1024).toFixed(1)} МБ`;
  }

  function fileCard(info) {
    const card = document.createElement("a");
    card.className = `file-card ${info.kind}`;
    card.href = Net.uploadUrl(info.id);
    card.target = "_blank";
    card.rel = "noopener";
    const icon = document.createElement("span");
    icon.className = "file-icon";
    icon.textContent = FILE_ICONS[info.kind] || "FILE";
    const text = document.createElement("span");
    text.className = "file-meta";
    const name = document.createElement("span");
    name.className = "file-name";
    name.textContent = info.name;
    name.title = info.name;
    const size = document.createElement("span");
    size.className = "file-size";
    size.textContent = fileSize(info.size);
    text.append(name, size);
    card.append(icon, text);
    return card;
  }

  function renderAttachments() {
    el.attachList.replaceChildren();
    state.attachments.forEach((item, index) => {
      const chip = document.createElement("div");
      chip.className = item.kind && item.kind !== "image" ? "chip chip-file" : "chip";
      let preview;
      if (item.kind && item.kind !== "image") preview = fileCard(item);
      else {
        preview = document.createElement("img");
        preview.src = Net.uploadUrl(item.id);
        preview.alt = "";
      }
      const del = document.createElement("button");
      del.textContent = "✕";
      del.onclick = () => {
        Net.api("DELETE", `/api/uploads/${item.id}`).catch(() => {});
        state.attachments.splice(index, 1);
        renderAttachments();
      };
      chip.append(preview, del);
      el.attachList.append(chip);
    });
  }

  async function addFiles(files) {
    for (const file of files) {
      if (state.attachments.length >= 5) break;
      const form = new FormData();
      form.append("file", file, file.name || "image.png");
      try {
        state.attachments.push(await Net.api("POST", "/api/uploads", form));
        renderAttachments();
      } catch (err) { addNote("error", `${t("err.upload")}: ${err.message}`); }
    }
  }

  async function onFilePicked() {
    const files = [...el.fileInput.files];
    el.fileInput.value = "";
    await addFiles(files);
  }

  const OK_FILE = /\.(pdf|docx|txt|png|jpe?g|webp)$/i;

  function onPaste(e) {
    const files = [...(e.clipboardData?.files || [])].filter((f) => f.type.startsWith("image/") || OK_FILE.test(f.name));
    if (!files.length) return;
    e.preventDefault();
    addFiles(files);
  }

  function onDrop(e) {
    const files = [...(e.dataTransfer?.files || [])].filter((f) => f.type.startsWith("image/") || OK_FILE.test(f.name));
    if (!files.length) return;
    e.preventDefault();
    addFiles(files);
  }

  function setCurrent(id) {
    state.current = id;
    Player.setChat(id);
  }

  function newChat() {
    Player.stop();
    setCurrent(null);
    state.plan = null;
    clearMessages(true);
    renderPlan();
    setAwaiting("none");
    ChatList.render();
    el.input.focus();   // режим (по умолчанию обучение) для нового чата не сбрасываем: выбор пользователя
  }

  async function openChat(id) {
    let chat;
    try { chat = await Net.api("GET", `/api/chats/${id}`); } catch (err) { addNote("error", err.message); return; }
    Player.stop();
    setCurrent(id);
    state.plan = chat.plan;
    clearMessages(!chat.messages.length);
    chat.messages.forEach(addSaved);
    state.stick = true;
    scrollDown(true);
    renderPlan();
    setMode(chat.mode || "learn");
    setAwaiting(chat.awaiting);
    ChatList.render();
    if (state.busy.has(id)) showStatus("status.think");
  }

  // ---------- события сервера ----------

  function forCurrent(handler) {
    return (msg) => { if (msg.chat_id === state.current) handler(msg); };
  }

  function bind() {
    Net.on("chat.message", forCurrent((m) => {
      state.sending = false;
      el.messages.querySelector(".welcome")?.remove();
      addUser(m.message);
      if (statusEl) el.messages.append(statusEl);   // сообщение ученика выше статуса
      scrollDown(true);
    }));
    Net.on("chat.status", forCurrent((m) => {
      state.sending = false;
      if (state.busy.has(m.chat_id)) showStatus(`status.${m.phase}`);
    }));
    Net.on("chat.plan", forCurrent((m) => {
      state.plan = { mode: m.mode, steps: m.steps, done: m.done, closed: !!m.closed };
      renderPlan();
      if (m.updated) addNote("note", t("chat.plan_updated"));
    }));
    Net.on("block.start", forCurrent((m) => {
      state.sending = false;
      hideStatus();
      el.messages.querySelector(".welcome")?.remove();
      const block = createAssistant(m.kind);
      block.div.classList.add("streaming", "waiting");
      state.blocks[m.block_id] = block;
      scrollDown();
    }));
    Net.on("block.type", forCurrent((m) => {
      state.blocks[m.block_id]?.div.classList.toggle("task", m.value === "task");
    }));
    Net.on("block.show_delta", forCurrent((m) => {
      const block = state.blocks[m.block_id];
      if (!block) return;
      block.raw += m.text;
      if (!block.queued) { block.queued = true; requestAnimationFrame(() => renderBlock(block)); }
    }));
    Net.on("block.end", forCurrent((m) => {
      const block = state.blocks[m.block_id];
      if (block) {
        renderBlock(block);
        block.div.classList.remove("streaming");
        if (m.interrupted) {
          const note = document.createElement("div");
          note.className = "interrupted";
          note.textContent = t("chat.interrupted");
          block.div.append(note);
        }
        SpeakBar.add(block, m.block_id);
      }
      if (m.finished) addNote("note", t("chat.finished"));
      setAwaiting(m.awaiting);
    }));
    const finishTurn = (m) => {
      state.busy.delete(m.chat_id);
      state.sending = false;
      if (m.chat_id === state.current) {
        hideStatus();
        for (const block of Object.values(state.blocks)) {
          block.div.classList.remove("waiting");
          if (!block.raw) block.div.remove();   // ход оборвался ошибкой до первого слова: пустой пузырь не оставляем
        }
      }
      for (const block of Object.values(state.blocks)) block.div.classList.remove("streaming");
      if (m.chat_id === state.current) { setAwaiting(m.awaiting); refreshPlan(); }
      ChatList.load();
    };
    Net.on("chat.state", finishTurn);
    Net.on("chat.stopped", finishTurn);
    Net.on("chat.closed", forCurrent(() => addNote("note", t("chat.closed"))));
    Net.on("chat.title", () => ChatList.load());
    Net.on("error", (m) => {
      if (m.chat_id && m.chat_id !== state.current) return;
      if (state.sending && m.code === "bad_message") {
        // сервер отклонил только что отправленное сообщение: ход не начался, снимаем «занято»
        state.sending = false;
        if (state.current) state.busy.delete(state.current);
        hideStatus();
        renderControls();
      }
      const note = addNote("error", m.message);
      if (["no_key", "auth", "no_model"].includes(m.code)) {
        const btn = document.createElement("button");
        btn.textContent = t("err.open_settings");
        btn.onclick = () => Settings.open();
        note.append(document.createElement("br"), btn);
      }
    });
    Net.on("ws:down", () => { state.busy.clear(); state.sending = false; hideStatus(); renderControls(); });
    Net.on("player:available", markTts);
    Net.on("asr:text", onAsrText);
    Net.on("mic:error", (m) => addNote("error", t(m.key)));
  }

  /* Распознанная речь попадает в поле ввода; при автоотправке уходит через 500 мс, если текст не менялся. */
  function onAsrText(m) {
    const text = m.text.trim();
    if (!text) { addNote("error", t("err.asr_empty")); return; }
    const typed = el.input.value.trim();
    el.input.value = typed ? `${typed} ${text}` : text;
    autosize();
    el.input.focus();
    if (!Settings.autoSend()) return;
    const sent = el.input.value;
    setTimeout(() => { if (el.input.value === sent) sendText(); }, 500);
  }

  function markTts() {
    el.messages.classList.toggle("no-tts", !Player.isAvailable());
  }

  // ---------- запуск ----------

  function init(boot) {
    el = { messages: $("messages"), plan: $("plan-bar"), actions: $("actions"), input: $("input"),
           send: $("btn-send"), stop: $("btn-stop"), toBottom: $("btn-bottom"), attachList: $("attach-list"), fileInput: $("file-input"),
           attach: $("btn-attach") };
    state.vision = boot.vision_enabled;
    el.attach.hidden = false;
    el.messages.addEventListener("scroll", onScroll);
    el.toBottom.onclick = () => { state.stick = true; scrollDown(true); onScroll(); };
    el.send.onclick = sendText;
    el.stop.onclick = () => { Player.stop(); sendWs({ type: "chat.stop", chat_id: state.current }); };
    el.input.addEventListener("input", autosize);
    el.input.addEventListener("keydown", (e) => {
      if (e.key === "Enter" && !e.shiftKey && !e.isComposing) { e.preventDefault(); sendText(); }
    });
    el.attach.onclick = () => el.fileInput.click();
    el.fileInput.onchange = onFilePicked;
    el.input.addEventListener("paste", onPaste);
    document.addEventListener("dragover", (e) => { if (e.dataTransfer?.types?.includes("Files")) e.preventDefault(); });
    document.addEventListener("drop", onDrop);
    $("btn-new-chat").onclick = () => { newChat(); setMode("learn"); };   // новый чат всегда начинается с обучения
    document.querySelectorAll("#mode-switch button").forEach((b) => { b.onclick = () => setMode(b.dataset.mode); });
    ChatList.init({ getCurrent: () => state.current, onOpen: openChat, onDeleted: newChat });
    SpeakBar.init(() => state.current);
    bind();
    markTts();
    newChat();
    ChatList.load();
  }

  function resync() {
    ChatList.load();
    if (state.current) openChat(state.current);
  }

  return { init, resync, newChat };
})();
