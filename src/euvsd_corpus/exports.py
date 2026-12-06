"""Exports for qualitative/quantitative tools: CSV, optional XLSX, one text file per case."""

from __future__ import annotations

import csv
import re
import sqlite3
from pathlib import Path

COLUMNS = [
    "case_id", "api_id", "url", "title", "date_published", "level", "level_reason",
    "countries", "tags", "languages", "link_domains", "claim", "response", "source",
]  # fmt: skip

_ILLEGAL = re.compile("[\x00-\x08\x0b\x0c\x0e-\x1f]")


def _query(date_from, date_to, levels):
    where, params = ["c.level IS NOT NULL" if levels is None else "1=1"], []
    if levels:
        where.append("c.level IN (%s)" % ",".join("?" * len(levels)))
        params += list(levels)
    if date_from:
        where.append("c.date_published >= ?")
        params.append(date_from)
    if date_to:
        where.append("c.date_published <= ?")
        params.append(date_to)
    sql = f"""SELECT c.case_id, c.api_id, c.url, c.title, c.date_published, c.level, c.level_reason,
      c.countries_raw AS countries, c.keywords_raw AS tags, c.languages_raw AS languages,
      (SELECT group_concat(d, '; ') FROM (SELECT DISTINCT domain d FROM case_links l
         WHERE l.case_id=c.case_id AND d IS NOT NULL)) AS link_domains,
      c.claim, c.response, c.source
      FROM cases c WHERE {" AND ".join(where)} ORDER BY c.date_published, c.case_id"""
    return sql, params


def fetch_rows(con: sqlite3.Connection, date_from=None, date_to=None, levels=None) -> list[dict]:
    sql, params = _query(date_from, date_to, levels)
    return [dict(r) for r in con.execute(sql, params)]


def export_csv(rows: list[dict], path: str | Path) -> Path:
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    with open(p, "w", newline="", encoding="utf-8-sig") as f:
        w = csv.DictWriter(f, COLUMNS)
        w.writeheader()
        w.writerows(rows)
    return p


def export_xlsx(rows: list[dict], path: str | Path) -> Path:
    try:
        from openpyxl import Workbook
    except ImportError as exc:  # pragma: no cover
        raise SystemExit("XLSX export needs openpyxl: pip install 'euvsdisinfo-corpus[xlsx]'") from exc
    wb = Workbook()
    ws = wb.active
    ws.title = "cases"
    ws.append(COLUMNS)
    for r in rows:
        ws.append([_ILLEGAL.sub("", str(v))[:32000] if v is not None else None for v in (r[c] for c in COLUMNS)])
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    wb.save(p)
    return p


def safe_name(value: str, max_len: int = 80) -> str:
    return re.sub(r"[^A-Za-z0-9_-]+", "-", str(value))[:max_len].strip("-") or "case"


def export_txt(rows: list[dict], directory: str | Path) -> int:
    """One UTF-8 text file per case (QualCoder / MAXQDA / ATLAS.ti friendly)."""
    d = Path(directory)
    d.mkdir(parents=True, exist_ok=True)
    for r in rows:
        name = f"{r['date_published']}_{r['level']}_{safe_name(r['case_id'])}.txt"
        (d / name).write_text(
            f"ID: {r['case_id']}\nTITLE: {r['title']}\nDATE: {r['date_published']}\n"
            f"LEVEL: {r['level']}\nREASON: {r['level_reason']}\nCOUNTRIES: {r['countries']}\n"
            f"TAGS: {r['tags']}\nLANGUAGES: {r['languages']}\nLINK DOMAINS: {r['link_domains']}\n"
            f"URL: {r['url']}\nSOURCE: EUvsDisinfo (EEAS East StratCom Task Force)\n\n"
            f"===== CLAIM =====\n{r['claim']}\n\n===== RESPONSE (EUvsDisinfo) =====\n{r['response']}\n",
            encoding="utf-8",
        )
    return len(rows)
