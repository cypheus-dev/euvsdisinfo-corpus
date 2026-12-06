"""Load downloaded API pages (``raw/cases_*.json``) into the SQLite corpus (idempotent upsert)."""

from __future__ import annotations

import datetime as dt
import glob
import html
import json
import re
import sqlite3
import urllib.parse
from pathlib import Path

from .db import get_or_create

_MOJIBAKE = re.compile("[âÃ][\x80-\xbf\u20ac\u201a-\u2122]")


def fix_mojibake(text: str | None) -> str | None:
    """Repair UTF-8 text that was decoded as cp1252/latin-1 upstream."""
    if not text or not _MOJIBAKE.search(text):
        return text
    for enc in ("cp1252", "latin-1"):
        try:
            return text.encode(enc).decode("utf-8")
        except (UnicodeEncodeError, UnicodeDecodeError):
            continue
    return text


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
    if not ts:
        return None
    return dt.datetime.fromtimestamp(int(ts), dt.timezone.utc).strftime("%Y-%m-%d")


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
    kws = rec.get("keywords") or []
    cts = rec.get("countries") or []
    links = rec.get("linksToDisinformation") or []
    langs: list[str] = []
    for ln in links:
        name = (ln.get("language") or {}).get("name")
        if name and name not in langs:
            langs.append(name)
    values = (
        api_id,
        "api",
        rec.get("url"),
        fix_mojibake(html.unescape(rec.get("title") or "")),
        html_to_text(fix_mojibake(rec.get("claim"))),
        html_to_text(fix_mojibake(rec.get("fact"))),
        iso_date(rec.get("date")),
        ", ".join(k["title"] for k in kws),
        ", ".join(c["title"] for c in cts),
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
        for item in items:
            rid = get_or_create(con, table, idc, item["title"])
            con.execute(f"INSERT OR IGNORE INTO {rel} VALUES(?,?)", (case_id, rid))
    con.execute("DELETE FROM case_languages WHERE case_id=?", (case_id,))
    for name in langs:
        lid = get_or_create(con, "languages", "language_id", name)
        con.execute("INSERT OR IGNORE INTO case_languages VALUES(?,?)", (case_id, lid))
    con.execute("DELETE FROM case_links WHERE case_id=?", (case_id,))
    for ln in links:
        snap = ln.get("snapShotURL")
        if snap and snap.endswith("/null"):
            snap = None
        con.execute(
            """INSERT INTO case_links(case_id,url,domain,headline,language,link_type,archive_url,
               snapshot_url) VALUES(?,?,?,?,?,?,?,?)""",
            (
                case_id,
                ln.get("url"),
                domain_of(ln.get("url")),
                fix_mojibake(ln.get("headLine")),
                (ln.get("language") or {}).get("name"),
                ln.get("type"),
                ln.get("archiveUrl") or None,
                snap,
            ),
        )
    return case_id


def ingest_raw_dir(con: sqlite3.Connection, raw_dir: str | Path) -> dict:
    """Ingest every ``cases_*.json`` page in ``raw_dir``. Returns counters."""
    now = dt.datetime.now().isoformat(timespec="seconds")
    seen: set[str] = set()
    new = updated = dupes = 0
    for fn in sorted(glob.glob(str(Path(raw_dir) / "cases_*.json"))):
        page = json.loads(Path(fn).read_text("utf-8"))
        for rec in page.get("cases", []):
            if rec["id"] in seen:
                dupes += 1
                continue
            seen.add(rec["id"])
            existed = con.execute("SELECT 1 FROM cases WHERE api_id=?", (rec["id"],)).fetchone()
            upsert_case(con, rec, now)
            updated += bool(existed)
            new += not existed
        con.commit()
    return {"new": new, "updated": updated, "duplicates": dupes, "distinct": len(seen)}
