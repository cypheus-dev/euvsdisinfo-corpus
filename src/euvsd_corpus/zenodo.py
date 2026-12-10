"""Optional: import the public Zenodo dataset of EUvsDisinfo debunks (metadata only, CC-BY-4.0).

Zenodo record 10514307 covers 2015-01..2023-08 and carries tags, outlets and dates but no
claim/response text. Rows are inserted with ``source='zenodo'``. A later ``euvsd ingest``
fills that row (matched on the shared UUID) but leaves ``case_id`` as the UUID, not the URL slug.
"""

from __future__ import annotations

import csv
import datetime as dt
import logging
import sqlite3
from pathlib import Path

from .db import begin_if_needed, get_or_create, utc_now
from .ingest import clean_label, domain_of

log = logging.getLogger("euvsd_corpus.zenodo")


def _zenodo_date(value: str) -> str:
    """Zenodo documents ``debunk_date`` as ``dd-mm-yyyy``. ISO dates are accepted too."""
    text = (value or "").strip()
    for fmt in ("%d-%m-%Y", "%Y-%m-%d"):
        try:
            return dt.datetime.strptime(text, fmt).date().isoformat()
        except ValueError:
            continue
    raise ValueError(f"unparseable debunk_date {text!r}")


def _keywords(rows: list[dict]) -> list[str]:
    out: list[str] = []
    for row in rows:
        for part in (row.get("keywords") or "").split(","):
            label = clean_label(part)
            if label and label not in out:
                out.append(label)
    return out


def import_zenodo_csv(con: sqlite3.Connection, path: str | Path) -> int:
    """Import rows of the Zenodo CSV (columns: debunk_id, keywords, article_*, debunk_date, class).

    A bad debunk is skipped. Keywords are the union of every row for that id.
    Languages are taken from disinformation-class rows only. An existing ``api_id``
    is left untouched, so an API row is never overwritten by this baseline.
    """
    now = utc_now()
    groups: dict[str, list[dict]] = {}
    with open(path, newline="", encoding="utf-8-sig") as f:
        reader = csv.DictReader(f)
        if not reader.fieldnames or "debunk_id" not in reader.fieldnames:
            raise ValueError("Zenodo CSV is missing a debunk_id column")
        for row in reader:
            cid = (row.get("debunk_id") or "").strip()
            if not cid:
                log.warning("skipping Zenodo row with no debunk_id")
                continue
            groups.setdefault(cid, []).append(row)
    n = 0
    begin_if_needed(con)  # outer transaction: per-record savepoints must not commit
    for cid, rows in groups.items():
        if con.execute("SELECT 1 FROM cases WHERE api_id=? OR case_id=?", (cid, cid)).fetchone():
            continue
        con.execute("SAVEPOINT zenodo_rec")
        try:
            dates = [_zenodo_date(r["debunk_date"]) for r in rows]
            if any(d != dates[0] for d in dates):
                log.warning("Zenodo debunk %s has disagreeing dates; keeping %s", cid, dates[0])
            kws = _keywords(rows)
            langs: list[str] = []
            disinfo = []
            for r in rows:
                if (r.get("class") or "").strip().casefold() != "disinformation":
                    continue
                disinfo.append(r)
                lang = clean_label(r.get("article_language"))
                if lang and lang not in langs:
                    langs.append(lang)
            con.execute(
                """INSERT INTO cases(case_id, api_id, source, date_published, keywords_raw,
                   languages_raw, fetched_at) VALUES(?,?,?,?,?,?,?)""",
                (cid, cid, "zenodo", dates[0], ", ".join(kws), ", ".join(langs), now),
            )
            for k in kws:
                kid = get_or_create(con, "keywords", "keyword_id", k)
                con.execute("INSERT OR IGNORE INTO case_keywords VALUES(?,?)", (cid, kid))
            for lang in langs:
                lid = get_or_create(con, "languages", "language_id", lang)
                con.execute("INSERT OR IGNORE INTO case_languages VALUES(?,?)", (cid, lid))
            for r in disinfo:
                url = r.get("article_url")
                con.execute(
                    "INSERT INTO case_links(case_id,url,domain,language,link_type) VALUES(?,?,?,?,?)",
                    (
                        cid,
                        url,
                        clean_label(r.get("article_domain")) or domain_of(url),
                        clean_label(r.get("article_language")),
                        "disinformation",
                    ),
                )
        except (KeyError, TypeError, ValueError, sqlite3.IntegrityError) as exc:
            con.execute("ROLLBACK TO SAVEPOINT zenodo_rec")
            con.execute("RELEASE SAVEPOINT zenodo_rec")
            log.warning("skipping Zenodo debunk %s (%s)", cid, exc)
            continue
        con.execute("RELEASE SAVEPOINT zenodo_rec")
        n += 1
    con.commit()
    return n
