"""Export tests: paths, keys, foreign keys, determinism, validation, loading."""

from __future__ import annotations

import copy
import datetime as dt
import json
import subprocess
import sys
from pathlib import Path

import duckdb
import mlcroissant as mlc
import pytest
import yaml
from conftest import FIXED_DATE

from corpus_croissant.check import FileResult, compare_domain, validate_file
from corpus_croissant.corpus import read_domain
from corpus_croissant.export import export, posix_rel

DOMAINS = ["finance", "healthcare_claims", "logistics", "retail"]


def load(path: Path) -> dict:
    return json.loads(path.read_text(encoding="utf-8"))


# --------------------------------------------------------------------------- paths
def backslash_findings(doc: dict) -> list[str]:
    """Every contentUrl and @id in the distribution that contains a backslash."""
    return [f"{d['@id']} | {d.get('contentUrl')}" for d in doc["distribution"]
            if "\\" in d.get("contentUrl", "") or "\\" in d["@id"]]


@pytest.mark.parametrize("domain", DOMAINS)
def test_content_urls_are_forward_slash_relative_paths(exported, domain):
    doc = load(exported / domain / "croissant.json")
    assert backslash_findings(doc) == []
    for d in doc["distribution"]:
        url = d["contentUrl"]
        assert not url.startswith(("/", "\\")) and ":" not in url and ".." not in url.split("/")


def test_backslash_check_really_fails_on_a_backslash(exported):
    doc = load(exported / "retail" / "croissant.json")
    doc["distribution"][0]["contentUrl"] = "data\\orders.parquet"  # what Croissant Baker writes on Windows
    assert backslash_findings(doc), "the detector must flag a backslash"


def test_posix_rel_rejects_backslash(tmp_path):
    base = tmp_path
    odd = tmp_path / "a\\b.txt"  # a legal file name on POSIX, never on Windows
    if sys.platform != "win32":
        odd.write_text("x")
        with pytest.raises(Exception, match="backslash"):
            posix_rel(odd, base)


# --------------------------------------------------------------------------- keys and foreign keys
def declared_fks(domain_dir: Path) -> dict[str, tuple[str, str]]:
    """schema.yaml foreign keys: '<table>/<col>' -> (target table, target column)."""
    schema = yaml.safe_load((domain_dir / "schema.yaml").read_text(encoding="utf-8"))
    out = {}
    for t, spec in schema["tables"].items():
        for fk in spec.get("foreign_keys") or []:
            ref_t, ref_c = fk["references"].split(".")
            for c in fk["columns"]:
                out[f"{t}/{c}"] = (ref_t, ref_c)
    return out


def emitted_refs(doc: dict) -> dict[str, str]:
    return {f["@id"]: f["references"]["field"]["@id"]
            for rs in doc["recordSet"] for f in rs.get("field", []) if "references" in f}


@pytest.mark.parametrize("domain", DOMAINS)
def test_references_come_only_from_schema_yaml_and_target_unique_keys(exported, corpus_root, domain):
    doc = load(exported / domain / "croissant.json")
    declared = declared_fks(corpus_root / domain)
    schema = yaml.safe_load((corpus_root / domain / "schema.yaml").read_text(encoding="utf-8"))
    refs = emitted_refs(doc)
    # 1. never inferred: every emitted reference is a declared foreign key with the same target
    for field_id, target in refs.items():
        assert field_id in declared, f"{field_id} has a reference that schema.yaml does not declare"
        assert target == "{}/{}".format(*declared[field_id])
    # 2. every references target is a unique key: the single-column primary key of its table ...
    con = duckdb.connect()
    for field_id, target in refs.items():
        t, c = target.split("/")
        assert schema["tables"][t]["primary_key"] == [c], f"{target} is not the primary key of {t}"
        # ... and the data agrees
        parquet = (corpus_root / domain / "data" / f"{t}.parquet").as_posix()
        n, d = con.execute(f"select count(*), count(distinct {c}) from '{parquet}'").fetchone()
        assert n == d, f"{target} is not unique in the data"
        # the key is declared on the target RecordSet too
        rs = next(r for r in doc["recordSet"] if r["@id"] == t)
        assert rs["key"] == {"@id": target}
    # 3. declared foreign keys that were not emitted are exactly those whose target is not a unique key
    for field_id, (t, c) in declared.items():
        if field_id not in refs:
            assert schema["tables"][t]["primary_key"] != [c]
            field = next(f for r in doc["recordSet"] for f in r["field"] if f["@id"] == field_id)
            assert "not a unique key" in field["description"]


