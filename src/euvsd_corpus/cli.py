"""Command-line interface: ``euvsd <command>`` (see ``euvsd --help``)."""

from __future__ import annotations

import argparse
import logging
import sys

from . import __version__
from .client import EuvsdClient
from .config import ConfigError, load_dotenv, load_settings
from .db import connect
from .exports import export_csv, export_txt, export_xlsx, fetch_rows
from .ingest import ingest_raw_dir
from .levels import apply_levels, load_profile
from .stats import top_domains, top_tags, yearly_by_level
from .zenodo import import_zenodo_csv


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="euvsd", description=__doc__)
    p.add_argument("--version", action="version", version=__version__)
    p.add_argument("-v", "--verbose", action="store_true")
    sub = p.add_subparsers(dest="cmd", required=True)
    f = sub.add_parser(
        "fetch",
        help="download case pages (resumes; does not refresh pages already saved)",
    )
    f.add_argument("--max-pages", type=int, help="stop after N pages (testing)")
    sub.add_parser("ingest", help="load downloaded pages into the SQLite DB")
    everything = sub.add_parser("all", help="fetch + ingest + levels")
    everything.add_argument("--max-pages", type=int, help="stop after N pages (testing)")
    everything.add_argument("--profile", help="YAML profile (default: packaged EU profile)")
    z = sub.add_parser("zenodo", help="import the public Zenodo metadata CSV (optional baseline)")
    z.add_argument("csv")
    lv = sub.add_parser("levels", help="compute relevance levels from a profile")
    lv.add_argument("--profile", help="YAML profile (default: packaged EU profile)")
    ex = sub.add_parser("export", help="write CSV/XLSX/TXT exports of classified cases")
    ex.add_argument("--out", default="exports")
    ex.add_argument("--from", dest="date_from", help="inclusive start date, YYYY-MM-DD")
    ex.add_argument("--to", dest="date_to", help="inclusive end date, YYYY-MM-DD")
    ex.add_argument("--levels", nargs="*", help="restrict to these levels")
    ex.add_argument("--xlsx", action="store_true")
    ex.add_argument("--txt", action="store_true", help="one text file per case")
    st = sub.add_parser("stats", help="print yearly counts per level, top tags and domains")
    st.add_argument("--profile")
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    logging.basicConfig(level=logging.DEBUG if args.verbose else logging.INFO, format="%(asctime)s %(message)s")
    load_dotenv()
    try:
        s = load_settings()
        if args.cmd in ("fetch", "all"):
            EuvsdClient(s).fetch_all(s.raw_dir, max_pages=getattr(args, "max_pages", None))
        if args.cmd in ("ingest", "all"):
            con = connect(s.db_path)
            print(ingest_raw_dir(con, s.raw_dir))
        if args.cmd == "zenodo":
            print("imported", import_zenodo_csv(connect(s.db_path), args.csv))
        if args.cmd in ("levels", "all"):
            profile = load_profile(getattr(args, "profile", None))
            print(apply_levels(connect(s.db_path), profile))
        if args.cmd == "export":
            rows = fetch_rows(connect(s.db_path), args.date_from, args.date_to, args.levels)
            print("csv", export_csv(rows, f"{args.out}/corpus.csv"), len(rows), "cases")
            if args.xlsx:
                print("xlsx", export_xlsx(rows, f"{args.out}/corpus.xlsx"))
            if args.txt:
                print("txt files", export_txt(rows, f"{args.out}/txt_cases"))
        if args.cmd == "stats":
            con = connect(s.db_path)
            profile = load_profile(args.profile)
            for row in yearly_by_level(con, list(profile.order)):
                print(row)
            print("top tags:", top_tags(con))
            print("top domains:", top_domains(con))
    except ConfigError as exc:
        print(f"configuration error: {exc}", file=sys.stderr)
        return 2
    except ValueError as exc:
        if args.verbose:
            raise
        print(f"error: {exc}", file=sys.stderr)
        return 2
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
