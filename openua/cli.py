"""Command line: serve the portal, fetch sources, probe endpoints, query the lake.

DuckDB allows one writing process per file. When the API server is running, ``fetch``,
``list`` and ``query`` go through its HTTP API instead of opening the lake directly.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import logging
import sys
import threading
import time
import webbrowser
from pathlib import Path
from typing import Any

import httpx

from . import __version__
from .access import is_loopback
from .catalog import Catalog, CatalogError, MissingSecret
from .cli_backend import Local, Remote, server_up
from .cli_backend import backend as backend_for_cli
from .config import get_settings
from .connect import app_ids as connect_apps
from .http import Http, HttpError
from .lake import Lake, QueryFailed, QueryRejected, QueryTimeout


def _setup_logging(verbose: bool) -> None:
    logging.basicConfig(
        level=logging.DEBUG if verbose else logging.INFO,
        format="%(asctime)s %(levelname)s %(name)s: %(message)s",
        datefmt="%H:%M:%S",
    )
    logging.getLogger("httpx").setLevel(logging.WARNING)


def cmd_validate(args: argparse.Namespace) -> int:
    settings = get_settings()
    if args.file:
        from pathlib import Path

        from .catalog import Source, _parse_file

        path = Path(args.file)
        sources = [Source.model_validate(raw) for raw in _parse_file(path)]
        ids = [s.id for s in sources]
        dupes = sorted({i for i in ids if ids.count(i) > 1})
        if dupes:
            print(f"{path.name}: duplicate ids {dupes}", file=sys.stderr)
            return 1
        print(f"{path.name} ok: {len(sources)} sources")
        return 0
    catalog = Catalog.load(settings.catalog_dir)
    fetchable = sum(1 for s in catalog if catalog.fetchability(s)[0])
    off = len(catalog.policy.off_ids & {s.id for s in catalog})
    print(f"catalog ok: {len(catalog)} sources, {len(catalog.categories())} categories, {fetchable} fetchable now, {off} off by the data policy")
    unknown = catalog.policy.unknown_ids({s.id for s in catalog})
    if unknown:
        print(f"  policy.json names sources that are not in the catalog: {', '.join(unknown)}", file=sys.stderr)
    for category, count in catalog.categories().items():
        print(f"  {category:<16} {count}")
    return _validate_views(settings.views_dir, args.strict)


def _validate_views(views_dir: Any, strict: bool) -> int:
    """Every headline and block should say what period its numbers are for (views as_of)."""
    from .views import ViewError, load_hubs, missing_as_of

    try:
        hubs = load_hubs(views_dir)
    except ViewError as exc:
        print(f"views: {exc}", file=sys.stderr)
        return 1
    missing = missing_as_of(hubs)
    print(f"views ok: {len(hubs)} topics, {sum(len(h.views) for h in hubs)} pages")
    if missing:
        level = "error" if strict else "warning"
        print(f"  {level}: {len(missing)} headlines and blocks have no as_of (the date their numbers are for):", file=sys.stderr)
        for item in missing:
            print(f"    {item}", file=sys.stderr)
    return 1 if missing and strict else 0


def cmd_list(args: argparse.Namespace) -> int:
    backend = backend_for_cli()
    rows = backend.list_sources(args.q or "", args.category)
    for row in rows:
        state = row["state"]
        print(
            f"{row['id']:<42} {row['category']:<14} {row['status']:<11} "
            f"{(state['last_status'] or 'never'):<8} {state['total_records']:>8}  {row['name']}"
        )
    print(f"{len(rows)} sources")
    if isinstance(backend, Local):
        backend.close()
    return 0


def _print_results(results: list[dict[str, Any]]) -> int:
    ok = 0
    for result in results:
        status = result.get("status")
        if status in {"ok", "empty"}:
            ok += 1
            print(f"OK    {result['source_id']:<42} {result.get('records', 0):>7} records ({result.get('new', 0)} new) {result.get('seconds', 0)}s")
        elif status == "skipped":
            print(f"SKIP  {result['source_id']:<42} {result.get('reason')}")
        elif status == "held":
            print(f"HELD  {result['source_id']:<42} {result.get('reason')}")
        else:
            print(f"FAIL  {result['source_id']:<42} {result.get('error') or status}")
    print(f"{ok}/{len(results)} succeeded")
    return 0 if ok == len(results) else 2


def _selected_ids(catalog_rows: list[dict[str, Any]], args: argparse.Namespace) -> list[str]:
    if args.all:
        return [r["id"] for r in catalog_rows]
    if args.category:
        return [r["id"] for r in catalog_rows if r["category"] == args.category]
    return list(args.ids)


async def _fetch_local(local: Local, ids: list[str], force: bool, accept: bool) -> list[dict[str, Any]]:
    try:
        return await local.scheduler.run_all(force=force, only=ids, accept=accept)
    finally:
        await local.http.aclose()


def cmd_fetch(args: argparse.Namespace) -> int:
    if not (args.ids or args.all or args.category):
        print("give source ids, --all, or --category", file=sys.stderr)
        return 1
    backend = backend_for_cli()
    rows = backend.list_sources("", None)
    unknown = sorted(set(args.ids) - {r["id"] for r in rows})
    if unknown:
        print(f"unknown source: {', '.join(unknown)} (openua list -q WORD finds ids)", file=sys.stderr)
        if isinstance(backend, Local):
            backend.close()
        return 1
    ids = _selected_ids(rows, args)
    if isinstance(backend, Remote):
        return _print_results([backend.fetch(source_id, args.accept) for source_id in ids])
    results = asyncio.run(_fetch_local(backend, ids, args.force, args.accept))
    backend.lake.close()
    return _print_results(results)


async def _probe(args: argparse.Namespace) -> int:
    """HEAD/GET every source's primary URL and report reachability (no parsing, no lake)."""
    from .recipes.base import RecipeError
    from .recipes.common import build_request

    settings = get_settings()
    catalog = Catalog.load(settings.catalog_dir)
    http = Http(timeout=settings.http_timeout, user_agent=settings.user_agent, retries=0)
    sources = [s for s in catalog if not args.ids or s.id in args.ids]
    semaphore = asyncio.Semaphore(8)

    async def one(source: Any) -> tuple[str, str]:
        if source.recipe.kind in {"mcp", "custom"}:
            return source.id, f"n/a ({source.recipe.kind})"
        try:
            url, params, headers, _ = build_request(source)
        except (MissingSecret, RecipeError) as exc:
            return source.id, f"needs key: {exc}"
        if source.recipe.kind == "ckan":
            base = (source.recipe.ckan.get("base_url") or "https://data.gov.ua").rstrip("/")
            url, params = f"{base}/api/3/action/package_show", {"id": source.recipe.ckan.get("package_id")}
        async with semaphore:
            try:
                response = await http.request(source.recipe.method, url, params=params, headers=headers)
                return source.id, f"HTTP {response.status} {response.content_type} {len(response.content)}B"
            except HttpError as exc:
                return source.id, f"ERR {exc}"

    try:
        results = await asyncio.gather(*(one(s) for s in sources))
    finally:
        await http.aclose()
    for source_id, verdict in results:
        print(f"{source_id:<42} {verdict}")
    return 0


