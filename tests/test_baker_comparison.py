"""Comparison against Croissant Baker 0.9.0 on the retail domain (docs/prior-art-and-spec-notes.md).

Needs the 'compare' extra (croissant-baker==0.9.0). Records, as assertions, what Baker produces versus
this exporter, so a change in either tool shows up here.
"""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys

import pytest

pytest.importorskip("croissant_baker", reason="install the 'compare' extra to run the Baker comparison")
pytestmark = pytest.mark.baker

DECLARED_FKS = {  # retail/schema.yaml, as of sql2iceberg 0.2.6
    "customers/referred_by": "customers/customer_id",
    "orders/promo_id": "promotions/promo_id",
    "order_items/order_id": "orders/order_id",
    "order_items/product_id": "products/product_id",
    "returns/order_item_id": "order_items/order_item_id",
}


@pytest.fixture(scope="module")
def baker_doc(corpus_root, tmp_path_factory):
    work = tmp_path_factory.mktemp("baker")
    src = work / "retail"
    shutil.copytree(corpus_root / "retail", src)
    out = work / "baker.json"
    env = {**os.environ, "PYTHONIOENCODING": "utf-8"}  # Baker's progress spinner crashes on a cp1252 console
    subprocess.run(
        [sys.executable, "-m", "croissant_baker", "-i", str(src), "-o", str(out), "--name", "retail",
         "--description", "Synthetic retail", "--license", "https://creativecommons.org/licenses/by/4.0/",
         "--url", "https://example.invalid/", "--creator", "Test", "--date-published", "2026-12-14",
         "--detect-references"],
        check=True, capture_output=True, env=env,
    )
    return json.loads(out.read_text(encoding="utf-8"))


def _ours(exported):
    return json.loads((exported / "retail" / "croissant.json").read_text(encoding="utf-8"))


def _refs(doc):
    out = {}
    for rs in doc["recordSet"]:
        for f in rs["field"]:
            if "references" in f:
                out[f["@id"]] = f["references"]["field"]["@id"]
    return out


def test_same_tables_columns_and_parquet_hashes(baker_doc, exported):
    ours = _ours(exported)
    ours_cols = {r["@id"]: [f["name"] for f in r["field"]] for r in ours["recordSet"] if r["@id"] != "cases"}
    baker_cols = {r["@id"]: [f["name"] for f in r["field"]] for r in baker_doc["recordSet"]}
    for table, cols in ours_cols.items():
        assert baker_cols[table] == cols
    ours_hash = {d["name"]: d["sha256"] for d in ours["distribution"] if d["name"].endswith(".parquet")}
    baker_hash = {d["name"]: d["sha256"] for d in baker_doc["distribution"] if d["name"].endswith(".parquet")}
    assert ours_hash == baker_hash  # both hash the file bytes


def test_baker_has_no_keys_ours_has_all(baker_doc, exported):
    assert not any("key" in r for r in baker_doc["recordSet"])
    ours = _ours(exported)
    assert all("key" in r for r in ours["recordSet"])


def test_baker_infers_foreign_keys_by_name_and_gets_them_wrong(baker_doc, exported):
    baker = _refs(baker_doc)
    declared = DECLARED_FKS
    # Baker agrees with schema.yaml on three ...
    assert {f for f in baker if f in declared and baker[f] == declared[f]} == {
        "order_items/order_id", "order_items/product_id", "returns/order_item_id"}
    # ... misses declared ones ...
    assert "orders/promo_id" not in baker and "customers/referred_by" not in baker
    # ... and adds undeclared ones, including a join to a column that is not unique (customers.customer_id)
    undeclared = {f: t for f, t in baker.items() if f not in declared}
    assert undeclared["orders/customer_id"] == "customers/customer_id"
    assert len(undeclared) >= 5
    # ours: exactly the declared ones whose target is a unique key
    ours = _refs(_ours(exported))
    assert ours == {f: t for f, t in declared.items() if f != "customers/referred_by"}


def test_baker_has_no_cases_record_set(baker_doc, exported):
    assert not any(r["@id"] == "cases" for r in baker_doc["recordSet"])
    assert any(r["@id"] == "cases" for r in _ours(exported)["recordSet"])


@pytest.mark.skipif(sys.platform != "win32", reason="Baker writes OS-native separators")
def test_baker_content_urls_have_backslashes_on_windows(baker_doc):
    assert any("\\" in d["contentUrl"] for d in baker_doc["distribution"])
