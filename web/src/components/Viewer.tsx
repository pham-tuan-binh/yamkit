import { type TrackReference, VideoTrack } from '@livekit/components-react';
import type { RemoteParticipant } from 'livekit-client';
import { useEffect, useRef, useState } from 'react';
import { type Samples, trackOf } from '../session';
import { Splitter } from './Splitter';

/** As the Rerun observer lays it out: color cameras, their depth beneath,
 * then each arm's joints with the executed actions overlaid. */
const CAMERAS = ['left_wrist', 'top', 'right_wrist'];
const ARMS = ['left_arm', 'right_arm'];

/** One flat grid, 1px lines between its cells: the six camera feeds fill their cells (cropped to fit), and the
 * boundary with the plots below drags to give either more height. */
export function Viewer({ robot, samples }: { robot?: RemoteParticipant; samples: Samples }) {
  const [cameras, setCameras] = useState(() => Number(localStorage.getItem('camera-share')) || 0.62);
  return (
    <div className="relative grid h-full min-h-0 gap-px bg-separator2" style={{ gridTemplateRows: `${cameras}fr ${1 - cameras}fr` }}>
      <div className="grid min-h-0 grid-cols-3 grid-rows-2 gap-px">
        {CAMERAS.map((c) => (
          <Camera key={c} robot={robot} name={c} label={c.replace('_', ' ')} />
        ))}
        {CAMERAS.map((c) => (
          <Camera key={`${c}_depth`} robot={robot} name={`${c}_depth`} label={`${c.replace('_', ' ')} depth`} />
        ))}
      </div>
      <div className="grid min-h-0 grid-cols-2 gap-px">
        {ARMS.map((a) => (
          <Plot key={a} group={a} samples={samples} />
        ))}
      </div>
      <Splitter
        vertical={false}
        at={`${cameras * 100}%`}
        onDrag={(y, total) => setCameras(Math.min(Math.max(y / total, 0.2), 0.85))}
        onDone={() => localStorage.setItem('camera-share', String(cameras))}
      />
    </div>
  );
}

function Tile({ label, children, live }: { label: string; children?: React.ReactNode; live: boolean }) {
  return (
    <div className="relative min-h-0 overflow-hidden bg-bg0">
      {children}
      <span className="absolute bottom-2 left-2 bg-bg0/65 px-2 py-0.5 font-mono text-[11px] text-fg1 backdrop-blur">
        {label}
      </span>
      {!live && (
        <span className="absolute inset-0 grid place-content-center font-mono text-[11px] uppercase tracking-[0.14em] text-fg4">
          no signal
        </span>
      )}
    </div>
  );
}

function Camera({ robot, name, label }: { robot?: RemoteParticipant; name: string; label: string }) {
  const ref = trackOf(robot, name);
  const live = !!ref?.publication.track;
  return (
    <Tile label={label} live={live}>
      {live && <VideoTrack trackRef={ref as TrackReference} className="size-full object-cover" />}
    </Tile>
  );
}

const COLORS = ['#1fd5f9', '#dc85ff', '#f5c26b', '#5be49b', '#ff7566', '#7c9cff', '#e6e6e6'];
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

      // The grid, as Rerun draws it: major lines at round values, fainter ones between.
      const step = niceStep((hi - lo) / Math.max(2, Math.floor((bottom - top) / 48)));
      g.font = '10px CommitMono, ui-monospace, monospace';
      g.lineWidth = 1;
      g.textBaseline = 'middle';
      g.textAlign = 'right';
      for (let v = Math.ceil(lo / (step / 2)) * (step / 2); v <= hi; v += step / 2) {
        const major = Math.abs(v / step - Math.round(v / step)) < 1e-6;
        g.strokeStyle = major ? '#262626' : '#151515';
        g.beginPath();
        g.moveTo(left, px(y(v)));
        g.lineTo(right, px(y(v)));
        g.stroke();
        if (major) {
          g.fillStyle = '#666';
          g.fillText(formatTick(v, step), left - 6, y(v));
        }
      }
      // Seconds back from the newest sample: a line every second, labelled every other.
      g.textBaseline = 'top';
      g.textAlign = 'center';
      for (let sec = 0; sec <= WINDOW_US / 1e6; sec++) {
        const at = px(x(end - sec * 1e6));
        g.strokeStyle = sec % 2 === 0 ? '#262626' : '#151515';
        g.beginPath();
        g.moveTo(at, top);
        g.lineTo(at, bottom);
        g.stroke();
        if (sec % 2 === 0 && sec < WINDOW_US / 1e6) {
          g.fillStyle = '#666';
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
    <div className="relative min-h-0 overflow-hidden bg-bg0">
      <canvas ref={canvas} className="absolute inset-0 size-full" />
      <div className="pointer-events-none absolute inset-x-2.5 top-2 flex items-center gap-3">
        <span className="font-mono text-[11px] text-fg1">{group.replace('_', ' ')}</span>
        <div ref={legend} className="flex gap-2 font-mono text-[10px]" />
        <span className="grow" />
        <span className="font-mono text-[10px] text-fg4">— state · - - action</span>
      </div>
    </div>
  );
}
