"""Offline tests: no network, no API key, synthetic fixtures only."""

import json
import logging
import shutil
import sqlite3
import unicodedata
from pathlib import Path

import pytest
import requests

from euvsd_corpus import __version__, cli
from euvsd_corpus.client import AuthError, EuvsdClient, parse_rpc_response
from euvsd_corpus.config import ConfigError, Settings, load_dotenv, load_settings
from euvsd_corpus.db import connect
from euvsd_corpus.exports import export_csv, export_txt, export_xlsx, fetch_rows, safe_name
from euvsd_corpus.ingest import fix_mojibake, html_to_text, ingest_raw_dir, iso_date, slug_of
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
    assert __version__ in s.user_agent


def test_key_file(tmp_path):
    kf = tmp_path / "k"
    kf.write_text(KEY + "\n")
    assert load_settings({"EUVSD_API_KEY_FILE": str(kf)}).api_key == KEY
    kf.write_text("\ufeff" + KEY + "\n")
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
    sleeps = []

    def boom(_a):
        raise requests.ConnectionError(f"failed for {KEY}")

    s = Settings(api_key=KEY, delay=0, max_retries=2)
    c = EuvsdClient(s, session=FakeSession(boom), sleep=sleeps.append)
    with pytest.raises(RuntimeError) as e:
        c.call(0)
    assert KEY not in str(e.value) and len(c.session.calls) == 2
    assert sleeps == [5]  # back off between tries only; the final failure does not sleep again


def test_server_error_redacts_key(caplog):
    def handler(_a):
        return FakeResp(200, json.dumps({"result": {"isError": True, "content": f"leak {KEY}"}}))

    c = _client(handler)
    failed: list[int] = []
    with caplog.at_level(logging.WARNING):
        c.call_split(3, 1, failed)
    assert failed == [3]
    assert KEY not in caplog.text


def _ids(raw: Path) -> set[str]:
    found = set()
    for fn in raw.glob("cases_*.json"):
        for rec in json.loads(fn.read_text("utf-8")).get("cases") or []:
            found.add(rec["id"])
    return found


def test_fetch_short_page_does_not_skip(tmp_path):
    def handler(a):
        # Server caps the window at 2 even when the client asked for more.
        o = a["offset"]
        n = min(2, max(0, 6 - o))
        return _ok([{"id": str(i)} for i in range(o, o + n)], 6)

    c = _client(handler)
    c.fetch_all(tmp_path, limit=4)
    assert _ids(tmp_path) == {"0", "1", "2", "3", "4", "5"}


def test_fetch_empty_middle_page_continues_and_is_retried(tmp_path):
    state = {"hole": True}

    def handler(a):
        o, n = a["offset"], a["limit"]
        if state["hole"] and o == 2:
            return _ok([], 6)
        return _ok([{"id": str(i)} for i in range(o, min(o + n, 6))], 6)

    c = _client(handler)
    c.fetch_all(tmp_path, limit=2)
    assert _ids(tmp_path) == {"0", "1", "4", "5"}
    state["hole"] = False
    c.fetch_all(tmp_path, limit=2)
    assert _ids(tmp_path) == {"0", "1", "2", "3", "4", "5"}


def test_fetch_accepts_numeric_string_total(tmp_path):
    def handler(a):
        o, n = a["offset"], a["limit"]
        cases = [{"id": str(i)} for i in range(o, min(o + n, 4))]
        body = {"result": {"structuredContent": {"cases": cases, "total": "4"}}}
        return FakeResp(200, "data: " + json.dumps(body))

    c = _client(handler)
    assert c.fetch_all(tmp_path, limit=2) == 2
    assert _ids(tmp_path) == {"0", "1", "2", "3"}