def test_expected_unexpressible_foreign_keys_on_the_real_corpus(exported, corpus_root):
    """The four declared foreign keys whose target is not unique (landing tables with repeated ids)."""
    missing = set()
    for domain in DOMAINS:
        refs = emitted_refs(load(exported / domain / "croissant.json"))
        missing |= {f"{domain}:{f}" for f in declared_fks(corpus_root / domain) if f not in refs}
    assert missing == {"finance:accounts/customer_id", "healthcare_claims:claims/member_id",
                       "healthcare_claims:claim_lines/claim_id", "retail:customers/referred_by"}


def test_primary_keys_match_schema_yaml_including_composite(exported, corpus_root):
    for domain in DOMAINS:
        doc = load(exported / domain / "croissant.json")
        schema = yaml.safe_load((corpus_root / domain / "schema.yaml").read_text(encoding="utf-8"))
        for t, spec in schema["tables"].items():
            rs = next(r for r in doc["recordSet"] if r["@id"] == t)
            want = [{"@id": f"{t}/{c}"} for c in spec["primary_key"]]
            got = rs["key"] if isinstance(rs["key"], list) else [rs["key"]]
            assert got == want
    scd2 = next(r for r in load(exported / "retail" / "croissant.json")["recordSet"] if r["@id"] == "customer_dim_scd2")
    assert len(scd2["key"]) == 2  # composite key (customer_id, valid_from)


def test_mini_corpus_non_unique_target_is_not_turned_into_a_reference(mini_corpus, tmp_path):
    export(mini_corpus, tmp_path, date_published=FIXED_DATE, dataset_version="0")
    doc = load(tmp_path / "mini" / "croissant.json")
    assert emitted_refs(doc) == {"children/parent_id": "parents/id"}
    loose = next(f for r in doc["recordSet"] if r["@id"] == "loose" for f in r["field"] if f["@id"] == "loose/parent_name")
    assert "references" not in loose and "parents.name" in loose["description"]


# --------------------------------------------------------------------------- determinism and metadata
def test_export_twice_is_byte_identical(corpus_root, tmp_path):
    a, b = tmp_path / "a", tmp_path / "b"
    export(corpus_root, a, date_published=FIXED_DATE, dataset_version="0.0.0-test")
    export(corpus_root, b, date_published=FIXED_DATE, dataset_version="0.0.0-test")
    files = sorted(p.relative_to(a).as_posix() for p in a.rglob("*.json"))
    assert len(files) == 5
    for rel in files:
        assert (a / rel).read_bytes() == (b / rel).read_bytes(), rel


def test_dataset_level_fields(exported):
    for domain in DOMAINS:
        doc = load(exported / domain / "croissant.json")
        assert doc["conformsTo"] == "http://mlcommons.org/croissant/1.1"
        assert doc["license"] == "https://creativecommons.org/licenses/by/4.0/"
        assert doc["url"] == "https://github.com/jey1987-cmd/sql2iceberg/tree/main/tests/corpus"
        assert doc["creator"]["name"] == "Jeyaraman Ramalingam"
        assert doc["citeAs"].startswith("TODO")
        assert "doi" not in json.dumps(doc).lower().replace("no doi has been assigned", "")
        assert doc["datePublished"].startswith("2026-12-14")


