# Prior art and spec notes (Phase 0)

Written 2026-12-13. Facts below come from the sources cited or from the library installed in a scratch venv on this date. Items marked **UNVERIFIED** were not checked and must be confirmed in Phase 1 before code relies on them.

## Croissant spec
- Current spec found: **1.1**, published 2026-01-29, canonical URI `http://mlcommons.org/croissant/1.1`. Source: <https://docs.mlcommons.org/croissant/docs/croissant-spec-1.1.html>, announcement <https://mlcommons.org/2026/02/croissant-1-1-standard/>. Only one search was run; a newer version was not ruled out.
- Spec is licensed CC BY-ND 4.0 (do not copy its text into this repo; link to it).
- **UNVERIFIED** (read the spec text in Phase 1): required dataset properties, exact FileObject / FileSet / RecordSet / Field / key / foreignKey syntax, `sha256` and `license` properties.
- **UNVERIFIED but expected**: Croissant describes files and record sets (rows and typed fields). It has no concept of table-format metadata (Iceberg schemas, partition specs, snapshots). Phase 1 must confirm and record the result in `croissant-gaps.md`.

## mlcroissant
- Installed from PyPI: **mlcroissant 1.1.1** (pip, Python venv, 2026-12-13).
- Public API seen via `dir()`: `Dataset`, `Metadata`, `FileObject`, `FileSet`, `RecordSet`, `Field`, `Source`, `Records`, `Issues`, `ValidationError`, `Organization`, `Person`, `CreativeWork`.
- CLI subcommands (from its own usage error): `validate`, `load`, `visualize`, `documentation`. There is no `--help`.
- The package defines both `V_1_0` and `V_1_1` conformsTo URIs (`mlcroissant/_src/core/context.py`).
- Pin: `mlcroissant==1.1.1` (tested). Backward-incompatible changes: **UNVERIFIED**, check the changelog in Phase 1.

## Hugging Face
- Hub serves auto-generated Croissant at `https://huggingface.co/api/datasets/<owner>/<name>/croissant`; dataset-viewer backend is `datasets-server.huggingface.co`. Source: <https://huggingface.co/docs/dataset-viewer/croissant>.
- It is generated from Parquet conversion and maps only a few card fields (name, description, license, creator, keywords, url) per a Hub discussion. It cannot carry our cases RecordSet. Source: <https://huggingface.co/datasets/laion/Scientific-Summaries/discussions/2>.
- Installed `huggingface_hub 2.7.0`. Anonymous download at a pinned commit hash via `snapshot_download(repo_type="dataset", revision=<sha>)`: **UNVERIFIED**, to be tested in the kaggle/fetch repo only if the HF adapter is added.

