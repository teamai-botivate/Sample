// Chat text helpers. Even if the model sends markdown, it is shown formatted (bold, lists, line breaks) and read aloud without symbols.
window.AR = (() => {
  const esc = (s) => String(s ?? "").replace(/[&<>"]/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;" }[c]));

  function md(raw) {
    const lines = esc(raw).split("\n");
    let html = "", list = null;
    const close = () => { if (list) { html += `</${list}>`; list = null; } };
    for (const line of lines) {
      const num = line.match(/^\s*\d+[.)]\s+(.*)$/);
      const dash = line.match(/^\s*[-*•]\s+(.*)$/);
      const item = num ? ["ol", num[1]] : dash ? ["ul", dash[1]] : null;
      if (item) {
        if (list !== item[0]) { close(); html += `<${item[0]}>`; list = item[0]; }
        html += `<li>${item[1]}</li>`;
      } else {
        close();
        const afterList = html.endsWith("</ol>") || html.endsWith("</ul>");
        html += (html && !afterList ? "<br>" : "") + line;
      }
    }
    close();
    return html
      .replace(/\*\*(.+?)\*\*/g, "<strong>$1</strong>")
      .replace(/(^|[^*])\*([^*\s][^*]*?)\*/g, "$1<em>$2</em>")
      .replace(/`([^`]+)`/g, "<code>$1</code>")
      .replace(/^#+\s*/gm, "");
  }

  // what is read aloud: no symbols
  const plain = (t) => String(t || "").replace(/[*#`_]+/g, "").replace(/^\s*[-•]\s+/gm, "").replace(/\s+/g, " ").trim();

  // a streamed reply arrives sentence by sentence; a sentence that ends with a newline starts a new line in the bubble
  function addPart(bubbleEl, text) {
    const endsNl = text.endsWith("\n");
    const clean = text.replace(/\s+$/, "");
    const raw = bubbleEl.dataset.raw || "";
    bubbleEl.dataset.raw = raw ? raw + (bubbleEl.dataset.nl ? "\n" : " ") + clean : clean;
    bubbleEl.dataset.nl = endsNl ? "1" : "";
    bubbleEl.innerHTML = md(bubbleEl.dataset.raw);
  }

  return { md, plain, addPart };
})();
