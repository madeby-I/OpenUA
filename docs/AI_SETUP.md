# Setting up OpenUA for somebody

This page is written for an AI assistant (Claude Code, Codex or another agent with a terminal) that was asked
to install OpenUA. A person can follow it too.

**What you are installing.** OpenUA gives you Ukraine's public data: exchange rates, prices, inflation, tenders,
budgets, jobs, energy, health. It runs on this computer, needs no account and no key, and
the sample it comes with works offline. It takes about 500 MB of disk, and the installer keeps a download cache
of about 170 MB (`uv cache clean` removes it).

**Before you start,** tell the person in one sentence that you are about to install the `openua` command and add
it to your own tools. If they only want to look around, step 2 and `openua demo` are enough.

## 1. See what is already there

```bash
openua --version
```

If it prints a version, go to step 3.

## 2. Install

macOS or Linux, with `curl` and `git`. Python is not needed; [the script](../install.sh) brings its own copy and
does not use `sudo`:

```bash
curl -LsSf https://raw.githubusercontent.com/madeby-I/openua/main/install.sh | sh
```

If the person already uses [uv](https://docs.astral.sh/uv/), this does the same:

```bash
uv tool install git+https://github.com/madeby-I/openua
```

If `openua` is not found afterwards, call it by its full path, `~/.local/bin/openua`.

## 3. Connect it to yourself

Run the line for the app you are:

```bash
openua connect claude-code
openua connect codex
openua connect claude-desktop
openua connect cursor
openua connect vscode
```

It adds the MCP server, gives Claude Code and Codex a short skill on using it, and then tries the tools once.
The last line should start with `10 tools work`. Add `--show` to see the change without making it.

## 4. Tell the person

- The tools appear in a **new** session, so they should start one.
- Good first questions:
  - What is annual inflation in Ukraine now, and what is getting pricier?
  - What is the average wage in Ukraine?
  - Which business grants are open, and who can apply?
- `openua demo` opens the same data as a website on this computer.
- The tools read the live site https://openua.pages.dev, which checks its sources every 15 minutes. Searching all
  records, SQL and `fetch_now` use the dated sample that came with the install, as does everything without internet; each answer says which. `openua serve` collects full live data
  for as long as it runs, and the tools switch to it by themselves.

## If something goes wrong

| What you see | What to do |
|---|---|
| `openua: command not found` | open a new terminal, or use `~/.local/bin/openua` |
| `the tools do not answer: …` | run `openua demo --no-serve --reinstall`, then `openua mcp --check` |
| the app refused the change | `openua connect <app> --show` prints what to add by hand |
| `something already answers at …:8790` | OpenUA is already running: open http://127.0.0.1:8790/. If that is another program, use `openua demo --port 8791` |

Do not work around a refusal by editing other settings of the app. Show the person the message instead.

## Taking it off again

```bash
openua connect claude-code --remove     # or codex, claude-desktop, cursor
uv tool uninstall openua
```

The data stays in `~/.local/share/openua`. Ask before deleting that folder: it may hold a lake the person collected.
