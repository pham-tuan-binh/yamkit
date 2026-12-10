import { Fragment, type ReactNode } from 'react';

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

/** The agent's Markdown, the parts it uses: code blocks, inline code, bold, lists. */
export function Markdown({ text }: { text: string }) {
  const blocks = text.split(/```(\w*)\n?([\s\S]*?)(?:```|$)/g);
  const out: ReactNode[] = [];
  for (let i = 0; i < blocks.length; i += 3) {
    if (blocks[i]) out.push(<Prose key={i} text={blocks[i]} />);
    if (i + 2 < blocks.length) {
      out.push(
        <pre key={`c${i}`} className="my-2 overflow-x-auto rounded-md border border-separator1 bg-bg0 px-3 py-2 font-mono text-[12px] leading-relaxed text-fg1">
          <Code code={blocks[i + 2].replace(/\n$/, '')} />
        </pre>,
      );
    }
  }
  return <>{out}</>;
}

function Prose({ text }: { text: string }) {
  const paragraphs = text.trim().split(/\n{2,}/);
  return (
    <>
      {paragraphs.map((p, i) => {
        const lines = p.split('\n');
        if (lines.every((l) => /^\s*([-*]|\d+\.)\s/.test(l))) {
          return (
            <ul key={i} className="my-1.5 space-y-0.5 pl-4">
              {lines.map((l, j) => (
                <li key={j} className="list-disc marker:text-fg4">
                  <Inline text={l.replace(/^\s*([-*]|\d+\.)\s/, '')} />
                </li>
              ))}
            </ul>
          );
        }
        return (
          <p key={i} className="my-1.5 first:mt-0 last:mb-0">
            {lines.map((l, j) => (
              <Fragment key={j}>
                {j > 0 && <br />}
                <Inline text={l} />
              </Fragment>
            ))}
          </p>
        );
      })}
    </>
  );
}

function Inline({ text }: { text: string }) {
  return (
    <>
      {text.split(/(`[^`]+`|\*\*[^*]+\*\*)/g).map((s, i) =>
        s.startsWith('`') && s.endsWith('`') && s.length > 1 ? (
          <code key={i} className="rounded bg-bg3 px-1 py-px font-mono text-[0.85em] text-fg0">
            {s.slice(1, -1)}
          </code>
        ) : s.startsWith('**') && s.endsWith('**') && s.length > 3 ? (
          <strong key={i} className="font-semibold text-fg0">
            {s.slice(2, -2)}
          </strong>
        ) : (
          s
        ),
      )}
    </>
  );
}