def cmd_query(args: argparse.Namespace) -> int:
    backend = backend_for_cli()
    try:
        result = backend.query(args.sql, args.limit)
    except (QueryRejected, QueryTimeout, QueryFailed) as exc:
        print(f"query failed: {exc}", file=sys.stderr)
        return 1
    finally:
        if isinstance(backend, Local):
            backend.close()
    if args.json:
        print(json.dumps(result, ensure_ascii=False, indent=2, default=str))
        return 0
    print(" | ".join(result["columns"]))
    for row in result["rows"]:
        print(" | ".join("" if v is None else str(v) for v in row))
    print(f"{result['row_count']} rows{' (truncated)' if result['truncated'] else ''}")
    return 0


def _refuses_to_start(host: str) -> bool:
    """A non-loopback address needs an owner list or an explicit OPENUA_ALLOW_OPEN=1."""
    settings = get_settings()
    if is_loopback(host) or settings.allowed_users or settings.allow_open:
        return False
    print(f"not starting on {host}: anyone who reaches it could run SQL, fetches and the copilot. Set "
          "OPENUA_ALLOWED_USERS (docs/SELF_HOSTING.md), or OPENUA_ALLOW_OPEN=1 if you mean it.", file=sys.stderr)
    return True


def cmd_serve(args: argparse.Namespace) -> int:
    import uvicorn

    settings = get_settings()
    if _refuses_to_start(args.host or settings.host):
        return 2
    uvicorn.run("openua.api:app", host=args.host or settings.host, port=args.port or settings.port, reload=args.reload, log_level="info")
    return 0