def test_version_is_taken_from_the_sql2iceberg_checkout(corpus_root, tmp_path):
    pyproject = corpus_root.resolve().parent.parent / "pyproject.toml"
    if not pyproject.is_file():
        pytest.skip("no pyproject.toml above the corpus")
    export(corpus_root, tmp_path, date_published=FIXED_DATE)
    version = next(l for l in pyproject.read_text(encoding="utf-8").splitlines() if l.startswith("version")).split('"')[1]
    assert load(tmp_path / "retail" / "croissant.json")["version"] == version


def test_date_published_defaults_to_the_export_date(mini_corpus, tmp_path):
    export(mini_corpus, tmp_path, dataset_version="0")
    stamp = load(tmp_path / "mini" / "croissant.json")["datePublished"]
    assert stamp.startswith(dt.date.today().isoformat())


def test_file_hashes_are_sha256_of_the_file_bytes(exported, corpus_root):
    import hashlib

    for domain in DOMAINS:
        for d in load(exported / domain / "croissant.json")["distribution"]:
            data = (corpus_root / domain / d["contentUrl"]).read_bytes()
            assert len(d["sha256"]) == 64
            assert hashlib.sha256(data).hexdigest() == d["sha256"], d["@id"]


def test_cases_record_set_matches_case_yaml(exported, corpus_root):
    total = 0
    for domain in DOMAINS:
        doc = load(exported / domain / "croissant.json")
        cases = next(r for r in doc["recordSet"] if r["@id"] == "cases")
        folders = sorted(p.name for p in (corpus_root / domain / "cases").iterdir() if p.is_dir())
        data = cases["data"] if isinstance(cases["data"], list) else [cases["data"]]
        assert sorted(r["cases/id"] for r in data) == folders
        ids = {d["@id"] for d in doc["distribution"]}
        for r in data:
            for key in ("source_file", "oracle_file", "expected_file"):
                assert r[f"cases/{key}"] in ids
        total += len(data)
    assert total == 64  # 42 Snowflake + 11 PostgreSQL + 11 Oracle at sql2iceberg 0.2.6


def test_top_level_file_lists_the_four_domain_files(exported):
    top = load(exported / "croissant.json")
    assert sorted(d["@id"] for d in top["distribution"]) == sorted(f"{d}/croissant.json" for d in DOMAINS)
    import hashlib

    for d in top["distribution"]:
        assert hashlib.sha256((exported / d["contentUrl"]).read_bytes()).hexdigest() == d["sha256"]


# --------------------------------------------------------------------------- mlcroissant validation and loading
@pytest.mark.parametrize("rel", ["croissant.json"] + [f"{d}/croissant.json" for d in DOMAINS])
def test_mlcroissant_validate_has_no_errors_or_warnings(exported, rel):
    ds, res = validate_file(exported / rel)
    assert ds is not None and res.errors == [] and res.warnings == []


@pytest.mark.parametrize("rel", ["croissant.json"] + [f"{d}/croissant.json" for d in DOMAINS])
def test_mlcroissant_validate_command_line_passes(exported, rel):
    """The documented command: python -m mlcroissant.scripts.validate (same code as `mlcroissant validate`)."""
    r = subprocess.run([sys.executable, "-I", "-m", "mlcroissant.scripts.validate", "--jsonld", str(exported / rel)],
                       capture_output=True, text=True, check=False)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "WARNING" not in (r.stdout + r.stderr).upper().replace("ABSL", "")


@pytest.mark.parametrize("domain", DOMAINS)
def test_every_record_set_loads_and_matches_the_parquet(exported, corpus_root, domain):
    d = read_domain(corpus_root / domain)
    res = FileResult(exported / domain / "croissant.json")
    compare_domain(d, res.path, res)
    assert res.errors == [] and res.warnings == [] and res.mismatches == []
    assert set(res.record_sets) == {t.name for t in d.tables} | {"cases"}
    for t in d.tables:
        assert res.record_sets[t.name] == t.rows
    assert res.record_sets["cases"] == len(d.cases)


