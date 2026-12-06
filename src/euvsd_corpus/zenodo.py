"""Optional: import the public Zenodo dataset of EUvsDisinfo debunks (metadata only, CC-BY-4.0).

Zenodo record 10514307 covers 2015-01..2023-08 and carries tags, outlets and dates but no
claim/response text. Rows are inserted with ``source='zenodo'`` and are replaced by richer API
data (matched on the shared UUID) when you later run ``euvsd ingest``.
"""

from __future__ import annotations

import csv
import datetime as dt
import sqlite3
from pathlib import Path

from .db import get_or_create
from .ingest import domain_of


def import_zenodo_csv(con: sqlite3.Connection, path: str | Path) -> int:
    """Import rows of the Zenodo CSV (columns: debunk_id, keywords, article_*, debunk_date, class)."""
    now = dt.datetime.now().isoformat(timespec="seconds")
    groups: dict[str, list[dict]] = {}
    with open(path, newline="", encoding="utf-8") as f:
        for row in csv.DictReader(f):
            groups.setdefault(row["debunk_id"], []).append(row)
    n = 0
    for cid, rows in groups.items():
        if con.execute("SELECT 1 FROM cases WHERE api_id=? OR case_id=?", (cid, cid)).fetchone():
            continue
        r0 = rows[0]
        kws = [k.strip() for k in (r0.get("keywords") or "").split(",") if k.strip()]
        date = dt.datetime.strptime(r0["debunk_date"], "%d-%m-%Y").date().isoformat()
        con.execute(
            """INSERT INTO cases(case_id, api_id, source, date_published, keywords_raw, fetched_at)
               VALUES(?,?,?,?,?,?)""",
            (cid, cid, "zenodo", date, ", ".join(kws), now),
        )
        for k in kws:
            kid = get_or_create(con, "keywords", "keyword_id", k)
            con.execute("INSERT OR IGNORE INTO case_keywords VALUES(?,?)", (cid, kid))
        for r in rows:
            if r.get("class") != "disinformation":
                continue
            con.execute(
                "INSERT INTO case_links(case_id,url,domain,language,link_type) VALUES(?,?,?,?,?)",
                (
                    cid,
                    r.get("article_url"),
                    r.get("article_domain") or domain_of(r.get("article_url")),
                    r.get("article_language"),
                    "disinformation",
                ),
            )
        n += 1
    con.commit()
    return n