def cmd_restore(args: argparse.Namespace) -> int:
    """Rebuild the lake from the snapshot archive (server must be stopped: one writer per file)."""
    from .restore import restore

    settings = get_settings()
    if server_up(settings.api_url):
        print(f"stop the server at {settings.api_url} first: the lake allows one writer", file=sys.stderr)
        return 1
    catalog = Catalog.load(settings.catalog_dir)
    lake = Lake(settings.db_path, settings.snapshots_dir, settings.snapshot_keep)
    try:
        def report(row: dict[str, Any]) -> None:
            mark = "ERR" if row.get("error") else "ok "
            print(f"{mark} {row['source_id']}: {row.get('error') or str(row['records']) + ' records'}", flush=True)

        results = restore(lake, catalog, args.ids or None, progress=report)
    finally:
        lake.close()
    failed = [r for r in results if r.get("error")]
    print(f"restored {len(results) - len(failed)} sources, {len(failed)} failed")
    return 1 if failed else 0


def cmd_copies(args: argparse.Namespace) -> int:
    """List the daily copies of the lake, or put one back (server must be stopped)."""
    from .lake_copy import NoCopy, copies, restore_copy

    settings = get_settings()
    if settings.copy_dir is None:
        print("no copies are made here: OPENUA_COPY_DIR is not set (docs/SELF_HOSTING.md)", file=sys.stderr)
        return 1
    if not args.restore:
        for kind, what in (("daily", "good"), ("damaged", "damaged")):
            for copy in copies(settings.copy_dir, kind):
                print(f"{copy.name}  {what}")
        return 0
    try:
        aside = restore_copy(args.restore, settings.copy_dir, settings.db_path, settings.snapshots_dir)
    except (NoCopy, OSError) as exc:
        print(f"nothing was restored: {exc}", file=sys.stderr)
        return 1
    print(f"{args.restore} is the lake now; the old one is in {aside}. Start the server.")
    return 0


def cmd_translate(args: argparse.Namespace) -> int:
    """The English translation store: counts, a worker run, import and export (JSON)."""
    from pathlib import Path

    from .translate import Store, TranslationWorker
    from .translate_engines import make_engine

    settings = get_settings()
    store = Store(settings.translations_path)
    try:
        if args.import_file:
            data = json.loads(Path(args.import_file).read_text(encoding="utf-8"))
            rows = data.get("translations", []) if isinstance(data, dict) else data
            saved, rejected = store.import_rows(rows, engine=args.engine or "manual")
            print(f"imported {saved}, rejected {len(rejected)}")
            for source, reason in rejected[:30]:
                print(f"  {reason:9} {source[:90]}")
        if args.run:
            engine = make_engine(args.engine or settings.translate_engine or "ollama", args.model or settings.translate_model, settings.ollama_url)
            if engine is None:
                print("no translation engine configured (OPENUA_TRANSLATE)", file=sys.stderr)
                return 1
            saved, rejected = TranslationWorker(store, engine, batch=args.batch).drain(args.limit)
            print(f"translated {saved}, rejected {rejected} with {engine.name}")
        if args.export_file:
            rows = store.export(status=args.only)
            Path(args.export_file).write_text(json.dumps(rows, ensure_ascii=False, indent=1) + "\n", encoding="utf-8")
            print(f"exported {len(rows)} to {args.export_file}")
        if args.status or not (args.import_file or args.run or args.export_file):
            counts = store.counts()
            engines = ", ".join(f"{k} {v}" for k, v in sorted(store.engines().items())) or "none"
            print(f"{store.path}\n  done {counts['done']} ({engines}) · queued {counts['queued']} · flagged {counts['flagged']}")
    finally:
        store.close()
    return 0
def cmd_push(args: argparse.Namespace) -> int:
    """Send what changed to the online copy once (the API process can also do it every few minutes)."""
    from .online import HttpReader
    from .push import HttpTransport, Pusher

    settings = get_settings()
    api = args.api or settings.api_url
    if not server_up(api):
        print(f"no OpenUA API at {api}: start the server first (the push reads it over HTTP)", file=sys.stderr)
        return 1
    url = args.url or settings.push_url
    if not url or not settings.push_key:
        print("set OPENUA_PUSH_URL (or --url) and OPENUA_PUSH_KEY or OPENUA_PUSH_KEY_FILE", file=sys.stderr)
        return 1
    pusher = Pusher(HttpReader(api), HttpTransport(url, settings.push_key), settings.push_daily_rows)
    report = pusher.push_once()  # logs its one-line summary
    return 1 if report.error else 0


def _open_when_up(api_url: str, attempts: int = 60) -> None:
    """Open the portal in the browser as soon as it answers."""
    for _ in range(attempts):
        if server_up(api_url):
            webbrowser.open(f"{api_url}/")
            return
        time.sleep(0.5)


