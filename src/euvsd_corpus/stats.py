"""Descriptive statistics for the classified corpus."""

from __future__ import annotations

import sqlite3


def yearly_by_level(con: sqlite3.Connection, levels: list[str]) -> list[dict]:
    """Per year: cases per level, classified total, all cases and share (%)."""
    out = []
    for (year,) in con.execute(
        "SELECT DISTINCT substr(date_published,1,4) FROM cases WHERE date_published IS NOT NULL ORDER BY 1"
    ).fetchall():
        row: dict = {"year": year}
        for lv in levels:
            row[lv] = con.execute(
                "SELECT count(*) FROM cases WHERE substr(date_published,1,4)=? AND level=?", (year, lv)
            ).fetchone()[0]
        row["classified"] = sum(row[lv] for lv in levels)
        row["all_cases"] = con.execute(
            "SELECT count(*) FROM cases WHERE substr(date_published,1,4)=?", (year,)
        ).fetchone()[0]
        row["share_pct"] = round(100 * row["classified"] / row["all_cases"], 1) if row["all_cases"] else 0.0
        out.append(row)
    return out


def top_tags(con: sqlite3.Connection, n: int = 25) -> list[tuple[str, int]]:
    return [
        tuple(r)
        for r in con.execute(
            """SELECT k.name, count(DISTINCT c.case_id) n FROM cases c
               JOIN case_keywords ck USING(case_id) JOIN keywords k USING(keyword_id)
               WHERE c.level IS NOT NULL GROUP BY 1 ORDER BY n DESC, 1 LIMIT ?""",
            (n,),
        )
    ]


def top_domains(con: sqlite3.Connection, n: int = 15) -> list[tuple[str, int]]:
    return [
        tuple(r)
        for r in con.execute(
            """SELECT l.domain, count(DISTINCT c.case_id) n FROM cases c
               JOIN case_links l USING(case_id)
               WHERE c.level IS NOT NULL AND l.domain IS NOT NULL GROUP BY 1 ORDER BY n DESC, 1 LIMIT ?""",
            (n,),
        )
    ]
