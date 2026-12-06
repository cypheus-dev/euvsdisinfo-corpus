"""Offline tests: no network, no API key, synthetic fixtures only."""

import json
import shutil
from pathlib import Path

import pytest
import requests

from euvsd_corpus import cli
from euvsd_corpus.client import AuthError, EuvsdClient, parse_rpc_response
from euvsd_corpus.config import ConfigError, Settings, load_dotenv, load_settings
from euvsd_corpus.db import connect
from euvsd_corpus.exports import export_csv, export_txt, fetch_rows, safe_name
from euvsd_corpus.ingest import fix_mojibake, html_to_text, ingest_raw_dir, slug_of
from euvsd_corpus.levels import apply_levels, classify, load_profile
from euvsd_corpus.stats import top_domains, yearly_by_level
from euvsd_corpus.zenodo import import_zenodo_csv

FIX = Path(__file__).parent / "fixtures"
KEY = "test-key-not-a-secret-1234"


@pytest.fixture()
def con(tmp_path):
    raw = tmp_path / "raw"
    raw.mkdir()
    shutil.copy(FIX / "cases_000000.json", raw / "cases_000000.json")
    c = connect(tmp_path / "t.db")
    ingest_raw_dir(c, raw)
    return c


# ---- config -----------------------------------------------------------------
def test_settings_from_env_and_key_hidden():
    s = load_settings({"EUVSD_API_KEY": KEY, "EUVSD_REQUEST_DELAY": "0.1"})
    assert s.api_key == KEY and s.delay == 0.1
    assert KEY not in repr(s)


def test_key_file(tmp_path):
    kf = tmp_path / "k"
    kf.write_text(KEY + "\n")
    assert load_settings({"EUVSD_API_KEY_FILE": str(kf)}).api_key == KEY


def test_missing_key_and_http_rejected():
    with pytest.raises(ConfigError):
        load_settings({}).require_key()
    with pytest.raises(ConfigError):
        load_settings({"EUVSD_API_URL": "http://insecure.example"})


def test_dotenv_does_not_override(tmp_path):
    p = tmp_path / ".env"
    p.write_text("A=1\nB='2'\n# c\n")
    env = {"A": "keep"}
    load_dotenv(p, env)
    assert env == {"A": "keep", "B": "2"}


# ---- client -----------------------------------------------------------------
class FakeResp:
    def __init__(self, status=200, body=""):
        self.status_code, self.content = status, body.encode()


class FakeSession:
    def __init__(self, handler):
        self.headers, self.handler, self.calls = {}, handler, []

    def post(self, url, json=None, timeout=None):
        self.calls.append((url, json, timeout))
        return self.handler(json["params"]["arguments"])


def _ok(cases, total):
    sc = {"cases": cases, "total": total}
    return FakeResp(200, "event: message\ndata: " + json.dumps({"result": {"structuredContent": sc}}))


def _client(handler, tmp_path=None):
    s = Settings(api_key=KEY, delay=0, max_retries=2)
    return EuvsdClient(s, session=FakeSession(handler), sleep=lambda _x: None)


def test_parse_sse_and_json():
    assert parse_rpc_response('data: {"a": 1}\n')["a"] == 1
    assert parse_rpc_response('{"a": 2}')["a"] == 2


def test_auth_header_and_no_key_in_url():
    c = _client(lambda a: _ok([], 0))
    assert c.session.headers["Authorization"] == f"Bearer {KEY}"
    c.call(0, 10)
    url = c.session.calls[0][0]
    assert KEY not in url and url.startswith("https://") and c.session.calls[0][2] == 60.0


def test_auth_error_not_retried():
    c = _client(lambda a: FakeResp(401))
    with pytest.raises(AuthError):
        c.call(0)
    assert len(c.session.calls) == 1


def test_retry_then_giveup_redacts_key():
    def boom(_a):
        raise requests.ConnectionError(f"failed for {KEY}")

    c = _client(boom)
    with pytest.raises(RuntimeError) as e:
        c.call(0)
    assert KEY not in str(e.value) and len(c.session.calls) == 2


def test_bisect_isolates_bad_record():
    bad = 5

    def handler(a):
        o, n = a["offset"], a["limit"]
        if o <= bad < o + n:
            if n == 1:
                return FakeResp(200, json.dumps({"result": {"isError": True, "content": "null field"}}))
            return FakeResp(200, json.dumps({"result": {"isError": True, "content": "null field"}}))
        return _ok([{"id": str(i)} for i in range(o, min(o + n, 10))], 10)

    c = _client(handler)
    failed: list[int] = []
    out = c.call_split(0, 10, failed)
    assert failed == [5] and len(out["cases"]) == 9


