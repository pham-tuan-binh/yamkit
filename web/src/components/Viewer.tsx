import { type TrackReference, VideoTrack } from '@livekit/components-react';
import type { RemoteParticipant } from 'livekit-client';
import { useEffect, useRef, useState } from 'react';
import { GAP } from '../layout';
import { type Samples, trackOf } from '../session';
import { Splitter } from './Splitter';

const CAMERAS: [string, string][] = [['left_wrist', 'left wrist'], ['top', 'top'], ['right_wrist', 'right wrist']];
const ARMS = ['left_arm', 'right_arm'];

/** The stage: one camera large (the top one unless another is picked), the other two stacked at its right, and each
 * arm's joints beneath. Clicking a small camera makes it the large one. The large one starts whole at the feeds'
 * 4:3; dragging the boundary to the plots gives either more height, and the cameras then fill theirs. */
export function Stage({ robot, samples, stills, task }: { robot?: RemoteParticipant; samples: Samples; stills?: Record<string, string>; task?: string }) {
  const [cameras, setCameras] = useState<number | null>(() => Number(localStorage.getItem('camera-height')) || null);
  const [main, setMain] = useState(() => localStorage.getItem('camera-main') ?? 'top');
  const pick = (name: string) => {
    setMain(name);
    localStorage.setItem('camera-main', name);
  };
  const small = CAMERAS.map(([name]) => name).filter((n) => n !== main);
  const row = useRef<HTMLDivElement>(null);
  const [rowHeight, setRowHeight] = useState(0); // where the handle sits, as laid out
  useEffect(() => {
    const el = row.current;
    if (!el) return;
    const seen = new ResizeObserver(() => setRowHeight(el.offsetHeight));
    seen.observe(el);
    return () => seen.disconnect();
  }, []);
  return (
    <div className="relative grid min-h-0 min-w-0" style={{ gap: GAP, gridTemplateRows: `${cameras == null ? 'auto' : `${cameras}px`} minmax(0, 1fr)` }}>
      {/* Every camera keeps its element when the large one changes: only its place in the grid moves. */}
      <div ref={row} className="grid min-h-0 grid-cols-[minmax(0,2fr)_minmax(0,1fr)] grid-rows-2" style={{ gap: GAP }}>
        {CAMERAS.map(([name, label]) =>
          name === main ? (
            <Camera key={name} robot={robot} name={name} label={label} still={stills?.[name]} whole={cameras == null} task={task} style={{ gridColumn: 1, gridRow: '1 / span 2' }} />
          ) : (
            <Camera key={name} robot={robot} name={name} label={label} still={stills?.[name]} whole={false} style={{ gridColumn: 2, gridRow: small.indexOf(name) + 1 }} onPick={() => pick(name)} />
          ),
        )}
      </div>
      <div className="grid min-h-0 grid-cols-2" style={{ gap: GAP }}>
        {ARMS.map((a) => (
          <Plot key={a} group={a} samples={samples} />
        ))}
      </div>
      <Splitter
        vertical={false}
        at={`${rowHeight + GAP / 2}px`}
        onDrag={(y, total) => setCameras(Math.round(Math.min(Math.max(y - GAP / 2, 120), total - GAP - 160)))}
        onDone={() => cameras != null && localStorage.setItem('camera-height', String(cameras))}
        onReset={() => {
          setCameras(null);
          localStorage.removeItem('camera-height');
        }}
      />
    </div>
  );
}

function Camera({ robot, name, label, still, whole, task, style, onPick }: { robot?: RemoteParticipant; name: string; label: string; still?: string; whole: boolean; task?: string; style: React.CSSProperties; onPick?: () => void }) {
  const ref = trackOf(robot, name);
  const live = !!ref?.publication.track;
  return (
    <div
      style={style}
      onClick={onPick}
      title={onPick ? `Show ${label} large` : undefined}
      className={`relative min-h-0 overflow-hidden border border-line bg-stage ${whole ? 'aspect-[4/3]' : ''} ${onPick ? 'cursor-pointer outline-accent hover:outline-2' : ''}`}
    >
      {live ? <VideoTrack trackRef={ref as TrackReference} className="absolute inset-0 size-full object-cover" /> : still && <img src={still} alt="" className="absolute inset-0 size-full object-cover" />}
      {/* A replayed episode names its task on the large camera: a video of the page says what is being done. */}
      {task && (
        <span className="absolute bottom-10 left-2 max-w-[80%] bg-black/75 px-3 py-1.5 text-s text-strong backdrop-blur">
          <span className="label mr-2 text-muted">task</span>
          {task}
        </span>
      )}
      <span className="label absolute bottom-2 left-2 bg-black/65 px-2 py-0.5 text-fg backdrop-blur">{label}</span>
      {!live && !still && <span className="label absolute inset-0 grid place-content-center text-faint">no signal</span>}
    </div>
  );
}

const COLORS = ['#5b9cf6', '#e8964e', '#b48cf2', '#46b97a', '#d6a13d', '#e0605a', '#d4d9de'];
const WINDOW_US = 10e6;

/** A round grid step near `raw`: 1, 2 or 5 times a power of ten. */
function niceStep(raw: number) {
  const p = 10 ** Math.floor(Math.log10(raw));
  const r = raw / p;
  return (r <= 1 ? 1 : r <= 2 ? 2 : r <= 5 ? 5 : 10) * p;
}

function formatTick(v: number, step: number) {
  const digits = Math.max(0, -Math.floor(Math.log10(step)));
  return (Math.abs(v) < step / 1e6 ? 0 : v).toFixed(digits);
}

