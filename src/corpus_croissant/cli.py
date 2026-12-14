"""Command line: corpus-croissant export <corpus> --out <dir> | check <corpus> <out>."""

from __future__ import annotations

import argparse
import datetime as dt
import sys
from pathlib import Path

from corpus_croissant.corpus import CorpusError


def _date(text: str) -> dt.date:
    try:
        return dt.date.fromisoformat(text)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(f"not an ISO date (YYYY-MM-DD): {text!r}") from exc


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="corpus-croissant", description=__doc__)
    sub = p.add_subparsers(dest="command", required=True)
    e = sub.add_parser("export", help="write Croissant files for every domain of a corpus")
    e.add_argument("corpus", type=Path, help="path to <sql2iceberg>/tests/corpus")
    e.add_argument("--out", type=Path, required=True, help="output folder")
    e.add_argument(
        "--date-published",
        type=_date,
        default=None,
        help="ISO date for datePublished. Default: today (the export date), a PLACEHOLDER to be set at publication.",
    )
    e.add_argument("--dataset-version", default=None, help="default: version of the sql2iceberg checkout")
    e.add_argument("--url", default=None, help="dataset url (default: the corpus folder on GitHub)")
    c = sub.add_parser("check", help="validate exported files with mlcroissant and compare loaded rows with the Parquet files")
    c.add_argument("corpus", type=Path)
    c.add_argument("out", type=Path, help="folder written by `export`")
    return p


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        if args.command == "export":
            from corpus_croissant.export import DEFAULT_URL, export

            files = export(
                args.corpus,
                args.out,
                date_published=args.date_published,
                dataset_version=args.dataset_version,
                url=args.url or DEFAULT_URL,
            )
            for f in files:
                print(f)
            if args.date_published is None:
                print(
                    "note: datePublished defaulted to today; it is a placeholder, set --date-published at publication",
                    file=sys.stderr,
                )
            return 0
        from corpus_croissant.check import check_all

        return 0 if check_all(args.corpus, args.out) else 1
    except CorpusError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
