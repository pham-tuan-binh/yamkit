// A video of the page replaying a recorded episode. yam-render runs it, after writing public/replay/<name>/:
//   node render.mjs <name> <out.mp4> [fps] [speed]
// Starts the page's dev server, opens ?replay=<name> in a headless browser, steps the episode's clock and
// pipes a picture of every step to ffmpeg. The last frame holds for two seconds.
import { spawn } from 'node:child_process';
import { chromium } from 'playwright';

const [name, out, fpsArg = '15', speedArg = '1'] = process.argv.slice(2);
if (!name || !out) throw new Error('usage: node render.mjs <name> <out.mp4> [fps] [speed]');
const fps = Number(fpsArg);
const speed = Number(speedArg);
const port = 5179;
const url = `http://localhost:${port}/?replay=${encodeURIComponent(name)}`;

const server = spawn('pnpm', ['exec', 'vite', '--port', String(port), '--strictPort'], { stdio: 'ignore' });
const ffmpeg = spawn('ffmpeg', ['-loglevel', 'error', '-y', '-f', 'image2pipe', '-framerate', String(fps), '-c:v', 'png', '-i', '-',
  '-c:v', 'libx264', '-crf', '21', '-pix_fmt', 'yuv420p', '-movflags', '+faststart', out], { stdio: ['pipe', 'inherit', 'inherit'] });
const write = (png) => new Promise((done) => (ffmpeg.stdin.write(png) ? done() : ffmpeg.stdin.once('drain', done)));
let browser;
try {
  for (let i = 0; ; i++) { // the dev server takes a moment
    if (await fetch(url).then((r) => r.ok, () => false)) break;
    if (i > 120) throw new Error('the page did not start');
    await new Promise((r) => setTimeout(r, 250));
  }
  browser = await chromium.launch();
  const page = await browser.newPage({ viewport: { width: 1440, height: 900 } });
  page.on('pageerror', (e) => console.log('[render] page error:', e.message));
  await page.goto(url);
  await page.waitForFunction(() => window.__yam?.ready, null, { timeout: 120000 });
  await page.evaluate(() => document.fonts.ready);
  const duration = await page.evaluate(() => window.__yam.duration);
  const count = Math.max(Math.ceil((duration / speed) * fps), 1);
  let png;
  for (let k = 0; k <= count; k++) {
    await page.evaluate((t) => window.__yam.seek(t), Math.min((k / fps) * speed, duration + 3)); // past the end: the last turn's result
    await page.waitForTimeout(40); // the turns' column scrolls to the newest
    png = await page.screenshot();
    await write(png);
    if (k % (fps * 10) === 0) console.log(`[render] ${k} of ${count} frames`);
  }
  for (let k = 0; k < 2 * fps; k++) await write(png);
} finally {
  await browser?.close();
  ffmpeg.stdin.end();
  await new Promise((done) => ffmpeg.on('close', done));
  server.kill();
}
