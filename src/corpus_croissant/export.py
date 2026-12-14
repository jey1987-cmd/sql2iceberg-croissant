"""Build Croissant 1.1 metadata for a sql2iceberg corpus with the mlcroissant 1.1.1 API.

Croissant spec 1.1: https://docs.mlcommons.org/croissant/docs/croissant-spec-1.1.html
mlcroissant 1.1.1 (PyPI). Using its Metadata class means the JSON-LD @context in the output is
the one mlcroissant itself writes.

Every spec/API claim below was checked against the spec text (2026-12-14) or the installed
library; see docs/prior-art-and-spec-notes.md.
"""

from __future__ import annotations

import datetime as dt
import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Any

import mlcroissant as mlc
from mlcroissant._src.core.context import CroissantVersion

from corpus_croissant.corpus import (
    CASE_FILES,
    Case,
    CorpusError,
    Domain,
    Table,
    list_domains,
    read_domain,
    sha256_file,
    sql2iceberg_version,
    verify_domain,
)

CONFORMS_TO = "http://mlcommons.org/croissant/1.1"
LICENSE_URL = "https://creativecommons.org/licenses/by/4.0/"  # CC-BY-4.0, the corpus data license
DEFAULT_URL = "https://github.com/jey1987-cmd/sql2iceberg/tree/main/tests/corpus"
CREATOR = "Jeyaraman Ramalingam"
CITE_AS_PLACEHOLDER = "TODO: add a citation. No DOI has been assigned yet."
# mlcroissant 1.1.1 only reads Parquet when encodingFormat is "application/x-parquet"
# (mlcroissant/_src/core/constants.py, EncodingFormat.PARQUET); "application/vnd.apache.parquet" is the
# IANA-registered name and validates but cannot be loaded. encodingFormat may repeat, so list both.
PARQUET = ["application/vnd.apache.parquet", "application/x-parquet"]
ENCODING = {
    "source.sql": "application/sql",
    "oracle.sql": "application/sql",
    "expected.csv": "text/csv",
}

# schema.yaml type -> Croissant data type (mlcroissant 1.1.1 DataType names)
_SIMPLE_TYPES = {
    "int": mlc.DataType.INT32,
    "bigint": mlc.DataType.INT64,
    "double": mlc.DataType.FLOAT64,
    "boolean": mlc.DataType.BOOL,
    "date": mlc.DataType.DATE,
    "timestamp": mlc.DataType.DATETIME,
    "timestamptz": mlc.DataType.DATETIME,
    "varchar": mlc.DataType.TEXT,
}
_DECIMAL_RE = re.compile(r"^decimal\(\d+,\s*\d+\)$")


def croissant_type(schema_type: str) -> str:
    """Map a schema.yaml type. Decimals become Float64 (Croissant has no decimal type; see gaps)."""
    t = schema_type.strip().lower()
    if t in _SIMPLE_TYPES:
        return _SIMPLE_TYPES[t]
    if _DECIMAL_RE.match(t):
        return mlc.DataType.FLOAT64
    raise CorpusError(f"unsupported schema.yaml type {schema_type!r}")


def posix_rel(path: Path, base: Path) -> str:
    """Relative path with forward slashes only (a backslash in contentUrl is never allowed)."""
    rel = path.relative_to(base).as_posix()
    if "\\" in rel:
        raise CorpusError(f"backslash in relative path {rel!r}")
    return rel


@dataclass(frozen=True)
class ExportOptions:
    date_published: dt.date
    dataset_version: str
    url: str = DEFAULT_URL


def _ctx() -> mlc.Context:
    return mlc.Context(conforms_to=CroissantVersion.V_1_1)


def declared_reference_target(domain: Domain, table: Table, fk) -> str | None:
    """Return the Croissant field id a foreign key may point at, or None.

    A Croissant ``references`` is a join to the key of another RecordSet, so we only emit one when
    the declared target is exactly the (single-column) primary key of the target table. Declared
    foreign keys that point at a non-unique column are not turned into references.
    """
    if len(fk.columns) != 1:
        return None
    target = next((t for t in domain.tables if t.name == fk.ref_table), None)
    if target is None or target.primary_key != (fk.ref_column,):
        return None
    return f"{fk.ref_table}/{fk.ref_column}"


def unexpressed_foreign_keys(domain: Domain) -> list[str]:
    out = []
    for t in domain.tables:
        for fk in t.foreign_keys:
            if declared_reference_target(domain, t, fk) is None:
                out.append(f"{t.name}.{','.join(fk.columns)} -> {fk.ref_table}.{fk.ref_column}")
    return out