/** One arm's joints over the last 10 seconds: measured (solid) and commanded (dashed). */
function Plot({ group, samples }: { group: string; samples: Samples }) {
  const canvas = useRef<HTMLCanvasElement>(null);
  const legend = useRef<HTMLDivElement>(null);

  useEffect(() => {
    let frame = 0;
    let legendFor = '';
    const draw = () => {
      frame = requestAnimationFrame(draw);
      const el = canvas.current;
      if (!el) return;
      const dpr = window.devicePixelRatio || 1;
      const w = el.clientWidth;
      const h = el.clientHeight;
      if (el.width !== Math.round(w * dpr) || el.height !== Math.round(h * dpr)) {
        el.width = Math.round(w * dpr);
        el.height = Math.round(h * dpr);
      }
      const g = el.getContext('2d')!;
      g.setTransform(dpr, 0, 0, dpr, 0, 0);
      g.clearRect(0, 0, w, h);

      const state = samples.series.get(`state/${group}`) ?? [];
      const action = samples.series.get(`action/${group}`) ?? [];
      const fields = samples.fields.get(group) ?? Object.keys(state.at(-1)?.values ?? {});

      const key = fields.join();
      if (legend.current && legendFor !== key) {
        legendFor = key;
        legend.current.innerHTML = fields
          .map((f, i) => `<span style="color:${COLORS[i % COLORS.length]}">${f.replace(/^(left|right)_/, '').replace('joint_', 'j')}</span>`)
          .join('');
      }

      const end = Math.max(state.at(-1)?.ts ?? 0, action.at(-1)?.ts ?? 0);
      const start = end - WINDOW_US;
      let lo = Infinity;
      let hi = -Infinity;
      for (const list of [state, action])
        for (const s of list) if (s.ts >= start) for (const f of fields) { const v = s.values[f]; if (v !== undefined) { lo = Math.min(lo, v); hi = Math.max(hi, v); } }
      if (!Number.isFinite(lo)) [lo, hi] = [-1, 1]; // no data yet: the grid alone
      const pad = Math.max((hi - lo) * 0.08, 0.05);
      lo -= pad;
      hi += pad;

      const left = 40;
      const right = w - 8;
      const top = 30;
      const bottom = h - 20; // room for the time labels
      const x = (ts: number) => left + ((ts - start) / WINDOW_US) * (right - left);
      const y = (v: number) => bottom - ((v - lo) / (hi - lo)) * (bottom - top);
      const px = (v: number) => Math.round(v) + 0.5; // crisp 1px lines

      // Major lines at round values, fainter ones between.
      const step = niceStep((hi - lo) / Math.max(2, Math.floor((bottom - top) / 48)));
      g.font = '11px "JetBrains Mono Variable", ui-monospace, Menlo, monospace';
      g.lineWidth = 1;
      g.textBaseline = 'middle';
      g.textAlign = 'right';
      for (let v = Math.ceil(lo / (step / 2)) * (step / 2); v <= hi; v += step / 2) {
        const major = Math.abs(v / step - Math.round(v / step)) < 1e-6;
        g.strokeStyle = major ? '#1a1a1a' : '#121212';
        g.beginPath();
        g.moveTo(left, px(y(v)));
        g.lineTo(right, px(y(v)));
        g.stroke();
        if (major) {
          g.fillStyle = '#646363';
          g.fillText(formatTick(v, step), left - 6, y(v));
        }
      }
      // Seconds back from the newest sample: a line every second, labelled every other.
      g.textBaseline = 'top';
      g.textAlign = 'center';
      for (let sec = 0; sec <= WINDOW_US / 1e6; sec++) {
        const at = px(x(end - sec * 1e6));
        g.strokeStyle = sec % 2 === 0 ? '#1a1a1a' : '#121212';
        g.beginPath();
        g.moveTo(at, top);
        g.lineTo(at, bottom);
        g.stroke();
        if (sec % 2 === 0 && sec < WINDOW_US / 1e6) {
          g.fillStyle = '#646363';
          g.textAlign = sec === 0 ? 'right' : 'center'; // 'now' sits on the right edge
          g.fillText(sec === 0 ? 'now' : `-${sec}s`, at, bottom + 5);
        }
      }
      g.textAlign = 'left';
      if (!state.length || !fields.length) return;

      const line = (list: typeof state, f: string, color: string, dashed: boolean) => {
        g.strokeStyle = color;
        g.globalAlpha = dashed ? 0.55 : 1;
        g.lineWidth = dashed ? 1 : 1.5;
        g.setLineDash(dashed ? [3, 3] : []);
        g.beginPath();
        let started = false;
        for (const s of list) {
          if (s.ts < start) continue;
          const v = s.values[f];
          if (v === undefined) continue;
          if (started) g.lineTo(x(s.ts), y(v));
          else g.moveTo(x(s.ts), y(v));
          started = true;
        }
        g.stroke();
      };
      fields.forEach((f, i) => {
        const color = COLORS[i % COLORS.length];
        line(action, f, color, true);
        line(state, f, color, false);
      });
      g.globalAlpha = 1;
      g.setLineDash([]);
    };
    draw();
    return () => cancelAnimationFrame(frame);
  }, [group, samples]);

  return (
    <div className="relative min-h-0 overflow-hidden border border-line bg-stage">
      <canvas ref={canvas} className="absolute inset-0 size-full" />
      <div className="pointer-events-none absolute inset-x-3 top-2 flex items-center gap-3">
        <span className="label text-fg">{group.replace('_', ' ')}</span>
        <div ref={legend} className="flex gap-2 font-mono text-[11px]" />
        <span className="grow" />
        <span className="font-mono text-[11px] text-faint">— measured · - - commanded</span>
      </div>
    </div>
  );
}
