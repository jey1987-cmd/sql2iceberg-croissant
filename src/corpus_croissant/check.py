"""Offline checks of exported files: mlcroissant validation, then load every RecordSet and compare.

mlcroissant 1.1.1 API used (inspected in the installed package): ``mlc.Dataset(jsonld=..., mapping=...)``
validates on construction (``dataset.metadata.issues.errors`` / ``.warnings``) and ``dataset.records(id)``
iterates records. ``mapping`` maps a FileObject @id to a local path, so the Croissant file can live in the
output folder while the data stays in the corpus.
"""

from __future__ import annotations

import datetime as dt
import json
import math
from dataclasses import dataclass, field
from pathlib import Path

import mlcroissant as mlc
import pyarrow.parquet as pq

from corpus_croissant.corpus import Domain, list_domains, read_domain


@dataclass
class FileResult:
    path: Path
    errors: list[str] = field(default_factory=list)  # validation errors
    warnings: list[str] = field(default_factory=list)  # validation warnings
    mismatches: list[str] = field(default_factory=list)  # load/compare problems
    record_sets: dict[str, int] = field(default_factory=dict)  # RecordSet id -> rows compared
    loaded_without_references: list[str] = field(default_factory=list)  # see _load()

    @property
    def ok(self) -> bool:
        return not (self.errors or self.mismatches)


def validate_file(path: Path, mapping: dict[str, Path] | None = None) -> tuple[mlc.Dataset | None, FileResult]:
    res = FileResult(path)
    try:
        ds = mlc.Dataset(jsonld=str(path), mapping=mapping)
    except Exception as exc:  # noqa: BLE001  mlcroissant raises ValidationError with the issue list in the message
        res.errors.append(f"{type(exc).__name__}: {exc}")
        return None, res
    res.errors += [str(e) for e in ds.metadata.issues.errors]
    res.warnings += [str(w) for w in ds.metadata.issues.warnings]
    return ds, res


def _norm(value, schema_type: str):
    """Bring a value from mlcroissant, or from pyarrow, to a comparable python value."""
    if value is None:
        return None
    if isinstance(value, float) and math.isnan(value):
        return None
    if isinstance(value, (bytes, bytearray)):
        return bytes(value).decode("utf-8")
    t = schema_type.lower()
    if t.startswith("decimal"):
        return float(value) if not isinstance(value, float) else value
    if hasattr(value, "to_pydatetime"):  # pandas Timestamp / NaT
        if str(value) == "NaT":
            return None
        value = value.to_pydatetime()
    if t == "date" and isinstance(value, dt.datetime):
        return value.date()
    if isinstance(value, dt.datetime) and value.tzinfo is not None:
        return value.astimezone(dt.timezone.utc)
    if hasattr(value, "item"):  # numpy scalar
        return value.item()
    return value


def _same(a, b, schema_type: str) -> bool:
    if a is None or b is None:
        return a is None and b is None
    if schema_type.lower().startswith("decimal") or isinstance(a, float):
        return a == b or math.isclose(float(a), float(b), rel_tol=1e-12, abs_tol=0.0)
    return a == b


def _strip_references(jsonld: dict) -> dict:
    stripped = json.loads(json.dumps(jsonld))
    for rs in stripped["recordSet"]:
        for f in rs.get("field", []):
            f.pop("references", None)
    return stripped


def _load(ds, jsonld: dict, mapping, record_set: str, res: FileResult) -> list:
    """Load a RecordSet. mlcroissant 1.1.1 fails to execute some joins (references) with
    ``AttributeError: 'generator' object has no attribute 'columns'`` (operations/join.py); for those
    RecordSets load the same metadata with ``references`` removed so the values can still be compared,
    and record it in ``res.loaded_without_references``."""
    try:
        return list(ds.records(record_set))
    except mlc.GenerationError:
        plain = mlc.Dataset(jsonld=_strip_references(jsonld), mapping=mapping)
        res.loaded_without_references.append(record_set)
        return list(plain.records(record_set))


def compare_domain(domain: Domain, jsonld: Path, res: FileResult) -> None:
    # mlcroissant rejects mapping keys that are not in the JSON-LD, so map exactly the distribution ids.
    doc = json.loads(jsonld.read_text(encoding="utf-8"))
    mapping = {d["@id"]: domain.path / d["@id"] for d in doc["distribution"]}
    ds, vres = validate_file(jsonld, mapping)
    res.errors += vres.errors
    res.warnings += vres.warnings
    if ds is None:
        return
    for t in domain.tables:
        table = pq.read_table(t.path)
        expected = table.to_pylist()
        loaded = _load(ds, doc, mapping, t.name, res)
        res.record_sets[t.name] = len(loaded)
        if len(loaded) != len(expected) or len(loaded) != t.rows:
            res.mismatches.append(f"{t.name}: {len(loaded)} loaded rows, {len(expected)} parquet rows, {t.rows} in checksums.json")
            continue
        types = dict(t.columns)
        bad = 0
        for i, (rec, row) in enumerate(zip(loaded, expected)):
            for col, stype in types.items():
                if not _same(_norm(rec[f"{t.name}/{col}"], stype), _norm(row[col], stype), stype):
                    bad += 1
                    if bad <= 3:
                        res.mismatches.append(f"{t.name} row {i} column {col}: {rec[f'{t.name}/{col}']!r} != {row[col]!r}")
        if bad > 3:
            res.mismatches.append(f"{t.name}: {bad} mismatching values in total")
    loaded_cases = {r["cases/id"]: r for r in ds.records("cases")}
    res.record_sets["cases"] = len(loaded_cases)
    if set(loaded_cases) != {c.id for c in domain.cases}:
        res.mismatches.append("cases: loaded ids differ from the case folders")
    for c in domain.cases:
        r = loaded_cases.get(c.id)
        if r is None:
            continue
        pairs = {
            "domain": (r["cases/domain"], c.domain),
            "source_dialect": (r["cases/source_dialect"], c.source_dialect),
            "complexity": (r["cases/complexity"], c.complexity),
            "constructs": (list(r["cases/constructs"]), list(c.constructs)),
            "expected_outcome": (r["cases/expected_outcome"], c.expected_outcome),
            "xfail_reason": (_norm(r["cases/xfail_reason"], "varchar"), c.xfail_reason),
        }
        for name, (got, want) in pairs.items():
            if got != want:
                res.mismatches.append(f"cases {c.id}.{name}: {got!r} != {want!r}")


def check_all(corpus_root: Path, out_dir: Path) -> bool:
    all_ok = True
    for ddir in list_domains(corpus_root.resolve()):
        domain = read_domain(ddir)
        res = FileResult(out_dir / domain.name / "croissant.json")
        compare_domain(domain, res.path, res)
        if res.loaded_without_references:
            print("    note: mlcroissant could not execute the joins of", res.loaded_without_references, "- compared without references")
        print(f"{domain.name}: {'OK' if res.ok else 'FAILED'}  record sets compared: {sum(res.record_sets.values())} rows in {len(res.record_sets)}")
        for line in [*res.errors, *(f"warning: {w}" for w in res.warnings), *res.mismatches]:
            print("   ", line)
        all_ok &= res.ok
    top = out_dir / "croissant.json"
    ds, tres = validate_file(top)
    ok = ds is not None and tres.ok
    print(f"top-level: {'OK' if ok else 'FAILED'}")
    for line in [*tres.errors, *(f"warning: {w}" for w in tres.warnings)]:
        print("   ", line)
    return all_ok and ok

