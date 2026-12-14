import { RoomContext } from '@livekit/components-react';
import { useState } from 'react';
import { Column, Composer } from './components/Chat';
import { Splitter } from './components/Splitter';
import { Stage } from './components/Viewer';
import { GAP } from './layout';
import { DEMO, useDemoSession } from './demo';
import { REPLAY, useReplaySession } from './replay';
import { useYamSession } from './session';

/** The site's bar, then the episode in a panel on the left (controls, the turns, the prompt) and the robot on the
 * right; the boundary between them drags. */
export function App() {
  const s: ReturnType<typeof useYamSession> & { stills?: Record<string, string>; task?: string } = REPLAY ? useReplaySession(REPLAY) : DEMO ? useDemoSession() : useYamSession(); // fixed per page load
  const [width, setWidth] = useState(() => Number(localStorage.getItem('chat-width')) || 440);

  const busy = s.agentState === 'thinking'; // an episode is running
  const ready = !!s.agent && !!s.agentState; // the agent sets its state once it has the robot
  // Where things stand, in one box beside the controls; the turns' area stays empty until there are turns.
  const [state, tone, icon]: [string, string, Icon] =
    s.status === 'error' ? ['Not connected', 'text-bad', 'error']
    : s.status !== 'connected' ? ['Joining the room', 'text-muted', 'loading']
    : !s.robot ? ['Waiting for the robot', 'text-muted', 'loading']
    : !ready ? ['Waiting for the model', 'text-muted', 'loading']
    : busy ? ['Running', 'text-accent-fg', 'loading']
    : ['Ready', 'text-ok', 'ok'];

  return (
    <RoomContext.Provider value={s.room}>
      <div className="flex h-full flex-col">
        {/* The site's bar: the title now, its navigation later; in line with the panel's content (margin, border, padding). */}
        <header className="flex h-14 shrink-0 items-center" style={{ paddingInline: 2 * GAP + 1 }}>
          <h1 className="whitespace-nowrap text-m font-semibold text-strong">A chronicle of post-training robot-use VLM</h1>
        </header>
        <main className="relative grid min-h-0 flex-1" style={{ padding: GAP, paddingTop: 0, gap: GAP, gridTemplateColumns: `${width}px minmax(0, 1fr)` }}>
          <aside className="flex min-h-0 min-w-0 flex-col rounded-lg border border-line" style={{ padding: GAP, gap: GAP }}>
            <div className="flex shrink-0 items-center gap-2">
              {/* The state, in a box the buttons' height and shape, taking the rest of the row. */}
              <span role="status" title={s.status === 'error' ? s.error : undefined} className={`label flex h-10 min-w-0 flex-1 items-center gap-2 border border-line bg-stage px-3 ${tone}`}>
                <StateIcon icon={icon} />
                <span className="truncate">{state}</span>
              </span>
              <button type="button" onClick={s.reset} disabled={!ready} title="New episode: stop the model, send both arms to their start pose, and in simulation place the objects anew" className="label h-10 border border-line bg-raised2 px-4 text-fg hover:bg-line hover:text-strong disabled:opacity-40">
                Reset
              </button>
              <button type="button" onClick={s.estop} disabled={!s.robot} title="Emergency stop: both arms stop now" className="label h-10 border border-bad/50 bg-bad/10 px-4 font-semibold text-bad hover:bg-bad/20 disabled:opacity-40">
                E-stop
              </button>
            </div>
            <Column items={s.items} busy={busy} />
            <Composer disabled={!ready} busy={busy} onSend={s.send} onStop={s.stop} />
          </aside>
          <Stage robot={s.robot} samples={s.samples} stills={s.stills} task={s.task} />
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

type Icon = 'loading' | 'ok' | 'error';

/** A 16px line icon for the state: a turning arc while something is on its way or an
 * episode runs, a check when ready, a cross when the room could not be joined. */
function StateIcon({ icon }: { icon: Icon }) {
  const paths = {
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
