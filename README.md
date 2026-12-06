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
* Reproducible, documented corpus construction for papers and research projects (the corpus is rebuilt from raw API
  pages by a single command; profiles are plain YAML you can cite in your methodology).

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

Explore interactively (optional): `pip install datasette && datasette data/euvsdisinfo.db --metadata examples/datasette-metadata.yml`
(bind to localhost only; do not expose the corpus publicly - see below).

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
| `EUVSD_USER_AGENT` | `euvsdisinfo-corpus/0.1 (academic research; contact: blazjus@gmail.com)` | Override if you prefer a different contact |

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

Design choices: raw API pages are kept on disk, so the database can always be rebuilt; `annotations` is a
researcher-owned table that ingest never overwrites; requests use bounded retries and a polite delay.

## Data terms and licences

* **API access.** The EUvsDisinfo API/MCP server requires an **API key granted by the EUvsDisinfo team**.
  Request one from them; do not share your key and never commit it. Follow any terms they attach to the key.
* **Data licence.** The API documentation does not state a data licence at the time of writing. Treat the
  content as © EUvsDisinfo / EEAS, cite it, and check with the team before redistributing it. **This
  repository therefore ships no data**; the fixtures in `tests/fixtures/` are synthetic.
* **Zenodo baseline.** The public Zenodo dataset of EUvsDisinfo debunks (record 10514307) is licensed
  CC-BY-4.0 - attribute it if you use `euvsd zenodo`.
* **Attribution.** Cite EUvsDisinfo (EEAS East StratCom Task Force, <https://euvsdisinfo.eu>) and your access date.
  Quote their disclaimer when you publish.

## Responsible use

* The cases and assessments are the work product of an EU institution's task force. They are a valuable
  but **not neutral ground truth**; selection criteria are not fully transparent and its methodology has been
  debated. Discuss this in your methodology and avoid presenting the corpus as a census of disinformation.
* The corpus contains disinformation claims. Do not republish or amplify them without the assessment;
  do not visit or link outlets in a way that drives traffic to them (archive links are provided).
* Keep the database and exports private unless you have confirmed redistribution rights.
* Do not use the data to profile individuals; it is intended for aggregate, scholarly analysis.

## Development

```bash
pip install -r requirements-dev.txt && pip install -e .
ruff check . && pytest -q
```

## Citation

See [`CITATION.cff`](CITATION.cff). Licence: [MIT](LICENSE) (code only).
