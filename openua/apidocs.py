"""A plain, self-contained API reference rendered from the OpenAPI document.

``/api/docs`` needs no outside file and no script, so it works offline and under the Cloudflare copy's
strict CSP (a CDN-hosted Swagger UI would show a blank page there): GET routes, their parameters and one
example each. The online copy ships a static copy listing only what it really serves.
"""

from __future__ import annotations

import html
from typing import Any

# What the Cloudflare copy answers (cloudflare/src/worker.js apiRead); everything else is the full install.
ONLINE_COPY_PATHS = (
    "/api/health", "/api/stats", "/api/hubs", "/api/hubs/{hub_id}", "/api/views/{view_id}",
    "/api/sources", "/api/sources/{source_id}", "/api/sources/{source_id}/preview", "/api/checks",
)
HIDDEN = {"/api/docs", "/api/openapi.json"}

STYLE = """
:root{color-scheme:light;--paper:#f7f8fb;--ink:#1d2330;--muted:#5a6273;--rule:#dde1ea;--accent:#1f4fd1}
*{box-sizing:border-box}body{margin:0;background:var(--paper);color:var(--ink);font:16px/1.55 ui-sans-serif,system-ui,-apple-system,"Segoe UI",sans-serif}
main{max-width:56rem;margin:0 auto;padding:2.5rem 1.25rem 4rem}h1{font-size:2rem;margin:0 0 .5rem;letter-spacing:-.02em}
p{margin:.5rem 0;color:var(--muted)}a{color:var(--accent)}code,pre{font:14px/1.5 ui-monospace,Menlo,monospace}
section{margin-top:1.5rem;padding:1rem 1.25rem;border:1px solid var(--rule);border-radius:10px;background:#fff}
h2{margin:0;font-size:1rem;display:flex;gap:.6rem;align-items:baseline;flex-wrap:wrap}
.m{font:600 12px/1 ui-monospace,Menlo,monospace;color:#fff;background:var(--accent);padding:4px 6px;border-radius:4px}
table{width:100%;border-collapse:collapse;margin-top:.75rem;font-size:14px}th,td{text-align:left;padding:.35rem .5rem;border-top:1px solid var(--rule);vertical-align:top}
th{color:var(--muted);font-weight:500}pre{margin:.75rem 0 0;padding:.75rem;background:#1b2130;color:#e8ebf2;border-radius:8px;overflow-x:auto}
"""


def _schema_type(param: dict[str, Any]) -> str:
    schema = param.get("schema") or {}
    options = schema.get("anyOf") or [schema]
    kinds = [o.get("type", "") for o in options if o.get("type") != "null"]
    text = " | ".join(k for k in kinds if k) or "string"
    if "pattern" in schema:
        text += f" ({schema['pattern']})"
    return text


def _example(path: str, params: list[dict[str, Any]]) -> str:
    filled = path
    for name, value in (("hub_id", "economy"), ("view_id", "economy-inflation"), ("source_id", "nbu-key-policy-rate")):
        filled = filled.replace("{" + name + "}", value)
    return f'curl -s "$OPENUA{filled}"'


def _operation(path: str, op: dict[str, Any]) -> str:
    params = [p for p in op.get("parameters") or [] if p.get("in") in {"path", "query"}]
    rows = "".join(
        f"<tr><td><code>{html.escape(p['name'])}</code></td><td>{html.escape(p['in'])}{', required' if p.get('required') else ''}</td>"
        f"<td>{html.escape(_schema_type(p))}</td><td>{html.escape(p.get('description') or '')}</td></tr>"
        for p in params
    )
    table = f"<table><tr><th>Parameter</th><th>Where</th><th>Type</th><th>Meaning</th></tr>{rows}</table>" if rows else ""
    summary = op.get("description") or op.get("summary") or ""
    return (f"<section><h2><span class=\"m\">GET</span><code>{html.escape(path)}</code></h2>"
            f"<p>{html.escape(summary.strip().splitlines()[0] if summary.strip() else '')}</p>{table}"
            f"<pre>{html.escape(_example(path, params))}</pre></section>")


def render_reference(spec: dict[str, Any], *, only: tuple[str, ...] | None = None, note: str = "", openapi_link: bool = True) -> str:
    """The HTML page: every GET route of ``spec`` (or only those in ``only``), in path order."""
    paths = spec.get("paths") or {}
    shown = [p for p in sorted(paths) if p not in HIDDEN and "get" in paths[p] and (only is None or p in only)]
    info = spec.get("info") or {}
    body = "".join(_operation(path, paths[path]["get"]) for path in shown)
    title = f"{info.get('title', 'OpenUA')} API {info.get('version', '')}".strip()
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width, initial-scale=1">
<title>{html.escape(title)}</title><style>{STYLE}</style></head>
<body><main><h1>{html.escape(title)}</h1>
<p>Read-only JSON over HTTPS. No key needed. In the examples, <code>$OPENUA</code> is this site's address.</p>
{f'<p>{html.escape(note)}</p>' if note else ''}
<p><a href="/#/developers">← For developers</a>{' · <a href="/api/openapi.json">OpenAPI file</a>' if openapi_link else ''}</p>
{body}</main></body></html>
"""
