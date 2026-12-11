import type { ReactNode } from 'react';

const KEYWORDS = new Set(
  'and as assert async await break class continue def del elif else except False finally for from global if import in is lambda None nonlocal not or pass raise return True try while with yield'.split(
    ' ',
  ),
);
const TOKEN = /(#[^\n]*)|("""[\s\S]*?"""|'''[\s\S]*?'''|"(?:\\.|[^"\\\n])*"|'(?:\\.|[^'\\\n])*')|(\b\d+(?:\.\d+)?(?:e-?\d+)?\b)|([A-Za-z_]\w*)(?=\s*\()|([A-Za-z_]\w*)/g;

/** Python, highlighted just enough to read. */
export function Code({ code }: { code: string }) {
  const parts: ReactNode[] = [];
  let last = 0;
  for (const m of code.matchAll(TOKEN)) {
    const i = m.index ?? 0;
    if (i > last) parts.push(code.slice(last, i));
    const [text, com, str, num, fn, word] = m;
    const cls = com ? 'tok-com' : str ? 'tok-str' : num ? 'tok-num' : fn && !KEYWORDS.has(fn) ? 'tok-fn' : KEYWORDS.has(fn ?? word ?? '') ? 'tok-kw' : '';
    parts.push(cls ? <span key={i} className={cls}>{text}</span> : text);
    last = i + text.length;
  }
  parts.push(code.slice(last));
  return <>{parts}</>;
}
