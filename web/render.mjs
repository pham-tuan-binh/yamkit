// A video of the page replaying a recorded episode. yam-render runs it, after writing public/replay/<name>/:
//   node render.mjs <name> <out.mp4> [fps] [speed] [workers] [width] [height]
// Starts the page's dev server and opens ?replay=<name> in several headless pages at once. Each page takes
// its own stretch of the episode: it steps the episode's clock, and pipes a JPEG of every step to its own
// ffmpeg. The stretches are then joined without encoding again. The last frame holds for two seconds.
import { spawn } from 'node:child_process';
import { once } from 'node:events';
import { rmSync, writeFileSync } from 'node:fs';
import { availableParallelism } from 'node:os';
import { chromium } from 'playwright';

const [name, out, fpsArg = '15', speedArg = '1', workersArg = '0', widthArg = '1440', heightArg = '900'] = process.argv.slice(2);
if (!name || !out) throw new Error('usage: node render.mjs <name> <out.mp4> [fps] [speed] [workers] [width] [height]');
const fps = Number(fpsArg);
const speed = Number(speedArg);
const viewport = { width: Number(widthArg), height: Number(heightArg) };
const port = 5179;
const url = `http://localhost:${port}/?replay=${encodeURIComponent(name)}`;

const server = spawn('pnpm', ['exec', 'vite', '--port', String(port), '--strictPort'], { stdio: 'ignore' });
const parts = [];
let browser;
try {
  for (let i = 0; ; i++) { // the dev server takes a moment
    if (await fetch(url).then((r) => r.ok, () => false)) break;
    if (i > 120) throw new Error('the page did not start');
    await new Promise((r) => setTimeout(r, 250));
  }
  browser = await chromium.launch();
  const open = async () => {
    const page = await browser.newPage({ viewport });
    page.on('pageerror', (e) => console.log('[render] page error:', e.message));
    await page.goto(url);
    await page.waitForFunction(() => window.__yam?.ready, null, { timeout: 120000 });
    await page.evaluate(() => document.fonts.ready);
    return page;
  };
  const first = await open();
  const duration = await first.evaluate(() => window.__yam.duration);
  const count = Math.max(Math.ceil((duration / speed) * fps), 1) + 1; // frames 0..count-1
  const workers = Math.max(1, Math.min(Number(workersArg) || Math.min(8, Math.ceil(availableParallelism() / 2)), Math.ceil(count / fps)));
  const pages = [first, ...(await Promise.all(Array.from({ length: workers - 1 }, open)))];
  console.log(`[render] ${count} frames on ${workers} pages`);

  let done = 0;
  const started = Date.now();
  const stretch = async (page, w) => {
    const from = Math.floor((count * w) / workers), to = Math.floor((count * (w + 1)) / workers);
    const part = `${out}.part${w}.ts`;
    parts[w] = part;
    const ffmpeg = spawn('ffmpeg', ['-loglevel', 'error', '-y', '-f', 'image2pipe', '-framerate', String(fps), '-c:v', 'mjpeg', '-i', '-',
      '-vf', 'scale=trunc(iw/2)*2:trunc(ih/2)*2', '-c:v', 'libx264', '-preset', 'veryfast', '-crf', '20', '-pix_fmt', 'yuv420p', '-f', 'mpegts', part],
      { stdio: ['pipe', 'inherit', 'inherit'] });
    const write = async (jpeg) => { if (!ffmpeg.stdin.write(jpeg)) await once(ffmpeg.stdin, 'drain'); };
    let jpeg;
    for (let k = from; k < to; k++) {
      // seek() returns once the three pictures are decoded and the page has drawn; one more frame lets the
      // turns' column scroll to the newest. Past the end: the last turn's result.
      await page.evaluate(async (t) => {
        await window.__yam.seek(t);
        await new Promise((r) => requestAnimationFrame(r));
      }, Math.min((k / fps) * speed, duration + 3));
      jpeg = await page.screenshot({ type: 'jpeg', quality: 92 });
      await write(jpeg);
      if (++done % (fps * 20) === 0) console.log(`[render] ${done} of ${count} frames, ${(done / ((Date.now() - started) / 1000)).toFixed(1)} a second`);
    }
    if (w === workers - 1) for (let k = 0; k < 2 * fps; k++) await write(jpeg);
    ffmpeg.stdin.end();
    const [code] = await once(ffmpeg, 'close');
    if (code) throw new Error(`ffmpeg failed on part ${w}`);
  };
  await Promise.all(pages.map(stretch));

  const list = `${out}.parts.txt`;
  parts.push(list);
  writeFileSync(list, parts.slice(0, workers).map((p) => `file '${p.replace(/'/g, "'\\''")}'\n`).join(''));
  const join = spawn('ffmpeg', ['-loglevel', 'error', '-y', '-f', 'concat', '-safe', '0', '-i', list, '-c', 'copy', '-movflags', '+faststart', out], { stdio: 'inherit' });
  const [code] = await once(join, 'close');
  if (code) throw new Error('ffmpeg could not join the parts');
  console.log(`[render] ${out}: ${count} frames in ${((Date.now() - started) / 1000).toFixed(0)} s`);
} finally {
  await browser?.close();
  for (const p of parts) rmSync(p, { force: true });
  server.kill();
}
