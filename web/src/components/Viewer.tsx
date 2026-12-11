import { type TrackReference, VideoTrack } from '@livekit/components-react';
import type { RemoteParticipant } from 'livekit-client';
import { useEffect, useRef } from 'react';
import { type Samples, trackOf } from '../session';

const ARMS = ['left_arm', 'right_arm'];

/** The stage: the cameras the model sees. The top view large, the two wrist views beside it; the joint plots
 * slide over the bottom when asked for. */
export function Stage({ robot, samples, plots, onClosePlots }: { robot?: RemoteParticipant; samples: Samples; plots: boolean; onClosePlots: () => void }) {
  return (
    <div className="relative grid min-h-0 min-w-0 grid-cols-[minmax(0,2fr)_minmax(0,1fr)] grid-rows-2 gap-3">
      <Camera robot={robot} name="top" label="top" className="row-span-2" />
      <Camera robot={robot} name="left_wrist" label="left wrist" dot="bg-left" />
      <Camera robot={robot} name="right_wrist" label="right wrist" dot="bg-right" />
      {plots && (
        <div className="absolute inset-x-0 bottom-0 grid h-[42%] grid-cols-2 gap-3 rounded-l bg-[rgba(12,14,16,0.92)] p-3 backdrop-blur">
          {ARMS.map((a) => (
            <Plot key={a} group={a} samples={samples} />
          ))}
          <button type="button" onClick={onClosePlots} title="Close the plots" className="absolute right-2 top-2 grid size-8 place-content-center rounded-s text-muted hover:bg-raised2 hover:text-strong">
            ✕
          </button>
        </div>
      )}
    </div>
  );
}

function Camera({ robot, name, label, dot, className = '' }: { robot?: RemoteParticipant; name: string; label: string; dot?: string; className?: string }) {
  const ref = trackOf(robot, name);
  const live = !!ref?.publication.track;
  return (
    <div className={`relative min-h-0 overflow-hidden rounded-l bg-stage ${className}`}>
      {live && <VideoTrack trackRef={ref as TrackReference} className="size-full object-cover" />}
      <span className="absolute left-3 top-3 flex items-center gap-2 rounded-s bg-[rgba(12,14,16,0.72)] px-2 py-1 text-xs text-fg">
        {dot && <span className={`size-2 rounded-full ${dot}`} />}
        {label}
      </span>
      {!live && <span className="absolute inset-0 grid place-content-center text-s text-muted">no picture yet</span>}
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
      g.font = '11px ui-monospace, "SF Mono", Menlo, Consolas, monospace';
      g.lineWidth = 1;
      g.textBaseline = 'middle';
      g.textAlign = 'right';
      for (let v = Math.ceil(lo / (step / 2)) * (step / 2); v <= hi; v += step / 2) {
        const major = Math.abs(v / step - Math.round(v / step)) < 1e-6;
        g.strokeStyle = major ? '#23282d' : '#1a1e22';
        g.beginPath();
        g.moveTo(left, px(y(v)));
        g.lineTo(right, px(y(v)));
        g.stroke();
        if (major) {
          g.fillStyle = '#5d656e';
          g.fillText(formatTick(v, step), left - 6, y(v));
        }
      }
      // Seconds back from the newest sample: a line every second, labelled every other.
      g.textBaseline = 'top';
      g.textAlign = 'center';
      for (let sec = 0; sec <= WINDOW_US / 1e6; sec++) {
        const at = px(x(end - sec * 1e6));
        g.strokeStyle = sec % 2 === 0 ? '#23282d' : '#1a1e22';
        g.beginPath();
        g.moveTo(at, top);
        g.lineTo(at, bottom);
        g.stroke();
        if (sec % 2 === 0 && sec < WINDOW_US / 1e6) {
          g.fillStyle = '#5d656e';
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
    <div className="relative min-h-0 overflow-hidden">
      <canvas ref={canvas} className="absolute inset-0 size-full" />
      <div className="pointer-events-none absolute inset-x-2 top-1 flex items-center gap-3 pr-8">
        <span className="flex items-center gap-2 text-xs text-fg">
          <span className={`size-2 rounded-full ${group.startsWith('left') ? 'bg-left' : 'bg-right'}`} />
          {group.replace('_', ' ')}
        </span>
        <div ref={legend} className="flex gap-2 font-mono text-xs" />
        <span className="grow" />
        <span className="font-mono text-xs text-faint">— measured · - - commanded</span>
      </div>
    </div>
  );
}
