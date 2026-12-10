"""Load downloaded API pages (``raw/cases_*.json``) into the SQLite corpus (idempotent upsert)."""

from __future__ import annotations

import datetime as dt
import glob
import html
import json
import logging
import re
import sqlite3
import unicodedata
import urllib.parse
from pathlib import Path

from .db import begin_if_needed, get_or_create, utc_now

log = logging.getLogger("euvsd_corpus.ingest")

# UTF-8 lead bytes read as latin-1/cp1252 (ÂÃÄÅ … ÐÑ for Cyrillic, â for
# punctuation), followed by a continuation byte or its cp1252 punctuation.
_CP1252_CONT = (
    "\u20ac\u201a\u0192\u201e\u2026\u2020\u2021\u02c6\u2030\u0160\u2039\u0152\u017d"
    "\u2018\u2019\u201c\u201d\u2022\u2013\u2014\u02dc\u2122"
    "\u0161\u203a\u0153\u017e\u0178"
)
_MOJIBAKE = re.compile("[\u00c2-\u00df\u00e2][\u0080-\u00bf" + _CP1252_CONT + "]")
# Seconds through year ~5138 stay seconds. Later values are millisecond timestamps.
_MS_THRESHOLD = 10**11


def fix_mojibake(text: str | None) -> str | None:
    """Repair UTF-8 text that was decoded as cp1252 or latin-1.

    The whole string is repaired only when it contains a mojibake sequence and
    the round-trip reduces those sequences. Clean Unicode (including Cyrillic,
    Polish and German) is left unchanged.
    """
    if not text or not _MOJIBAKE.search(text):
        return text
    before = len(_MOJIBAKE.findall(text))
    for enc in ("cp1252", "latin-1"):
        try:
            fixed = text.encode(enc).decode("utf-8")
        except (UnicodeEncodeError, UnicodeDecodeError):
            continue
        if fixed != text and len(_MOJIBAKE.findall(fixed)) < before:
            return fixed
    return text


def clean_text(text: str | None) -> str | None:
    """Mojibake repair plus NFC, so composed and decomposed diacritics match."""
    text = fix_mojibake(text)
    if text is None:
        return None
    return unicodedata.normalize("NFC", text)


def clean_label(text: str | None) -> str | None:
    """Label form used for tags, countries and languages."""
    text = clean_text(text)
    if text is None:
        return None
    text = text.strip()
    return text or None


def html_to_text(fragment: str | None) -> str:
    if not fragment:
        return ""
    t = re.sub(r"</p>\s*<p[^>]*>", "\n\n", fragment)
    t = re.sub(r"<br\s*/?>", "\n", t)
    t = re.sub(r"<[^>]+>", "", t)
    return html.unescape(t).strip()


def slug_of(url: str | None) -> str | None:
    path = urllib.parse.urlparse(url or "").path.strip("/")
    return path.split("/")[-1] if path else None


def domain_of(url: str | None) -> str | None:
    try:
        host = urllib.parse.urlparse(url or "").netloc.lower()
    except ValueError:
        return None
    return host.removeprefix("www.") or None


def iso_date(ts) -> str | None:
    """UTC calendar date of a unix timestamp in seconds or milliseconds.

    Missing values and ``0`` stay empty, matching earlier builds. A timestamp
    the API meant as local midnight can fall on the previous UTC date.
    """
    if isinstance(ts, bool) or ts is None or ts == "" or ts == 0 or ts == 0.0:
        return None
    try:
        n = float(ts)
    except (TypeError, ValueError):
        log.warning("unparseable case date %r", ts)
        return None
    if n == 0:
        return None
    if abs(n) > _MS_THRESHOLD:
        n /= 1000.0
    try:
        return dt.datetime.fromtimestamp(n, dt.timezone.utc).strftime("%Y-%m-%d")
    except (OverflowError, OSError, ValueError):
        log.warning("unparseable case date %r", ts)
        return None


def _labels(items, field: str) -> list[str]:
    if items is None:
        return []
    if not isinstance(items, list):
        raise ValueError(f"{field} is not a list")
    out: list[str] = []
    for item in items:
        if isinstance(item, str):
            raw = item
        elif isinstance(item, dict):
            raw = item.get("title")
        else:
            continue
        label = clean_label(raw)
        if label and label not in out:
            out.append(label)
    return out


def _plain(fragment) -> str:
    return unicodedata.normalize("NFC", html_to_text(fix_mojibake(fragment)))


