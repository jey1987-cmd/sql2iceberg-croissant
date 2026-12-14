# corpus-croissant

Export the synthetic SQL migration test corpus of [sql2iceberg](https://github.com/jey1987-cmd/sql2iceberg) (`tests/corpus`) as [Croissant](https://docs.mlcommons.org/croissant/docs/croissant-spec-1.1.html) 1.1 metadata. This tool only **reads** the corpus; it does not modify sql2iceberg, and sql2iceberg does not know about it.

Built with AI assistance (Claude). Code is MIT licensed. The corpus data keeps its own license (CC-BY-4.0); this repo does not relicense it.

Status: Phase 1 (offline exporter). Nothing has been published or uploaded; the `url`, citation and publication date are placeholders (see below).

## What it does

```
python -m corpus_croissant export <sql2iceberg>/tests/corpus --out <dir> [--date-published YYYY-MM-DD] [--dataset-version X] [--url URL]
python -m corpus_croissant check  <sql2iceberg>/tests/corpus <dir>
```

(`corpus-croissant ...` is the same command once the package is installed.)

`export` writes `<dir>/<domain>/croissant.json` for each of the four domains and a top-level `<dir>/croissant.json` that indexes them. First it verifies the corpus and refuses to write anything on a mismatch: `checksums.json` (row count and row-content hash, recomputed with the same algorithm as sql2iceberg), `format_version` 1 in `schema.yaml` and every `case.yaml`, and the presence of the four files of every case.

Each domain file contains:

- the Parquet tables as FileObjects (forward-slash relative `contentUrl`, `sha256` of the file bytes), one RecordSet per table typed from `schema.yaml`, with its primary key (composite keys included);
- `references` only for foreign keys declared in `schema.yaml` **and** pointing at the single-column primary key of the target table. Nothing is inferred. Four declared keys point at non-unique columns and are described in text instead (see `docs/croissant-gaps.md`);
- a `cases` RecordSet from `case.yaml` (id, domain, source_dialect, complexity, constructs, expected_outcome, xfail_reason, ...), and `source.sql`, `oracle.sql`, `expected.csv` of every case as FileObjects with sha256;
- dataset fields: license CC-BY-4.0 (URL), creator Jeyaraman Ramalingam, `version` = the sql2iceberg version of the checkout holding the corpus (override with `--dataset-version`), `url` = the corpus folder on GitHub, `citeAs` = a TODO (no DOI exists).

`datePublished` is **required by the spec**. `--date-published` sets it; the default is the export date and is only a **placeholder** to be replaced at publication. mlcroissant 1.1.1 only warns when it is missing.

Output is deterministic: exporting twice gives byte-identical files (given the same `--date-published`).

`check` runs mlcroissant validation on every file, loads every RecordSet through mlcroissant and compares row counts and every value with the Parquet files, and compares the `cases` records with `case.yaml`.

## Run the tests

```
pip install -e ".[dev]"          # mlcroissant==1.1.1 (pinned), pyyaml, pyarrow, pytest, duckdb
git clone <sql2iceberg> ../sql2iceberg-src   # or set CORPUS_DIR to <sql2iceberg>/tests/corpus
pytest                           # offline
pip install -e ".[compare]"      # croissant-baker==0.9.0, adds the comparison tests (marker: baker)
```

Use a checkout with `core.autocrlf=false` (see below).

## Results on sql2iceberg 0.2.6 (2026-12-14, mlcroissant 1.1.1, Windows, Python 3.12)

- 57 tests: 52 passed in the base environment; the 5 Baker comparison tests pass with the `compare` extra (they are skipped without it).
- `mlcroissant` validation: all 5 files, no errors and no warnings; the command-line entry point (`mlcroissant.scripts.validate`) exits 0 on all 5.
- Load and compare: 37 table RecordSets (41,905 rows) and 64 case records match the Parquet files and `case.yaml`. For `retail.order_items`, `retail.returns` and `logistics.shipment_events` mlcroissant 1.1.1 cannot execute the joins implied by `references` (a defect in its `join.py`), so those were loaded and compared with the same metadata minus `references`; the exported files still carry the references.

## What is not covered

Listed with the questions for the Croissant working group in [`docs/croissant-gaps.md`](docs/croissant-gaps.md): exact decimals are `Float64`; no time zone or precision for timestamps; no nullability; 4 declared foreign keys to non-unique columns are not expressed as references; test-case semantics are embedded as plain fields; `case.yaml` `notes` are not exported; Iceberg table metadata is not described.

Also:

- Hashes of SQL and CSV files depend on line endings. Export from a checkout without line-ending conversion.
- `checksums.json` values are row-content hashes; the Croissant `sha256` values are file-byte hashes. Regenerating the corpus can change Parquet bytes.
- Only format_version 1 is supported.
- No Hugging Face or Kaggle code lives here; fetching and verifying a corpus is a separate project (`sql2iceberg-datasets`).
- `croissant.json` files are written to a separate folder, so loading them with mlcroissant needs a `mapping` from FileObject ids to the corpus folder (`check` does this), or copying each domain file into its domain folder.

## Sources

Croissant 1.1 spec (read 2026-12-14), mlcroissant 1.1.1 (installed API and source), Croissant Baker 0.9.0 (comparison only). Details and versions: [`docs/prior-art-and-spec-notes.md`](docs/prior-art-and-spec-notes.md).
