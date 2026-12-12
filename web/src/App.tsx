import { RoomContext } from '@livekit/components-react';
import { useState } from 'react';
import { Column, Composer } from './components/Chat';
import { Splitter } from './components/Splitter';
import { Stage } from './components/Viewer';
import { GAP } from './layout';
import { useYamSession } from './session';

/** The site's bar, then the episode in a panel on the left (controls, the turns, the prompt) and the robot on the
 * right; the boundary between them drags. */
export function App() {
  const s = useYamSession();
  const [width, setWidth] = useState(() => Number(localStorage.getItem('chat-width')) || 440);

  const busy = s.agentState === 'thinking'; // an episode is running
  const ready = !!s.agent && !!s.agentState; // the agent sets its state once it has the robot
  // Where things stand, beside the controls.
  // While something is still on its way, the column says what; the row beside the controls says how a ready one stands.
  const waiting = s.status === 'error' ? null : s.status !== 'connected' ? 'Joining the room' : !s.robot ? 'Waiting for the robot' : !ready ? 'Waiting for the model' : null;
  const [state, tone, icon]: [string, string, Icon] =
    s.status === 'error' ? ['Not connected', 'text-bad', 'error']
    : waiting ? ['Not ready', 'text-muted', 'idle']
    : busy ? ['Running', 'text-accent', 'loading']
    : ['Ready', 'text-ok', 'ok'];

  return (
    <RoomContext.Provider value={s.room}>
      <div className="flex h-full flex-col">
        {/* The site's bar: the title now, its navigation later; in line with the panel's content (margin, border, padding). */}
        <header className="flex h-14 shrink-0 items-center" style={{ paddingInline: 2 * GAP + 1 }}>
          <h1 className="whitespace-nowrap text-m font-semibold text-strong">A chronicle of post-training robot-use VLM</h1>
        </header>
        <main className="relative grid min-h-0 flex-1" style={{ padding: GAP, paddingTop: 0, gap: GAP, gridTemplateColumns: `${width}px minmax(0, 1fr)` }}>
          <aside className="flex min-h-0 min-w-0 flex-col rounded-lg border border-raised2" style={{ padding: GAP, gap: GAP }}>
            <div className="flex shrink-0 items-center gap-2">
              {/* The state, in a box the buttons' height and shape, taking the rest of the row. */}
              <span role="status" title={s.status === 'error' ? s.error : undefined} className={`flex h-10 min-w-0 flex-1 items-center gap-2 rounded-sm bg-raised px-3 text-s font-medium ${tone}`}>
                <StateIcon icon={icon} />
                <span className="truncate">{state}</span>
              </span>
              <button type="button" onClick={s.reset} disabled={!ready} title="New episode: stop the model, send both arms to their start pose, and in simulation place the objects anew" className="h-10 rounded-sm bg-raised2 px-4 text-s font-semibold text-fg hover:text-strong hover:brightness-125 disabled:opacity-40">
                Reset
              </button>
              <button type="button" onClick={s.estop} disabled={!s.robot} title="Emergency stop: both arms stop now" className="h-10 rounded-sm bg-bad px-4 text-s font-semibold text-[#1a0b0a] hover:brightness-110 disabled:opacity-40">
                E-stop
              </button>
            </div>
            {waiting ? <Waiting label={waiting} /> : <Column items={s.items} busy={busy} />}
            <Composer disabled={!ready} busy={busy} onSend={s.send} onStop={s.stop} />
          </aside>
          <Stage robot={s.robot} samples={s.samples} />
          <Splitter
            vertical
            at={`${GAP + width + GAP / 2}px`}
            onDrag={(x, total) => setWidth(Math.min(Math.max(x - GAP - GAP / 2, 320), total * 0.6))}
            onDone={() => localStorage.setItem('chat-width', String(width))}
          />
        </main>
      </div>
    </RoomContext.Provider>
  );
}

/** Fills the column while a peer is on its way: what it waits for, over a bar that runs until it arrives. */
function Waiting({ label }: { label: string }) {
  return (
    <div role="status" className="flex min-h-0 flex-1 flex-col items-center justify-center gap-3 rounded-lg bg-stage">
      <span className="text-s text-muted">{label}</span>
      <span className="relative h-1 w-40 overflow-hidden rounded-sm bg-raised2">
        <span className="loading-bar absolute inset-y-0 w-1/3 rounded-sm bg-accent" />
      </span>
    </div>
  );
}

type Icon = 'idle' | 'loading' | 'ok' | 'error';

/** A 16px line icon for the state: a dashed ring until the robot and the model are
 * here, a turning arc while an episode runs, a check when ready, a cross when the room could not be joined. */
function StateIcon({ icon }: { icon: Icon }) {
  const paths = {
    idle: <circle cx="8" cy="8" r="6" strokeDasharray="2 2.7" />,
    loading: <path d="M14 8a6 6 0 1 1-6-6" />,
    ok: <><circle cx="8" cy="8" r="6" /><path d="m5.5 8.2 1.8 1.8 3.2-3.5" /></>,
    error: <><circle cx="8" cy="8" r="6" /><path d="m6 6 4 4M10 6l-4 4" /></>,
  }[icon];
  return (
    <svg viewBox="0 0 16 16" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round" aria-hidden className={`size-4 shrink-0 ${icon === 'loading' ? 'animate-spin motion-reduce:animate-none' : ''}`}>
      {paths}
    </svg>
  );
}
