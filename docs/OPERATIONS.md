# Run and inspect the example

Use native Genie for Q&A. The Databricks App only serves the existing PDFs.

## Rerun processing

```bash
databricks bundle run ingest_documents -t demo --profile YOUR_PROFILE
```

IDs present in `document_chunks` are skipped; IDs without saved chunks are
retried. Inspect `document_ingestion_status` and the index-update task. Changing
an API version parameter does not refresh an indexed document. See
[processing](PIPELINE.md) for statuses and lifecycle limits.

## Check the API

Open its `/docs` or `/documents` path. A known PDF request returns
`application/pdf`, `Cache-Control: no-store` and mock/latest version headers.
An unknown ID returns 404. A known file returning 503 indicates source-access
problems for the app identity.

```bash
databricks apps logs edms-document-api --follow --profile YOUR_PROFILE
```

Use your actual app name if changed. Stop following logs with Ctrl+C. Do not add
PDF-body logging while diagnosing requests.

If a notebook receives 401/403 before processing, check that its run-as identity
can use the API app and that the exchange helper is targeting the App's current
OAuth audience. It refreshes credentials in memory; do not diagnose this by
printing credentials or enabling request-header/body debug logs. A 503 returned
by the PDF endpoint instead concerns the App's access to its source volume.

## Check Genie and search

Open the printed Genie URL, inspect its `search_documents` function and ask a
document question. Check returned passage content, document/page references and
source API links. The function searches `document_index` with `vector_search()`.
The attached `document_catalog` view lists metadata only. The existing
`document_index` is also explicitly attached as a data source for query
authorization; the function is the configured content-search route.

Inspect index state as well as queryability: the latest update can fail even
when older data remains searchable. Check function, index, warehouse and Genie
permissions if a user cannot search.

For a downstream HTTP 403 inside `vector_search()`, check that `document_index`
is present in the Agent's data sources alongside `document_catalog`, and inspect
the existing permissions. A function reference alone was insufficient in the
tested workspace. The index is shown as a `FOREIGN` table in Unity Catalog.
The tested fix used existing grants.

## Native benchmarks

Review the Agent's configured 20 questions and reference grading notes in its
native benchmark area. Run them using the supported Agent benchmark workflow,
then inspect individual responses and evidence. Setup does not execute an
external evaluation job or create a separate evaluation service.

After changing the benchmark seed or search function, use `setup_genie.py` to
review and intentionally apply the configuration. It writes local draft JSON and
SQL before applying; preserve any manual Agent configuration you want to keep.
See [evaluation](EVALUATION.md) for reference grading and manual comparison.

## Access and cleanup

Databricks Apps controls permission to use the shared API. The app identity reads
only the existing source volume. Genie users need the relevant Agent, warehouse
and search-function/data permissions. Document-level production rules are not
implemented here.

The source volume belongs to the existing mock EDMS and must remain intact.
Preserve any derived data and native benchmark results you need, then inspect
target and profile before the destructive command:

```bash
databricks bundle destroy -t demo --profile YOUR_PROFILE
```

The ingestion-created index and separately configured Genie Agent/function may
require explicit cleanup before their parent resources can be removed. Inspect
the actual deployment record. Never delete the original volume or a shared
catalog to clean up this example.
