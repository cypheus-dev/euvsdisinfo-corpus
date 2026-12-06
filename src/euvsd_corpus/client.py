"""Client for the official EUvsDisinfo MCP/API endpoint (JSON-RPC 2.0 over Streamable HTTP).

Safe defaults: HTTPS only, bearer token in the ``Authorization`` header (never in the URL),
request timeout, bounded retries with exponential back-off, polite delay between requests,
key redacted from every log/exception message, resumable downloads with atomic file writes.
"""

from __future__ import annotations

import json
import logging
import os
import time
from pathlib import Path

import requests

from .config import Settings

log = logging.getLogger("euvsd_corpus.client")
PAGE_LIMIT = 100
# Stop if the server keeps returning empty windows. One hole must not end the
# crawl; a long run of holes means `total` is not usable as a bound.
_EMPTY_PAGE_LIMIT = 5


def _as_total(value):
    """Coerce an API record count. Numeric strings are accepted; 0 is a real total."""
    if isinstance(value, bool) or value is None:
        return None
    try:
        n = int(value)
    except (TypeError, ValueError):
        return None
    return n if n >= 0 else None


class AuthError(RuntimeError):
    """The API rejected the key (HTTP 401/403)."""


class ServerSideError(RuntimeError):
    """The server answered with ``isError`` (typically one malformed record in the window)."""


def parse_rpc_response(text: str) -> dict:
    """Parse a JSON-RPC response that is either plain JSON or an SSE stream (``data: ...``)."""
    for line in text.splitlines():
        if line.startswith("data:"):
            return json.loads(line[5:])
    return json.loads(text)