def cmd_demo(args: argparse.Namespace) -> int:
    """Install the bundled demo dataset into its own folder and serve the portal from it."""
    from . import demo

    data_dir = Path(args.data_dir).expanduser().resolve() if args.data_dir else demo.DEFAULT_DATA_DIR
    demo.use_folder(data_dir, args.port)
    settings = get_settings()
    catalog = Catalog.load(settings.catalog_dir)
    try:
        result = demo.install(demo.DEMO_DIR, data_dir, catalog, force=args.reinstall)
    except demo.DemoError as exc:
        print(f"demo: {exc}", file=sys.stderr)
        return 1
    if result["skipped"]:
        print(f"demo data already in {data_dir} ({result['sources']} sources)")
    else:
        print(f"demo data installed in {data_dir}: {result['sources']} sources, {result['records']:,} records, "
              f"{result['translations']} English texts")
    print(f"the data is a sample taken on {result['data_as_of']} (Kyiv); it does not update. "
          "For live data use `openua fetch --all` and `openua serve`.", flush=True)
    if args.no_serve:
        return 0
    if _refuses_to_start(settings.host):
        return 2
    if server_up(settings.api_url):
        print(f"something already answers at {settings.api_url}: stop it or pass --port", file=sys.stderr)
        return 1
    import uvicorn

    print(f"open http://{settings.host}:{settings.port}/  (Ctrl+C stops it)", flush=True)
    if sys.stdout.isatty() and not args.no_open:
        threading.Thread(target=_open_when_up, args=(settings.api_url,), daemon=True).start()
    uvicorn.run("openua.api:app", host=settings.host, port=settings.port, log_level="warning")
    return 0


def _check_tools() -> int:
    from .standalone import check

    try:
        print(asyncio.run(check()))
    except Exception as exc:  # noqa: BLE001 - whatever is wrong, the answer is one readable line
        print(f"the tools do not answer: {exc}", file=sys.stderr)
        return 1
    return 0


def cmd_mcp(args: argparse.Namespace) -> int:
    from .mcp_server import main as mcp_main

    logging.getLogger().setLevel(logging.WARNING)  # the assistant's log is not ours to fill
    if args.check:
        return _check_tools()
    mcp_main()
    return 0


def cmd_connect(args: argparse.Namespace) -> int:
    from . import connect

    if not args.app:
        print(connect.overview())
        return 0
    try:
        print(connect.remove(args.app) if args.remove else connect.add(args.app, show_only=args.show))
    except connect.ConnectError as exc:
        print(f"connect: {exc}", file=sys.stderr)
        return 1
    if args.show or args.remove:
        return 0
    logging.getLogger().setLevel(logging.WARNING)
    return _check_tools()


EPILOG = """examples:
  openua demo                      try it offline on the bundled sample, http://127.0.0.1:8790/
  openua connect claude-code       give Claude Code the data (also: codex, claude-desktop, cursor, vscode)
  openua serve                     portal, API and MCP on your own lake; the scheduler keeps it fresh
  openua fetch nbu-exchange-rates  pull one source now
  openua query "SELECT cc, rate FROM t_nbu_exchange_rates LIMIT 5"

Settings are environment variables (docs/ENV.md)."""


def _add_server_commands(sub: argparse._SubParsersAction) -> None:
    p_demo = sub.add_parser("demo", help="try OpenUA offline: install the bundled sample data and serve the portal")
    p_demo.add_argument("--port", type=int, help="default: OPENUA_PORT or 8790")
    p_demo.add_argument("--data-dir", help="where the demo lake goes (default: data/demo in a clone, ~/.local/share/openua/demo when installed)")
    p_demo.add_argument("--reinstall", action="store_true", help="install the sample again even if it is there")
    p_demo.add_argument("--no-serve", action="store_true", help="install only, do not start the server")
    p_demo.add_argument("--no-open", action="store_true", help="do not open the browser")
    p_demo.set_defaults(func=cmd_demo)

    p_serve = sub.add_parser("serve", help="run the portal, API and MCP server (and the scheduler)")
    p_serve.add_argument("--host")
    p_serve.add_argument("--port", type=int)
    p_serve.add_argument("--reload", action="store_true")
    p_serve.set_defaults(func=cmd_serve)

    p_mcp = sub.add_parser("mcp", help="the MCP server an AI app starts (your running server, else the live site and the bundled sample)")
    p_mcp.add_argument("--check", action="store_true", help="try the tools once, print the result and stop")
    p_mcp.set_defaults(func=cmd_mcp)

    p_connect = sub.add_parser("connect", help="add OpenUA to Claude Code, Codex, Claude Desktop, Cursor or VS Code")
    p_connect.add_argument("app", nargs="?", choices=connect_apps(), help="leave out to see which apps are on this computer")
    p_connect.add_argument("--show", action="store_true", help="print what would be done, change nothing")
    p_connect.add_argument("--remove", action="store_true", help="take OpenUA out of the app again")
    p_connect.set_defaults(func=cmd_connect)

    p_push = sub.add_parser("push", help="send changed pages and sources to the online copy once")
    p_push.add_argument("--api", help="the OpenUA API to read (default: OPENUA_API_URL)")
    p_push.add_argument("--url", help="the online copy (default: OPENUA_PUSH_URL)")
    p_push.set_defaults(func=cmd_push)


