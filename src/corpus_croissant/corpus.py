"""Read a sql2iceberg corpus domain (read-only) and verify it.

Corpus layout, as found in sql2iceberg ``tests/corpus`` (format_version 1):

    <domain>/schema.yaml            tables, columns, primary_key, foreign_keys
    <domain>/data/<table>.parquet   data
    <domain>/data/checksums.json    {"seed", "size", "tables": {name: {rows, sha256}}}
    <domain>/cases/<id>/{case.yaml,source.sql,oracle.sql,expected.csv}

This module never writes to the corpus.
"""

from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass, field
from pathlib import Path

import pyarrow.parquet as pq
import yaml
import json

SUPPORTED_FORMAT_VERSIONS = frozenset({1})
CASE_FILES = ("source.sql", "oracle.sql", "expected.csv")


class CorpusError(Exception):
    """The corpus is missing something, is malformed, or fails verification."""


@dataclass(frozen=True)
class ForeignKey:
    columns: tuple[str, ...]
    ref_table: str
    ref_column: str


@dataclass(frozen=True)
class Table:
    name: str
    description: str | None
    columns: tuple[tuple[str, str], ...]  # (name, schema.yaml type) in file order
    primary_key: tuple[str, ...]
    foreign_keys: tuple[ForeignKey, ...]
    rows: int
    content_sha256: str  # checksums.json value: a hash of the row VALUES, not of the file bytes
    path: Path


@dataclass(frozen=True)
class Case:
    id: str
    domain: str
    source_dialect: str
    complexity: str
    constructs: tuple[str, ...]
    order_sensitive: bool
    float_tolerance: float
    shared_parser: bool
    expected_outcome: str
    xfail_reason: str | None
    folder: Path