def test_fetch_retries_failed_offsets(tmp_path):
    state = {"fail": True}

    def handler(a):
        o, n = a["offset"], a["limit"]
        if state["fail"] and o <= 1 < o + n:
            return FakeResp(200, json.dumps({"result": {"isError": True, "content": "bad record"}}))
        return _ok([{"id": str(i)} for i in range(o, min(o + n, 4))], 4)

    c = _client(handler)
    c.fetch_all(tmp_path, limit=4)
    page = json.loads((tmp_path / "cases_000000.json").read_text("utf-8"))
    assert page["failed_offsets"] == [1]
    assert {rec["id"] for rec in page["cases"]} == {"0", "2", "3"}
    state["fail"] = False
    c.fetch_all(tmp_path, limit=4)
    page = json.loads((tmp_path / "cases_000000.json").read_text("utf-8"))
    assert page["failed_offsets"] == []
    assert {rec["id"] for rec in page["cases"]} == {"0", "1", "2", "3"}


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
def _mojibake(text: str, encoding: str = "latin-1") -> str:
    return text.encode("utf-8").decode(encoding)


def test_helpers():
    assert html_to_text("<p>a &amp; b</p><p>c</p>") == "a & b\n\nc"
    assert fix_mojibake("cafÃ©") == "café"
    assert slug_of("https://x.org/report/my-slug/") == "my-slug"


def test_mojibake_repairs_cyrillic_polish_and_cp1252_without_touching_clean_text():
    assert fix_mojibake(_mojibake("Москва")) == "Москва"
    assert fix_mojibake(_mojibake("Łączność")) == "Łączność"
    assert fix_mojibake(_mojibake("«EU»")) == "«EU»"
    assert fix_mojibake(_mojibake("Straße", "cp1252")) == "Straße"
    for clean in ("Москва", "Łączność", "Äpfel", "café", "Straße", "Ñoño"):
        assert fix_mojibake(clean) == clean


def test_iso_date_milliseconds_and_garbage(caplog):
    assert iso_date(1641859200) == "2022-01-11"
    assert iso_date(1641859200000) == "2022-01-11"
    assert iso_date(0) is None
    with caplog.at_level(logging.WARNING):
        assert iso_date("nope") is None
    assert "unparseable case date" in caplog.text


def test_ingest_skips_bad_record_and_normalizes_labels(tmp_path, caplog):
    raw = tmp_path / "raw"
    raw.mkdir()
    nfd = unicodedata.normalize("NFD", "Łódź")
    assert nfd != "Łódź"
    page = {
        "cases": [
            {
                "id": "good-1",
                "url": "https://example.org/report/good-1/",
                "title": "T",
                "claim": "<p>c</p>",
                "fact": "<p>f</p>",
                "date": 1641859200,
                "keywords": [{"title": " European Union "}, {"title": ""}],
                "countries": [],
                "linksToDisinformation": [
                    {"url": "https://news.example/a", "headLine": _mojibake("Москва"), "language": {"name": "Russian"}}
                ],
            },
            {"id": "bad-shape", "keywords": "not-a-list", "date": 1641859200},
            {
                "id": "good-ms",
                "title": "U",
                "claim": "c",
                "fact": "f",
                "date": 1641859200000,
                "keywords": [{"title": nfd}],
                "countries": [],
                "linksToDisinformation": [],
            },
            {
                "id": "bad-date",
                "title": "D",
                "date": "nope",
                "keywords": [],
                "countries": [],
                "linksToDisinformation": [],
            },
            "not-a-record",
        ]
    }
    (raw / "cases_000000.json").write_text(json.dumps(page), encoding="utf-8")
    con = connect(tmp_path / "t.db")
    with caplog.at_level(logging.WARNING):
        stats = ingest_raw_dir(con, raw)
    assert stats["new"] == 3 and stats["errors"] == 2
    assert con.execute("SELECT claim FROM cases WHERE case_id='good-1'").fetchone()[0] == "c"
    assert con.execute("SELECT keywords_raw FROM cases WHERE case_id='good-1'").fetchone()[0] == "European Union"
    assert con.execute("SELECT count(*) FROM keywords").fetchone()[0] == 2
    headline = con.execute("SELECT headline FROM case_links WHERE case_id='good-1'").fetchone()[0]
    assert headline == "Москва"
    assert con.execute("SELECT date_published FROM cases WHERE case_id='good-ms'").fetchone()[0] == "2022-01-11"
    stored = con.execute("SELECT name FROM keywords WHERE name LIKE '%ódź'").fetchone()[0]
    assert stored == "Łódź" and unicodedata.is_normalized("NFC", stored)
    assert con.execute("SELECT date_published FROM cases WHERE api_id='bad-date'").fetchone()[0] is None
    assert con.execute("SELECT 1 FROM cases WHERE api_id='bad-shape'").fetchone() is None
    assert con.execute("SELECT fetched_at FROM cases").fetchone()[0].endswith("+00:00")
    y = tmp_path / "city.yaml"
    y.write_text("name: city\npriority: [core]\nlevels:\n  core:\n    tags: [Łódź]\n", encoding="utf-8")
    assert apply_levels(con, load_profile(y))["core"] == 1
    assert apply_levels(con, load_profile())["core"] == 1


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