def test_load_check_has_teeth_wrong_file_hash_is_detected(exported, corpus_root, tmp_path):
    doc = load(exported / "retail" / "croissant.json")
    next(f for f in doc["distribution"] if f["@id"] == "data/dim_date.parquet")["sha256"] = "0" * 64
    bad = tmp_path / "croissant.json"
    bad.write_text(json.dumps(doc))
    res = FileResult(bad)
    with pytest.raises(mlc.GenerationError) as info:
        compare_domain(read_domain(corpus_root / "retail"), bad, res)
    chain, exc = [], info.value
    while exc is not None:
        chain.append(str(exc))
        exc = exc.__cause__
    assert any("Hash of downloaded file" in m for m in chain), chain


def test_mini_corpus_round_trips(mini_corpus, tmp_path):
    out = tmp_path / "out"
    export(mini_corpus, out, date_published=FIXED_DATE, dataset_version="0")
    res = FileResult(out / "mini" / "croissant.json")
    compare_domain(read_domain(mini_corpus / "mini"), res.path, res)
    assert res.ok and res.warnings == [] and res.record_sets == {"parents": 3, "children": 2, "loose": 1, "cases": 1}


def test_value_comparison_detects_differences():
    from corpus_croissant.check import _norm, _same

    assert _same(_norm(b"x", "varchar"), _norm("x", "varchar"), "varchar")
    assert not _same(_norm(b"x", "varchar"), _norm("y", "varchar"), "varchar")
    assert not _same(_norm(1, "bigint"), _norm(2, "bigint"), "bigint")
    assert _same(_norm(float("nan"), "varchar"), None, "varchar")  # missing values load as NaN
    assert not _same(1.5, _norm(__import__("decimal").Decimal("1.51"), "decimal(12,2)"), "decimal(12,2)")
    assert _same(_norm(__import__("pandas").Timestamp("2024-01-01"), "date"), dt.date(2024, 1, 1), "date")


# --------------------------------------------------------------------------- spec-vs-library behaviour (recorded in docs/croissant-gaps.md)
def _variant(doc: dict, value, tmp_path: Path, name: str) -> Path:
    d = copy.deepcopy(doc)
    f = next(f for r in d["recordSet"] if r["@id"] == "children" for f in r["field"] if f["@id"] == "children/parent_id")
    f["references"] = value
    p = tmp_path / f"{name}.json"
    p.write_text(json.dumps(d))
    return p


def test_reference_syntax_with_the_context_mlcroissant_writes(mini_corpus, tmp_path):
    """mlcroissant 1.1.1 accepts references = {"field": {"@id": ...}} (emitted by the exporter).
    The spec's own examples, {"@id": ...} and {"@idfield": ...}, make validation crash."""
    out = tmp_path / "out"
    export(mini_corpus, out, date_published=FIXED_DATE, dataset_version="0")
    doc = load(out / "mini" / "croissant.json")
    assert doc["@context"]["references"] == {"@id": "cr:references", "@type": "@id"} or "references" in doc["@context"]
    ok = _variant(doc, {"field": {"@id": "parents/id"}}, tmp_path, "field_form")
    ds, res = validate_file(ok)
    assert ds is not None and res.errors == []
    for name, value in (("at_id", {"@id": "parents/id"}), ("at_idfield", {"@idfield": "parents/id"})):
        ds, res = validate_file(_variant(doc, value, tmp_path, name))
        assert ds is None and res.errors, f"{name} unexpectedly validated"
        print(name, "->", res.errors[0][:120])  # shown with pytest -s; recorded in docs/croissant-gaps.md


def test_missing_date_published_is_a_warning_not_an_error(mini_corpus, tmp_path):
    out = tmp_path / "out"
    export(mini_corpus, out, date_published=FIXED_DATE, dataset_version="0")
    doc = load(out / "mini" / "croissant.json")
    del doc["datePublished"]
    p = tmp_path / "no_date.json"
    p.write_text(json.dumps(doc))
    ds, res = validate_file(p)
    assert ds is not None and res.errors == []
    assert any("datePublished" in w for w in res.warnings)
