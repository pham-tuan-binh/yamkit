import { RoomContext } from '@livekit/components-react';
import { useState } from 'react';
import { Column, Composer } from './components/Chat';
import { Stage } from './components/Viewer';
import { type Item, useYamSession } from './session';

/** The Space's page: a top bar, the stage (here the robot's live cameras) beside one reading column, and a
 * bottom row with the episode's turns. */
export function App() {
  const s = useYamSession();
  const [plots, setPlots] = useState(false);

  const busy = s.agentState === 'thinking'; // an episode is running
  const ready = !!s.agent && !!s.agentState; // the agent sets its state once it has the robot
  const cells = s.items.filter((x): x is Extract<Item, { kind: 'cell' }> => x.kind === 'cell' && x.n > 0);
  const state = s.status === 'error' ? 'Could not join the room' : s.status !== 'connected' ? 'Joining the room' : !s.robot ? 'Waiting for the robot' : !ready ? 'Waiting for the model' : busy ? 'Running' : 'Ready';

  return (
    <RoomContext.Provider value={s.room}>
      <div className="grid h-full grid-rows-[64px_minmax(0,1fr)_64px]">
        <header className="flex min-w-0 items-center gap-2 px-6">
          <h1 className="mr-4 whitespace-nowrap text-m font-semibold text-strong">ABC Code-as-Policy</h1>
          <span className="flex items-center gap-2 text-m text-muted">
            <span className={`size-2 rounded-full ${state === 'Ready' ? 'bg-ok' : busy ? 'animate-pulse bg-accent motion-reduce:animate-none' : s.status === 'error' ? 'bg-bad' : 'bg-faint'}`} />
            {state}
          </span>
          <span className="grow" />
          <button type="button" onClick={s.reset} disabled={!ready} title="New episode: stop the model, send both arms to their start pose, and in simulation place the objects anew" className="h-10 rounded-s px-3 text-s text-muted hover:bg-raised2 hover:text-strong disabled:opacity-35">
            Reset
          </button>
          <button type="button" onClick={s.estop} disabled={!s.robot} title="Emergency stop: both arms stop now" className="h-10 rounded-s bg-bad px-4 text-s font-semibold text-[#1a0b0a] hover:brightness-110 disabled:opacity-40">
            E-stop
          </button>
        </header>

        <main className="grid min-h-0 grid-cols-[minmax(0,1fr)_clamp(360px,34vw,520px)] gap-x-6 px-6 pb-3">
          <Stage robot={s.robot} samples={s.samples} plots={plots} onClosePlots={() => setPlots(false)} />
          <aside className="flex min-h-0 min-w-0 flex-col gap-3">
            {s.status === 'error' ? <p className="text-m leading-relaxed text-bad">Could not join the room: {s.error}</p> : <Column items={s.items} busy={busy} />}
            <Composer disabled={!ready} busy={busy} onSend={s.send} onStop={s.stop} />
          </aside>
        </main>

        <footer className="grid grid-cols-[auto_minmax(0,1fr)_auto] items-center gap-4 px-6">
          <span className="min-w-12 font-mono text-xs tabular-nums text-muted">{cells.length ? `turn ${cells.length}` : 'turn –'}</span>
          <Turns cells={cells} />
          <button type="button" onClick={() => setPlots((v) => !v)} title="Joint positions and commands, the last 10 seconds" className={`h-10 rounded-s px-3 text-s hover:bg-raised2 hover:text-strong ${plots ? 'bg-raised2 text-strong' : 'text-muted'}`}>
            Joints
          </button>
        </footer>
      </div>
    </RoomContext.Provider>
  );
}

/** One segment per cell the model has run: the running one in the accent, a failed one in red, done() in green. */
function Turns({ cells }: { cells: Extract<Item, { kind: 'cell' }>[] }) {
  return (
    <div className="flex h-12 items-center gap-1">
      {cells.map((c) => (
        <span
          key={c.id}
          title={`cell ${c.n}`}
          className={`h-2 max-w-16 flex-1 rounded-full ${c.running ? 'bg-accent' : c.done != null ? 'bg-ok' : c.status && c.status !== 'ok' ? 'bg-bad/70' : 'bg-raised2'}`}
        />
      ))}
    </div>
  );
}