## Kaggle (relevant to the fetch repo; noted here for completeness)
- **Verified today:** `kagglehub 1.0.3`, `dataset_download("uciml/iris")` succeeded with no credentials (empty HOME, no KAGGLE_* env vars, so no credential file could be read). Public downloads therefore work anonymously with this version. Private or consent-gated datasets are documented to need auth (<https://github.com/Kaggle/kagglehub>); not tested.

## Existing tool: Croissant Baker
- <https://lcp.mit.edu/croissant-baker/>, paper <https://arxiv.org/abs/2605.15079>, PyPI `croissant-baker` 0.9.0 (MIT). Local-first CLI generating Croissant 1.1 from a dataset folder; handles Parquet (incl. partitioned), CSV, etc.; depends on `mlcroissant>=1.1.0,<1.2.0`; has a `validate` command.
- Overlap: generic Parquet files to FileObject/RecordSet with typed fields.
- Differences for this project (to be confirmed by running it on the corpus in Phase 1): it infers from file contents, so it will not read `schema.yaml` (primary/foreign keys), `checksums.json` (sha256 verification), or `case.yaml` (a cases RecordSet), nor enforce corpus `format_version`. Not yet run on the corpus; **UNVERIFIED** whether it can be configured to do any of this.
- Verdict: does not already do everything. Phase 1 should still run it on one domain and compare, then decide whether to build on it or stay independent.

## Not covered by Croissant (to carry into `croissant-gaps.md`)
Iceberg schema/partition/snapshot metadata; per-case SQL dialect semantics; expected-outcome (xfail) semantics. Needs confirmation against the spec.

## Addendum 2026-12-14: spec read, version cross-check, Baker comparison

### Spec version, second source
- Spec text read from <https://docs.mlcommons.org/croissant/docs/croissant-spec-1.1.html> (dataset-level, FileObject, FileSet, RecordSet, Field, Joins, Checksums sections).
- Second source: GitHub `mlcommons/croissant` (README links the 1.1 spec; `docs/` contains `croissant-spec-1.1.md` and no 1.2 spec; newest tags `v1.1.1`, `v1.1.0`) and PyPI (`mlcroissant` 1.1.1 is latest, released 2026-10-05; 1.1.0 on 2026-04-16). Pinned: `mlcroissant==1.1.1`, `kagglehub==1.0.3`.

### Spec facts the exporter relies on (spec 1.1)
- Required dataset properties: `@context`, `@type`, `conformsTo`, `description`, `license`, `name`, `url`, `creator`, `datePublished`, plus `distribution` (FileObject/FileSet). `citeAs`, `version`, `sdVersion` etc. are optional/recommended.
- FileObject: `contentUrl`, `contentSize`, `encodingFormat`, `sha256` (the spec examples use short placeholder hashes; we use full 64-char SHA-256 hex digests).
- RecordSet `key` may list several fields (composite keys). A foreign key is a Field `references` naming a Field of another RecordSet.
- The spec examples are inconsistent: one uses `"references": {"@idfield": ...}`, others `{"@id": ...}`.

### mlcroissant 1.1.1 behaviour (tested, minimal 1.1 file, scratch tests)
- `references: {"field": {"@id": "a/id"}}` validates (exit 0). This is the form Croissant Baker emits.
- `references: {"@id": "a/id"}` (the spec's own example form) crashes validation with `AttributeError: '_MISSING_TYPE' object has no attribute 'uuid'` in `structure_graph/graph.py`. `references: {"@idfield": ...}` crashes with `RecursionError`. Caveat: my test used a minimal hand-written `@context`; not re-tested with the official context. Phase 1 must re-test with the context mlcroissant itself emits.
- Missing `datePublished` (spec: required): only a **warning** ("recommended, but does not exist"), exit 0. Missing `license`: warning. Missing `url` or `creator`: no message at all, exit 0. Missing `citeAs`: warning. So the validator is laxer than the spec.
- mlcroissant's `validate` writes its log (incl. "Done.") to stderr; success is exit code 0.

### Croissant Baker 0.9.0 run on the retail domain (copy in scratch, not in the repo)
Command: `python -m croissant_baker -i <retail> -o retail.json ... --detect-references` (the `croissant-baker.exe` launcher is blocked by an Application Control policy here, and `--help` crashes with typer 0.29.3, so options were read from its source; its console spinner also fails on a cp1252 console after finishing, but the file is written).
| Aspect | Baker output | Ours must add |
|---|---|---|
| Result | 84 files scanned, 29 described (10 parquet, 18 `expected.csv`, `checksums.json`), 55 not described (SQL and `case.yaml`: no handler). Validates with mlcroissant (exit 0). | |
| sha256 | present for all 29, computed from file bytes | verify against `checksums.json` and fail on mismatch; add hashes for SQL files |
| contentUrl | `data\\customers.parquet` (Windows backslashes, not portable) | forward-slash relative paths |
| Primary/composite keys | none (0 of 29 RecordSets have `key`) | from `schema.yaml` |
| Foreign keys | 9 inferred by name matching, 3 of which match the 6 declared in `schema.yaml`; it misses `customers.referred_by` and `orders.promo_id`, adds 6 undeclared ones (e.g. `orders.customer_id -> customers.customer_id`, although `customer_id` is not unique in the landing table `customers`) and 2 on `expected.csv` RecordSets | exactly the declared ones |
| Column types | from Parquet footer (`cr:Int64`, `sc:Text`, `sc:Date`...) | from `schema.yaml` (incl. decimal, timestamp) |
| `format_version` | not checked (no handler for `schema.yaml` or `case.yaml`) | check |
| Cases table | none; each `expected.csv` becomes its own RecordSet | one `cases` RecordSet from `case.yaml` |
| License/creator/url/date | via CLI flags only | fixed defaults |

Stop rule check: Baker covers none of keys, `format_version`, the cases table; checksums only as computed (not verified) and references only heuristically. The rule is not triggered. Baker's output will be used as a comparison test (same tables, same Parquet files, same column names).
