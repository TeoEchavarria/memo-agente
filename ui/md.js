/* Markdown seguro y pequeño para los textos del agente. Funcion pura (sin DOM): se prueba desde Python con node.
   Primero se escapa TODO el HTML; despues se convierte un subconjunto: titulos, negrita, cursiva, `codigo`, bloques de codigo, listas, citas,
   enlaces [text](https://...) y URLs sueltas. Solo http(s): nada de javascript: ni data:. */
"use strict";

function mdEsc(s) {
  return String(s == null ? "" : s).replace(/&/g, "&amp;").replace(/</g, "&lt;").replace(/>/g, "&gt;").replace(/"/g, "&quot;").replace(/'/g, "&#39;");
}

function mdInline(text) {
  const stashed = [];
  const stash = (html) => "\u0000" + (stashed.push(html) - 1) + "\u0000";
  let t = mdEsc(text);
  t = t.replace(/`([^`\n]+)`/g, (_, c) => stash("<code>" + c + "</code>"));
  t = t.replace(/\[([^\]\n]+)\]\((https?:\/\/[^\s)]+)\)/g, (_, a, u) => stash('<a href="' + u + '" target="_blank" rel="noopener noreferrer">' + a + "</a>"));
  t = t.replace(/(^|[\s(])(https?:\/\/[^\s<)]+[^\s<).,;:!?])/g, (_, pre, u) => pre + stash('<a href="' + u + '" target="_blank" rel="noopener noreferrer">' + u + "</a>"));
  t = t.replace(/\*\*([^*\n]+)\*\*/g, "<strong>$1</strong>").replace(/(^|[^*\w])\*([^*\n]+)\*(?!\w)/g, "$1<em>$2</em>");
  return t.replace(/\u0000(\d+)\u0000/g, (_, i) => stashed[Number(i)]);
}

function md(text) {
  const lines = String(text == null ? "" : text).replace(/\r\n?/g, "\n").split("\n");
  const out = [];
  let i = 0;
  const peek = (re) => i < lines.length && re.test(lines[i]);
  while (i < lines.length) {
    const l = lines[i];
    if (/^\s*```/.test(l)) {                                              // bloque de codigo
      const code_lines = [];
      i++;
      while (i < lines.length && !/^\s*```/.test(lines[i])) code_lines.push(lines[i++]);
      i++;
      out.push("<pre><code>" + mdEsc(code_lines.join("\n")) + "</code></pre>");
    } else if (!l.trim()) {
      i++;
    } else if (/^\s{0,3}#{1,6}\s+/.test(l)) {                            // titulo: siempre pequeño (es una etiqueta, no un titular de pagina)
      out.push('<h5 class="md-h">' + mdInline(l.replace(/^\s{0,3}#{1,6}\s+/, "").replace(/\s#+\s*$/, "")) + "</h5>");
      i++;
    } else if (/^\s*[-*+]\s+/.test(l)) {
      const li = [];
      while (peek(/^\s*[-*+]\s+/)) li.push("<li>" + mdInline(lines[i++].replace(/^\s*[-*+]\s+/, "")) + "</li>");
      out.push("<ul>" + li.join("") + "</ul>");
    } else if (/^\s*\d+[.)]\s+/.test(l)) {
      const li = [];
      while (peek(/^\s*\d+[.)]\s+/)) li.push("<li>" + mdInline(lines[i++].replace(/^\s*\d+[.)]\s+/, "")) + "</li>");
      out.push("<ol>" + li.join("") + "</ol>");
    } else if (/^\s*>\s?/.test(l)) {
      const q = [];
      while (peek(/^\s*>\s?/)) q.push(mdInline(lines[i++].replace(/^\s*>\s?/, "")));
      out.push("<blockquote>" + q.join("<br>") + "</blockquote>");
    } else {
      const p = [];
      while (i < lines.length && lines[i].trim() && !/^\s*(```|#{1,6}\s|[-*+]\s|\d+[.)]\s|>)/.test(lines[i])) p.push(mdInline(lines[i++]));
      out.push("<p>" + p.join("<br>") + "</p>");
    }
  }
  return out.join("");
}