def _add_source_commands(sub: argparse._SubParsersAction) -> None:
    p_validate = sub.add_parser("validate", help="validate the catalog files")
    p_validate.add_argument("--file", help="validate a single catalog file instead of the whole directory")
    p_validate.add_argument("--strict", action="store_true", help="fail when a view headline or block has no as_of date")
    p_validate.set_defaults(func=cmd_validate)

    p_list = sub.add_parser("list", help="list sources and their state")
    p_list.add_argument("-q", default="", help="words to look for in ids, names and publishers")
    p_list.add_argument("--category")
    p_list.set_defaults(func=cmd_list)

    p_fetch = sub.add_parser("fetch", help="pull one or more sources now")
    p_fetch.add_argument("ids", nargs="*")
    p_fetch.add_argument("--all", action="store_true")
    p_fetch.add_argument("--category")
    p_fetch.add_argument("--force", action="store_true", help="fetch even if the catalog marks it non-fetchable (local mode only)")
    p_fetch.add_argument("--accept", action="store_true", help="store the pull even if the shrink guard would hold it")
    p_fetch.set_defaults(func=cmd_fetch)

    p_probe = sub.add_parser("probe", help="check that every source's address answers from this machine")
    p_probe.add_argument("ids", nargs="*")
    p_probe.set_defaults(func=lambda a: asyncio.run(_probe(a)))

    p_restore = sub.add_parser("restore", help="rebuild the lake from archived snapshots (server stopped)")
    p_restore.add_argument("ids", nargs="*", help="only these sources (default: every source with a snapshot)")
    p_restore.set_defaults(func=cmd_restore)

    p_copies = sub.add_parser("copies", help="the daily copies of the lake (OPENUA_COPY_DIR), and the way back to one")
    p_copies.add_argument("--restore", metavar="NAME", help="put this copy in the place of the lake (server stopped); the old lake is kept")
    p_copies.set_defaults(func=cmd_copies)


def _add_data_commands(sub: argparse._SubParsersAction) -> None:
    p_query = sub.add_parser("query", help="run a read-only SQL query")
    p_query.add_argument("sql")
    p_query.add_argument("--limit", type=int, default=50)
    p_query.add_argument("--json", action="store_true")
    p_query.set_defaults(func=cmd_query)

    p_tr = sub.add_parser("translate", help="English translations of the data: status, run the worker, import/export")
    p_tr.add_argument("--status", action="store_true", help="counts: done, queued, flagged (default)")
    p_tr.add_argument("--run", action="store_true", help="translate the queue now with the configured engine")
    p_tr.add_argument("--import", dest="import_file", metavar="FILE", help="JSON list of {source, english[, engine, kind]}")
    p_tr.add_argument("--export", dest="export_file", metavar="FILE", help="write the store as JSON")
    p_tr.add_argument("--only", choices=["done", "queued", "flagged"], help="export only these")
    p_tr.add_argument("--engine", help="ollama | anthropic (run); label for imported rows without one (import)")
    p_tr.add_argument("--model", help="model for --run (default OPENUA_TRANSLATE_MODEL)")
    p_tr.add_argument("--limit", type=int, help="stop --run after this many items")
    p_tr.add_argument("--batch", type=int, default=6, help="texts per model call")
    p_tr.set_defaults(func=cmd_translate)


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(
        prog="openua",
        description="OpenUA: Ukrainian public data, pulled into one lake and shown as pages, an API and an MCP server.",
        epilog=EPILOG,
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.add_argument("--version", action="version", version=f"openua {__version__}")
    parser.add_argument("-v", "--verbose", action="store_true", help="debug logging")
    sub = parser.add_subparsers(dest="command", required=True, metavar="command")
    _add_server_commands(sub)
    _add_source_commands(sub)
    _add_data_commands(sub)
    return parser


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    _setup_logging(args.verbose)
    try:
        return int(args.func(args) or 0)
    except CatalogError as exc:
        print(f"catalog error: {exc}", file=sys.stderr)
        return 1
    except KeyError as exc:
        print(f"unknown source: {exc}", file=sys.stderr)
        return 1
    except httpx.HTTPError as exc:
        print(f"server error: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
