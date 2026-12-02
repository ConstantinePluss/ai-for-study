/* Кнопки озвучки под блоком ИИ: 🔊 озвучить/остановить, ⏸ пауза/продолжить, ↻ сначала. Глобальный объект SpeakBar. */
const SpeakBar = (() => {
  const t = (key) => I18n.t(key);
  const bars = new Map();
  let currentChat = () => null;

  function button(icon, titleKey) {
    const btn = document.createElement("button");
    btn.className = "speak-btn";
    btn.textContent = icon;
    btn.title = t(titleKey);
    return btn;
  }

  function refresh() {
    const cur = Player.current();
    for (const [id, bar] of bars) {
      const active = cur.state !== "idle" && cur.block_id === id;
      const resumable = active && (cur.state === "paused" || cur.state === "blocked");
      bar.play.classList.toggle("active", active);
      bar.play.textContent = active ? "⏹" : "🔊";
      bar.play.title = t(active ? "speak.stop" : "speak.play");
      bar.pause.disabled = !active;
      bar.pause.textContent = resumable ? "▶" : "⏸";
      bar.pause.title = t(resumable ? "speak.resume" : "speak.pause");
      bar.pause.classList.toggle("attention", active && cur.state === "blocked");
    }
  }

  /* Добавляет панель под блок; block = { div }, blockId = id сообщения в истории. */
  function add(block, blockId) {
    if (!blockId || block.div.querySelector(".speak-bar")) return;
    const bar = document.createElement("div");
    bar.className = "speak-bar";
    const play = button("🔊", "speak.play");
    const pause = button("⏸", "speak.pause");
    const again = button("↻", "speak.again");
    play.onclick = () => {
      const cur = Player.current();
      if (cur.state !== "idle" && cur.block_id === blockId) Player.stop();
      else Player.play(currentChat(), blockId);
    };
    pause.onclick = () => Player.togglePause();
    again.onclick = () => Player.play(currentChat(), blockId);
    bar.append(play, pause, again);
    block.div.append(bar);
    bars.set(blockId, { play, pause });
    refresh();
  }

  function init(getChat) {
    currentChat = getChat;
    Net.on("player:state", refresh);
  }

  return { init, add, clear: () => bars.clear() };
})();
