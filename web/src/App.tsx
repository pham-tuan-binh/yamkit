import { RoomContext } from '@livekit/components-react';
import { useState } from 'react';
import { Chat } from './components/Chat';
import { Splitter } from './components/Splitter';
import { Viewer } from './components/Viewer';
import { useYamSession } from './session';

export function App() {
  const s = useYamSession();
  const [width, setWidth] = useState(() => Number(localStorage.getItem('chat-width')) || 420);

  const busy = s.agentState === 'thinking'; // a task is running

  return (
    <RoomContext.Provider value={s.room}>
      <main className="relative grid h-full gap-px bg-separator2" style={{ gridTemplateColumns: `${width}px minmax(0, 1fr)` }}>
        <section className="flex min-h-0 flex-col overflow-hidden bg-bg1">
          {s.status === 'error' ? (
            <div className="m-4 border border-separator-serious bg-bg-serious px-3 py-2 font-mono text-xs text-serious">
              Could not join the room: {s.error}
            </div>
          ) : (
            <Chat
              items={s.items}
              connected={s.status === 'connected'}
              agentReady={!!s.agent && !!s.agentState} // the agent sets its state once it has the robot
              busy={busy}
              onSend={s.send}
              onStop={s.stop}
              onReset={s.reset}
              onEstop={s.estop}
            />
          )}
        </section>
        <Viewer robot={s.robot} samples={s.samples} />
        <Splitter
          vertical
          at={`${width}px`}
          onDrag={(x, total) => setWidth(Math.min(Math.max(x, 320), total * 0.6))}
          onDone={() => localStorage.setItem('chat-width', String(width))}
        />
      </main>
    </RoomContext.Provider>
  );
}
