# Croissant gaps: what the format or the tools could not express

Checked 2026-12-14 against the Croissant 1.1 spec text (<https://docs.mlcommons.org/croissant/docs/croissant-spec-1.1.html>) and mlcroissant 1.1.1. Nothing here has been filed upstream; the questions are written so they can be asked later, by hand.

## A. Things the corpus has that Croissant 1.1 cannot say

| # | Corpus fact | What the exporter does | Question for the Croissant working group |
|---|---|---|---|
| 1 | Column type `decimal(p,s)` (exact decimals) | `cr:Float64`; the original type is in each field's `description` (`schema.yaml type: decimal(12,2).`) | The data type list in spec 1.1 (Boolean, Date, Time, DateTime, Float, Integer, Text) has no exact decimal. Is there a recommended type, or a way to carry precision and scale? Float64 can lose digits above about 15 significant digits (the corpus has `decimal(18,6)`). |
| 2 | `timestamp` (no zone) and `timestamptz` | both `sc:DateTime`; original type in the description | DateTime does not say whether a zone applies or what the precision is (corpus: microseconds). Is there a property for that? |
| 3 | Nullability, uniqueness other than `key`, and check constraints | not expressed | I found no property for nullable / not null in the spec text. Is there one? |
| 4 | 4 declared foreign keys whose target is **not** a unique column (landing tables hold repeated ids): `finance: accounts.customer_id -> customers.customer_id`, `healthcare_claims: claims.member_id -> members.member_id`, `healthcare_claims: claim_lines.claim_id -> claims.claim_id`, `retail: customers.referred_by -> customers.customer_id` | **no `references` emitted** (it would claim a join to a key that is not one); the field's description says it is a logical reference to a non-unique column | Spec 1.1 says the `references` target "is generally the key of the target RecordSet". Is a reference to a non-key field allowed, and with what join meaning? |
| 5 | Composite primary keys (`customer_dim_scd2`: `customer_id, valid_from`) | `key` lists both fields (validates and loads) | None; composite keys work. Composite *foreign* keys have no equivalent (`references` is per field); the corpus has none. |
| 6 | Test-case semantics: SQL dialect, `expected_outcome` (pass or strict xfail), `xfail_reason`, oracle vs source SQL | one embedded `cases` RecordSet (spec section "Embedding data") with plain Text/Boolean/Float fields; SQL and CSV files are FileObjects (`application/sql`, `text/csv`) with sha256 | Is there a vocabulary for "test case" / "expected result" resources, or is embedding the right way? Records from YAML cannot be read by a RecordSet (no YAML encoding format), so `case.yaml` contents are copied into `data`. `notes` (free text lists in `case.yaml`) are not exported. |
| 7 | A corpus made of four independent domains | one Croissant file per domain, plus a top-level `croissant.json` whose `distribution` lists the four domain files (`application/ld+json`, sha256) and whose embedded `domains` RecordSet counts tables and cases | Croissant has no way to include or compose other datasets. Is `schema.org/hasPart`, or something else, recommended? |
| 8 | Iceberg table metadata (schemas, partition specs, snapshots) | not applicable to the input: the corpus is plain Parquet plus `schema.yaml`. sql2iceberg *creates* Iceberg tables from SQL | I found nothing about table formats in the spec text (only the word "snapshot" for live datasets). Nothing to ask unless Iceberg tables themselves are to be described. |

## B. Checksums

- `checksums.json` holds a hash of the **row values** (`table_checksum` in sql2iceberg `tests/corpus/tools/corpus_lib.py`), not the sha256 of the Parquet file. The exporter recomputes that value and fails the export on any mismatch, then writes the sha256 **of the file bytes** into `sha256` (what the spec property means and what mlcroissant verifies on load). The row-content hash is kept in the FileObject `description`.
- Question: should Croissant have a way to state a content (logical) checksum that survives re-encoding? Parquet file bytes depend on the writer version, so regenerating the corpus can change file hashes while the content hash stays the same.
- Text files (SQL, CSV) are hashed as stored. A checkout that converts line endings (Git `core.autocrlf=true` on Windows) gives different hashes than a Linux checkout. The development copy used here was cloned with `core.autocrlf=false`. Exporting from a converted checkout produces a different, still self-consistent file.

## C. Spec vs mlcroissant 1.1.1 behaviour

1. **Foreign key syntax.** The spec's own examples write `"references": {"@id": "movies/movie_id"}` (and one example, `{"@idfield": ...}`). With the JSON-LD context mlcroissant itself writes, both forms crash `mlcroissant validate` (`@id`: `AttributeError: '_MISSING_TYPE' object has no attribute 'uuid'`; `@idfield`: `RecursionError`). Only `{"field": {"@id": "..."}}` validates and loads. The exporter uses that form (it is also what Croissant Baker writes). Test: `test_reference_syntax_with_the_context_mlcroissant_writes`. Not filed upstream.
2. **Joins fail for some record sets.** Loading `retail.order_items`, `retail.returns` and `logistics.shipment_events` raises `AttributeError: 'generator' object has no attribute 'columns'` in mlcroissant `operation_graph/operations/join.py` because they reference a table that has references of its own. The check then loads the same metadata with `references` removed to compare values, and prints a note. The exported files are unchanged.
3. **Parquet MIME type.** mlcroissant 1.1.1 reads Parquet only for `encodingFormat: application/x-parquet`; the registered name `application/vnd.apache.parquet` validates but cannot be loaded. The spec text does not mention Parquet. FileObjects list both values. Croissant Baker 0.9.0 writes only the registered name; its retail output validates with mlcroissant 1.1.1 but `records()` fails with "None of the provided encoding formats ... returned a valid pandas dataframe".
4. **`datePublished`.** The spec lists it as required. mlcroissant 1.1.1 only warns when it is missing (error: none, exit 0); a missing `url` or `creator` produces no message at all; a missing `license` and a missing `citeAs` warn. The exporter writes `--date-published` and defaults to the export date. **That default is a placeholder; set the real date at publication.** (Test: `test_missing_date_published_is_a_warning_not_an_error`.)
5. `mlcroissant validate` takes `--jsonld`; there is no `--help` (the CLI raises a ValueError on unknown commands). Logs go to stderr.

## D. Croissant Baker 0.9.0 on `retail` (comparison test: `tests/test_baker_comparison.py`)

Baker infers foreign keys by column name (`--detect-references`). On retail, against the 5 foreign keys declared in `schema.yaml`:

- matches 3: `order_items.order_id`, `order_items.product_id`, `returns.order_item_id`;
- misses 2 declared ones: `orders.promo_id -> promotions.promo_id` and `customers.referred_by`;
- adds 6 that are not declared, e.g. `orders.customer_id -> customers.customer_id`, `events.customer_id`, `customer_stage.customer_id`, `customer_dim_scd2.customer_id`, plus two on `expected.csv` record sets. `customers.customer_id` is not unique (the table is a landing table with late-arriving rows), so those references point at a non-key;
- writes no `key` on any RecordSet, no cases RecordSet (each `expected.csv` becomes its own RecordSet), `contentUrl` with backslashes on Windows, and does not read `schema.yaml`, `case.yaml` or `checksums.json`.

Its sha256 values (of file bytes) and column names are identical to ours; the test asserts that too.
