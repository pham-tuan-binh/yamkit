import { useEffect, useRef, useState } from 'react';
import { StickToBottom, useStickToBottomContext } from 'use-stick-to-bottom';
import type { Item } from '../session';
import { Code } from './Text';

/** The reading column, as in the Space: the goal, then for each turn the plan, the code, the result behind a
 * disclosure and the frames the model saw. It follows the newest turn, and lets go when you scroll up. */
export function Column({ items, busy }: { items: Item[]; busy: boolean }) {
  return (
    <StickToBottom className="fade-bottom relative min-h-0 flex-1" resize="smooth" initial="instant">
      <StickToBottom.Content className="flex min-h-full flex-col gap-6 pb-12">
        {items.length === 0 ? (
          <p className="mt-auto text-m leading-relaxed text-muted">
            Give the model a task. Each turn it writes a short plan and one Python cell; the cell runs on the robot, and
            what it printed and the camera frames come back as the next turn.
          </p>
        ) : (
          items.map((item) => <Entry key={item.id} item={item} />)
        )}
        {busy && (
          <p className="flex items-center gap-2 text-s text-muted">
            <span className="size-3 animate-spin rounded-full border-2 border-raised2 border-t-muted motion-reduce:animate-none" />
            working
          </p>
        )}
      </StickToBottom.Content>
      <JumpToLatest />
    </StickToBottom>
  );
}

function JumpToLatest() {
  const { isAtBottom, scrollToBottom } = useStickToBottomContext();
  if (isAtBottom) return null;
  return (
    <button type="button" onClick={() => scrollToBottom()} className="absolute bottom-3 left-1/2 h-8 -translate-x-1/2 rounded-full bg-raised2 px-3 text-xs text-fg shadow-lg hover:text-strong">
      ↓ latest
    </button>
  );
}

function Entry({ item }: { item: Item }) {
  switch (item.kind) {
    case 'user': // the goal
      return <p className="whitespace-pre-wrap text-m font-medium leading-relaxed text-strong">{item.text}</p>;
    case 'agent': {
      // The cell below shows the code: the reply keeps only the plan.
      const plan = item.text.replace(/```(?:python|py)?[ \t]*\n[\s\S]*?(```|$)/g, '').trim();
      return plan ? <p className="whitespace-pre-wrap text-m leading-relaxed text-fg">{plan}</p> : null;
    }
    case 'notice':
      return <p className={`text-s leading-relaxed ${item.tone === 'error' ? 'text-bad' : 'text-muted'}`}>{item.text}</p>;
    case 'cell':
      return <Cell item={item} />;
  }
}

function Cell({ item }: { item: Extract<Item, { kind: 'cell' }> }) {
  const failed = !!item.status && item.status !== 'ok';
  const label = item.n === 0 ? 'what the model starts from' : item.running ? `cell ${item.n} · running` : `cell ${item.n} · ${item.status ?? 'ok'}`;
  return (
    <section className="flex flex-col gap-2">
      {item.code && (
        <pre className="overflow-x-auto rounded-s bg-raised px-4 py-3 font-mono text-s leading-[1.6]">
          <Code code={item.code.replace(/\n$/, '')} />
        </pre>
      )}
      {item.running ? (
        <p className="flex items-center gap-2 font-mono text-xs text-accent">
          <span className="size-2 animate-pulse rounded-full bg-accent motion-reduce:animate-none" />
          {label}
        </p>
      ) : (
        <>
          <details>
            <summary className={`inline-flex h-10 cursor-pointer items-center gap-2 rounded-s px-3 font-mono text-xs hover:bg-raised hover:text-strong ${failed ? 'text-bad' : 'text-muted'}`}>
              ▸ {label}
            </summary>
            {/* What the model gets back: the whole turn text. */}
            <pre className="mt-2 max-h-96 overflow-auto whitespace-pre-wrap rounded-s bg-raised px-4 py-3 font-mono text-xs leading-[1.6] text-muted">{item.text}</pre>
          </details>
          {item.images.length > 0 && (
            <div className="grid grid-cols-3 gap-2">
              {item.images.map((image, i) => (
                <Frame key={i} src={image.src} tag={image.tag} />
              ))}
            </div>
          )}
          {item.done != null && (
            <p className="flex items-start gap-2 text-m leading-relaxed text-fg">
              <span className="text-ok">✓</span>
              <span>done{item.done ? `: ${item.done}` : ''}</span>
            </p>
          )}
        </>
      )}
    </section>
  );
}

/** A frame the model saw, with its tag; click to enlarge. */
function Frame({ src, tag }: { src: string; tag: string }) {
  const [open, setOpen] = useState(false);
  return (
    <button type="button" onClick={() => setOpen((v) => !v)} title={open ? 'Shrink' : 'Enlarge'} className={`relative overflow-hidden rounded-s bg-raised text-left ${open ? 'col-span-3' : ''}`}>
      <img src={src} alt={tag} className="block aspect-[4/3] w-full object-cover" />
      <span className="absolute inset-x-1 bottom-1 truncate rounded-s bg-[rgba(12,14,16,0.72)] px-2 py-px font-mono text-xs text-fg">{tag.replace(/^\[image: camera |\]$/g, '')}</span>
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
        placeholder={disabled ? 'Waiting for the model…' : 'Put the bottles in the bin. Call done() when you are finished.'}
        className="min-h-10 flex-1 resize-none rounded-s bg-raised px-4 py-2.5 text-s leading-normal text-fg placeholder:text-faint disabled:opacity-50"
      />
      {busy ? (
        <button type="button" onClick={onStop} className="h-10 shrink-0 rounded-s bg-raised2 px-4 text-s font-semibold text-strong hover:brightness-110">
          Stop
        </button>
      ) : (
        <button type="submit" disabled={disabled || !text.trim()} className="h-10 shrink-0 rounded-s bg-accent px-4 text-s font-semibold text-[#0b1220] hover:brightness-110 disabled:cursor-default disabled:opacity-40">
          Run
        </button>
      )}
    </form>
  );
}
