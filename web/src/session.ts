import {
  type Participant,
  ParticipantKind,
  type RemoteParticipant,
  Room,
  RoomEvent,
  type TextStreamReader,
} from 'livekit-client';
import { useCallback, useEffect, useMemo, useRef, useState } from 'react';

declare const __AGENT_NAME__: string; // from vite.config.ts

export const CODE_TOPIC = 'yam.code';
export const STATE_TOPIC = 'yam.state';

export type Shown = { tag: string; src: string };

export type Item =
  | { kind: 'user'; id: string; text: string }
  | { kind: 'agent'; id: string; text: string; done: boolean }
  | { kind: 'cell'; id: string; n: number; code: string; text?: string; images: Shown[]; done?: string | null; status?: string; running: boolean }
  | { kind: 'notice'; id: string; text: string; tone: 'info' | 'error' };

export type Sample = { kind: 'state' | 'action'; group: string; ts: number; values: Record<string, number>; fields?: string[] };

type CodeEvent =
  | { t: 'cell'; id: string; n: number; code: string }
  | { t: 'result'; id: string; text: string; images: Shown[]; done: string | null; status: string }
  | { t: 'notice'; text: string };

const ROLE = 'lk.portal.role';

/** Joint samples, kept outside React: plots read them every frame. */
export class Samples {
  readonly series = new Map<string, Sample[]>(); // `${kind}/${group}`
  readonly fields = new Map<string, string[]>();
  push(s: Sample) {
    const key = `${s.kind}/${s.group}`;
    const list = this.series.get(key) ?? [];
    list.push(s);
    while (list.length && s.ts - list[0].ts > 20e6) list.shift(); // 20 s
    this.series.set(key, list);
    if (s.fields && !this.fields.has(s.group)) this.fields.set(s.group, s.fields);
  }
}

let tokenRequest: Promise<{ url: string; token: string }> | undefined;

/** One token, and so one agent dispatched, per page load: StrictMode runs
 * effects twice in development. */
function fetchToken() {
  tokenRequest ??= fetch('/api/token').then(async (res) => {
    const body = await res.json();
    if (!res.ok) {
      tokenRequest = undefined;
      throw new Error(body.error ?? res.statusText);
    }
    return body;
  });
  return tokenRequest;
}

