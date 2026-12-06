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
            raise ServerSideError(str(result.get("content"))[:200])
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
            return {"cases": a["cases"] + b["cases"], "total": a.get("total") or b.get("total")}

    # -- public -------------------------------------------------------------
    def fetch_all(self, raw_dir: str | Path, limit: int = PAGE_LIMIT, max_pages: int | None = None) -> int:
        """Download every page to ``raw_dir/cases_<offset>.json``; resumable. Returns pages seen."""
        raw = Path(raw_dir)
        raw.mkdir(parents=True, exist_ok=True)
        offset, total, pages = 0, None, 0
        while total is None or offset < total:
            if max_pages is not None and pages >= max_pages:
                break
            fn = raw / f"cases_{offset:06d}.json"
            if fn.exists():
                page = json.loads(fn.read_text("utf-8"))
            else:
                failed: list[int] = []
                page = self.call_split(offset, limit, failed)
                page["total"] = page.get("total") or total
                page["failed_offsets"] = failed
                tmp = fn.with_suffix(".json.tmp")
                tmp.write_text(json.dumps(page, ensure_ascii=False), "utf-8")
                os.replace(tmp, fn)
                self._sleep(self.s.delay)
            total = page.get("total")
            pages += 1
            log.info("offset %s: %s cases (total %s)", offset, len(page["cases"]), total)
            if not page["cases"]:
                break
            offset += limit
        return pages
