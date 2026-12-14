/** `?replay=<name>`: the page on a recorded episode instead of a room. `yam-render` writes the episode to
 * `public/replay/<name>/` (the turns, the joints, every camera frame) and steps this page's clock through
 * `window.__yam.seek(seconds)`, saving a picture of each step: the video is the page as it was during the run. */
import type { RemoteParticipant } from 'livekit-client';
import { Room } from 'livekit-client';
import { useEffect, useMemo, useState } from 'react';
import { type Item, Samples, type useYamSession } from './session';

export const REPLAY = new URLSearchParams(location.search).get('replay');

type Event = { t: number; kind: 'task' | 'cell' | 'result' | 'notice' | 'end'; n?: number; reply?: string; text?: string; status?: string; done?: string | null };
type Arm = { fields: string[]; t: number[]; values: number[][] };
type Episode = { task: string; duration: number; events: Event[]; frames: Record<string, [number, string][]>; joints: Record<string, Arm> };
type CellItem = Extract<Item, { kind: 'cell' }>;

declare global {
  interface Window {
    __yam?: { ready: boolean; duration: number; seek: (seconds: number) => Promise<void> };
  }
}

/** The last index of a rising list of times at or before t (0 before the first). */
function at(times: number[], t: number) {
  let lo = 0;
  let hi = times.length - 1;
  while (lo < hi) {
    const mid = (lo + hi + 1) >> 1;
    if (times[mid] <= t) lo = mid;
    else hi = mid - 1;
  }
  return lo;
}

/** The turns as the page had them at time t: a cell is running until its result arrives. */
function itemsAt(episode: Episode, t: number): Item[] {
  const items: Item[] = [{ kind: 'user', id: 'task', text: episode.task }];
  const cells = new Map<number, CellItem>();
  const cell = (n: number, code: string) => {
    const item: CellItem = { kind: 'cell', id: `c${n}`, n, code, images: [], running: true };
    cells.set(n, item);
    items.push(item);
    return item;
  };
  for (const e of episode.events) {
    if (e.t > t) break;
    if (e.kind === 'cell') {
      const reply = e.reply ?? '';
      items.push({ kind: 'agent', id: `a${e.n}`, text: reply, done: true });
      cell(e.n ?? 0, /```(?:python|py)?[ \t]*\n([\s\S]*?)(?:```|$)/.exec(reply)?.[1] ?? '');
    } else if (e.kind === 'result') {
      Object.assign(cells.get(e.n ?? 0) ?? cell(e.n ?? 0, ''), { text: e.text, status: e.status, done: e.done, running: false });
    } else if ((e.kind === 'notice' || e.kind === 'end') && e.text) {
      items.push({ kind: 'notice', id: `n${e.t}`, text: e.text, tone: 'info' });
    }
  }
  return items;
}

const WINDOW_S = 12; // the plots show the last 10 s

export function useReplaySession(name: string) {
  const [episode, setEpisode] = useState<Episode>();
  const [t, setT] = useState(0);
  const samples = useMemo(() => new Samples(), []);
  const room = useMemo(() => new Room(), []);
  const base = `/replay/${name}`;

  useEffect(() => {
    fetch(`${base}/episode.json`).then((r) => r.json()).then(setEpisode);
  }, [base]);

  useEffect(() => {
    if (!episode) return;
    const seek = async (seconds: number) => {
      // The three pictures of that moment are loaded before the page shows them: no frame is saved half drawn.
      await Promise.all(
        Object.values(episode.frames).map((shots) => {
          const image = new Image();
          image.src = `${base}/${shots[at(shots.map((s) => s[0]), seconds)][1]}`;
          return image.decode().catch(() => {});
        }),
      );
      samples.series.clear();
      for (const [group, arm] of Object.entries(episode.joints)) {
        const last = at(arm.t, seconds);
        for (let i = at(arm.t, seconds - WINDOW_S); i <= last; i++)
          samples.push({ kind: 'state', group, ts: Math.round(arm.t[i] * 1e6), fields: arm.fields, values: Object.fromEntries(arm.fields.map((f, k) => [f, arm.values[i][k]])) });
      }
      setT(seconds);
      await new Promise<void>((done) => requestAnimationFrame(() => requestAnimationFrame(() => done())));
    };
    void seek(0).then(() => {
      window.__yam = { ready: true, duration: episode.duration, seek };
    });
  }, [episode, base, samples]);

  const stills = useMemo(
    () => (episode ? Object.fromEntries(Object.entries(episode.frames).map(([camera, shots]) => [camera, `${base}/${shots[at(shots.map((s) => s[0]), t)][1]}`])) : {}),
    [episode, base, t],
  );
  const items = useMemo(() => (episode ? itemsAt(episode, t) : []), [episode, t]);
  const ended = !!episode && episode.events.some((e) => e.kind === 'end' && e.t <= t);

  return {
    room,
    status: 'connected' as const,
    error: '',
    items,
    robot: { identity: 'yam-robot', trackPublications: new Map() } as unknown as RemoteParticipant,
    agent: { identity: 'yam-agent' } as unknown as RemoteParticipant,
    agentState: (ended ? 'listening' : 'thinking') as ReturnType<typeof useYamSession>['agentState'],
    samples,
    send: async () => {},
    stop: async () => {},
    reset: async () => {},
    estop: async () => {},
    stills,
    task: episode?.task,
  };
}