def test_fetch_all_resumable(tmp_path):
    def handler(a):
        o = a["offset"]
        return _ok([{"id": str(i)} for i in range(o, min(o + a["limit"], 5))], 5)

    c = _client(handler)
    c.fetch_all(tmp_path, limit=2)
    n1 = len(c.session.calls)
    assert len(list(tmp_path.glob("cases_*.json"))) == 3
    c.fetch_all(tmp_path, limit=2)  # everything cached -> no new calls
    assert len(c.session.calls) == n1


# ---- ingest -----------------------------------------------------------------
def test_helpers():
    assert html_to_text("<p>a &amp; b</p><p>c</p>") == "a & b\n\nc"
    assert fix_mojibake("cafÃ©") == "café"
    assert slug_of("https://x.org/report/my-slug/") == "my-slug"


def test_ingest_idempotent_and_fields(con, tmp_path):
    assert con.execute("SELECT count(*) FROM cases").fetchone()[0] == 3
    r = ingest_raw_dir(con, tmp_path / "raw")
    assert r["new"] == 0 and r["updated"] == 3
    assert con.execute("SELECT count(*) FROM cases").fetchone()[0] == 3
    row = con.execute("SELECT * FROM cases WHERE case_id='synthetic-eu-collapse-claim'").fetchone()
    assert row["claim"].startswith("Synthetic claim") and "& more" in row["claim"]
    assert row["date_published"] == "2022-01-11" and row["languages_raw"] == "English"
    link = con.execute("SELECT * FROM case_links WHERE case_id='synthetic-eu-collapse-claim'").fetchone()
    assert link["domain"] == "news.example.com" and link["snapshot_url"] is None
    assert con.execute("SELECT headline FROM case_links WHERE domain='blog.example.net'").fetchone()[0].endswith("café")


# ---- levels, exports, stats ---------------------------------------------------
def test_classify_priority():
    p = load_profile()
    assert classify(["European Union", "Brexit"], [], p)[0] == "core"
    assert classify(["Brexit"], [], p)[0] == "image"
    assert classify([], ["Europe"], p) == ("context", "country:Europe")
    assert classify(["Sanctions"], ["Russia"], p) == (None, None)


def test_apply_levels_and_export(con, tmp_path):
    counts = apply_levels(con, load_profile())
    assert counts == {"core": 1, "context": 1, None: 1}
    rows = fetch_rows(con, date_from="2022-01-01", date_to="2022-12-31")
    assert [r["case_id"] for r in rows] == ["synthetic-eu-collapse-claim"]
    p = export_csv(rows, tmp_path / "out" / "c.csv")
    assert "synthetic-eu-collapse-claim" in p.read_text(encoding="utf-8-sig")
    assert export_txt(fetch_rows(con), tmp_path / "txt") == 2
    assert len(list((tmp_path / "txt").glob("*.txt"))) == 2


def test_custom_profile(con, tmp_path):
    y = tmp_path / "nato.yaml"
    y.write_text("name: nato\npriority: [core]\nlevels:\n  core:\n    tags: [NATO]\n")
    assert apply_levels(con, load_profile(y)) == {"core": 1, None: 2}


def test_stats(con):
    apply_levels(con, load_profile())
    y = {r["year"]: r for r in yearly_by_level(con, ["core", "image", "context"])}
    assert y["2022"]["core"] == 1 and y["2023"]["context"] == 1 and y["2024"]["classified"] == 0
    assert top_domains(con)[0][1] == 1


def test_safe_name():
    assert safe_name("../../etc/passwd") == "etc-passwd"


# ---- zenodo ---------------------------------------------------------------
def test_zenodo_import_skips_existing(con):
    assert import_zenodo_csv(con, FIX / "zenodo_sample.csv") == 1  # ...0001 already from the API
    row = con.execute("SELECT source, date_published FROM cases WHERE api_id LIKE '%0009'").fetchone()
    assert tuple(row) == ("zenodo", "2022-06-01")
    assert con.execute("SELECT count(*) FROM case_links WHERE case_id LIKE '%0009'").fetchone()[0] == 1


# ---- cli ------------------------------------------------------------------
def test_cli_requires_key(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("EUVSD_API_KEY", raising=False)
    monkeypatch.delenv("EUVSD_API_KEY_FILE", raising=False)
    assert cli.main(["fetch"]) == 2
    assert "No API key" in capsys.readouterr().err


def test_cli_offline_pipeline(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    (tmp_path / "data" / "raw").mkdir(parents=True)
    shutil.copy(FIX / "cases_000000.json", tmp_path / "data" / "raw")
    monkeypatch.delenv("EUVSD_API_KEY", raising=False)
    assert cli.main(["ingest"]) == 0
    assert cli.main(["levels"]) == 0
    assert cli.main(["export", "--out", "out", "--txt"]) == 0
    assert (tmp_path / "out" / "corpus.csv").exists()
    assert cli.main(["stats"]) == 0
    assert "top tags" in capsys.readouterr().out