def _table_record_set(ctx, domain: Domain, table: Table, fo_id: str) -> mlc.RecordSet:
    fk_by_col = {fk.columns[0]: fk for fk in table.foreign_keys if len(fk.columns) == 1}
    fields = []
    for col, stype in table.columns:
        desc = f"schema.yaml type: {stype}."
        kwargs: dict[str, Any] = {}
        fk = fk_by_col.get(col)
        if fk is not None:
            target = declared_reference_target(domain, table, fk)
            if target is not None:
                kwargs["references"] = mlc.Source(ctx=ctx, field=target)
            else:
                desc += (
                    f" Declared in schema.yaml as a logical reference to {fk.ref_table}.{fk.ref_column},"
                    " which is not a unique key, so no Croissant reference is emitted."
                )
        fields.append(
            mlc.Field(
                ctx=ctx,
                id=f"{table.name}/{col}",
                name=col,
                description=desc,
                data_types=[croissant_type(stype)],
                source=mlc.Source(ctx=ctx, file_object=fo_id, extract=mlc.Extract(ctx=ctx, column=col)),
                **kwargs,
            )
        )
    return mlc.RecordSet(
        ctx=ctx,
        id=table.name,
        name=table.name,
        description=table.description or f"Table {table.name} of the {domain.name} domain.",
        key=[f"{table.name}/{c}" for c in table.primary_key] or None,
        fields=fields,
    )


def _case_file_id(case: Case, fname: str) -> str:
    return f"cases/{case.id}/{fname}"


def _cases_record_set(ctx, domain: Domain) -> mlc.RecordSet:
    def f(name, dtype, desc, is_array=None):
        return mlc.Field(
            ctx=ctx, id=f"cases/{name}", name=name, description=desc, data_types=[dtype], is_array=is_array
        )

    T = mlc.DataType.TEXT
    fields = [
        f("id", T, "Case id; also the folder name under cases/."),
        f("domain", T, "Domain folder the case belongs to."),
        f("source_dialect", T, "SQL dialect of source.sql (snowflake, postgres or oracle)."),
        f("complexity", T, "Complexity label from case.yaml (L2 or L3)."),
        f("constructs", T, "SQL constructs the case exercises.", is_array=True),
        f("order_sensitive", mlc.DataType.BOOL, "Whether row order is part of the expected result."),
        f("float_tolerance", mlc.DataType.FLOAT64, "Absolute tolerance used when comparing floats."),
        f("shared_parser", mlc.DataType.BOOL, "shared_parser flag from case.yaml."),
        f("expected_outcome", T, "pass, or xfail for a known converter gap."),
        f("xfail_reason", T, "Why the case is an expected failure; null for passing cases."),
        f("source_file", T, "Path (also the FileObject @id) of the SQL in the source dialect."),
        f("oracle_file", T, "Path (also the FileObject @id) of the independent DuckDB oracle SQL."),
        f("expected_file", T, "Path (also the FileObject @id) of the expected result CSV."),
    ]
    data = []
    for c in domain.cases:
        data.append(
            {
                "cases/id": c.id,
                "cases/domain": c.domain,
                "cases/source_dialect": c.source_dialect,
                "cases/complexity": c.complexity,
                "cases/constructs": list(c.constructs),
                "cases/order_sensitive": c.order_sensitive,
                "cases/float_tolerance": c.float_tolerance,
                "cases/shared_parser": c.shared_parser,
                "cases/expected_outcome": c.expected_outcome,
                "cases/xfail_reason": c.xfail_reason,
                "cases/source_file": _case_file_id(c, "source.sql"),
                "cases/oracle_file": _case_file_id(c, "oracle.sql"),
                "cases/expected_file": _case_file_id(c, "expected.csv"),
            }
        )
    return mlc.RecordSet(
        ctx=ctx,
        id="cases",
        name="cases",
        description="One record per SQL migration test case, from case.yaml (embedded; Croissant cannot read YAML).",
        key=["cases/id"],
        fields=fields,
        data=data,
    )


def _metadata(ctx, name: str, description: str, opts: ExportOptions, distribution, record_sets, keywords):
    return mlc.Metadata(
        ctx=ctx,
        name=name,
        description=description,
        conforms_to=[CONFORMS_TO],
        license=[LICENSE_URL],
        url=opts.url,
        creators=[mlc.Person(ctx=ctx, name=CREATOR)],
        date_published=dt.datetime.combine(opts.date_published, dt.time()),
        version=opts.dataset_version,
        cite_as=CITE_AS_PLACEHOLDER,
        keywords=keywords,
        distribution=distribution,
        record_sets=record_sets,
    )


