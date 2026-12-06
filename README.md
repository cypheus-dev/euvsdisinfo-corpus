# euvsdisinfo-corpus

[![ci](https://github.com/cypheus-dev/euvsdisinfo-corpus/actions/workflows/ci.yml/badge.svg)](https://github.com/cypheus-dev/euvsdisinfo-corpus/actions)
[![license: MIT](https://img.shields.io/badge/license-MIT-blue.svg)](LICENSE)

Build a **local, queryable SQLite corpus of [EUvsDisinfo](https://euvsdisinfo.eu) cases** through the
official EUvsDisinfo API, tag each case with configurable *topical relevance levels* (by default: "the EU
as an object of pro-Kremlin disinformation") and export it for quantitative and qualitative analysis.

This is research software. It contains **code only, no data**: you download the data yourself with your own
API key (see [Data terms](#data-terms-and-licences)).

> **Not affiliated with EUvsDisinfo, the EEAS East StratCom Task Force or the European Union.**
> Developed with AI assistance (Grok); the code was reviewed and is covered by offline tests, but you are
> responsible for validating it for your own study.

## What it does

| Step | Command | Result |
|---|---|---|
| Download | `euvsd fetch` | Resumable, rate-limited download of all case pages (JSON) to `data/raw/` |
| Ingest | `euvsd ingest` | Idempotent upsert into SQLite: cases, tags, countries, languages, links to disinformation items |
| Classify | `euvsd levels [--profile my.yaml]` | `cases.level` / `level_reason` from a YAML profile of tags and countries |
| Optional baseline | `euvsd zenodo file.csv` | Import the public Zenodo metadata (2015-2023) |
| Export | `euvsd export --from 2021-01-01 --to 2025-12-31 [--xlsx] [--txt]` | CSV/XLSX and one `.txt` per case for QualCoder/MAXQDA/ATLAS.ti |
| Describe | `euvsd stats` | Cases per year and level, top tags, top outlet domains |

## Research use cases

* Constructing a **sampling frame** for qualitative content/frame analysis of disinformation about the EU,
  a member state, NATO or any other object (edit the profile, not the code).
* Time series of EU-related disinformation per year/month and the **share of the whole database**
  (important because EUvsDisinfo's editorial practice changes over time).
* Outlet-domain, language and country co-occurrence analyses; exporting texts for manual coding.
* Documented corpus construction for a paper: raw API pages stay on disk, profiles are plain YAML, and
  `euvsd ingest` then `euvsd levels` rebuilds the database from those pages. See [Limits](#limits-that-affect-research-use)
  before treating a rebuild as identical to an earlier run.

## Quickstart

```bash
python -m venv .venv && source .venv/bin/activate
pip install -r requirements.txt && pip install -e .
cp .env.example .env         # then put your EUvsDisinfo API key in .env (git-ignored)
euvsd fetch                  # polite: ~1.5 s between requests; resumable
euvsd ingest
euvsd levels
euvsd stats
euvsd export --from 2021-01-01 --to 2025-12-31 --txt
```

Explore interactively (optional): `pip install datasette && datasette data/euvsdisinfo.db --host 127.0.0.1 --metadata examples/datasette-metadata.yml`
Do not expose the corpus publicly - see below.

## Configuration

All configuration is via environment variables or a local `.env` (see [`.env.example`](.env.example)).

| Variable | Default | Meaning |
|---|---|---|
| `EUVSD_API_KEY` / `EUVSD_API_KEY_FILE` | - | API key, or path to a file containing only the key |
| `EUVSD_API_URL` | `https://mcp.euvsd.info/mcp` | Endpoint (must be `https://`) |
| `EUVSD_DATA_DIR` | `./data` | Raw pages and database live here (git-ignored) |
| `EUVSD_DB` | `$EUVSD_DATA_DIR/euvsdisinfo.db` | SQLite file |
| `EUVSD_REQUEST_DELAY` | `1.5` | Seconds between requests |
| `EUVSD_TIMEOUT` | `60` | Per-request timeout |
| `EUVSD_MAX_RETRIES` | `5` | Retries with exponential back-off |
| `EUVSD_USER_AGENT` | `euvsdisinfo-corpus/<version> (academic research; contact: blazjus@gmail.com)` | Default tracks the installed version. Override if you prefer a different contact |

### Relevance-level profiles

A profile is a YAML file mapping *levels* to EUvsDisinfo **tags** and **countries**; the highest-priority
matching level wins and `level_reason` lists every criterion that fired. The packaged
[`eu.yaml`](src/euvsd_corpus/profiles/eu.yaml) is a *proposal* (levels `core` / `image` / `context`) that you
should justify in your own methodology; [`examples/profile.example.yaml`](examples/profile.example.yaml) shows a
single-country profile. Levels are derived from metadata assigned by EUvsDisinfo, **not** from content
analysis - treat them as a pre-filter, not as coding.

## Architecture

```
src/euvsd_corpus/
  config.py    env/.env settings (key never in repr, https enforced)
  client.py    JSON-RPC client: timeouts, retries, bisecting around bad server records, resumable
  ingest.py    raw JSON -> SQLite (HTML->text, mojibake repair, idempotent upsert)
  schema.sql   cases, keywords, countries, languages, case_links, annotations
  levels.py    YAML profiles -> level / reason
  zenodo.py    optional public baseline importer
  exports.py   CSV / XLSX / per-case TXT
  stats.py     descriptive tables
  cli.py       `euvsd` entry point
tests/         offline tests on synthetic fixtures (no network, no key)
notebooks/     example analysis notebook
```

Design choices: raw API pages are kept on disk so the database can be rebuilt from them; `annotations` is a
researcher-owned table that ingest never overwrites; requests use bounded retries and a polite delay.

## Data terms and licences

* **API access.** The EUvsDisinfo API/MCP server requires an **API key granted by the EUvsDisinfo team**.
  Request one from them; do not share your key and never commit it. Follow any terms they attach to the key.
* **What this client requests.** It does not crawl <https://euvsdisinfo.eu/>. That site's `robots.txt` disallows
  paths such as `/page/` and several query strings. The client only POSTs to the HTTPS URL in `EUVSD_API_URL`,
  sends the key as a bearer token (never in the URL), identifies itself with `EUVSD_USER_AGENT`, waits
  `EUVSD_REQUEST_DELAY` seconds between requests (default 1.5), and retries with exponential back-off.
  `https://mcp.euvsd.info/robots.txt` returned HTTP 404 when this was written.
* **Data licence.** The API documentation does not state a data licence at the time of writing. Treat the
  content as © EUvsDisinfo / EEAS, cite it, and check with the team before redistributing it. **This
  repository therefore ships no data**; the fixtures in `tests/fixtures/` are synthetic.
* **Zenodo baseline.** Record [10514307](https://doi.org/10.5281/zenodo.10514307) (Leite, Razuvayevskaya,
  Bontcheva and Scarton, 2024) states **CC-BY-4.0** in its Zenodo metadata. Attribute that record if you use
  `euvsd zenodo`. Dates in the file are `dd-mm-yyyy`.
* **Attribution.** Cite EUvsDisinfo (EEAS East StratCom Task Force, <https://euvsdisinfo.eu>) and the fetch
  time stored in `cases.fetched_at` (UTC). Keep their disclaimer with any quotation:

  > Cases in the EUvsDisinfo database focus on messages in the international information space that are
  > identified as providing a partial, distorted, or false depiction of reality and spread key pro-Kremlin
  > messages. This does not necessarily imply, however, that a given outlet is linked to the Kremlin or
  > editorially pro-Kremlin, or that it has intentionally sought to disinform. EUvsDisinfo publications do not
  > represent an official EU position, as the information and opinions expressed are based on media reporting
  > and analysis of the East StratCom Task Force.

## Responsible use

* The database is a **curated catalogue**, not a population of disinformation. The task force selects
  pro-Kremlin messages, in a limited set of languages, and publishes the cases it chooses to document.
  Counts and shares describe this catalogue. They do not estimate how much disinformation about the EU,
  a member state, or Russia exists outside it. Editorial focus has changed over time, so a yearly count
  mixes events in the world with changes in what was recorded. Report a level's share of all cases in
  the database for that period, and describe that share as a share of the catalogue.
* The assessments are the work product of an EU institution's task force. Selection criteria are not a
  published sampling frame, and the methodology has been debated. `euvsd levels` only reads tags and
  countries EUvsDisinfo already assigned. It is a pre-filter, not a content analysis.
* The corpus contains disinformation claims. Do not republish or amplify them without the assessment;
  do not visit or link outlets in a way that drives traffic to them (archive links are provided).
* Keep the database and exports private unless you have confirmed redistribution rights.
* Do not use the data to profile individuals; it is intended for aggregate, scholarly analysis.

## Limits that affect research use

* **A second fetch continues an interrupted download.** Page files already in `data/raw/` are kept, and the
  run stops at the `total` saved in those files. Cases added or edited upstream show up after you remove the
  affected files (or the whole `data/raw/` directory) and fetch again. A saved empty window in the middle of
  the catalogue, and any offset the server rejected, is requested again on the next run. Offsets are whatever
  the API returns; this tool does not check that they stay stable.
* **No snapshot hash.** The database can be rebuilt from the raw pages you still have. A later API response
  can differ. For a paper, archive `data/raw/`, record the tool version (`euvsd --version`) and
  `cases.fetched_at`, and cite the profile file. `fetched_at` is the time of the latest ingest, in UTC, not
  the first time a case was seen.
* **Identifiers depend on import order.** `case_id` is the URL slug when the API row is ingested first. If
  that UUID was imported with `euvsd zenodo` first, `case_id` stays the UUID. `annotations` uses `case_id`.
* **Dates.** `date_published` is the UTC calendar date of the API unix timestamp (seconds or milliseconds).
  A timestamp meant as local midnight can fall on the previous UTC day. Confirm that convention before
  publishing a time series. Zenodo dates follow `dd-mm-yyyy` from that file.
* **Text extraction is lossy.** HTML claims turn `<p>` and `<br>` into line breaks and strip other tags.
  `<div>`, `<li>`, headings and `<script>` are not interpreted (block text can be concatenated, and script
  text can remain). Non-breaking spaces stay as NBSP. Read the stored claim before quoting it.
* **Ingest does not refresh levels.** Run `euvsd levels` again after ingest or after editing a profile.
  Cases that disappear upstream are not deleted locally.
* **Exports.** `--from` and `--to` are inclusive `YYYY-MM-DD`. The default export keeps rows with a level.
  CSV `tags`, `countries` and `languages` are comma-joined; split those on the relational tables, because a
  label that itself contains a comma is ambiguous. The CSV column `source` means `api` or `zenodo`. The outlet
  is `link_domains`. Legal attribution is the EEAS credit above and the header of each `.txt` file.
  Tag matching is exact after Unicode NFC and stripping; `european union` does not match `European Union`.

## Development

```bash
pip install -r requirements-dev.txt && pip install -e .
ruff check . && pytest -q
```

## Citation

See [`CITATION.cff`](CITATION.cff). Version history: [`CHANGELOG.md`](CHANGELOG.md). Licence: [MIT](LICENSE) (code only).
