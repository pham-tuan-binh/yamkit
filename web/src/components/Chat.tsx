import { useEffect, useRef, useState } from 'react';
import { StickToBottom, useStickToBottomContext } from 'use-stick-to-bottom';
import type { Item } from '../session';
import { Code, Markdown } from './Text';

type Props = {
  items: Item[];
  connected: boolean;
  agentReady: boolean;
  busy: boolean;
  onSend: (text: string) => void;
  onStop: () => void;
  onReset: () => void;
  onEstop: () => void;
};

export function Chat({ items, connected, agentReady, busy, onSend, onStop, onReset, onEstop }: Props) {
  return (
    <>
      {/* use-stick-to-bottom (as in Vercel's AI Elements): follows new messages and streamed text,
          lets go when you scroll up, and follows again once you're back at the bottom. */}
      <StickToBottom className="relative min-h-0 flex-1" resize="smooth" initial="instant">
        <StickToBottom.Content className="flex min-h-full flex-col px-4 py-4">
          {items.length === 0 ? (
            <Empty connected={connected} agentReady={agentReady} />
          ) : (
            <div className="space-y-3">
              {items.map((item) => (
                <Entry key={item.id} item={item} />
              ))}
              {busy && <Thinking />}
            </div>
          )}
        </StickToBottom.Content>
        <JumpToLatest />
      </StickToBottom>
      <Composer disabled={!agentReady} busy={busy} onSend={onSend} onStop={onStop} onReset={onReset} onEstop={onEstop} />
    </>
  );
}

function JumpToLatest() {
  const { isAtBottom, scrollToBottom } = useStickToBottomContext();
  if (isAtBottom) return null;
  return (
    <button
      type="button"
      onClick={() => scrollToBottom()}
      className="absolute bottom-3 left-1/2 -translate-x-1/2 rounded-full border border-separator2 bg-bg3 px-3 py-1 font-mono text-[11px] uppercase tracking-wider text-fg1 shadow-lg transition-colors hover:bg-separator2"
    >
      ↓ latest
    </button>
  );
}

function Empty({ connected, agentReady }: { connected: boolean; agentReady: boolean }) {
  return (
    <div className="flex flex-1 flex-col justify-end gap-2 pb-2">
      {/* Only while the page can't take a task yet: the input is disabled then. */}
      {!(connected && agentReady) && (
        <p className="font-mono text-[11px] uppercase tracking-[0.14em] text-fg4">
          {connected ? 'Waiting for the agent' : 'Joining the room'}
        </p>
      )}
      <p className="max-w-sm text-sm leading-relaxed text-fg3">
        Give the agent a task. It plans, writes a Python cell and runs it on the robot; each cell shows here with
        what it printed and the images it saw.
      </p>
    </div>
  );
}

function Speaker({ name, dot }: { name: string; dot: string }) {
  return (
    <div className="flex items-center gap-2 font-mono text-[11px] uppercase tracking-[0.14em] text-fg3">
      <span className={`size-1.5 rounded-full ${dot}`} />
      {name}
    </div>
  );
}

function Thinking() {
  return (
    <div className="flex items-center gap-2 py-1 font-mono text-[11px] uppercase tracking-[0.14em] text-fg4">
      <span className="size-1.5 animate-pulse rounded-full bg-accent1 motion-reduce:animate-none" />
      working
    </div>
  );
}

function Entry({ item }: { item: Item }) {
  switch (item.kind) {
    case 'user':
      return (
        <div className="flex justify-end">
          <div className="max-w-[85%] whitespace-pre-wrap rounded-lg border border-separator2 bg-bg2 px-3 py-2 text-sm leading-relaxed text-fg0">
            {item.text}
          </div>
        </div>
      );
    case 'agent': {
      // The cell card below shows the code: the reply keeps only the plan.
      const plan = item.text.replace(/```(?:python|py)?[ \t]*\n[\s\S]*?(```|$)/g, '').trim();
      return plan ? (
        <div className="space-y-1.5 pt-2">
          <Speaker name="agent" dot="bg-accent1" />
          <div className="text-sm leading-relaxed text-fg1">
            <Markdown text={plan} />
          </div>
        </div>
      ) : null;
    }
    case 'notice':
      return (
        <div
          className={
            item.tone === 'error'
              ? 'rounded-lg border border-separator-serious bg-bg-serious px-3 py-2 font-mono text-xs text-serious'
              : 'rounded-lg border border-separator1 bg-bg2 px-3 py-2 font-mono text-xs text-fg2'
          }
        >
          {item.text}
        </div>
      );
    case 'cell':
      return <Cell item={item} />;
  }
}

