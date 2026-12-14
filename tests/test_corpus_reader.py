"""Reader and verification failures must be clear (corrupted checksum, bad format_version, missing file)."""

from __future__ import annotations

import json

import pytest
import yaml
from conftest import FIXED_DATE, make_mini_corpus

from corpus_croissant.corpus import CorpusError, list_domains, read_domain, verify_domain
from corpus_croissant.export import export


def test_mini_corpus_is_valid(mini_corpus):
    domain = read_domain(list_domains(mini_corpus)[0])
    verify_domain(domain)
    assert [t.name for t in domain.tables] == ["parents", "children", "loose"]


def test_corrupted_checksum_fails_export_and_nothing_is_written(mini_corpus, tmp_path):
    sums = mini_corpus / "mini" / "data" / "checksums.json"
    data = json.loads(sums.read_text())
    data["tables"]["parents"]["sha256"] = "0" * 64
    sums.write_text(json.dumps(data))
    out = tmp_path / "out"
    with pytest.raises(CorpusError, match="content checksum"):
        export(mini_corpus, out, date_published=FIXED_DATE, dataset_version="0")
    assert not out.exists()


def test_changed_parquet_data_fails(mini_corpus):
    import pyarrow as pa
    import pyarrow.parquet as pq

    p = mini_corpus / "mini" / "data" / "children.parquet"
    pq.write_table(pa.table({"id": [10, 11], "parent_id": [1, 2]}), p)  # value changed, same row count
    with pytest.raises(CorpusError, match="children.parquet"):
        verify_domain(read_domain(mini_corpus / "mini"))


def test_row_count_mismatch_fails(mini_corpus):
    sums = mini_corpus / "mini" / "data" / "checksums.json"
    data = json.loads(sums.read_text())
    data["tables"]["loose"]["rows"] = 5
    sums.write_text(json.dumps(data))
    with pytest.raises(CorpusError, match="1 rows != checksums.json 5"):
        verify_domain(read_domain(mini_corpus / "mini"))


@pytest.mark.parametrize("which", ["schema", "case"])
def test_unsupported_format_version_fails(mini_corpus, which):
    path = mini_corpus / "mini" / ("schema.yaml" if which == "schema" else "cases/c1/case.yaml")
    data = yaml.safe_load(path.read_text())
    data["format_version"] = 2
    path.write_text(yaml.safe_dump(data))
    with pytest.raises(CorpusError, match="unsupported format_version 2"):
        read_domain(mini_corpus / "mini")


def test_missing_format_version_fails(mini_corpus):
    path = mini_corpus / "mini" / "schema.yaml"
    data = yaml.safe_load(path.read_text())
    del data["format_version"]
    path.write_text(yaml.safe_dump(data))
    with pytest.raises(CorpusError, match="unsupported format_version None"):
        read_domain(mini_corpus / "mini")


@pytest.mark.parametrize("relpath", ["data/children.parquet", "cases/c1/oracle.sql", "cases/c1/expected.csv", "data/checksums.json"])
def test_missing_file_fails(mini_corpus, relpath):
    (mini_corpus / "mini" / relpath).unlink()
    with pytest.raises(CorpusError, match="missing file"):
        read_domain(mini_corpus / "mini")


def test_no_domain_found(tmp_path):
    with pytest.raises(CorpusError, match="no domain"):
        list_domains(tmp_path)
    with pytest.raises(CorpusError, match="not found"):
        list_domains(tmp_path / "nope")


def test_make_mini_corpus_rejects_nothing_else(tmp_path):
    # guard: the helper itself writes a readable corpus for any supported version
    make_mini_corpus(tmp_path)
    read_domain(tmp_path / "mini")
