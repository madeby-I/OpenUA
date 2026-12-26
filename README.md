<img src="docs/images/hero.svg" width="100%" alt="OpenUA: 1,161 public sources stand on the map of Ukraine as dots, then sort themselves into 26 subjects">

## Ukraine's data. Every 15 minutes.

**Exchange rates, prices, tenders, budgets, jobs, energy and more, in one place and in plain words, in Ukrainian
and English. Every number says what period it is for, who published it and when we last checked.**

### [Open the live site](https://openua.pages.dev/?lang=en)

Nothing to install. A countdown on every page shows when the next round of checks lands ([what that
means](#what-every-15-minutes-means)). The copilot there runs on [your own key](#ask-with-your-own-key);
without one, a question searches the pages.

[Українською](README.uk.md) · [Install](#install) · [Claude Code, Codex and others](#use-it-from-your-ai) ·
[API](#use-it-from-your-code) · [How it works](#how-it-works) · [Self-hosting](docs/SELF_HOSTING.md)

<a href="https://madeby-i.github.io/OpenUA/"><img src="docs/images/copy-for-ai.svg" width="100%" alt="Copy for your AI: paste the lines below into Claude Code or Codex"></a>
<a name="copy"></a>

```text
Install OpenUA (Ukraine's public data) on this computer and connect it to yourself.
Follow these steps: https://raw.githubusercontent.com/madeby-I/openua/main/docs/AI_SETUP.md
```

The copy icon is in the corner of the box. Your assistant installs OpenUA, connects itself and tells you what
to ask ([the steps it follows](docs/AI_SETUP.md)).

<a href="https://openua.pages.dev/?lang=en"><picture>
  <source media="(prefers-reduced-motion: reduce)" srcset="docs/images/home.png">
  <img src="docs/images/tour.webp" width="100%" alt="A walk through the portal: today's numbers, exchange rates, inflation, Odesa region, and the switch to Ukrainian">
</picture></a>

OpenUA pulls <!--fact:sources-->1,161<!--/fact--> public sources on a schedule into one DuckDB lake and
shows them as <!--fact:topics-->15<!--/fact--> topics of short, readable pages. The same data is a REST API,
an MCP server for AI assistants, and a copilot that answers questions from the pages.

<details>
<summary>Still pictures, and how it looks on a phone</summary>

| Grocery basket | Inflation | One region |
|---|---|---|
| ![A basket of ten foods at one shop against the national average](docs/images/basket.png) | ![Annual inflation and what is getting pricier](docs/images/inflation.png) | ![Odesa region: pay, people and jobs](docs/images/region.png) |

| Home | Exchange rates | Grocery basket | One region | Copilot |
|---|---|---|---|---|
| ![Home page on a phone](docs/images/phone-home.png) | ![Exchange rates on a phone](docs/images/phone-rates.png) | ![Grocery basket on a phone](docs/images/phone-basket.png) | ![Odesa region on a phone](docs/images/phone-region.png) | ![The copilot on a phone](docs/images/phone-copilot.png) |

</details>

## Why I built OpenUA

I wanted one clear dashboard where every number comes from a legitimate source.

It is for Ukrainian entrepreneurs and business people, and for international investors who are looking at the
Ukrainian market and need economic information they can check.

The hardest decision was the copilot. Every answer costs money, so I couldn’t let everyone use my key. I
didn’t want to close it either. So visitors can ask with their own key, which goes straight to the AI service
they choose and never through OpenUA.

## In 1.0

- **Your own key.** The copilot on the live site works with a key for Claude, OpenAI, Gemini or OpenRouter, sent
  from your browser straight to that service.
- **Saved chats**, kept only in your browser: a full window, a list with search, rename and delete.
- **Checks every 15 minutes** that download only what changed, and a countdown on every page.
- **Full counts.** Land, lease, asset-sale and EU tender pages count every open lot.

All changes: [CHANGELOG.md](CHANGELOG.md).

## Install

<img src="docs/images/terminal.svg" width="100%" alt="Three commands: install, connect Claude Code, open the portal">

macOS or Linux (on Windows, inside WSL), with `curl` and `git`. No Python, no account and no keys needed:

```bash
curl -LsSf https://raw.githubusercontent.com/madeby-I/openua/main/install.sh | sh
```

```bash
openua demo      # the portal with sample data, http://127.0.0.1:8790/
openua serve     # the same with live data: pulls start at once
```

Is port 8790 taken on your computer? Add `--port 8791`, or any other free port.

[The script](install.sh) installs one command, `openua`, without `sudo`. With [uv](https://docs.astral.sh/uv/)
already there, `uv tool install git+https://github.com/madeby-I/openua` does the same.

The demo is a bundled sample of <!--fact:demo_sources-->122<!--/fact--> openly licensed sources taken
on <!--fact:demo_date-->2026-12-25<!--/fact--> ([what is in it](demo/README.md)). It does not update, and pages
whose sources may not be copied say "Not in the demo data".

## Use it from your AI

<img src="docs/images/assistant.svg" width="100%" alt="An assistant is asked for annual inflation in Ukraine, calls list_views and read_view, and answers 12.0% with the source">

| Your app | One command |
|---|---|
| Claude Code | `openua connect claude-code` |
| Codex | `openua connect codex` |
| Claude Desktop | `openua connect claude-desktop` |
| Cursor | `openua connect cursor` |
| VS Code | `openua connect vscode` |

It adds the MCP server, gives Claude Code and Codex a [skill](plugin/skills/openua/SKILL.md) on reading the data
well, and tries the tools once. Add `--show` to see the change first, `--remove` to undo it. No server has to be
running: the tools read the [live site](https://openua.pages.dev), which checks its sources every 15 minutes, and the
bundled sample for searching all records, for SQL, for `fetch_now` and when the site cannot be reached. Every such answer says where it is from and how old it is. While
`openua serve` runs, they use it for everything.

Then ask, in a new session:

- What is annual inflation in Ukraine now, and what is getting pricier?
- Which business grants are open, and who can apply?
- Compare the average wage and the number of vacancies.

<details>
<summary>Without installing anything first</summary>

These start OpenUA through `uvx`, so [uv](https://docs.astral.sh/uv/) has to be there, and the first start is slow.

- Claude Code, as a plugin: `/plugin install openua --marketplace madeby-I/openua`
- Claude Code, the server only: `claude mcp add openua -- uvx --from git+https://github.com/madeby-I/openua openua mcp`
- Codex: `codex mcp add openua -- uvx --from git+https://github.com/madeby-I/openua openua mcp`
- [Add to VS Code][vscode] · [Add to Cursor][cursor]

</details>

All ten tools with real answers: [MCP.md](docs/MCP.md).

## Use it from your code

Start `openua demo` or `openua serve`, and every page is one address away, with its numbers computed, dated and
sourced:

```bash
curl -s http://127.0.0.1:8790/api/views/economy-inflation
```

```python
import json, urllib.request

page = json.load(urllib.request.urlopen("http://127.0.0.1:8790/api/views/economy-inflation"))
print(page["headline"]["value"], page["headline"]["as_of"]["value"])  # 12.0 2026-11
```

```js
const page = await (await fetch('http://127.0.0.1:8790/api/views/economy-inflation')).json();
console.log(page.headline.value, page.headline.as_of.value); // 12 '2026-11'
```

Or ask in SQL. Every source has its own typed table:

```bash
curl -s -X POST http://127.0.0.1:8790/api/query -H 'content-type: application/json' \
  -d '{"sql": "SELECT cc, rate FROM t_nbu_exchange_rates WHERE cc = '\''USD'\''"}'
```

```json
{"columns": ["cc", "rate"], "rows": [["USD", 44.9557]], "row_count": 1, "truncated": false}
```

Every endpoint: [API.md](docs/API.md), or `/api/docs` on a running server.

## What "every 15 minutes" means

The live site checks its sources in rounds of <!--fact:round_minutes-->15<!--/fact--> minutes
(`OPENUA_CHECK_SECONDS=900`). A check asks whether anything changed and downloads only what did
([how](docs/ARCHITECTURE.md#a-check-is-not-a-download)). Not every source is in every round:

- Of the <!--fact:sources-->1,161<!--/fact--> sources, <!--fact:sources_without_key-->974<!--/fact--> can be
  asked without a key. The others are switched off with a reason, need a key, or have no machine-readable
  address yet.
- In every round, <!--fact:round_sources-->947<!--/fact--> of them are due. <!--fact:round_slower-->27<!--/fact-->
  wait longer on purpose: <!--fact:round_hourly_lists-->7<!--/fact--> long lists that are read page by page
  wait an hour, the milk prices of <!--fact:round_six_hour_lists-->2<!--/fact--> shops wait six,
  and <!--fact:round_host_paced-->18<!--/fact--> come from publishers that set a slower pace.
- A publisher that answers "too many requests" is asked half as often. A big file that cannot say whether it
  changed is downloaded within a daily allowance. Some sites refuse automated requests, or answer only from Ukraine.

So a round reaches a little fewer: on 26 December 2026, about 900 sources answered within one round. Every
number on a page says when its source was last checked.

## How it works

![How OpenUA works: sources, scheduler, recipes, the lake with the data policy, and the four ways to read it](docs/images/architecture.svg)

A catalog of JSON entries says what to pull and how. The scheduler pulls what is due, a recipe parses
it, and the lake keeps every pull as a compressed snapshot plus a typed DuckDB table per source. A data
policy decides, on every read, what may be shown. Pages, the API, MCP and the copilot all read through it.
More in [ARCHITECTURE.md](docs/ARCHITECTURE.md).

## Work on it

You need Python 3.12 or newer and `git`:

```bash
git clone https://github.com/madeby-I/openua.git && cd openua
make setup
make demo
```

If `make setup` says your Python is too old, the one-line install above has already brought a newer one:
`make setup PYTHON=$(uv python find '>=3.12')`.

`make test` runs the Python and JavaScript tests, `make lint` the linter. Without `make`:
`python3 -m venv .venv && .venv/bin/pip install -e ".[dev]" && .venv/bin/openua demo`. Coding agents find
their way through [AGENTS.md](AGENTS.md).

## Add a source in ten lines

```json
{
  "id": "nbu-exchange-rates",
  "name": "NBU official exchange rates",
  "name_uk": "Офіційні курси НБУ",
  "category": "finance",
  "website": "https://bank.gov.ua/",
  "license": "CC BY 4.0",
  "business_value": "The official hryvnia rate for every currency.",
  "refresh_seconds": 3600,
  "recipe": {"kind": "http_json", "url": "https://bank.gov.ua/NBUStatService/v1/statdirectory/exchange?json", "key": ["r030"]}
}
```

Put it in a file in `catalog/`, run `openua validate`, and the scheduler pulls it every hour into
`t_nbu_exchange_rates`. CSV, Excel, RSS, XML, GeoJSON, CKAN portals, HTML tables and MCP servers work the
same way: [ADDING_A_SOURCE.md](docs/ADDING_A_SOURCE.md).

## Engineering notes

- **One writer.** DuckDB allows one writing process per file, so the server owns the lake and the CLI
  talks to the server when one is running.
- **Typed tables per source.** Every pull becomes real columns through DuckDB's JSON detection, with a
  relaxed retry and a JSON-only fallback; the raw records and an archive of every pull stay underneath.
- **Change guards.** An identical pull writes nothing; a pull that shrinks sharply or loses a column a
  page uses is held, and the last good table stays.
- **Fair to publishers.** At most <!--fact:per_host_pulls-->2<!--/fact--> pulls per host at once,
  exponential backoff, and `robots.txt` read before any page is crawled.
- **The live layer.** The engine renders what the portal shows and pushes only changed rows to an
  optional Cloudflare copy, within a daily budget.
- **An honest copilot.** It reads the pages first so its numbers match the screen, uses read-only tools,
  never treats data as instructions, and shows the sources behind each answer.
- **Policy in the query path.** SQL runs against views that apply the data policy; DuckDB has external
  access off and can read only OpenUA's own folder.

## Ask with your own key

On the live site, and on an install without a server key, choose **Ask with your own key** and paste an API key from
[Claude](https://platform.claude.com/keys/api-keys), [OpenAI](https://platform.openai.com/api-keys),
[Gemini](https://aistudio.google.com/apikey) or [OpenRouter](https://openrouter.ai/settings/keys), then pick a model.

- The key stays in your browser: for this tab, or on the device if you tick **Remember**. It goes only to the
  service it belongs to.
- Your questions go from your browser straight to that service, not through OpenUA's server.
- You pay the service for the tokens. A finished answer shows how many it took; a stopped one may not. **Stop**, or
  closing the chat, ends an answer.
- Your chats stay in this browser, with the key: for this tab, or on the device when it is remembered. **Chats**
  lists and searches them, and **Remove key** asks whether they go too. A chat has its own address
  (`#/ask/<id>`), so a reload or a bookmark opens it again.
- Without a key, the question box searches the pages instead.

| The copilot, in its own window | Chats, kept in your browser |
|---|---|
| ![The copilot answers what annual inflation is and what is getting pricier, with a table and the sources it read](docs/images/copilot.png) | ![Chats: three saved chats with search, rename and delete](docs/images/chats.png) |

A server key (`ANTHROPIC_API_KEY`) gives your own install the full copilot, which can also run SQL and search records.
The offer to use your own key is then hidden, as it is for testers of the live site who already have the copilot.

## Data policy and licences

Public does not always mean harmless. OpenUA does not show private people (sole traders by name,
debtors, wanted persons), pages whose `robots.txt` asks not to be fetched, or anything that could help
locate strikes or troops. <!--fact:off_sources-->105<!--/fact--> sources are switched off with a reason, and
personal fields are blanked in <!--fact:masked_sources-->147<!--/fact--> others. Every source has a licence
class: <!--fact:licence_open-->743<!--/fact--> open, <!--fact:licence_public-->175<!--/fact--> public
information, <!--fact:licence_noncommercial-->28<!--/fact--> non-commercial
and <!--fact:licence_unofficial-->215<!--/fact--> unofficial, which decides what a public copy may carry.
See [DATA_POLICY.md](docs/DATA_POLICY.md), including how to ask for a removal, and
[DATA_LICENSES.md](docs/DATA_LICENSES.md).

## Limitations

- **Sources break.** Publishers change formats and addresses without notice. The guards keep old data
  on screen, but a broken recipe needs a person to fix it, and on any given day some sources fail.
- **Not everything is reachable.** <!--fact:keyed_sources-->47<!--/fact--> sources need an API key, and some
  Ukrainian sites refuse requests from outside Ukraine or the EU.
- **The demo is partial.** It carries only freely licensed sources, so <!--fact:demo_pages_alive-->87<!--/fact-->
  of its <!--fact:demo_pages-->117<!--/fact--> pages show data; the rest need a full install.
- **English is partly machine-made.** Free text is translated by a model and checked automatically,
  not by a person; names are romanised by rule.
- **The policy is rules, not judgement.** Patterns can miss a name. If you find personal data, report it
  and it is switched off first.
- **The copilot needs a key**, yours or the server's, and can still be wrong; check the sources it shows.
- **One machine.** The design favours one process and one file over scale-out.

## Roadmap

Ideas, in rough order, not promises: history charts from the snapshot archive; "what changed since
last week" on every page; more official APIs in place of scraped pages; a public read-only instance.

## Credits

The data belongs to its publishers, and OpenUA would be nothing without them: the State Statistics
Service, the National Bank of Ukraine, the Ministry of Finance, Prozorro and Prozorro.Sale, the National
Health Service, the Verkhovna Rada, the State Customs, Tax and Employment Services, the Office of the
Prosecutor General, Kyiv City, data.gov.ua and every ministry and city that publishes open data, as well as
Eurostat, the World Bank and OpenStreetMap contributors. Each source names its publisher and licence in
[SOURCES.md](docs/SOURCES.md) and [DATA_LICENSES.md](docs/DATA_LICENSES.md). OpenUA is not affiliated with
any of them.

The dots on the map stand on official community centres from OCHA's
[administrative boundaries](https://data.humdata.org/dataset/cod-ab-ukr) (CC BY-IGO).

Built by Ivan Serediuk. Fonts: Inter, Space Grotesk and JetBrains Mono (SIL Open Font License).

## Licence

The code is MIT ([LICENSE](LICENSE)). The data keeps its publishers' licences.
[CONTRIBUTING.md](CONTRIBUTING.md) · [SECURITY.md](SECURITY.md) · [CODE_OF_CONDUCT.md](CODE_OF_CONDUCT.md) ·
[CHANGELOG.md](CHANGELOG.md)

[vscode]: https://insiders.vscode.dev/redirect?url=vscode%3Amcp%2Finstall%3F%257B%2522name%2522%253A%2522openua%2522%252C%2522command%2522%253A%2522uvx%2522%252C%2522args%2522%253A%255B%2522--from%2522%252C%2522git%252Bhttps%253A%252F%252Fgithub.com%252Fmadeby-I%252Fopenua%2522%252C%2522openua%2522%252C%2522mcp%2522%255D%257D
[cursor]: https://cursor.com/en/install-mcp?name=openua&config=eyJjb21tYW5kIjoidXZ4IiwiYXJncyI6WyItLWZyb20iLCJnaXQraHR0cHM6Ly9naXRodWIuY29tL21hZGVieS1JL29wZW51YSIsIm9wZW51YSIsIm1jcCJdfQ%3D%3D