export function useYamSession() {
  const [room, setRoom] = useState(() => new Room({ adaptiveStream: true }));
  const samples = useMemo(() => new Samples(), []);
  const [status, setStatus] = useState<'connecting' | 'connected' | 'error'>('connecting');
  const [error, setError] = useState<string>();
  const [items, setItems] = useState<Item[]>([]);
  const [version, setVersion] = useState(0); // participants, tracks or attributes changed
  const seq = useRef(0);

  const update = useCallback((fn: (items: Item[]) => Item[]) => setItems(fn), []);
  const notice = useCallback(
    (text: string, tone: 'info' | 'error' = 'info') =>
      update((xs) => [...xs, { kind: 'notice', id: `n${seq.current++}`, text, tone }]),
    [update],
  );

  useEffect(() => {
    let cancelled = false;
    // A fresh Room each mount (StrictMode mounts twice): one disconnected and
    // connected again no longer delivers text streams.
    const room = new Room({ adaptiveStream: true });
    setRoom(room);
    const bump = () => setVersion((v) => v + 1);
    const events = [
      RoomEvent.ParticipantConnected,
      RoomEvent.ParticipantDisconnected,
      RoomEvent.TrackPublished,
      RoomEvent.TrackUnpublished,
      RoomEvent.TrackSubscribed,
      RoomEvent.TrackUnsubscribed,
      RoomEvent.ParticipantAttributesChanged,
    ] as const;
    events.forEach((e) => room.on(e, bump));

    room.on(RoomEvent.DataReceived, (payload, _p, _k, topic) => {
      if (topic !== STATE_TOPIC) return;
      try {
        samples.push(JSON.parse(new TextDecoder().decode(payload)));
      } catch {
        /* a torn packet: the next one comes in 1/15 s */
      }
    });

    // The agent's replies, streamed.
    room.registerTextStreamHandler('lk.transcription', async (reader: TextStreamReader) => {
      const id = `a-${reader.info.id}`;
      update((xs) => [...xs, { kind: 'agent', id, text: '', done: false }]);
      for await (const chunk of reader) {
        update((xs) => xs.map((x) => (x.id === id && x.kind === 'agent' ? { ...x, text: x.text + chunk } : x)));
      }
      update((xs) => xs.map((x) => (x.id === id && x.kind === 'agent' ? { ...x, done: true } : x)));
    });

    // Each cell, then its result.
    room.registerTextStreamHandler(CODE_TOPIC, async (reader: TextStreamReader) => {
      const ev = JSON.parse(await reader.readAll()) as CodeEvent;
      if (ev.t === 'notice') notice(ev.text);
      else if (ev.t === 'cell') update((xs) => [...xs, { kind: 'cell', id: ev.id, n: ev.n, code: ev.code, images: [], running: true }]);
      else
        update((xs) =>
          xs.map((x) =>
            x.kind === 'cell' && x.id === ev.id ? { ...x, text: ev.text, images: ev.images, done: ev.done, status: ev.status, running: false } : x,
          ),
        );
    });

    (async () => {
      try {
        const body = await fetchToken();
        if (cancelled) return;
        await room.connect(body.url, body.token);
        if (cancelled) return room.disconnect();
        setStatus('connected');
        bump();
      } catch (e) {
        if (cancelled) return;
        setStatus('error');
        setError(e instanceof Error ? e.message : String(e));
      }
    })();

    return () => {
      cancelled = true;
      room.unregisterTextStreamHandler('lk.transcription');
      room.unregisterTextStreamHandler(CODE_TOPIC);
      room.removeAllListeners();
      void room.disconnect();
    };
  }, [samples, update, notice]);

  const participants = useMemo(() => [...room.remoteParticipants.values()], [room, version]);
  const robot = participants.find((p) => p.attributes[ROLE] === 'robot');
  // This page's own agent: dispatched for it, and marked with its identity.
  const agent = participants.find(
    (p) =>
      p.kind === ParticipantKind.AGENT &&
      p.attributes['lk.agent.name'] === __AGENT_NAME__ &&
      p.attributes['yam.page'] === room.localParticipant.identity,
  );
  const agentState = agent?.attributes['lk.agent.state'];

  const send = useCallback(
    async (text: string) => {
      if (!agent) return notice('No model in the room yet.', 'error');
      // A task is a new episode: the column starts over with its goal.
      update(() => [{ kind: 'user', id: `u${seq.current++}`, text }]);
      try {
        await room.localParticipant.sendText(text, { topic: 'lk.chat', destinationIdentities: [agent.identity] });
      } catch (e) {
        notice(`Not sent: ${e instanceof Error ? e.message : e}`, 'error');
      }
    },
    [room, agent, update, notice],
  );

  /** An RPC, its reply or error shown as a notice. The agent's `yam.stop` (its reply and any
   * running cell) and `yam.reset` (a new episode); the robot's `emergency_stop`, called
   * directly (Portal RPCs are LiveKit RPCs with JSON arguments), so it works without an agent. */
  const call = useCallback(
    async (peer: 'agent' | 'robot', method: string, name: string, responseTimeout = 10_000) => {
      const to = peer === 'agent' ? agent : robot;
      if (!to) return notice(`${name} failed: no ${peer} in the room.`, 'error');
      try {
        const reply = await room.localParticipant.performRpc({ destinationIdentity: to.identity, method, payload: '{}', responseTimeout });
        if (reply) notice(reply.startsWith('"') ? JSON.parse(reply) : reply);
      } catch (e) {
        notice(`${name} failed: ${e instanceof Error ? e.message : e}`, 'error');
      }
    },
    [room, agent, robot, notice],
  );
  const stop = () => call('agent', 'yam.stop', 'Stop');
  const reset = () => call('agent', 'yam.reset', 'Reset', 45_000); // a reset rebuilds the scene
  const estop = () => call('robot', 'emergency_stop', 'Emergency stop');

  return { room, status, error, items, robot, agent, agentState, samples, send, stop, reset, estop };
}

export function trackOf(robot: RemoteParticipant | undefined, name: string) {
  if (!robot) return undefined;
  for (const pub of robot.trackPublications.values()) {
    if (pub.trackName === name) return { participant: robot as Participant, publication: pub, source: pub.source };
  }
  return undefined;
}