def domain_metadata(domain: Domain, opts: ExportOptions) -> dict:
    ctx = _ctx()
    base = domain.path
    dist: list[Any] = []
    record_sets = []
    for t in domain.tables:
        fo_id = posix_rel(t.path, base)
        dist.append(
            mlc.FileObject(
                ctx=ctx,
                id=fo_id,
                name=t.path.name,
                content_url=fo_id,
                content_size=f"{t.path.stat().st_size} B",
                encoding_formats=list(PARQUET),
                description=(
                    f"Parquet file for table {t.name}. sql2iceberg row-content checksum (checksums.json, "
                    f"verified before export): {t.content_sha256}. The sha256 property is the hash of the file bytes."
                ),
                sha256=sha256_file(t.path),
            )
        )
        record_sets.append(_table_record_set(ctx, domain, t, fo_id))
    for c in domain.cases:
        for fname in CASE_FILES:
            p = c.folder / fname
            rel = posix_rel(p, base)
            dist.append(
                mlc.FileObject(
                    ctx=ctx,
                    id=rel,
                    name=f"{c.id}/{fname}",
                    content_url=rel,
                    content_size=f"{p.stat().st_size} B",
                    encoding_formats=[ENCODING[fname]],
                    sha256=sha256_file(p),
                )
            )
    record_sets.append(_cases_record_set(ctx, domain))
    desc = (
        f"{domain.description} SQL migration test corpus for the sql2iceberg domain '{domain.name}': "
        f"{len(domain.tables)} tables as Parquet with a primary key per table, and {len(domain.cases)} test cases "
        "(source SQL, an independent DuckDB oracle and the expected result)."
    )
    md = _metadata(
        ctx,
        f"sql2iceberg-corpus-{domain.name}",
        desc,
        opts,
        dist,
        record_sets,
        ["sql2iceberg", "synthetic data", "SQL migration", "test corpus", domain.name],
    )
    return md.to_json()


def top_level_metadata(domains: list[Domain], files: dict[str, Path], opts: ExportOptions) -> dict:
    ctx = _ctx()
    dist = []
    for d in domains:
        p = files[d.name]
        rel = f"{d.name}/croissant.json"
        dist.append(
            mlc.FileObject(
                ctx=ctx,
                id=rel,
                name=rel,
                content_url=rel,
                content_size=f"{p.stat().st_size} B",
                encoding_formats=["application/ld+json"],
                sha256=sha256_file(p),
            )
        )
    T, I = mlc.DataType.TEXT, mlc.DataType.INT64
    fields = [
        mlc.Field(ctx=ctx, id="domains/name", name="name", description="Domain name.", data_types=[T]),
        mlc.Field(ctx=ctx, id="domains/croissant_file", name="croissant_file",
                  description="Path (also the FileObject @id) of the domain's Croissant file.", data_types=[T]),
        mlc.Field(ctx=ctx, id="domains/table_count", name="table_count", description="Tables in the domain.", data_types=[I]),
        mlc.Field(ctx=ctx, id="domains/case_count", name="case_count", description="Test cases in the domain.", data_types=[I]),
    ]
    data = [
        {
            "domains/name": d.name,
            "domains/croissant_file": f"{d.name}/croissant.json",
            "domains/table_count": len(d.tables),
            "domains/case_count": len(d.cases),
        }
        for d in domains
    ]
    rs = mlc.RecordSet(
        ctx=ctx, id="domains", name="domains",
        description="The corpus domains; each has its own Croissant file (Croissant 1.1 has no way to include another dataset).",
        key=["domains/name"], fields=fields, data=data,
    )
    md = _metadata(
        ctx,
        "sql2iceberg-corpus",
        "Index of the sql2iceberg synthetic SQL migration test corpus. Each domain has its own Croissant file "
        "with the Parquet tables, keys and test cases.",
        opts,
        dist,
        [rs],
        ["sql2iceberg", "synthetic data", "SQL migration", "test corpus"],
    )
    return md.to_json()


def dumps(obj: dict) -> bytes:
    """Deterministic serialisation: UTF-8, LF, 2-space indent, trailing newline."""
    return (json.dumps(obj, indent=2, ensure_ascii=False) + "\n").encode("utf-8")


def export(corpus_root: Path, out_dir: Path, opts: ExportOptions | None = None, *, date_published: dt.date | None = None,
           dataset_version: str | None = None, url: str = DEFAULT_URL) -> list[Path]:
    """Verify the corpus, then write <out>/<domain>/croissant.json and <out>/croissant.json."""
    corpus_root = corpus_root.resolve()
    if opts is None:
        version = dataset_version or sql2iceberg_version(corpus_root)
        if not version:
            raise CorpusError("cannot find the sql2iceberg version (pyproject.toml above the corpus); pass --dataset-version")
        opts = ExportOptions(date_published or dt.date.today(), version, url)
    domains = [read_domain(p) for p in list_domains(corpus_root)]
    for d in domains:
        verify_domain(d)  # raises CorpusError on any sha256 or row-count mismatch
    written: dict[str, Path] = {}
    for d in domains:
        target = out_dir / d.name / "croissant.json"
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_bytes(dumps(domain_metadata(d, opts)))
        written[d.name] = target
    top = out_dir / "croissant.json"
    top.write_bytes(dumps(top_level_metadata(domains, written, opts)))
    return [top, *written.values()]

