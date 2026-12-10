# Changelog

## 0.1.1 - 2026-12-06

Fixes for silent data loss and a few export and provenance bugs. Re-ingest after upgrading.
Claim, title and headline text can change where mojibake is now repaired (Cyrillic, Polish, cp1252
punctuation). `cases.fetched_at` is rewritten as a UTC timestamp.

- Fetch: a short page no longer skips the next window; an empty page in the middle no longer ends the crawl and is retried later; failed record offsets are retried; a numeric-string `total` is accepted.
- Ingest: mojibake repair covers Cyrillic, Latin Extended and cp1252 punctuation without rewriting clean Unicode; labels are NFC-normalised and stripped; one malformed record no longer drops the rest of the page; millisecond timestamps are accepted; `fetched_at` is UTC.
- Export: text files no longer overwrite each other or write the literal `None`; XLSX stores `=` as text and marks truncated cells; export dates must be real calendar dates; link domains are sorted.
- Zenodo: UTF-8 BOM, a bad row, extra keywords and disinformation-row languages no longer drop or discard the rest of the file.
- Export: a numeric suffix added for a colliding text-file name can no longer land on the plain name of another case (e.g. `a!`, `a-2`, `a?`); names that differ only by letter case are treated as colliding too.
- Ingest and Zenodo import: per-record savepoints now run inside one transaction per page (or per Zenodo file), so records are no longer committed to disk one by one. Malformed records are still skipped individually.
- Profiles reject a bare string where a list of tags is required. `euvsd all` accepts `--profile` and `--max-pages`.

## 0.1.0 - 2026-12-05

Initial public release: API fetch, SQLite ingest, YAML relevance levels, CSV/XLSX/TXT export, optional Zenodo baseline.
