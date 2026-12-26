// Run this worktree's Worker on this machine without wrangler: plain Node, FakeD1 (in-memory SQLite
// with schema.sql) for the database and dist/ (export.py) for the static files. For trying the live
// layer end to end: `openua push` -> http://127.0.0.1:<port>/ingest/live, then open the portal.
//
//   OPENUA_ACCESS_KEY=... OPENUA_PUSH_KEY=... [PUBLIC_DEMO=1] [COPILOT_GUEST_DAILY=0] [REPO_URL=...] node dev/local.js [port]
//   open http://127.0.0.1:<port>/open/<OPENUA_ACCESS_KEY> once (sets the cookie), then /
//
// Not for production: no rate limits, no edge cache, and the database lives only as long as the process.
// Text is gzipped like Cloudflare does. Logs one line per /api and /ingest request (path, status).
import { createHash } from 'node:crypto';
import { readFile } from 'node:fs/promises';
import { createServer } from 'node:http';
import { extname, join, normalize } from 'node:path';
import { Readable } from 'node:stream';
import { createGzip } from 'node:zlib';

import worker from '../src/worker.js';
import { FakeD1 } from '../test/fake-d1.js';

const PORT = Number(process.argv[2] || 8898);
const DIST = new URL('../dist/', import.meta.url).pathname;
const TYPES = { '.html': 'text/html; charset=utf-8', '.js': 'text/javascript; charset=utf-8', '.css': 'text/css; charset=utf-8',
  '.json': 'application/json; charset=utf-8', '.txt': 'text/plain; charset=utf-8', '.ndjson': 'text/plain; charset=utf-8', '.svg': 'image/svg+xml',
  '.woff2': 'font/woff2', '.png': 'image/png' };
// Cloudflare compresses text on the way out; do the same, so local timings and sizes are honest.
const COMPRESSIBLE = /^(?:text\/|application\/(?:json|xml|javascript))/;

/** Like the Workers asset store: decoded path, index.html for /, an ETag, and 304 on If-None-Match. */
const assets = {
  async fetch(request) {
    let path = decodeURIComponent(new URL(request.url).pathname);
    if (path.endsWith('/')) path += 'index.html';
    const file = normalize(join(DIST, path));
    if (!file.startsWith(DIST)) return new Response('Not found', { status: 404 });
    let body;
    try {
      body = await readFile(file);
    } catch (_) {
      return new Response('Not found', { status: 404 });
    }
    const etag = `"${createHash('sha1').update(body).digest('hex').slice(0, 20)}"`;
    if (request.headers.get('If-None-Match') === etag) return new Response(null, { status: 304, headers: { ETag: etag } });
    return new Response(body, { headers: { 'Content-Type': TYPES[extname(file)] || 'application/octet-stream', ETag: etag } });
  },
};

const env = {
  OPENUA_ACCESS_KEY: process.env.OPENUA_ACCESS_KEY || '',
  OPENUA_PUSH_KEY: process.env.OPENUA_PUSH_KEY || '',
  OPENUA_MODEL: 'claude-opus-5-5',
  PUBLIC_DEMO: process.env.PUBLIC_DEMO || '0',
  COPILOT_GUEST_DAILY: process.env.COPILOT_GUEST_DAILY,
  REPO_URL: process.env.REPO_URL,
  ASSETS: assets,
  DB: new FakeD1(),
};
const ctx = { waitUntil(promise) { promise.catch((error) => console.error('waitUntil failed:', error)); } };

createServer(async (req, res) => {
  const chunks = [];
  for await (const chunk of req) chunks.push(chunk);
  const headers = new Headers();
  for (const [name, value] of Object.entries(req.headers)) if (typeof value === 'string') headers.set(name, value);
  const init = { method: req.method, headers };
  if (!['GET', 'HEAD'].includes(req.method)) init.body = Buffer.concat(chunks);
  // The Worker sets Secure cookies; browsers accept them on http://127.0.0.1 (a trustworthy origin).
  const response = await worker.fetch(new Request(`http://127.0.0.1:${PORT}${req.url}`, init), env, ctx);
  const path = req.url.split('?')[0];
  if (path.startsWith('/api/') || path.startsWith('/ingest/')) console.log(`${new Date().toISOString()} ${req.method} ${req.url} ${response.status}`);
  const out = Object.fromEntries(response.headers);
  const gzip = response.body && COMPRESSIBLE.test(out['content-type'] || '') && /\bgzip\b/.test(req.headers['accept-encoding'] || '');
  if (gzip) {
    out['content-encoding'] = 'gzip';
    delete out['content-length'];
  }
  res.writeHead(response.status, out);
  if (!response.body) res.end();
  else if (gzip) Readable.fromWeb(response.body).pipe(createGzip()).pipe(res);
  else Readable.fromWeb(response.body).pipe(res);
}).listen(PORT, '127.0.0.1', () => console.log(`OpenUA Worker (local, FakeD1) on http://127.0.0.1:${PORT}`));
