// Records docs/images/tour.webp: a short walk through the real portal on the bundled sample.
//
//   .venv/bin/openua demo --port 8853 --no-open &
//   npm install --no-save playwright && npx playwright install chromium
//   node scripts/record_tour.mjs http://127.0.0.1:8853 docs/images/tour.webp      (needs img2webp from libwebp)
//
// The dot is drawn over the page to show what is being clicked; everything else is the page itself.
import { execFileSync } from 'node:child_process';
import { mkdtempSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';

const [base, out] = process.argv.slice(2);
const { chromium } = await import(process.env.PLAYWRIGHT || 'playwright').then((m) => m.default || m);
const SIZE = { width: 1200, height: 720 };
const STEP_MS = 80; // the shortest time between two frames

const browser = await chromium.launch({ executablePath: process.env.CHROMIUM || undefined });
const context = await browser.newContext({ viewport: SIZE, locale: 'en-US' });
const page = await context.newPage();
await page.addInitScript(() => {
  addEventListener('DOMContentLoaded', () => {
    const dot = document.createElement('div');
    dot.id = 'tour-dot';
    dot.style.cssText = 'position:fixed;z-index:99999;left:0;top:0;width:22px;height:22px;margin:-11px;border-radius:50%;background:rgb(0 118 237/.55);box-shadow:0 0 0 2px #fff;pointer-events:none;opacity:0;transition:opacity .2s;transform:translate(640px,520px)';
    document.documentElement.append(dot);
  });
});

let at = { x: 640, y: 520 };
const ease = (t) => (t < 0.5 ? 4 * t ** 3 : 1 - (-2 * t + 2) ** 3 / 2);
const wait = (ms) => page.waitForTimeout(ms);
const dot = (x, y, size = 1, opacity = 1) => page.evaluate(([a, b, c, d]) => {
  Object.assign(document.getElementById('tour-dot').style, { transform: `translate(${a}px,${b}px) scale(${c})`, opacity: d });
}, [x, y, size, opacity]);

async function glide(steps, move) {
  for (let i = 1; i <= steps; i += 1) { await move(ease(i / steps)); await wait(24); }
}

async function click(selector) {
  const box = await page.locator(selector).first().boundingBox();
  const to = { x: box.x + Math.min(box.width / 2, 90), y: box.y + box.height / 2 };
  const from = at;
  await glide(16, (t) => dot(from.x + (to.x - from.x) * t, from.y + (to.y - from.y) * t));
  at = to;
  await dot(to.x, to.y, 0.65);
  await page.mouse.click(to.x, to.y);
  await wait(120);
  await dot(to.x, to.y, 1, 0);
}

async function scroll(by) {
  const start = await page.evaluate(() => scrollY);
  await glide(22, (t) => page.evaluate((y) => scrollTo(0, y), start + by * t));
}

await page.goto(base);
await page.waitForSelector('main h1');
await wait(1800);

const session = await context.newCDPSession(page);
const frames = [];
session.on('Page.screencastFrame', ({ data, metadata, sessionId }) => {
  frames.push({ data, time: metadata.timestamp * 1000 });
  session.send('Page.screencastFrameAck', { sessionId });
});
await session.send('Page.startScreencast', { format: 'png' });

await wait(900);
await scroll(420);
await wait(500);
await click('main a[href="#/t/finance"]:visible >> nth=-1');
await wait(900);
await click('main a[href="#/v/exchange-rates"]');
await wait(1100);
await scroll(380);
await wait(800);
await page.evaluate(() => { location.hash = '#/v/economy-inflation'; });
await wait(1500);
await scroll(330);
await wait(900);
await page.evaluate(() => { location.hash = '#/v/region-odesa'; });
await wait(1500);
await scroll(420);
await wait(700);
await scroll(-420);
await click('header button:has-text("Українська")');
await wait(1500);
await click('header a[href="#/"]');
await wait(1700);
const end = Date.now();
await session.send('Page.stopScreencast');
await browser.close();

// One frame per STEP_MS at most, each shown for as long as the page really looked like that.
const kept = frames.filter((f, i) => i === 0 || Math.floor(f.time / STEP_MS) !== Math.floor(frames[i - 1].time / STEP_MS));
const folder = mkdtempSync(join(tmpdir(), 'tour-'));
const args = ['-loop', '0', '-min_size', '-kmax', '30'];
kept.forEach((frame, i) => {
  const file = join(folder, `${String(i).padStart(4, '0')}.png`);
  writeFileSync(file, Buffer.from(frame.data, 'base64'));
  const shown = Math.max(20, Math.round((kept[i + 1]?.time ?? end) - frame.time));
  args.push('-d', String(shown), '-lossy', '-q', '62', '-m', '4', file);
});
execFileSync('img2webp', [...args, '-o', out], { stdio: ['ignore', 'ignore', 'inherit'] });
console.log(`${kept.length} frames, ${((end - kept[0].time) / 1000).toFixed(1)} s, from ${folder}`);