def upsert_case(con: sqlite3.Connection, rec: dict, now: str) -> str:
    """Insert or update one API record; returns the case_id."""
    api_id = rec["id"]
    slug = slug_of(rec.get("url"))
    row = con.execute("SELECT case_id FROM cases WHERE api_id=?", (api_id,)).fetchone()
    if row:
        case_id = row[0]
    elif slug and not con.execute("SELECT 1 FROM cases WHERE case_id=?", (slug,)).fetchone():
        case_id = slug
    else:
        case_id = api_id
    kws = _labels(rec.get("keywords"), "keywords")
    cts = _labels(rec.get("countries"), "countries")
    links = rec.get("linksToDisinformation")
    if links is None:
        links = []
    if not isinstance(links, list):
        raise ValueError("linksToDisinformation is not a list")
    langs: list[str] = []
    for ln in links:
        if not isinstance(ln, dict):
            continue
        name = clean_label((ln.get("language") or {}).get("name") if isinstance(ln.get("language"), dict) else None)
        if name and name not in langs:
            langs.append(name)
    values = (
        api_id,
        "api",
        rec.get("url"),
        clean_text(html.unescape(rec.get("title") or "")) or "",
        _plain(rec.get("claim")),
        _plain(rec.get("fact")),
        iso_date(rec.get("date")),
        ", ".join(kws),
        ", ".join(cts),
        ", ".join(langs),
        now,
        case_id,
    )
    if row:
        con.execute(
            """UPDATE cases SET api_id=?, source=?, url=?, title=?, claim=?, response=?,
               date_published=?, keywords_raw=?, countries_raw=?, languages_raw=?, fetched_at=?
               WHERE case_id=?""",
            values,
        )
    else:
        con.execute(
            """INSERT INTO cases(api_id, source, url, title, claim, response, date_published,
               keywords_raw, countries_raw, languages_raw, fetched_at, case_id)
               VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""",
            values,
        )
    for table, rel, idc, items in (
        ("keywords", "case_keywords", "keyword_id", kws),
        ("countries", "case_countries", "country_id", cts),
    ):
        con.execute(f"DELETE FROM {rel} WHERE case_id=?", (case_id,))
        for name in items:
            rid = get_or_create(con, table, idc, name)
            con.execute(f"INSERT OR IGNORE INTO {rel} VALUES(?,?)", (case_id, rid))
    con.execute("DELETE FROM case_languages WHERE case_id=?", (case_id,))
    for name in langs:
        lid = get_or_create(con, "languages", "language_id", name)
        con.execute("INSERT OR IGNORE INTO case_languages VALUES(?,?)", (case_id, lid))
    con.execute("DELETE FROM case_links WHERE case_id=?", (case_id,))
    for ln in links:
        if not isinstance(ln, dict):
            continue
        snap = ln.get("snapShotURL")
        if isinstance(snap, str) and snap.endswith("/null"):
            snap = None
        elif not isinstance(snap, str):
            snap = None
        lang = ln.get("language")
        lang_name = clean_label(lang.get("name")) if isinstance(lang, dict) else None
        url = ln.get("url") if isinstance(ln.get("url"), str) else None
        con.execute(
            """INSERT INTO case_links(case_id,url,domain,headline,language,link_type,archive_url,
               snapshot_url) VALUES(?,?,?,?,?,?,?,?)""",
            (
                case_id,
                url,
                domain_of(url),
                clean_text(ln.get("headLine")) if isinstance(ln.get("headLine"), str) else None,
                lang_name,
                ln.get("type") if isinstance(ln.get("type"), str) else None,
                ln.get("archiveUrl") or None,
                snap,
            ),
        )
    return case_id


def ingest_raw_dir(con: sqlite3.Connection, raw_dir: str | Path) -> dict:
    """Ingest every ``cases_*.json`` page in ``raw_dir``. Returns counters.

    One malformed record is skipped and counted in ``errors``. Earlier records
    in the same page are kept. ``fetched_at`` is UTC.
    """
    now = utc_now()
    seen: set[str] = set()
    new = updated = dupes = errors = 0
    for fn in sorted(glob.glob(str(Path(raw_dir) / "cases_*.json"))):
        page = json.loads(Path(fn).read_text("utf-8"))
        raw_cases = page.get("cases", []) if isinstance(page, dict) else None
        if not isinstance(raw_cases, list):
            errors += 1
            log.warning("%s: 'cases' is not a list", fn)
            continue
        begin_if_needed(con)  # outer transaction: per-record savepoints must not commit
        for rec in raw_cases:
            if not isinstance(rec, dict) or not rec.get("id"):
                errors += 1
                log.warning("%s: record without id", fn)
                continue
            if rec["id"] in seen:
                dupes += 1
                continue
            seen.add(rec["id"])
            existed = con.execute("SELECT 1 FROM cases WHERE api_id=?", (rec["id"],)).fetchone()
            con.execute("SAVEPOINT ingest_rec")
            try:
                upsert_case(con, rec, now)
            except (KeyError, TypeError, ValueError, sqlite3.IntegrityError) as exc:
                con.execute("ROLLBACK TO SAVEPOINT ingest_rec")
                con.execute("RELEASE SAVEPOINT ingest_rec")
                seen.discard(rec["id"])
                errors += 1
                log.warning("%s: skipping %s (%s)", fn, rec.get("id"), exc)
                continue
            con.execute("RELEASE SAVEPOINT ingest_rec")
            updated += bool(existed)
            new += not existed
        con.commit()
    return {"new": new, "updated": updated, "duplicates": dupes, "distinct": len(seen), "errors": errors}