def test_classify_normalizes_decomposed_and_padded_labels(tmp_path):
    assert classify([" European Union "], [], load_profile())[0] == "core"
    y = tmp_path / "city.yaml"
    y.write_text("name: city\npriority: [core]\nlevels:\n  core:\n    tags: [Łódź]\n", encoding="utf-8")
    nfd = unicodedata.normalize("NFD", "Łódź")
    assert nfd != "Łódź"
    assert classify([nfd], [], load_profile(y)) == ("core", "tag:Łódź")


def test_profile_tags_must_be_a_list(tmp_path):
    y = tmp_path / "bad.yaml"
    y.write_text("name: bad\npriority: [core]\nlevels:\n  core:\n    tags: European Union\n", encoding="utf-8")
    with pytest.raises(ValueError, match="list"):
        load_profile(y)


def test_export_txt_collision_and_nulls(tmp_path):
    long_a = "A" * 120
    rows = [
        {
            "case_id": long_a,
            "date_published": "2022-01-11",
            "level": "../evil",
            "title": None,
            "claim": None,
            "response": None,
            "level_reason": None,
            "countries": None,
            "tags": None,
            "languages": None,
            "link_domains": None,
            "url": None,
        },
        {
            "case_id": long_a + "B",
            "date_published": "2022-01-11",
            "level": "../evil",
            "title": "second",
            "claim": "keep",
            "response": "r",
            "level_reason": "",
            "countries": "",
            "tags": "",
            "languages": "",
            "link_domains": "",
            "url": "",
        },
    ]
    out = tmp_path / "txt"
    assert export_txt(rows, out) == 2
    files = list(out.glob("*.txt"))
    assert len(files) == 2
    assert all(p.parent.resolve() == out.resolve() for p in files)
    bodies = {p.read_text(encoding="utf-8") for p in files}
    assert any("TITLE: \n" in b and "None" not in b for b in bodies)
    assert any("TITLE: second" in b for b in bodies)


def test_export_domains_are_sorted(con):
    con.execute(
        "INSERT INTO case_links(case_id, url, domain) VALUES(?, ?, ?)",
        ("synthetic-eu-collapse-claim", "https://b.example/x", "b.example"),
    )
    con.execute(
        "INSERT INTO case_links(case_id, url, domain) VALUES(?, ?, ?)",
        ("synthetic-eu-collapse-claim", "https://a.example/x", "a.example"),
    )
    apply_levels(con, load_profile())
    rows = fetch_rows(con, date_from="2022-1-1", date_to="2022-1-31")
    assert rows and rows[0]["case_id"] == "synthetic-eu-collapse-claim"
    assert "a.example; b.example" in rows[0]["link_domains"]


