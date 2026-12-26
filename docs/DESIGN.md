# Design

The portal's design system. New pages follow it; when it needs to grow, change this file first, then
the pages. Tokens live in `web/tokens.css`.

## Principle

People see information, never data plumbing. No SQL, no field names, no record IDs, no JSON,
no fetch logs on any user page. Numbers are formatted, codes become words, every page says in one
line what it is. Raw access lives only on the Developers page (`#/developers`). The copilot is the
front door: an ask box on the home page and a panel on every page.

## Genre
modern-minimal (the product is a tool; calm, precise, fast).

## Macrostructure family
- Launcher pages (Home, Topic): **Bento Grid** — big clickable tiles of mixed spans
  (`l` 2×2, `m` 2×1, `s` 1×1), each tile = icon, title, one headline number with a caption,
  one summary line. Knobs: tiles 8–16, spans irregular, border hairline-all.
- Reading pages (View, Source): **Stat-Led** — a row of big numbers first, then one clean table,
  cards or a bar list per block. At most one hero figure per view.
- Utility pages (All data, Ask, Developers): **Workbench** — one column, search/filter row on top.

## Theme — Cobalt (unchanged, see web/tokens.css)
- `--color-paper` oklch(98.5% 0.004 250) · `--color-ink` oklch(24% 0.020 258)
- `--color-accent` oklch(58% 0.200 256) — bars, active tab underline, focus; ≤ 5 % of a viewport
- `--color-accent-fill` oklch(47% 0.210 256) — the one solid button (Ask) only
- Semantic: ok / warn / error tokens, always with a word or glyph, never colour alone.

## Typography
- Display: Space Grotesk 600, roman, tracking -0.02 to -0.03em; hero figures in Space Grotesk too.
- Body: Inter 400/500. Mono: JetBrains Mono — Developers page and kbd hints only.
- Big standalone numbers use proportional figures; table columns use tabular figures.

## Spacing, radius, motion
- Named 4-pt scale from tokens.css only. Radii: 6 px controls, 10 px tiles/cards, pill for chips.
- One reveal (fade + 10 px rise, once). Hover: tiles lift 1 px + accent border; no scale.
- Reduced motion: opacity only, ≤ 150 ms.

## Microinteractions stance
- Silent success; errors in plain words with what to do next.
- Copilot shows a one-line status ("Дивлюся: НБУ…"), never tool calls.
- Tooltips: hover 800 ms, focus 0 ms. Focus ring always visible, never animated.

## CTA voice
- Primary: "Запитати / Ask" — solid cobalt, 6 px radius, on the ask box and dock only.
- Secondary: typographic links with an arrow ("Усі курси →").

## Charts
- Single-series horizontal bars in `--color-accent` (validated: passes lightness, chroma, contrast
  on paper). ≤ 16 px thick, 4 px rounded data end, square baseline; value at the tip in text ink;
  per-bar hover/focus tooltip. No dual axes, no pies.

## What pages MUST share
Wordmark, nav (brand · search · Topics · All data · Ask), footer line, Cobalt tokens, fonts, tile
anatomy, the copilot dock, bilingual labels (uk first, en second).
