/* ==========================================================================
   Syntax highlighting for the sheet language.

   Rendered as a <pre> underneath a transparent <textarea>, so the editor
   keeps native text editing — selection, undo, IME, accessibility — while
   showing colour. The tokeniser mirrors the Python one closely enough to be
   useful and is deliberately forgiving: a half-typed line should still look
   reasonable rather than flashing red at every keystroke.
   ========================================================================== */
"use strict";

const HL = (() => {
  const KEYWORDS = /^(assert|derate|sweep)\b/;
  const INLINE_KW = /\b(in|of|as|from|to|steps)\b/g;
  const TAG_KEYS = /\b(src|ref|cond|lot|part|dielectric|case|class|pmax|vmax|imax|tjmax|tmax|absmax|prated|vrated|irated|trated|isat|vgsmax|vdsmax)\b/g;
  const NUM = /(?<![A-Za-z_0-9.])(\d+\.?\d*(?:[eE][+-]?\d+)?|\.\d+)/g;
  const UNIT = /(?<=\d\s?)([A-Za-zµμ°Ω]+(?:\^-?\d+)?(?:[*/][A-Za-zµμ°Ω]+(?:\^-?\d+)?)*)/g;
  const TOL = /(\+-|±|\+\/-)\s*[\d.]+\s*%?|~(?:normal|uniform|triangular|gauss)|\.\./g;
  const STR = /"[^"]*"/g;
  const FN = /\b([a-z_][a-z_0-9]*)\s*(?=\()/g;

  const esc = s => s.replace(/[&<>]/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;"}[c]));

  /* Token spans are collected as [start, end, class] and painted in one pass,
     so overlapping matches never produce nested broken markup. */
  function paint(line) {
    if (!line.trim()) return "";
    const t = line.trimStart();
    if (t.startsWith("#")) return `<span class="tk-comment">${esc(line)}</span>`;
    if (t.startsWith(">")) return `<span class="tk-prose">${esc(line)}</span>`;
    if (t.startsWith("@")) {
      const m = line.match(/^(\s*@[A-Za-z_]+)(.*)$/);
      if (m) return `<span class="tk-meta">${esc(m[1])}</span>` +
                    `<span class="tk-str">${esc(m[2])}</span>`;
    }

    const marks = new Array(line.length).fill(null);
    const put = (a, b, cls) => {
      for (let i = a; i < b && i < line.length; i++)
        if (marks[i] === null) marks[i] = cls;
    };
    const scan = (re, cls, group) => {
      re.lastIndex = 0;
      let m;
      while ((m = re.exec(line)) !== null) {
        const g = group ? m[group] : m[0];
        const at = group ? m.index + m[0].indexOf(g) : m.index;
        put(at, at + g.length, cls);
        if (m.index === re.lastIndex) re.lastIndex++;
      }
    };

    scan(STR, "tk-str");
    const kw = line.match(KEYWORDS ? /^(\s*)(assert|derate|sweep)\b/ : null);
    if (kw) put(kw[1].length, kw[1].length + kw[2].length, "tk-kw");
    scan(INLINE_KW, "tk-kw");
    scan(TOL, "tk-tol");
    scan(FN, "tk-fn", 1);
    scan(TAG_KEYS, "tk-tag");
    scan(NUM, "tk-num", 1);
    scan(UNIT, "tk-unit", 1);

    let out = "", i = 0;
    while (i < line.length) {
      const cls = marks[i];
      let j = i;
      while (j < line.length && marks[j] === cls) j++;
      const chunk = esc(line.slice(i, j));
      out += cls ? `<span class="${cls}">${chunk}</span>` : chunk;
      i = j;
    }
    return out;
  }

  return {
    render(text, errorLine) {
      return text.split("\n").map((l, i) => {
        const html = paint(l) || "&nbsp;";
        return (errorLine && i + 1 === errorLine)
          ? `<span class="hl-errline">${html}</span>` : html;
      }).join("\n");
    },
  };
})();
