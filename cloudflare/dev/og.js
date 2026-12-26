// The sharing previews (og:image, 1200×630) from real screenshots of the portal's home page, one per
// language. Run the Worker locally in public mode first, then:
//
//   PUBLIC_DEMO=1 OPENUA_ACCESS_KEY=x node dev/local.js 8898 &
//   node dev/og.js http://127.0.0.1:8898
//
// macOS (Google Chrome in /Applications, `sips` to scale). Writes public/og/openua-{uk,en}.png;
// export.py copies public/ into dist/ on the next publish.
import { execFileSync } from 'node:child_process';
import { mkdirSync, mkdtempSync, rmSync, statSync, writeFileSync } from 'node:fs';
import { tmpdir } from 'node:os';
import { join } from 'node:path';

import { waitFor, withPage } from './chrome.js';

const BASE = (process.argv[2] || 'http://127.0.0.1:8898').replace(/\/$/, '');
const OUT = new URL('../public/og/', import.meta.url).pathname;
const [WIDTH, HEIGHT, SCALE] = [1200, 630, 2]; // shot at 2x, scaled down: sharp text
// The home page is drawn: topic tiles with numbers are on screen and the fonts have loaded.
const READY = "document.querySelectorAll('#view a[href^=\"#/v/\"], #view .tile').length > 3 && document.fonts.status === 'loaded'";

mkdirSync(OUT, { recursive: true });
const scratch = mkdtempSync(join(tmpdir(), 'openua-og-'));
try {
  await withPage(async (page) => {
    await page.send('Emulation.setDeviceMetricsOverride', { width: WIDTH, height: HEIGHT, deviceScaleFactor: SCALE, mobile: false });
    for (const lang of ['uk', 'en']) {
      await page.send('Page.navigate', { url: `${BASE}/?lang=${lang}` });
      await waitFor(page, READY);
      await new Promise((resolve) => setTimeout(resolve, 800)); // let the last numbers settle
      const { data } = await page.send('Page.captureScreenshot', { format: 'png', captureBeyondViewport: false });
      const shot = join(scratch, `${lang}.png`);
      writeFileSync(shot, Buffer.from(data, 'base64'));
      const target = join(OUT, `openua-${lang}.png`);
      execFileSync('sips', ['-z', String(HEIGHT), String(WIDTH), shot, '--out', target], { stdio: 'ignore' });
      console.log(`${target}: ${Math.round(statSync(target).size / 1024)} KB`);
    }
  });
} finally {
  rmSync(scratch, { recursive: true, force: true });
}
