"""Fixtures: the real corpus (read-only clone of sql2iceberg) and a tiny synthetic corpus for negative tests."""

from __future__ import annotations

import datetime as dt
import json
import os
from pathlib import Path

import pyarrow as pa
import pyarrow.parquet as pq
import pytest
import yaml

from corpus_croissant.corpus import table_content_checksum
from corpus_croissant.export import export

HERE = Path(__file__).resolve().parent
DEFAULT_CORPUS = HERE.parent.parent / "sql2iceberg-src" / "tests" / "corpus"
FIXED_DATE = dt.date(2026, 12, 14)


@pytest.fixture(scope="session")
def corpus_root() -> Path:
    root = Path(os.environ.get("CORPUS_DIR", DEFAULT_CORPUS))
    if not root.is_dir():
        pytest.skip(f"corpus not found at {root}; set CORPUS_DIR to <sql2iceberg>/tests/corpus")
    return root


@pytest.fixture(scope="session")
def exported(corpus_root, tmp_path_factory) -> Path:
    out = tmp_path_factory.mktemp("croissant_out")
    export(corpus_root, out, date_published=FIXED_DATE, dataset_version="0.0.0-test")
    return out


def _write_table(domain_dir: Path, name: str, columns: dict, rows: dict) -> dict:
    arrays = {c: pa.array(v) for c, v in rows.items()}
    table = pa.table(arrays)
    (domain_dir / "data").mkdir(parents=True, exist_ok=True)
    pq.write_table(table, domain_dir / "data" / f"{name}.parquet")
    values = [tuple(r.values()) for r in table.to_pylist()]
    return {"rows": len(values), "sha256": table_content_checksum(values)}


def make_mini_corpus(root: Path, *, format_version: int = 1) -> Path:
    """<root>/mini with three tables: parents(id PK), children(parent_id -> parents.id),
    loose(parent_name -> parents.name, where name is NOT unique)."""
    d = root / "mini"
    schema = {
        "format_version": format_version,
        "domain": "mini",
        "seed": 1,
        "description": "Tiny synthetic corpus for tests.",
        "tables": {
            "parents": {
                "primary_key": ["id"],
                "foreign_keys": [],
                "columns": {"id": "bigint", "name": "varchar", "amount": "decimal(12,2)", "born": "date"},
            },
            "children": {
                "primary_key": ["id"],
                "foreign_keys": [{"columns": ["parent_id"], "references": "parents.id"}],
                "columns": {"id": "bigint", "parent_id": "bigint"},
            },
            "loose": {
                "primary_key": ["id"],
                "foreign_keys": [{"columns": ["parent_name"], "references": "parents.name"}],
                "columns": {"id": "bigint", "parent_name": "varchar"},
            },
        },
    }
    d.mkdir(parents=True)
    (d / "schema.yaml").write_text(yaml.safe_dump(schema, sort_keys=False), encoding="utf-8")
    import decimal

    sums = {
        "parents": _write_table(
            d, "parents", {}, {"id": [1, 2, 3], "name": ["a", "a", "b"],
                               "amount": pa.array([decimal.Decimal("1.50"), decimal.Decimal("2.00"), None], pa.decimal128(12, 2)),
                               "born": [dt.date(2020, 1, 1), dt.date(2021, 2, 2), dt.date(2022, 3, 3)]}),
        "children": _write_table(d, "children", {}, {"id": [10, 11], "parent_id": [1, 3]}),
        "loose": _write_table(d, "loose", {}, {"id": [20], "parent_name": ["a"]}),
    }
    (d / "data" / "checksums.json").write_text(json.dumps({"seed": 1, "size": "ci", "tables": sums}), encoding="utf-8")
    case = d / "cases" / "c1"
    case.mkdir(parents=True)
    (case / "source.sql").write_text("SELECT 1\n", encoding="utf-8")
    (case / "oracle.sql").write_text("SELECT 1\n", encoding="utf-8")
    (case / "expected.csv").write_text("x\n1\n", encoding="utf-8")
    (case / "case.yaml").write_text(
        yaml.safe_dump({
            "format_version": format_version, "id": "c1", "domain": "mini", "source_dialect": "postgres",
            "complexity": "L2", "constructs": ["JOIN"], "order_sensitive": False, "float_tolerance": 0.0,
            "shared_parser": False, "expected_outcome": "xfail", "xfail_reason": "demo gap",
        }), encoding="utf-8")
    return d


@pytest.fixture()
def mini_corpus(tmp_path) -> Path:
    root = tmp_path / "corpus"
    root.mkdir()
    make_mini_corpus(root)
    return root
