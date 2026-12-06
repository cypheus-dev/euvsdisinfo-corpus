-- Local research corpus of EUvsDisinfo cases (SQLite).
-- Claim ("claim") and the EUvsDisinfo assessment ("response") are stored separately.
CREATE TABLE IF NOT EXISTS cases (
  case_id        TEXT PRIMARY KEY,   -- URL slug when available, otherwise the API id
  api_id         TEXT UNIQUE,        -- id returned by the API (UUID)
  source         TEXT NOT NULL,      -- 'api' | 'zenodo'
  url            TEXT,
  title          TEXT,
  claim          TEXT,               -- plain-text claim
  response       TEXT,               -- plain-text EUvsDisinfo assessment
  date_published TEXT,               -- ISO date of the case
  keywords_raw   TEXT,               -- comma-separated tags
  countries_raw  TEXT,               -- comma-separated countries/regions discussed
  languages_raw  TEXT,
  fetched_at     TEXT,
  level          TEXT,               -- relevance level from a profile (see `euvsd levels`)
  level_reason   TEXT
);
CREATE INDEX IF NOT EXISTS ix_cases_date ON cases(date_published);
CREATE INDEX IF NOT EXISTS ix_cases_level ON cases(level);

CREATE TABLE IF NOT EXISTS keywords (keyword_id INTEGER PRIMARY KEY, name TEXT UNIQUE);
CREATE TABLE IF NOT EXISTS case_keywords (
  case_id TEXT, keyword_id INTEGER, PRIMARY KEY (case_id, keyword_id));
CREATE TABLE IF NOT EXISTS countries (country_id INTEGER PRIMARY KEY, name TEXT UNIQUE);
CREATE TABLE IF NOT EXISTS case_countries (
  case_id TEXT, country_id INTEGER, PRIMARY KEY (case_id, country_id));
CREATE TABLE IF NOT EXISTS languages (language_id INTEGER PRIMARY KEY, name TEXT UNIQUE);
CREATE TABLE IF NOT EXISTS case_languages (
  case_id TEXT, language_id INTEGER, PRIMARY KEY (case_id, language_id));

-- Links to the disinformation items (URL, headline, language, archive). Metadata only.
CREATE TABLE IF NOT EXISTS case_links (
  link_id      INTEGER PRIMARY KEY,
  case_id      TEXT NOT NULL,
  url          TEXT,
  domain       TEXT,
  headline     TEXT,
  language     TEXT,
  link_type    TEXT,
  archive_url  TEXT,
  snapshot_url TEXT
);
CREATE INDEX IF NOT EXISTS ix_links_case ON case_links(case_id);
CREATE INDEX IF NOT EXISTS ix_links_domain ON case_links(domain);

-- Researcher-owned qualitative layer; never overwritten by ingest.
CREATE TABLE IF NOT EXISTS annotations (
  case_id TEXT, coder TEXT, code TEXT, note TEXT, created_at TEXT,
  PRIMARY KEY (case_id, coder, code));