def test_export_rejects_bad_dates(con):
    with pytest.raises(ValueError):
        fetch_rows(con, date_from="2022-13-01")
    with pytest.raises(ValueError):
        fetch_rows(con, date_from="yesterday")
    with pytest.raises(ValueError):
        fetch_rows(con, date_from="2024-01-01", date_to="2023-01-01")


def test_xlsx_preserves_formula_text_and_marks_truncation(tmp_path):
    row = {c: None for c in (
        "case_id", "api_id", "url", "title", "date_published", "level", "level_reason",
        "countries", "tags", "languages", "link_domains", "claim", "response", "source",
    )}
    row["case_id"] = "c"
    row["claim"] = "=1+1"
    row["response"] = "x" * 40000
    path = export_xlsx([row], tmp_path / "c.xlsx")
    from openpyxl import load_workbook

    ws = load_workbook(path).active
    header = [cell.value for cell in ws[1]]
    values = {header[i]: ws[2][i] for i in range(len(header))}
    assert values["claim"].value == "=1+1" and values["claim"].data_type == "s"
    assert values["response"].value.endswith(" [truncated]")
    assert len(values["response"].value) == 32000


# ---- zenodo ---------------------------------------------------------------
def test_zenodo_import_skips_existing(con):
    assert import_zenodo_csv(con, FIX / "zenodo_sample.csv") == 1  # ...0001 already from the API
    row = con.execute("SELECT source, date_published, languages_raw FROM cases WHERE api_id LIKE '%0009'").fetchone()
    assert tuple(row) == ("zenodo", "2022-06-01", "English")
    assert con.execute("SELECT count(*) FROM case_links WHERE case_id LIKE '%0009'").fetchone()[0] == 1


def test_zenodo_bom_partial_keywords_and_language(tmp_path, caplog):
    raw = "\ufeff" + (
        "debunk_id,keywords,article_url,article_domain,article_language,debunk_date,class\n"
        'bbbbbbbb-0000-4000-8000-000000000010,"Alpha, Beta",https://a.example/a,a.example,German,01-06-2022,disinformation\n'
        "bbbbbbbb-0000-4000-8000-000000000010,Gamma,https://b.example/b,b.example,French,02-06-2022,Disinformation\n"
        "bbbbbbbb-0000-4000-8000-000000000010,Alpha,https://c.example/c,c.example,French,01-06-2022,trustworthy\n"
        "cccccccc-0000-4000-8000-000000000011,Nope,https://d.example/d,d.example,English,not-a-date,disinformation\n"
        "dddddddd-0000-4000-8000-000000000012,Kept,https://e.example/e,e.example,Polish,03-06-2022,disinformation\n"
    )
    path = tmp_path / "z.csv"
    path.write_bytes(raw.encode("utf-8"))
    con = connect(tmp_path / "t.db")
    with caplog.at_level(logging.WARNING):
        assert import_zenodo_csv(con, path) == 2
    row = con.execute(
        "SELECT date_published, keywords_raw, languages_raw FROM cases WHERE api_id LIKE '%0010'"
    ).fetchone()
    assert tuple(row) == ("2022-06-01", "Alpha, Beta, Gamma", "German, French")
    assert con.execute("SELECT count(*) FROM case_links WHERE case_id LIKE '%0010'").fetchone()[0] == 2
    assert con.execute("SELECT 1 FROM cases WHERE api_id LIKE '%0011'").fetchone() is None
    assert con.execute("SELECT languages_raw FROM cases WHERE api_id LIKE '%0012'").fetchone()[0] == "Polish"
    assert "disagreeing dates" in caplog.text
    assert con.execute("SELECT fetched_at FROM cases").fetchone()[0].endswith("+00:00")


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