@dataclass(frozen=True)
class Domain:
    name: str
    description: str
    seed: int
    path: Path
    tables: tuple[Table, ...]
    cases: tuple[Case, ...] = field(default_factory=tuple)


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as fh:
        for chunk in iter(lambda: fh.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def _load_yaml(path: Path) -> dict:
    if not path.is_file():
        raise CorpusError(f"missing file: {path}")
    try:
        data = yaml.safe_load(path.read_text(encoding="utf-8"))
    except yaml.YAMLError as exc:
        raise CorpusError(f"cannot parse {path}: {exc}") from exc
    if not isinstance(data, dict):
        raise CorpusError(f"{path} is not a mapping")
    return data


def _check_format_version(data: dict, path: Path) -> None:
    fv = data.get("format_version")
    if fv not in SUPPORTED_FORMAT_VERSIONS:
        raise CorpusError(
            f"{path}: unsupported format_version {fv!r}; this tool supports "
            f"{sorted(SUPPORTED_FORMAT_VERSIONS)}"
        )


_FK_RE = re.compile(r"^([A-Za-z_][A-Za-z0-9_]*)\.([A-Za-z_][A-Za-z0-9_]*)$")


def _parse_fk(raw: dict, table: str, path: Path) -> ForeignKey:
    ref = _FK_RE.match(str(raw.get("references", "")))
    cols = raw.get("columns")
    if not ref or not isinstance(cols, list) or not cols:
        raise CorpusError(f"{path}: malformed foreign key in table {table}: {raw!r}")
    return ForeignKey(tuple(cols), ref.group(1), ref.group(2))


def list_domains(corpus_root: Path) -> list[Path]:
    """Domain folders (those holding a schema.yaml), sorted by name."""
    if not corpus_root.is_dir():
        raise CorpusError(f"corpus folder not found: {corpus_root}")
    found = sorted(p for p in corpus_root.iterdir() if (p / "schema.yaml").is_file())
    if not found:
        raise CorpusError(f"no domain (folder with schema.yaml) found in {corpus_root}")
    return found


def read_domain(domain_dir: Path) -> Domain:
    schema_path = domain_dir / "schema.yaml"
    schema = _load_yaml(schema_path)
    _check_format_version(schema, schema_path)

    sums_path = domain_dir / "data" / "checksums.json"
    if not sums_path.is_file():
        raise CorpusError(f"missing file: {sums_path}")
    sums = json.loads(sums_path.read_text(encoding="utf-8"))
    sums_tables = sums.get("tables", {})

    tables = []
    for name, spec in schema["tables"].items():
        if name not in sums_tables:
            raise CorpusError(f"{sums_path}: no checksum entry for table {name}")
        path = domain_dir / "data" / f"{name}.parquet"
        if not path.is_file():
            raise CorpusError(f"missing file: {path}")
        tables.append(
            Table(
                name=name,
                description=spec.get("description"),
                columns=tuple((c, str(t)) for c, t in spec["columns"].items()),
                primary_key=tuple(spec.get("primary_key") or ()),
                foreign_keys=tuple(
                    _parse_fk(fk, name, schema_path) for fk in spec.get("foreign_keys") or ()
                ),
                rows=int(sums_tables[name]["rows"]),
                content_sha256=str(sums_tables[name]["sha256"]),
                path=path,
            )
        )
    extra = sorted(set(sums_tables) - {t.name for t in tables})
    if extra:
        raise CorpusError(f"{sums_path}: checksum entries without a table in schema.yaml: {extra}")

    cases = []
    cases_dir = domain_dir / "cases"
    for folder in sorted(p for p in cases_dir.iterdir() if p.is_dir()) if cases_dir.is_dir() else []:
        case_path = folder / "case.yaml"
        raw = _load_yaml(case_path)
        _check_format_version(raw, case_path)
        for fname in CASE_FILES:
            if not (folder / fname).is_file():
                raise CorpusError(f"missing file: {folder / fname}")
        cases.append(
            Case(
                id=str(raw["id"]),
                domain=str(raw["domain"]),
                source_dialect=str(raw["source_dialect"]),
                complexity=str(raw["complexity"]),
                constructs=tuple(str(c) for c in raw.get("constructs") or ()),
                order_sensitive=bool(raw.get("order_sensitive", False)),
                float_tolerance=float(raw.get("float_tolerance", 0.0)),
                shared_parser=bool(raw.get("shared_parser", False)),
                expected_outcome=str(raw["expected_outcome"]),
                xfail_reason=(str(raw["xfail_reason"]) if raw.get("xfail_reason") else None),
                folder=folder,
            )
        )
        if cases[-1].id != folder.name:
            raise CorpusError(f"{case_path}: id {cases[-1].id!r} differs from folder name {folder.name!r}")
        if cases[-1].domain != domain_dir.name:
            raise CorpusError(f"{case_path}: domain {cases[-1].domain!r} differs from {domain_dir.name!r}")

    return Domain(
        name=str(schema.get("domain", domain_dir.name)),
        description=str(schema.get("description", "")),
        seed=int(schema.get("seed", 0)),
        path=domain_dir,
        tables=tuple(tables),
        cases=tuple(cases),
    )


def table_content_checksum(rows: list[tuple]) -> str:
    """Same algorithm as ``table_checksum`` in sql2iceberg tests/corpus/tools/corpus_lib.py (read, not imported).

    checksums.json holds this hash of the row values, NOT the sha256 of the Parquet file bytes.
    """
    h = hashlib.sha256()
    for r in rows:
        h.update(
            json.dumps(
                [None if v is None else (v if isinstance(v, (bool, int)) else str(v)) for v in r],
                ensure_ascii=False,
                separators=(",", ":"),
            ).encode("utf-8")
        )
        h.update(b"\n")
    return h.hexdigest()


def verify_domain(domain: Domain) -> None:
    """Fail on any mismatch between checksums.json and the Parquet files (row count and content hash)."""
    problems = []
    for t in domain.tables:
        table = pq.read_table(t.path)
        if table.num_rows != t.rows:
            problems.append(f"{t.path}: {table.num_rows} rows != checksums.json {t.rows}")
        actual = table_content_checksum([tuple(r.values()) for r in table.to_pylist()])
        if actual != t.content_sha256:
            problems.append(f"{t.path}: content checksum {actual} != checksums.json {t.content_sha256}")
    if problems:
        raise CorpusError("corpus verification failed:\n  " + "\n  ".join(problems))


def sql2iceberg_version(corpus_root: Path) -> str | None:
    """Version of the sql2iceberg checkout that holds this corpus, from its pyproject.toml.

    Looks at <repo>/pyproject.toml for ``<repo>/tests/corpus``. Returns None when not found.
    """
    pyproject = corpus_root.resolve().parent.parent / "pyproject.toml"
    if not pyproject.is_file():
        return None
    m = re.search(r'(?m)^version\s*=\s*"([^"]+)"', pyproject.read_text(encoding="utf-8"))
    return m.group(1) if m else None

