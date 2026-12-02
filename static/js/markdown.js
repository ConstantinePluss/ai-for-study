/* Markdown -> безопасный HTML: marked, DOMPurify, формулы KaTeX. Глобальный объект Md. */
const Md = (() => {
  const MATH_RE = /\$\$([\s\S]+?)\$\$|\\\[([\s\S]+?)\\\]|\\\(([\s\S]+?)\\\)|(?<![\\$])\$(?!\s)([^$\n]+?)(?<!\s)\$(?!\d)/g;

  function escapeHtml(text) {
    return text.replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));
  }

  if (typeof DOMPurify !== "undefined") {
    DOMPurify.addHook("afterSanitizeAttributes", (node) => {
      if (node.tagName === "A") {
        node.setAttribute("target", "_blank");
        node.setAttribute("rel", "noopener noreferrer");
      }
      if (node.tagName === "IMG") {
        const src = node.getAttribute("src") || "";
        if (!/^(data:image\/|\/)/.test(src)) node.remove();  // внешние картинки не грузим
      }
    });
  }

  function renderMath(tex, display) {
    try {
      return katex.renderToString(tex, { displayMode: display, throwOnError: false });
    } catch (err) {
      return `<code>${escapeHtml(tex)}</code>`;
    }
  }

  function render(source) {
    if (typeof marked === "undefined" || typeof DOMPurify === "undefined") {
      return `<p style="white-space:pre-wrap">${escapeHtml(source)}</p>`;
    }
    const maths = [];
    const text = source.replace(MATH_RE, (m, a, b, c, d) => {
      const display = a !== undefined || b !== undefined;
      maths.push({ tex: (a ?? b ?? c ?? d).trim(), display });
      return `zzmath${maths.length - 1}zz`;
    });
    const html = DOMPurify.sanitize(marked.parse(text, { gfm: true, breaks: true }));
    if (typeof katex === "undefined") return html;
    return html.replace(/zzmath(\d+)zz/g, (m, i) => {
      const item = maths[Number(i)];
      return item ? renderMath(item.tex, item.display) : m;
    });
  }

  return { render, escapeHtml };
})();