def test_all_parser_accepts_profile_and_max_pages():
    args = cli.build_parser().parse_args(["all", "--profile", "x.yaml", "--max-pages", "2"])
    assert args.cmd == "all" and args.profile == "x.yaml" and args.max_pages == 2


def test_cli_rejects_bad_export_date(tmp_path, monkeypatch, capsys):
    monkeypatch.chdir(tmp_path)
    monkeypatch.delenv("EUVSD_API_KEY", raising=False)
    assert cli.main(["export", "--from", "yesterday"]) == 2
    assert "YYYY-MM-DD" in capsys.readouterr().err


def test_export_txt_suffix_never_hits_another_stem(tmp_path):
    # Codex review on PR #1: generated suffix "a-2" must not overwrite the case "a-2".
    def row(i):
        return {"case_id": i, "date_published": "2022-01-11", "level": "core", "title": i}

    orders = [
        ["a!", "a-2", "a?"],
        ["a!", "a?", "a-2"],
        ["a-2", "a-3", "a!", "a?", "a#"],
        ["A!", "a?"],  # differ only by case: same file on Windows / default macOS
    ]
    for k, ids in enumerate(orders):
        out = tmp_path / f"txt{k}"
        assert export_txt([row(i) for i in ids], out) == len(ids)
        files = list(out.glob("*.txt"))
        assert len({p.name.casefold() for p in files}) == len(ids)
        kept = sorted(
            line[4:] for p in files for line in p.read_text(encoding="utf-8").splitlines() if line.startswith("ID: ")
        )
        assert kept == sorted(ids)


class _CountingConnection(sqlite3.Connection):
    """Counts statements/commits that end a write transaction (one disk commit each)."""

    disk_commits = 0

    def execute(self, sql, *args):
        before = self.in_transaction
        result = super().execute(sql, *args)
        if before and not self.in_transaction and not sql.strip().upper().startswith("ROLLBACK"):
            _CountingConnection.disk_commits += 1
        return result

    def commit(self):
        before = self.in_transaction
        super().commit()
        if before and not self.in_transaction:
            _CountingConnection.disk_commits += 1


def _counting_db(path):
    from importlib import resources

    con = sqlite3.connect(path, factory=_CountingConnection)
    con.row_factory = sqlite3.Row
    con.executescript(resources.files("euvsd_corpus").joinpath("schema.sql").read_text("utf-8"))
    return con


def test_ingest_and_zenodo_commit_once_per_page(tmp_path):
    # Codex review on PR #1: a per-record SAVEPOINT outside a transaction commits on RELEASE.
    raw = tmp_path / "raw"
    raw.mkdir()
    page = json.loads((FIX / "cases_000000.json").read_text("utf-8"))
    base = page["cases"]
    recs = []
    for i in range(20):
        rec = json.loads(json.dumps(base[i % len(base)]))
        rec["id"] = f"id-{i}"
        rec["url"] = f"https://example.org/report/s-{i}/"
        recs.append(rec)
    recs.insert(5, {"id": "bad-shape", "keywords": "not-a-list", "date": 1641859200})
    page["cases"] = recs
    (raw / "cases_000000.json").write_text(json.dumps(page), encoding="utf-8")
    shutil.copy(raw / "cases_000000.json", raw / "cases_000001.json")

    con = _counting_db(tmp_path / "t.db")
    _CountingConnection.disk_commits = 0
    stats = ingest_raw_dir(con, raw)
    assert _CountingConnection.disk_commits == 2  # one per page file, not one per record
    assert stats["new"] == 20 and stats["duplicates"] == 20 and stats["errors"] == 2
    assert con.execute("SELECT count(*) FROM cases").fetchone()[0] == 20
    assert con.execute("SELECT 1 FROM cases WHERE api_id='bad-shape'").fetchone() is None

    _CountingConnection.disk_commits = 0
    import_zenodo_csv(con, FIX / "zenodo_sample.csv")
    assert _CountingConnection.disk_commits == 1
    assert not con.in_transaction
