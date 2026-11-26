# Deploy the document API and Genie assistant

Deploy the document API, prepare searchable text from its PDFs, and ask questions
in native Databricks Genie. A **profile** selects a workspace login. A **bundle**
is the configuration describing the resources to deploy.

## Before you start

You need:

- Access to this private repository, Git, Python 3.11, and
  [uv](https://docs.astral.sh/uv/getting-started/installation/).
- Databricks CLI 1.26.0 or newer and an authenticated workspace profile.
- An existing Unity Catalog catalog where you can create a dedicated schema,
  text tables and SQL functions.
- Permission to deploy Databricks Apps, jobs, AI Search and a Genie Agent,
  and to grant their required resource permissions.
- Permission for the processing job's run-as identity to use the API app. The
  app's own identity separately needs read access to the existing volume.
- A usable serverless SQL warehouse supporting `vector_search()` and Genie.
- Read access to the existing mock source volume. Its default is
  `classic_stable_dankeeling.agentic_rag.source_documents`; its filenames must
  match [the fixed manifest](../src/document_api/manifest.py).
- Support for `ai_parse_document`, `ai_prep_search` and `ai_extract` in the
  processing environment. Enable **AI Prep Search** in **Settings → Previews**;
  setup checks that workspace setting before processing.
- Access to the configured embedding endpoint. Genie manages its answering model.

Managed compute, AI functions, embeddings, search, warehouse use and Genie can
incur charges. Allow time for the first processing and index update.

## 1. Get the code

```bash
git clone https://github.com/dan-keeling-databricks/databricks-edms-genie-rag.git
cd databricks-edms-genie-rag
uv venv --python 3.11
source .venv/bin/activate
uv pip install -r requirements.txt
```

The examples use macOS/Linux shell syntax. In PowerShell, activate
`.venv\Scripts\Activate.ps1` instead. Runtime requirements cover the API;
the processing notebook uses its bundle-managed environment.

## 2. Choose your workspace and warehouse

```bash
databricks auth profiles
databricks current-user me --profile YOUR_PROFILE
databricks warehouses list --profile YOUR_PROFILE
```

Replace `YOUR_PROFILE` with the profile for your intended workspace and copy a
suitable warehouse ID. Create a login if needed:

```bash
databricks auth login --host https://YOUR_WORKSPACE_HOST --profile YOUR_PROFILE
```

The CLI selects your authenticated workspace. For notebook-to-App requests, the
provided helper exchanges the current notebook credential for a short-lived
credential intended for this App, keeps it in memory and refreshes it before
expiry. The SDK uses it for API request headers. Do not copy credentials into
source files or enable HTTP credential/body logging.

## 3. Deploy

```bash
python scripts/deploy.py --profile YOUR_PROFILE --catalog YOUR_CATALOG --warehouse-id YOUR_WAREHOUSE_ID
```

Defaults are schema `edms_genie_rag`, app `edms-document-api` and search endpoint
`edms-genie-rag-search`. Use `python scripts/deploy.py --help` to change names.
For another existing mock source, add
`--source-volume YOUR_CATALOG.YOUR_SCHEMA.YOUR_VOLUME`. It must contain the
manifest's filenames; setup uploads no PDFs and creates no source volume.

The command deploys the API, grants it read access to the existing volume,
checks the authenticated manifest, runs PDF processing and index creation,
then creates the search function and metadata-only document catalog view. Genie
attaches both that view and the existing search index, with the function as its
configured content-search route, plus its 20 native benchmarks.
It prints the API and Genie URLs. Local settings and resource IDs are saved
under `.databricks/` and `.local/`, excluded from Git.

If setup fails, resolve the reported feature or permission problem and rerun
the same command. Inspect the actual failing task before assuming processing
has completed. The original solution is not modified.

## 4. Ask a question in Genie

Open the Genie URL printed by setup and try:

> What are the main differences between Auto Loader and COPY INTO?

Check the answer's document names, physical PDF pages and source API links.
Opening a PDF link requires permission to use the API app. Every authorized
reader shares the same source collection.

The API itself has no Q&A UI. Open its `/docs` endpoint for the API reference,
`/documents` for the manifest, or `/documents/doc-017?version=latest` for the
LLM guide PDF.

## 5. Review native Genie benchmarks

Open the Agent's **Benchmarks** area. Setup includes the original 20 questions,
reference-answer grading notes and fixed context for the two follow-up cases.
Select **Agent mode** in the native benchmark workflow to run and review them.
The generator prepares SQL that returns the existing reference answers as fixed
rows, plus the original grading notes. It does not search for its own ground
truth. A full native run has nevertheless flagged SQL-column differences, so
review final answers and assessment reasons before treating aggregate grades
as semantic accuracy. See [validation](VALIDATION.md) for the grading-note trial
and current limits.

Inspect individual answers and evidence as well as any aggregate result. These
reference rows support semantic grading, not exact SQL or result-table matching. Read
[evaluation](EVALUATION.md), [validation](VALIDATION.md) and
[comparison](COMPARISON.md) for the supported grading path and measured results.
Creating the questions does not mean they have already been scored.

## If something fails

| Symptom | Check |
| --- | --- |
| Known PDF returns 503 | API identity has source-volume and parent catalog/schema access. |
| Notebook gets 401/403 from the API | Job identity can use the App; the OAuth exchange targets that App's audience. |
| PDF returns 404 | ID is allowlisted and the exact source filename exists. |
| Processing fails | `document_ingestion_status` for safe stage/type error details. |
| `ai_prep_search` unavailable | Workspace preview and actual processing environment. |
| Genie cannot search or `vector_search()` returns 403 | Both `document_catalog` and `document_index` are attached data sources, the search function is configured, and existing index/warehouse/user permissions are valid. |
| Benchmark UI offers only exact SQL grading | Select Agent mode; static reference rows are not targets for Chat-mode SQL matching. |

See [operations](OPERATIONS.md) for reruns and cleanup, and
[hardening](HARDENING.md) before production use.
