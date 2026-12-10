"""Topical relevance levels computed from tags and countries, driven by a YAML profile.

Write your own profile (e.g. NATO, a single member state) and pass ``--profile my.yaml``.
"""

from __future__ import annotations

import sqlite3
import unicodedata
from dataclasses import dataclass
from importlib import resources
from pathlib import Path

import yaml


@dataclass(frozen=True)
class Profile:
    name: str
    order: tuple[str, ...]  # highest priority first
    tags: dict[str, frozenset[str]]
    countries: dict[str, frozenset[str]]


def _norm_token(value) -> str:
    return unicodedata.normalize("NFC", str(value).strip())


def _as_labels(value, where: str) -> frozenset[str]:
    if value is None:
        return frozenset()
    if not isinstance(value, (list, tuple)):
        raise ValueError(f"{where} must be a list of strings")
    return frozenset(_norm_token(v) for v in value if _norm_token(v))


def load_profile(path: str | Path | None = None) -> Profile:
    """Load a profile; ``None`` loads the packaged EU profile."""
    if path is None:
        text = resources.files("euvsd_corpus").joinpath("profiles/eu.yaml").read_text("utf-8")
    else:
        text = Path(path).read_text("utf-8")
    cfg = yaml.safe_load(text)
    levels = cfg["levels"]
    order = tuple(cfg.get("priority") or list(levels))
    for lv in order:
        if lv not in levels:
            raise ValueError(f"level {lv!r} listed in priority but not defined")
    tags: dict[str, frozenset[str]] = {}
    countries: dict[str, frozenset[str]] = {}
    for key, spec in levels.items():
        if not isinstance(spec, dict):
            raise ValueError(f"level {key!r} must be a mapping with tags and countries")
        tags[key] = _as_labels(spec.get("tags"), f"levels.{key}.tags")
        countries[key] = _as_labels(spec.get("countries"), f"levels.{key}.countries")
    return Profile(name=cfg.get("name", "custom"), order=order, tags=tags, countries=countries)


def classify(tags: list[str], countries: list[str], profile: Profile) -> tuple[str | None, str | None]:
    """Return (level, reason). The first level in ``profile.order`` that matches wins."""
    tags = [_norm_token(t) for t in tags if t and _norm_token(t)]
    countries = [_norm_token(c) for c in countries if c and _norm_token(c)]
    hits: dict[str, list[str]] = {}
    for lv in profile.order:
        for t in tags:
            if t in profile.tags[lv]:
                hits.setdefault(lv, []).append(f"tag:{t}")
        for c in countries:
            if c in profile.countries[lv]:
                hits.setdefault(lv, []).append(f"country:{c}")
    if not hits:
        return None, None
    reasons = [r for lv in profile.order for r in hits.get(lv, [])]
    best = next(lv for lv in profile.order if lv in hits)
    return best, "; ".join(reasons)


def _split(raw: str | None) -> list[str]:
    return [_norm_token(x) for x in (raw or "").split(",") if _norm_token(x)]


def apply_levels(con: sqlite3.Connection, profile: Profile) -> dict[str | None, int]:
    """(Re)compute ``cases.level`` / ``level_reason`` for every case, including Zenodo rows.

    Ingest does not refresh levels. Run this again after ingest or after editing a profile.
    """
    counts: dict[str | None, int] = {}
    tag_rows: dict[str, list[str]] = {}
    for cid, name in con.execute("SELECT ck.case_id, k.name FROM case_keywords ck JOIN keywords k USING(keyword_id)"):
        tag_rows.setdefault(cid, []).append(name)
    ctry_rows: dict[str, list[str]] = {}
    for cid, name in con.execute("SELECT cc.case_id, c.name FROM case_countries cc JOIN countries c USING(country_id)"):
        ctry_rows.setdefault(cid, []).append(name)
    for cid, kraw, craw in con.execute("SELECT case_id, keywords_raw, countries_raw FROM cases").fetchall():
        tags = tag_rows.get(cid) or _split(kraw)
        ctry = ctry_rows.get(cid) or _split(craw)
        level, reason = classify(tags, ctry, profile)
        con.execute("UPDATE cases SET level=?, level_reason=? WHERE case_id=?", (level, reason, cid))
        counts[level] = counts.get(level, 0) + 1
    con.commit()
    return counts