function Cell({ item }: { item: Extract<Item, { kind: 'cell' }> }) {
  const failed = !!item.text?.includes('Traceback (most recent call last)');
  return (
    <div className="overflow-hidden rounded-lg border border-separator2 bg-bg2">
      <div className="flex items-center gap-2 border-b border-separator2 bg-bg3 px-3 py-1.5 font-mono text-[11px] uppercase tracking-[0.14em] text-fg3">
        {item.n === 0 ? 'observation · what the agent starts from' : `cell ${item.n}`}
        <span className="grow" />
        <Status running={item.running} failed={failed} done={item.done != null} />
      </div>
      {item.code && (
        <pre className="max-h-80 overflow-auto border-b border-separator2 px-3 py-2.5 font-mono text-[12px] leading-relaxed text-fg1">
          <Code code={item.code} />
        </pre>
      )}
      {!item.running && (
        <div className="space-y-2 bg-bg3 px-3 py-2.5 font-mono text-[12px] leading-relaxed">
          {/* What the model gets back: the whole turn text, then its images with their tags. */}
          <pre className={`max-h-96 overflow-auto whitespace-pre-wrap ${failed ? 'text-serious' : 'text-fg2'}`}>
            {item.text}
          </pre>
          {item.done != null && <p className="text-accent1">done: {item.done}</p>}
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

function Status({ running, failed, done }: { running: boolean; failed: boolean; done: boolean }) {
  if (running)
    return (
      <span className="inline-flex items-center gap-1.5 rounded-full bg-bg-accent px-2 py-0.5 text-[10px] tracking-wider text-accent1">
        <span className="size-1.5 animate-pulse rounded-full bg-accent1 motion-reduce:animate-none" />
        running
      </span>
    );
  if (failed) return <span className="rounded-full bg-bg-serious px-2 py-0.5 text-[10px] tracking-wider text-serious">error</span>;
  return <span className={`px-2 py-0.5 text-[10px] tracking-wider ${done ? 'text-accent1' : 'text-fg4'}`}>{done ? 'done' : 'ok'}</span>;
}

function Frame({ src, tag }: { src: string; tag: string }) {
  const [open, setOpen] = useState(false);
  return (
    <button
      type="button"
      onClick={() => setOpen((v) => !v)}
      className={`relative overflow-hidden rounded-md border border-separator1 bg-bg0 text-left ${open ? 'col-span-2' : ''}`}
      title={open ? 'Shrink' : 'Enlarge'}
    >
      <img src={src} alt={tag} className="block w-full" />
      <span className="absolute inset-x-1.5 bottom-1.5 truncate rounded bg-bg0/65 px-1.5 py-px font-mono text-[10px] text-fg1 backdrop-blur">
        {tag.replace(/^\[image: camera |\]$/g, '')}
      </span>
    </button>
  );
}

function Composer({ disabled, busy, onSend, onStop, onReset, onEstop }: { disabled: boolean; busy: boolean; onSend: (t: string) => void; onStop: () => void; onReset: () => void; onEstop: () => void }) {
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
    if (!t || disabled) return;
    onSend(t);
    setText('');
  };

  return (
    <form
      onSubmit={(e) => {
        e.preventDefault();
        submit();
      }}
      className="flex shrink-0 items-end gap-2 border-t border-separator1 p-3"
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
        placeholder={disabled ? 'Waiting for the agent…' : 'Put the bottles in the bin'}
        className="min-h-9 flex-1 resize-none rounded-md border border-separator2 bg-bg1 px-3 py-2 text-sm text-fg1 outline-none transition-colors placeholder:text-fg4 focus:border-accent1 disabled:opacity-50"
      />
      {busy && !text.trim() ? (
        <button
          type="button"
          onClick={onStop}
          className="h-9 shrink-0 rounded-md border border-separator2 bg-bg3 px-3 font-mono text-[11px] font-semibold uppercase tracking-wider text-fg1 transition-colors hover:bg-separator2"
        >
          Stop
        </button>
      ) : (
        <button
          type="submit"
          disabled={disabled || !text.trim()}
          className="h-9 shrink-0 rounded-md bg-accent1 px-3 font-mono text-[11px] font-semibold uppercase tracking-wider text-bg0 transition-opacity hover:opacity-90 disabled:cursor-not-allowed disabled:opacity-40"
        >
          Send
        </button>
      )}
      <button
        type="button"
        onClick={onReset}
        disabled={disabled}
        title="New episode: stop the task, place the objects anew and send both arms to their start pose"
        className="h-9 shrink-0 rounded-md border border-separator2 bg-bg3 px-3 font-mono text-[11px] font-semibold uppercase tracking-wider text-fg1 transition-colors hover:bg-separator2 disabled:opacity-40"
      >
        Reset
      </button>
      <button
        type="button"
        onClick={onEstop}
        disabled={disabled}
        title="Emergency stop: both arms hold where they are"
        className="h-9 shrink-0 rounded-md border border-separator-serious bg-bg-serious px-3 font-mono text-[11px] font-semibold uppercase tracking-wider text-serious transition-colors hover:bg-separator-serious disabled:opacity-40"
      >
        E-stop
      </button>
    </form>
  );
}
