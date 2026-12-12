import { useEffect, useRef, useState } from 'react';
import { StickToBottom, useStickToBottomContext } from 'use-stick-to-bottom';
import type { Item } from '../session';
import { Code, Markdown } from './Text';

type CellItem = Extract<Item, { kind: 'cell' }>;
type Turn = { key: string; label: string | null; items: Item[]; cell?: CellItem };

/** The items in turns: what comes before the model's first reply (the task, notices), the start (what the model
 * starts from), then one turn per reply, with the cell it ran. */
function turns(items: Item[]): Turn[] {
  const out: Turn[] = [{ key: 'head', label: null, items: [] }];
  let n = 0;
  for (const item of items) {
    if (item.kind === 'agent') out.push({ key: item.id, label: `turn ${++n}`, items: [] });
    else if (item.kind === 'cell' && item.n === 0) out.push({ key: item.id, label: 'start', items: [] });
    const turn = out.at(-1)!;
    turn.items.push(item);
    if (item.kind === 'cell') turn.cell = item;
  }
  return out.filter((t) => t.items.length > 0);
}

/** The episode as it happened: the task, then each turn under its own rule, the model's plan and the cell it ran
 * with what came back. It follows the newest turn, and lets go when you scroll up. */
export function Column({ items, busy }: { items: Item[]; busy: boolean }) {
  return (
    <StickToBottom className="no-scrollbar relative min-h-0 flex-1" resize="smooth" initial="instant">
      <StickToBottom.Content className="flex min-h-full flex-col justify-end gap-3">
        {turns(items).map((turn) => (
          <section key={turn.key} className={`flex flex-col gap-3 ${turn.label ? 'rounded-lg bg-raised p-3' : ''}`}>
            {turn.label && <TurnHead label={turn.label} cell={turn.cell} />}
            {turn.items.map((item) => (
              <Entry key={item.id} item={item} />
            ))}
          </section>
        ))}
        {/* Not while a reply streams in: the words arriving say it already. */}
        {busy && !(items.at(-1)?.kind === 'agent' && !(items.at(-1) as { done: boolean }).done) && <Working />}
      </StickToBottom.Content>
      <JumpToLatest />
    </StickToBottom>
  );
}

function JumpToLatest() {
  const { isAtBottom, scrollToBottom } = useStickToBottomContext();
  if (isAtBottom) return null;
  return (
    <button type="button" onClick={() => scrollToBottom()} className="absolute bottom-3 left-1/2 h-8 -translate-x-1/2 rounded-sm bg-raised2 px-3 text-xs text-fg shadow-lg hover:text-strong">
      ↓ latest
    </button>
  );
}

function Entry({ item }: { item: Item }) {
  switch (item.kind) {
    case 'user': // the task
      return (
        <div className="flex justify-end">
          <div className="max-w-[85%] whitespace-pre-wrap rounded-lg bg-raised2 px-3 py-2 text-s leading-relaxed text-strong">{item.text}</div>
        </div>
      );
    case 'agent': {
      // The cell card below shows the code: the reply keeps only the plan.
      const plan = item.text.replace(/```(?:python|py)?[ \t]*\n[\s\S]*?(```|$)/g, '').trim();
      return plan ? (
        <div className="text-s leading-relaxed text-fg">
          <Markdown text={plan} />
        </div>
      ) : null;
    }
    case 'notice':
      return (
        <div className={`rounded-lg px-3 py-2 font-mono text-xs ${item.tone === 'error' ? 'border border-bad/40 bg-bad/10 text-bad' : 'bg-raised text-muted'}`}>{item.text}</div>
      );
    case 'cell':
      return <Cell item={item} />;
  }
}

