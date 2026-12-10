"""Exports for qualitative/quantitative tools: CSV, optional XLSX, one text file per case."""

from __future__ import annotations

import csv
import datetime as dt
import re
import sqlite3
from pathlib import Path

COLUMNS = [
    "case_id", "api_id", "url", "title", "date_published", "level", "level_reason",
    "countries", "tags", "languages", "link_domains", "claim", "response", "source",
]  # fmt: skip

_ILLEGAL = re.compile("[\x00-\x08\x0b\x0c\x0e-\x1f]")
_XLSX_LIMIT = 32000
_TRUNC = " [truncated]"


def _require_iso(value, label: str) -> str | None:
    """Accept ``YYYY-MM-DD`` with or without zero padding. Reject everything else."""
    if value is None or str(value).strip() == "":
        return None
    text = str(value).strip()
    match = re.fullmatch(r"(\d{4})-(\d{1,2})-(\d{1,2})", text)
    if not match:
        raise ValueError(f"{label} must be YYYY-MM-DD, got {text!r}")
    try:
        return dt.date(int(match.group(1)), int(match.group(2)), int(match.group(3))).isoformat()
    except ValueError as exc:
        raise ValueError(f"{label} must be YYYY-MM-DD, got {text!r}") from exc


def _query(date_from, date_to, levels):
    date_from = _require_iso(date_from, "--from")
    date_to = _require_iso(date_to, "--to")
    if date_from and date_to and date_from > date_to:
        raise ValueError(f"--from {date_from} is after --to {date_to}")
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
      (SELECT group_concat(d, '; ') FROM (SELECT domain AS d FROM case_links l
         WHERE l.case_id=c.case_id AND domain IS NOT NULL GROUP BY domain ORDER BY domain)) AS link_domains,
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


def _xlsx_value(value):
    if value is None:
        return None
    text = _ILLEGAL.sub("", str(value))
    if len(text) > _XLSX_LIMIT:
        text = text[: _XLSX_LIMIT - len(_TRUNC)] + _TRUNC
    return text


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
        ws.append([_xlsx_value(r.get(c)) for c in COLUMNS])
        for cell in ws[ws.max_row]:
            # A claim that starts with "=" is text. Excel would otherwise treat it as a formula.
            if isinstance(cell.value, str):
                cell.data_type = "s"
    p = Path(path)
    p.parent.mkdir(parents=True, exist_ok=True)
    wb.save(p)
    return p


def safe_name(value: str, max_len: int = 80) -> str:
    return re.sub(r"[^A-Za-z0-9_-]+", "-", str(value))[:max_len].strip("-") or "case"


def _text(value) -> str:
    return "" if value is None else str(value)


def _txt_stem(row: dict) -> str:
    date = safe_name(row.get("date_published") or "undated", 32)
    level = safe_name(row.get("level") or "unclassified", 40)
    ident = safe_name(row.get("case_id") or row.get("api_id") or "case")
    return f"{date}_{level}_{ident}"


def export_txt(rows: list[dict], directory: str | Path) -> int:
    """One UTF-8 text file per case (QualCoder / MAXQDA / ATLAS.ti friendly).

    Names that collide after sanitising (truncated ids, ``/`` in a level) get a
    numeric suffix so a later case cannot overwrite an earlier file. The suffix is
    increased until the final name is unused, including names that earlier suffixes
    produced, so every case gets its own file.
    """
    d = Path(directory)
    d.mkdir(parents=True, exist_ok=True)
    # Every final name is reserved, so a generated suffix (``a`` -> ``a-2``) can never
    # land on the plain stem of another case (``a-2``). Case-folded for filesystems
    # that ignore case (Windows, default macOS).
    used: set[str] = set()
    for r in rows:
        stem = _txt_stem(r)
        name = stem
        n = 1
        while name.casefold() in used:
            n += 1
            name = f"{stem}-{n}"
        used.add(name.casefold())
        (d / f"{name}.txt").write_text(
            f"ID: {_text(r.get('case_id'))}\nTITLE: {_text(r.get('title'))}\nDATE: {_text(r.get('date_published'))}\n"
            f"LEVEL: {_text(r.get('level'))}\nREASON: {_text(r.get('level_reason'))}\n"
            f"COUNTRIES: {_text(r.get('countries'))}\nTAGS: {_text(r.get('tags'))}\n"
            f"LANGUAGES: {_text(r.get('languages'))}\nLINK DOMAINS: {_text(r.get('link_domains'))}\n"
            f"URL: {_text(r.get('url'))}\nSOURCE: EUvsDisinfo (EEAS East StratCom Task Force)\n\n"
            f"===== CLAIM =====\n{_text(r.get('claim'))}\n\n===== RESPONSE (EUvsDisinfo) =====\n"
            f"{_text(r.get('response'))}\n",
            encoding="utf-8",
        )
    return len(rows)
