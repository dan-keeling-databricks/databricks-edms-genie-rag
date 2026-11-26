# Configure the reference

Workspace and derived-data resources are configurable. The mock EDMS remains a
short hard-coded manifest over an existing source volume.

## Deployment command

```bash
python scripts/deploy.py --profile YOUR_PROFILE --catalog YOUR_CATALOG --warehouse-id YOUR_WAREHOUSE_ID
```

| Option | Meaning | Default |
| --- | --- | --- |
| `--profile` | Explicit CLI profile selecting the workspace. | Required |
| `--catalog` | Existing catalog for derived text and search function. | Required |
| `--warehouse-id` | Warehouse used by SQL search and Genie. | Required |
| `--schema` | Dedicated derived-data schema. | `edms_genie_rag` |
| `--app-name` | Document-serving API app. | `edms-document-api` |
| `--search-endpoint` | Managed AI Search endpoint. | `edms-genie-rag-search` |
| `--source-volume` | Existing source as `catalog.schema.volume`. | `classic_stable_dankeeling.agentic_rag.source_documents` |

The bundle is `databricks-edms-genie-rag`, target `demo`. Local overrides live in
`.databricks/bundle/demo/variable-overrides.json`; generated IDs and Genie setup
state live under `.local/`. These directories are excluded from Git. The source
volume is not created or managed by this bundle.

## Fixed API manifest and versions

[`src/document_api/manifest.py`](../src/document_api/manifest.py) maps `doc-001`
through `doc-029` to exact existing filenames. A runtime directory scan does not
add documents. Change the manifest intentionally when changing the sample corpus.

`SOURCE_VOLUME` accepts `/Volumes/catalog/schema/volume` or
`catalog.schema.volume`. The bundle injects the configured source resource; code
has the existing sample path as a default. Choosing another source
requires the allowlisted filenames or an intentional adapter/manifest change.

| Path | Behavior |
| --- | --- |
| `/health` | Process health, not a complete downstream access test. |
| `/docs` | Generated API reference. |
| `/documents` | Static IDs, filenames, relative PDF paths and version metadata. |
| `/documents/{id}?version=latest` | Stream one PDF. Any string up to 128 characters resolves to the same file. |

PDF responses set `Cache-Control: no-store`, `X-Document-Versioning: mock` and
`X-Document-Resolved-Version: latest`. The requested value is percent-encoded
UTF-8 in `X-Document-Requested-Version`, as stated by
`X-Document-Version-Encoding`; arbitrary accepted text cannot inject headers.
Unknown IDs return 404 before source access. This version parameter does not
implement refresh or historical files.

The app runs `python run_app.py`. Uvicorn binds to `0.0.0.0` and the assigned
`DATABRICKS_APP_PORT` (8000 locally). Runtime requirements are the SDK, FastAPI and
Uvicorn. Development requirements add testing tools; the processing job gets its
SDK from the bundle environment. The API uses Databricks-managed app credentials.
For notebook-to-App calls, [auth.py](../src/edms_ingestion/auth.py) reads the
current notebook credential and exchanges it for a short-lived OAuth credential
whose **audience** is this App's OAuth client ID. Audience means the service the
credential is intended to call. The helper keeps the result in memory, refreshes
it before expiry and supplies it through a dedicated SDK credential provider.
It does not write credentials or include them in notebook output. Workspace
metadata calls retain a separate runtime SDK client; the exchange does not create
a new caller identity or grant permission to use the App.

## Search and Genie settings

| Variable | Meaning |
| --- | --- |
| `embedding_endpoint` | Managed AI Search embeddings; default `databricks-gte-large-en`. |
| `extraction_schema` | JSON field schema for `ai_extract`; default title, summary and topics. |
| `api_base_url` | Deployed API root; setup fills it after starting the app. |
| `.local/genie-state.json` | Native Genie Agent ID and URL saved by setup. |

Genie manages its own answering model. There is no customer-selected answering
model or separate judge service in this deployment.

`src/genie_search/configuration.py` builds the UC function and Agent configuration.
Genie attaches both the metadata-only `document_catalog` view and the existing
`document_index` as data sources, alongside `search_documents`. The view provides
inventory fields: document IDs, filenames, API URLs, version metadata, titles
and page counts. The index attachment is required for downstream query
authorization; Unity Catalog exposes it as a `FOREIGN` table. Instructions
configure passage retrieval through the function, while the attached index and
underlying permissions remain part of Genie's data access. This attachment does
not add broader grants.
`scripts/setup_genie.py` writes a local review draft by default; `--apply` applies
the function and creates or updates the selected Agent. The deploy command calls
this apply step after the index exists. Native benchmarks come from
`evaluation/benchmark.jsonl`; setup preserves its questions and prepares static
SQL rows containing the existing reference answers, facts, evidence and
answerability, alongside the original grading notes. These support Agent-mode
semantic assessment, not Chat-mode SQL matching. The full native run exposed
SQL-column comparison effects, so automatic grades need review. Experimental
grading-note preambles live in `evaluation/agent_note_variants.json`; normal
setup retains its baseline notes until a formulation is validated. See
[evaluation](EVALUATION.md) and [validation](VALIDATION.md) for the trial and
measured limits.
