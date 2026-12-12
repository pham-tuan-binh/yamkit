/** `?demo`: the page with a made-up episode and no room, to judge the design with every element on screen: the
 * task, the start, turns that went fine, failed, finished and are still running, a notice, the frames the model
 * saw, drawn camera pictures and moving joint plots. `?demo=ready` shows it idle instead of running. */
import type { RemoteParticipant } from 'livekit-client';
import { Room } from 'livekit-client';
import { useEffect, useMemo } from 'react';
import { type Item, Samples, type useYamSession } from './session';

export const DEMO = new URLSearchParams(location.search).has('demo');
const RUNNING = new URLSearchParams(location.search).get('demo') !== 'ready';

/** A camera's picture: a table seen from above or from a wrist, with two bottles and a bin, drawn on a canvas. */
function scene(view: 'top' | 'left_wrist' | 'right_wrist'): string {
  const c = document.createElement('canvas');
  c.width = 640;
  c.height = 480;
  const g = c.getContext('2d')!;
  const sky = g.createLinearGradient(0, 0, 0, 480);
  sky.addColorStop(0, '#2a2622');
  sky.addColorStop(1, '#141210');
  g.fillStyle = sky;
  g.fillRect(0, 0, 640, 480);
  const table = view === 'top' ? [60, 60, 520, 360] : [0, 180, 640, 300];
  g.fillStyle = '#6b5a45';
  g.fillRect(table[0], table[1], table[2], table[3]);
  g.fillStyle = '#2f3a44'; // the bin
  if (view === 'top') g.fillRect(420, 120, 120, 120);
  else g.fillRect(view === 'left_wrist' ? 430 : 40, 200, 170, 140);
  const bottles = view === 'top' ? [[220, 260], [300, 180]] : view === 'left_wrist' ? [[220, 300], [330, 260]] : [[280, 280], [400, 250]];
  for (const [x, y] of bottles) {
    g.fillStyle = 'rgba(190, 220, 235, 0.85)';
    g.fillRect(x - 18, y - 55, 36, 110);
    g.fillStyle = '#d9e4ea';
    g.fillRect(x - 9, y - 72, 18, 18);
  }
  if (view !== 'top') {
    g.fillStyle = '#1b1b1b'; // the gripper's fingers in front of the lens
    g.fillRect(40, 380, 90, 100);
    g.fillRect(510, 380, 90, 100);
  }
  return c.toDataURL('image/png');
}

function items(stills: Record<string, string>): Item[] {
  const frame = (view: keyof typeof stills) => ({ tag: `[image: camera ${view}]`, src: stills[view] });
  const list: Item[] = [
    { kind: 'user', id: 'u', text: 'Put the plastic bottles in the bin.' },
    {
      kind: 'cell', id: 'c0', n: 0, code: '', running: false, status: 'ok', images: [frame('top')],
      text: 'Task: put the plastic bottles in the bin.\n\n# Robot state\nleft tool (0.20, 0.25, 0.15), gripper open\nright tool (0.20, -0.25, 0.15), gripper open',
    },
    { kind: 'agent', id: 'a1', done: true, text: 'Two bottles stand on the table and the bin is on the left. I will **look** first:\n- find the bottles with `robot.look()`\n- take the nearer one with the right arm' },
    {
      kind: 'cell', id: 'c1', n: 1, running: false, status: 'ok', images: [frame('top'), frame('right_wrist')],
      code: 'objs = robot.look("top")\nfor o in objs:\n    print(o.name, o.position)  # metres, workspace frame',
      text: 'bottle_1 (0.31, -0.08, 0.04)\nbottle_2 (0.27, 0.12, 0.04)\nbin (0.42, 0.30, 0.00)',
    },
    { kind: 'agent', id: 'a2', done: true, text: 'Grasping bottle_1 with the right arm, from above.' },
    {
      kind: 'cell', id: 'c2', n: 2, running: false, status: 'error', images: [],
      code: 'robot.move(right=(0.31, -0.08, 0.04), right_gripper=0)',
      text: 'Traceback (most recent call last):\n  File "<cell 2>", line 1, in <module>\nRobotError: 4002 out of reach: right arm to (0.31, -0.08, 0.04)',
    },
    { kind: 'notice', id: 'n1', tone: 'info', text: 'The right arm stopped short of its pose by 1.4 cm.' },
    { kind: 'agent', id: 'a3', done: true, text: 'Out of reach from above; approaching from the side, then dropping it in the bin.' },
    {
      kind: 'cell', id: 'c3', n: 3, running: false, status: 'ok', done: 'both bottles are in the bin', images: [frame('top')],
      code: 'robot.move(right=(0.29, -0.06, 0.07), right_quat=(0.7071, 0, 0.7071, 0))\nrobot.set_grippers(right=0)\nrobot.move(right=(0.40, 0.28, 0.20))\nrobot.set_grippers(right=1)\ndone("both bottles are in the bin")',
      text: 'moved in 2.1 s\ngrasped: something between the fingers\nmoved in 1.8 s\nreleased',
    },
  ];
  if (RUNNING)
    list.push(
      { kind: 'user', id: 'u2', text: 'Now put them back on the table.' },
      { kind: 'agent', id: 'a4', done: true, text: 'Taking bottle_1 out of the bin first.' },
      { kind: 'cell', id: 'c4', n: 4, running: true, images: [], code: 'robot.move(right=(0.40, 0.28, 0.12))\nrobot.set_grippers(right=0)' },
    );
  return list;
}

const FIELDS = ['joint_1', 'joint_2', 'joint_3', 'joint_4', 'joint_5', 'joint_6', 'gripper'];

/** The session's shape, made up: a room that never connects, a robot with no tracks, an agent that is working. */
export function useDemoSession() {
  const stills = useMemo(() => ({ top: scene('top'), left_wrist: scene('left_wrist'), right_wrist: scene('right_wrist') }), []);
  const demo = useMemo(
    () => ({
      room: new Room(),
      status: 'connected' as const,
      error: '',
      items: items(stills),
      robot: { identity: 'yam-robot', trackPublications: new Map() } as unknown as RemoteParticipant,
      agent: { identity: 'yam-agent' } as unknown as RemoteParticipant,
      agentState: (RUNNING ? 'thinking' : 'listening') as ReturnType<typeof useYamSession>['agentState'],
      samples: new Samples(),
      send: async () => {},
      stop: async () => {},
      reset: async () => {},
      estop: async () => {},
      stills,
    }),
    [stills],
  );

  // Joints moving slowly, the commands leading the measurements a little.
  useEffect(() => {
    const start = performance.now();
    const tick = () => {
      const t = (performance.now() - start) / 1000;
      const ts = Math.round(performance.now() * 1000);
      for (const [g, side] of [['left_arm', 0], ['right_arm', 1]] as const) {
        const at = (lag: number) =>
          Object.fromEntries(FIELDS.map((f, i) => [`${g.split('_')[0]}_${f}`, i === 6 ? 0.5 + 0.45 * Math.sin((t - lag) * 0.6 + side) : 0.9 * Math.sin((t - lag) * (0.3 + i * 0.07) + i + side * 2)]));
        const fields = FIELDS.map((f) => `${g.split('_')[0]}_${f}`);
        demo.samples.push({ kind: 'state', group: g, ts, values: at(0.25), fields });
        demo.samples.push({ kind: 'action', group: g, ts, values: at(0) });
      }
    };
    const id = setInterval(tick, 66);
    return () => clearInterval(id);
  }, [demo]);

  return demo;
}