/** One cell as a card: a header with its number and how it ended, the code, then what the model got back. */
function Cell({ item }: { item: CellItem }) {
  const failed = failedCell(item);
  return (
    <div className="divide-y divide-raised2 overflow-hidden rounded-sm border border-raised2 bg-app/60">
      {item.code && (
        <pre className="max-h-80 overflow-auto px-3 py-2.5 font-mono text-xs leading-relaxed text-fg">
          <Code code={item.code.replace(/\n$/, '')} />
        </pre>
      )}
      {!item.running && (
        <div className="flex flex-col gap-2 bg-app/40 px-3 py-2.5 font-mono text-xs leading-relaxed">
          {/* What the model gets back: the whole turn text, then its images with their tags. */}
          {item.text && <pre className={`max-h-96 overflow-auto whitespace-pre-wrap ${failed ? 'text-bad' : 'text-muted'}`}>{item.text}</pre>}
          {item.done != null && <p className="text-ok">done{item.done ? `: ${item.done}` : ''}</p>}
          {item.images.length > 0 && (
            <div className="grid grid-cols-2 gap-2">
              {item.images.map((image, i) => (
                <Frame key={i} src={image.src} tag={image.tag} />
              ))}
            </div>
          )}
        </div>
      )}
    </div>
  );
}

const failedCell = (cell: CellItem) => !cell.running && !!cell.status && cell.status !== 'ok';

/** The top of a turn's box: its name, and only what stands out about its cell: running, an error, or done. */
function TurnHead({ label, cell }: { label: string; cell?: CellItem }) {
  const tag = !cell ? null : cell.running ? ['running', 'bg-accent/15 text-accent'] : failedCell(cell) ? [cell.status, 'bg-bad/15 text-bad'] : cell.done != null ? ['done', 'bg-ok/15 text-ok'] : null;
  return (
    <div className="flex h-6 items-center justify-between font-mono text-xs text-muted">
      <span>{label}</span>
      {tag && <span className={`rounded-sm px-2 py-0.5 ${tag[1]}`}>{tag[0]}</span>}
    </div>
  );
}

/** While the model is thinking or a cell runs: the word, with a light passing over it. */
function Working() {
  return (
    <p role="status" className="shimmer text-s">
      Working
    </p>
  );
}

/** A frame the model saw, with its tag; click to enlarge. */
function Frame({ src, tag }: { src: string; tag: string }) {
  const [open, setOpen] = useState(false);
  return (
    <button type="button" onClick={() => setOpen((v) => !v)} title={open ? 'Shrink' : 'Enlarge'} className={`relative overflow-hidden rounded-sm bg-app text-left ${open ? 'col-span-2' : ''}`}>
      <img src={src} alt={tag} className="block w-full" />
      <span className="absolute inset-x-1.5 bottom-1.5 truncate rounded-sm bg-[rgba(12,14,16,0.72)] px-1.5 py-px text-xs text-fg">{tag.replace(/^\[image: camera |\]$/g, '')}</span>
    </button>
  );
}

export function Composer({ disabled, busy, onSend, onStop }: { disabled: boolean; busy: boolean; onSend: (t: string) => void; onStop: () => void }) {
  const [text, setText] = useState('');
  const input = useRef<HTMLTextAreaElement>(null);

  useEffect(() => {
    const el = input.current;
    if (!el) return;
    el.style.height = 'auto';
    el.style.height = `${Math.min(el.scrollHeight, 160)}px`;
  }, [text]);

  const submit = () => {
    const t = text.trim();
    if (!t || disabled || busy) return;
    onSend(t);
    setText('');
  };

  return (
    <form
      onSubmit={(e) => {
        e.preventDefault();
        submit();
      }}
      className="flex shrink-0 items-end gap-2"
    >
      <textarea
        ref={input}
        rows={1}
        value={text}
        disabled={disabled}
        onChange={(e) => setText(e.target.value)}
        onKeyDown={(e) => {
          if (e.key === 'Enter' && !e.shiftKey && !e.nativeEvent.isComposing) {
            e.preventDefault();
            submit();
          }
        }}
        placeholder={disabled ? 'Not ready' : 'Give the model a task'}
        className="h-10 min-w-0 flex-1 resize-none rounded-sm bg-raised px-4 py-2 text-s leading-6 text-fg placeholder:text-faint disabled:opacity-50"
      />
      {busy ? (
        <button type="button" onClick={onStop} className="h-10 shrink-0 rounded-sm bg-raised2 px-4 text-s font-semibold text-strong hover:brightness-110">
          Stop
        </button>
      ) : (
        <button type="submit" disabled={disabled || !text.trim()} className="h-10 shrink-0 rounded-sm bg-accent px-4 text-s font-semibold text-[#0b1220] hover:brightness-110 disabled:cursor-default disabled:opacity-40">
          Run
        </button>
      )}
    </form>
  );
}
