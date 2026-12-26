// Access gate. The copy is private; two kinds of visitors get in:
//   owner  — opened /open/<OPENUA_ACCESS_KEY> once; cookie = sha256 of the key (never the key itself)
//   tester — opened /open/<invite token> made on /admin; cookie = i.<invite id>.<HMAC of the id>
// Invite tokens are stored only as sha256 hashes in D1 (table invites); revoking an invite locks its
// cookie out within REVOKE_CACHE_MS. All comparisons hash both sides first, so they take the same time.

export const COOKIE = 'ou_access';
const MAX_AGE = 400 * 24 * 3600; // Chrome caps cookie lifetime at 400 days
const REVOKE_CACHE_MS = 60_000;
const INVITE_ID = /^[a-z0-9]{6,32}$/;
const encoder = new TextEncoder();
const inviteCache = new Map(); // invite id -> { active, name, at }

async function sha256(text) {
  return new Uint8Array(await crypto.subtle.digest('SHA-256', encoder.encode(text)));
}

export function hex(bytes) {
  return [...bytes].map((b) => b.toString(16).padStart(2, '0')).join('');
}

export async function sha256Hex(text) {
  return hex(await sha256(text));
}

/** Constant-time string comparison (both sides hashed to equal-length digests first). */
export async function safeEqual(a, b) {
  const [x, y] = await Promise.all([sha256(String(a)), sha256(String(b))]);
  let diff = 0;
  for (let i = 0; i < x.length; i += 1) diff |= x[i] ^ y[i];
  return diff === 0;
}

/** The owner cookie value: a one-way hash, so a leaked cookie does not reveal the link. */
export async function cookieToken(key) {
  return sha256Hex(`openua-access:${key}`);
}

async function inviteSignature(key, inviteId) {
  const hmacKey = await crypto.subtle.importKey('raw', encoder.encode(`openua-invite:${key}`), { name: 'HMAC', hash: 'SHA-256' }, false, ['sign']);
  return hex(new Uint8Array(await crypto.subtle.sign('HMAC', hmacKey, encoder.encode(`invite:${inviteId}`))));
}

export async function inviteCookie(key, inviteId) {
  return `i.${inviteId}.${await inviteSignature(key, inviteId)}`;
}

export function readCookie(request, name) {
  const header = request.headers.get('Cookie') || '';
  for (const part of header.split(';')) {
    const [k, ...v] = part.trim().split('=');
    if (k === name) return v.join('=');
  }
  return '';
}

/** Is this invite still active? Cached per isolate for a minute to keep D1 off the hot path. */
async function activeInvite(env, inviteId) {
  const hit = inviteCache.get(inviteId);
  if (hit && Date.now() - hit.at < REVOKE_CACHE_MS) return hit;
  if (!env.DB) return { active: false };
  const row = await env.DB.prepare('SELECT name, revoked_at FROM invites WHERE id = ?').bind(inviteId).first();
  const entry = { active: Boolean(row && !row.revoked_at), name: row?.name || '', at: Date.now() };
  inviteCache.set(inviteId, entry);
  return entry;
}

export function forgetInvite(inviteId) {
  inviteCache.delete(inviteId);
}

/** Who is this? {kind:'owner'|'tester', id, name} or null (locked out). */
export async function identify(request, env) {
  const key = env.OPENUA_ACCESS_KEY;
  if (!key) return null;
  const value = readCookie(request, COOKIE);
  if (!value) return null;
  if (value.startsWith('i.')) {
    const [, inviteId, signature] = value.split('.');
    if (!INVITE_ID.test(inviteId || '') || !signature) return null;
    if (!(await safeEqual(signature, await inviteSignature(key, inviteId)))) return null;
    const invite = await activeInvite(env, inviteId);
    return invite.active ? { kind: 'tester', id: inviteId, name: invite.name } : null;
  }
  if (await safeEqual(value, await cookieToken(key))) return { kind: 'owner', id: 'owner', name: 'Owner' };
  return null;
}