class EuvsdClient:
    def __init__(self, settings: Settings, session: requests.Session | None = None, sleep=time.sleep):
        self.s = settings
        self._sleep = sleep
        self.session = session or requests.Session()
        key = settings.require_key()
        self._key = key
        self.session.headers.update(
            {
                "Content-Type": "application/json",
                "Accept": "application/json, text/event-stream",
                "Authorization": f"Bearer {key}",
                "User-Agent": settings.user_agent,
            }
        )

    # -- helpers ------------------------------------------------------------
    def _redact(self, msg: str) -> str:
        return msg.replace(self._key, "***") if self._key else msg

    def _call_once(self, offset: int, limit: int) -> dict:
        body = {
            "jsonrpc": "2.0",
            "id": 1,
            "method": "tools/call",
            "params": {"name": "cases", "arguments": {"limit": limit, "offset": offset}},
        }
        r = self.session.post(self.s.api_url, json=body, timeout=self.s.timeout)
        if r.status_code in (401, 403):
            raise AuthError(f"API rejected the key (HTTP {r.status_code}).")
        if r.status_code != 200:
            raise requests.HTTPError(f"HTTP {r.status_code}")
        data = parse_rpc_response(r.content.decode("utf-8"))
        if "error" in data:
            raise RuntimeError("rpc error: " + str(data["error"])[:200])
        result = data["result"]
        if result.get("isError"):
            raise ServerSideError(self._redact(str(result.get("content"))[:200]))
        return result["structuredContent"]

    def call(self, offset: int, limit: int = PAGE_LIMIT) -> dict:
        """One page with retries (auth and server-side data errors are not retried)."""
        for attempt in range(self.s.max_retries):
            try:
                return self._call_once(offset, limit)
            except (AuthError, ServerSideError):
                raise
            except Exception as exc:  # network errors, 5xx, bad JSON
                log.warning("offset %s try %s: %s", offset, attempt, self._redact(str(exc))[:150])
                if attempt + 1 >= self.s.max_retries:
                    break
                self._sleep(min(120, 5 * 2**attempt))
        raise RuntimeError(f"giving up at offset {offset}")

    def call_split(self, offset: int, limit: int, failed: list[int]) -> dict:
        """Bisect the window when the server chokes on a single record; skip it and report."""
        try:
            return self.call(offset, limit)
        except ServerSideError as exc:
            if limit == 1:
                log.warning("skipping offset %s (server-side error: %s)", offset, exc)
                failed.append(offset)
                return {"cases": [], "total": None}
            half = limit // 2
            a = self.call_split(offset, half, failed)
            self._sleep(self.s.delay)
            b = self.call_split(offset + half, limit - half, failed)
            total = _as_total(a.get("total"))
            if total is None:
                total = _as_total(b.get("total"))
            return {"cases": a["cases"] + b["cases"], "total": total}

    def _write_page(self, fn: Path, page: dict) -> None:
        tmp = fn.with_suffix(".json.tmp")
        tmp.write_text(json.dumps(page, ensure_ascii=False), "utf-8")
        os.replace(tmp, fn)

    def _prepare_page(self, page, fallback_total) -> dict:
        if not isinstance(page, dict):
            raise ValueError("API page is not a JSON object")
        cases = page.get("cases")
        if cases is None:
            cases = []
        if not isinstance(cases, list):
            raise ValueError("API page 'cases' is not a list")
        failed = page.get("failed_offsets") or []
        if not isinstance(failed, list):
            failed = []
        total = _as_total(page.get("total"))
        if total is None:
            total = _as_total(fallback_total)
        page["cases"] = cases
        page["failed_offsets"] = failed
        page["total"] = total
        return page

    def _retry_failed(self, fn: Path, page: dict) -> dict:
        """Ask again for offsets skipped on an earlier run. A saved failure is not permanent."""
        original = list(page.get("failed_offsets") or [])
        still: list[int] = []
        recovered: list[dict] = []
        for off in original:
            try:
                off_i = int(off)
            except (TypeError, ValueError):
                continue
            one: list[int] = []
            part = self.call_split(off_i, 1, one)
            if one:
                still.extend(one)
            else:
                recovered.extend(part.get("cases") or [])
            self._sleep(self.s.delay)
        if not recovered and still == original:
            return page
        seen: set = set()
        cases: list = []
        for rec in list(page.get("cases") or []) + recovered:
            rid = rec.get("id") if isinstance(rec, dict) else None
            if rid is not None and rid in seen:
                continue
            if rid is not None:
                seen.add(rid)
            cases.append(rec)
        page["cases"] = cases
        page["failed_offsets"] = still
        self._write_page(fn, page)
        return page

    # -- public -------------------------------------------------------------
    def fetch_all(self, raw_dir: str | Path, limit: int = PAGE_LIMIT, max_pages: int | None = None) -> int:
        """Download every page to ``raw_dir/cases_<offset>.json``; resumable. Returns pages seen.

        A saved page is not downloaded again. Offsets that previously failed server-side
        are retried. A short page before the end advances by the number of rows actually
        returned, so a server cap below ``limit`` does not skip the next window. An empty
        window does not end the crawl while ``total`` says more rows remain.
        """
        if limit < 1:
            raise ValueError("limit must be >= 1")
        raw = Path(raw_dir)
        raw.mkdir(parents=True, exist_ok=True)
        offset, total, pages = 0, None, 0
        empty_run = 0
        while total is None or offset < total:
            if max_pages is not None and pages >= max_pages:
                break
            fn = raw / f"cases_{offset:06d}.json"
            cached = fn.is_file()
            if cached:
                page = self._prepare_page(json.loads(fn.read_text("utf-8")), total)
                known_total = page.get("total") if page.get("total") is not None else total
                # A saved empty window in the middle is a hole, not proof the crawl ended.
                hole = (
                    not page["cases"]
                    and not page["failed_offsets"]
                    and known_total is not None
                    and offset + limit < known_total
                )
                if page["failed_offsets"]:
                    page = self._retry_failed(fn, page)
                elif hole:
                    cached = False
            if not cached:
                failed: list[int] = []
                page = self._prepare_page(self.call_split(offset, limit, failed), total)
                page["failed_offsets"] = failed
                self._write_page(fn, page)
                self._sleep(self.s.delay)
            total = page.get("total")
            pages += 1
            cases = page["cases"]
            failed_n = len(page.get("failed_offsets") or [])
            log.info("offset %s: %s cases (total %s)", offset, len(cases), total)
            if not cases:
                empty_run += 1
                if total is not None and offset + limit < total and empty_run <= _EMPTY_PAGE_LIMIT:
                    log.warning(
                        "empty page at offset %s with total %s; continuing (%s consecutive empty)",
                        offset,
                        total,
                        empty_run,
                    )
                    offset += limit
                    continue
                if empty_run > _EMPTY_PAGE_LIMIT:
                    log.warning("stopping after %s consecutive empty pages at offset %s", empty_run, offset)
                break
            empty_run = 0
            # A short page with no skipped offsets did not cover [offset, offset+limit).
            # Advancing by `limit` would skip the records the server did not send.
            if failed_n == 0 and len(cases) < limit and total is not None and offset + len(cases) < total:
                offset += len(cases)
            else:
                offset += limit
        return pages
