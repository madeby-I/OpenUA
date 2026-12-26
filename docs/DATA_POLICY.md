# Data policy

OpenUA collects public Ukrainian data so that people can read it in plain words. Public does not mean
harmless, so some of it is kept back on purpose. Every decision is in one file,
[`catalog/policy.json`](../catalog/policy.json), and the engine applies it to every page, the API, search,
SQL, the copilot, the MCP server and the online copy.

## What we show

Prices, rates, budgets, tenders, statistics, registers of companies and public bodies, official decisions,
news headlines. Officials appear by name when they act in office (a minister, a judge, the official who
signs a contract). Companies appear by name.

## What we do not show, and why

- **Private people.** Wanted persons, debtors, people convicted or sanctioned as individuals, personal
  bankruptcies, sole traders (ФОП) by name, home addresses, private phones and e-mails, dates of birth,
  personal tax numbers, number plates and VIN codes. Sources that are mostly about people are switched off.
  In sources that mix people and companies, people's rows stay as counts with their names and numbers
  blanked: a bankruptcy page lists companies and says how many people went bankrupt. Contact persons
  inside tenders and auctions are blanked as well.
- **What a site asks us not to fetch.** A web page or an unofficial endpoint whose `robots.txt` disallows
  OpenUA is switched off, and the engine reads `robots.txt` before every page it crawls. Official APIs and
  open-data portals are not crawling. `scripts/check_robots.py` re-checks every host; the result is in
  [`robots-report.json`](robots-report.json). A site that refuses automated requests (a bot check, or data
  served only to its own pages or app) is switched off too: OpenUA always sends its own name, never a
  browser's, and does not work around a refusal. The catalog validator rejects a browser User-Agent.
- **Wartime risks.** Nothing that locates strikes, shelling or air-defence activity, positions of troops or
  equipment, the front line, live movement of military value, or grid details beyond the outage schedules
  operators publish for consumers. Air-raid alerts are region-level from official feeds; conflict statistics
  are after the fact and by oblast.
- **Other people's work in bulk.** Each source has a licence class
  ([`DATA_LICENSES.md`](DATA_LICENSES.md)). For sources with unofficial or proprietary terms, the public copy
  shows only a small preview with attribution and a link to the original, never their records.

A switched-off source stays in the catalog with a one-line reason, so you can see what exists and why it is
not here. It is not pulled, and rows stored before the decision are not served either: the rules apply when
data is read, not when it is saved.

## Asking for a removal

If something about you, or something that should not be public, appears here, report it privately on
GitHub (Security → Report a vulnerability), or open an issue titled "Removal request" with only the page
address. Do not repeat the personal details in a public issue. We switch the source or field off first
and talk afterwards.

## Running your own copy

`catalog/policy.json` is part of the code: change it with a pull request and the reason. On a private
install an operator may set `OPENUA_INCLUDE_PERSONAL_DATA=1` to see personal data that the sources
themselves publish (for example, for due diligence or journalism). That operator then becomes responsible
for it under Ukraine's personal-data law and the GDPR: a lawful purpose, access limited to people who need
it, no republication, and deletion on request. The robots.txt and wartime rules do not switch off.