function enter(cookieValue) {
  return new Response(null, {
    status: 303,
    headers: {
      Location: '/',
      'Set-Cookie': `${COOKIE}=${cookieValue}; Path=/; Max-Age=${MAX_AGE}; HttpOnly; Secure; SameSite=Lax`,
      'Cache-Control': 'no-store',
      'Referrer-Policy': 'no-referrer',
    },
  });
}

/** /open/<candidate>: the owner key, or an active invite token. */
export async function unlock(candidate, env, request = null) {
  const key = env.OPENUA_ACCESS_KEY;
  if (!key || !candidate) return lockedPage(404);
  if (await safeEqual(candidate, key)) return enter(await cookieToken(key));
  // An invite opened in the owner's own browser would silently replace the owner session (and could
  // be forced by a link): keep the owner signed in and say how to test an invite instead.
  if (request && readCookie(request, COOKIE) && (await safeEqual(readCookie(request, COOKIE), await cookieToken(key)))) {
    return ownerHere();
  }
  if (env.DB && candidate.length >= 20 && candidate.length <= 100) {
    const row = await env.DB.prepare('SELECT id FROM invites WHERE token_hash = ? AND revoked_at IS NULL')
      .bind(await sha256Hex(`openua-invite-token:${candidate}`)).first();
    if (row) {
      await env.DB.prepare('UPDATE invites SET first_seen_at = COALESCE(first_seen_at, ?) WHERE id = ?')
        .bind(new Date().toISOString(), row.id).run();
      forgetInvite(row.id);
      return enter(await inviteCookie(key, row.id));
    }
  }
  return lockedPage(404);
}

function ownerHere() {
  const html = `<!doctype html><html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><meta name="robots" content="noindex"><title>OpenUA</title>
<style>body{margin:0;min-height:100vh;display:grid;place-items:center;font:16px/1.5 system-ui,sans-serif;padding:16px;background:#f7f8fb;color:#14161c}
main{max-width:30rem;border:1px solid #dfe3ec;border-radius:10px;padding:28px}h1{font-size:1.3rem;margin:0 0 8px}p{margin:0 0 10px;color:#5b6170}a{color:#234bd6}</style>
</head><body><main><h1>You're signed in as the owner</h1>
<p>This is a tester's invite link. Opening it here would sign you out of your owner view, so nothing changed.</p>
<p>To see OpenUA as that tester, open the link in a private (incognito) window. To send it, just copy it.</p>
<p><a href="/admin/#/testers">Back to testers</a></p></main></body></html>`;
  return new Response(html, { status: 409, headers: { 'Content-Type': 'text/html; charset=utf-8', 'Cache-Control': 'no-store' } });
}

export function lockedPage(status = 401) {
  const html = `<!doctype html><html lang="uk"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1"><meta name="robots" content="noindex">
<title>OpenUA</title><style>
:root{color-scheme:light dark;--ink:#14161c;--muted:#5b6170;--paper:#f7f8fb;--line:#dfe3ec}
@media (prefers-color-scheme:dark){:root{--ink:#eef0f5;--muted:#a5abb8;--paper:#0f1115;--line:#2a2f3a}}
body{margin:0;min-height:100vh;display:grid;place-items:center;background:var(--paper);color:var(--ink);
font:16px/1.5 system-ui,-apple-system,"Segoe UI",sans-serif;padding:16px}
main{max-width:26rem;border:1px solid var(--line);border-radius:10px;padding:28px}
h1{font-size:1.4rem;margin:0 0 8px;letter-spacing:-.02em}p{margin:0;color:var(--muted)}
</style></head><body><main><h1>OpenUA</h1>
<p>Це приватна копія. Відкрийте її своїм персональним посиланням.</p>
<p lang="en" style="margin-top:8px">This is a private copy. Open it with your personal link.</p>
</main></body></html>`;
  return new Response(html, {
    status,
    headers: { 'Content-Type': 'text/html; charset=utf-8', 'Cache-Control': 'no-store', 'X-Robots-Tag': 'noindex, nofollow' },
  });
}
