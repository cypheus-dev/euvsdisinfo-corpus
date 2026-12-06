"""Configuration from environment variables (optionally a local ``.env`` file).

The API key is never hard-coded, never logged and never placed in a URL.
"""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

from . import __version__

DEFAULT_API_URL = "https://mcp.euvsd.info/mcp"
DEFAULT_USER_AGENT = f"euvsdisinfo-corpus/{__version__} (academic research; contact: blazjus@gmail.com)"


class ConfigError(RuntimeError):
    """Raised when required configuration is missing or unsafe."""


def load_dotenv(path: str | os.PathLike = ".env", environ=None) -> None:
    """Tiny .env loader: KEY=VALUE lines, ``#`` comments; never overrides existing variables."""
    environ = os.environ if environ is None else environ
    p = Path(path)
    if not p.is_file():
        return
    for line in p.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        k, v = k.strip(), v.strip().strip('"').strip("'")
        if k and k not in environ:
            environ[k] = v


@dataclass(frozen=True)
class Settings:
    api_key: str = field(default="", repr=False)  # excluded from repr/logs
    api_url: str = DEFAULT_API_URL
    data_dir: Path = Path("data")
    db_path: Path = Path("data/euvsdisinfo.db")
    delay: float = 1.5
    timeout: float = 60.0
    max_retries: int = 5
    user_agent: str = DEFAULT_USER_AGENT

    @property
    def raw_dir(self) -> Path:
        return self.data_dir / "raw"

    def require_key(self) -> str:
        if not self.api_key:
            raise ConfigError(
                "No API key. Set EUVSD_API_KEY (or EUVSD_API_KEY_FILE) - see .env.example. "
                "Keys are granted by the EUvsDisinfo team."
            )
        return self.api_key


def _read_key_file(path: str) -> str:
    p = Path(path).expanduser()
    if not p.is_file():
        raise ConfigError(f"EUVSD_API_KEY_FILE does not exist: {p}")
    return p.read_text(encoding="utf-8-sig").strip()


def load_settings(environ=None) -> Settings:
    """Build :class:`Settings` from ``environ`` (default: ``os.environ``)."""
    env = os.environ if environ is None else environ
    key = (env.get("EUVSD_API_KEY") or "").strip()
    if not key and env.get("EUVSD_API_KEY_FILE"):
        key = _read_key_file(env["EUVSD_API_KEY_FILE"])
    url = env.get("EUVSD_API_URL", DEFAULT_API_URL).strip()
    if not url.lower().startswith("https://"):
        raise ConfigError("EUVSD_API_URL must be an https:// URL (the key is sent as a bearer token).")
    data_dir = Path(env.get("EUVSD_DATA_DIR", "data")).expanduser()
    db_path = Path(env.get("EUVSD_DB", str(data_dir / "euvsdisinfo.db"))).expanduser()
    try:
        delay = max(0.0, float(env.get("EUVSD_REQUEST_DELAY", "1.5")))
        timeout = max(1.0, float(env.get("EUVSD_TIMEOUT", "60")))
        retries = max(1, int(env.get("EUVSD_MAX_RETRIES", "5")))
    except ValueError as exc:
        raise ConfigError(f"Invalid numeric setting: {exc}") from exc
    return Settings(
        api_key=key,
        api_url=url,
        data_dir=data_dir,
        db_path=db_path,
        delay=delay,
        timeout=timeout,
        max_retries=retries,
        user_agent=env.get("EUVSD_USER_AGENT") or DEFAULT_USER_AGENT,
    )
