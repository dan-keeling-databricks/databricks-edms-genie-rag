# How the pieces fit together

The Databricks App serves documents. Native Genie provides the Q&A interface.
A processing notebook turns transient API responses into searchable text.

```mermaid
flowchart LR
    V[Existing sample volume: mock EDMS source] --> A[FastAPI document API]
    A --> P[PDF response in memory]
    P --> F[Parse, prepare search and extract metadata]
    F --> D[Derived text and metadata in Delta with CDF]
    D --> I[Managed-embedding Delta Sync AI Search index]
    D --> C[Metadata-only document_catalog view]
    I --> T[UC SQL function wrapping vector_search]
    Q[Question in native Genie Agent] --> T
    C --> Q
    I -. query authorization attachment .-> Q
    T --> G[Genie answer with document/page evidence]
    G --> A
    B[Identical 20 questions and reference grading notes] --> N[Native Genie benchmarks]
```

## Document access

The API has a fixed allowlist of IDs and filenames. It uses
`WorkspaceClient.files.download` to stream the existing file to each caller.
Databricks Apps controls sign-in and shared API access; no custom identity
store or document-specific authorization layer is added.

For job-to-App calls, the ingestion helper exchanges the current notebook
credential for a temporary OAuth credential intended for that App's audience.
An SDK credential provider holds it in memory and refreshes it before expiry.
The caller still needs permission to use the App. The API's own managed identity
then reads the source volume; that is separate from the notebook-to-App call.

The existing volume is the explicit mock EDMS source. Setup makes no additional
PDF volume. Every accepted version string resolves to the same existing file,
with mock/latest metadata disclosed in response headers.

## Prepare and search

The ingestion job reads one PDF response at a time. Its transient binary
DataFrame feeds `ai_parse_document`. A new plan starts from the parsed textual
JSON and applies `ai_prep_search` and `ai_extract`. Only derived passages,
metadata, provenance and status are written to Delta.

The text source table enables change data feed. AI Search's managed-embedding
Delta Sync index embeds `chunk_to_embed` and returns `chunk_to_retrieve`. The
index-update task waits for synchronization after preparation. See
[processing](PIPELINE.md) for saved fields, retries and lifecycle limits.

## Genie integration

`<catalog>.<schema>.search_documents` is a UC SQL table-valued function wrapping
`vector_search()` over `document_index`. It uses hybrid keyword/semantic search
and returns content, document IDs, filenames, page ranges, API URLs and mock
version metadata.

The Agent configuration includes all three objects:

| Object | Purpose |
| --- | --- |
| `document_catalog` view | Document inventory: ID, filename, source URL, requested/resolved version, mock-versioning indicator, title and page count. |
| `document_index` AI Search index | Explicit data-source attachment for Genie's query authorization. Unity Catalog exposes the index as a `FOREIGN` table. |
| `search_documents` SQL function | Configured hybrid passage-search route, returning content and source provenance. |

The metadata catalog satisfies Genie's inventory/data-source requirement. The
index must also be attached: omitting it caused a downstream authorization error
inside `vector_search()` in the tested workspace. Adding its existing reference
resolved that error without broadening grants. The index remains an attached
data source; the wrapper guides retrieval and is not a separate security barrier.
Underlying Unity Catalog permissions govern access.

The native Genie Agent is configured to use that function, retrieve evidence,
provide document/page citations and acknowledge insufficient evidence. Genie
manages its own answering model and Q&A flow. There is no custom answering app
or separately deployed judge model.

## Native benchmark configuration

The benchmark file preserves the original 20 questions and references exactly.
The generator adds reference-answer grading notes and SQL queries that return
the same answers, facts, evidence and answerability as fixed rows. These queries
do not retrieve from the index: they are held-out reference fixtures for native
Agent-mode semantic grading, not SQL or result-table matching. All twenty live
benchmark entries include these static references. Both follow-up cases carry
their fixed history explicitly in the request context with unchanged final
question text. See [validation](VALIDATION.md) for the completed pilot and the
status of the full benchmark run.

The native benchmark stack has also reported SQL-column mismatches between
these reference rows and retrieved passages. The intended semantic grading
behavior is under validation; reference-row execution alone does not establish
that automatic grades measure final-answer quality. Three note formulations
were tested without changing the answering agent; none demonstrated improvement
on the two test questions. See [validation](VALIDATION.md).

Run and review benchmarks through the native Genie workflow available in the
workspace. The setup code creates configuration, not a new measured score.
Compare individual outputs with the original results manually; scoring methods
and execution conditions can differ. See [evaluation](EVALUATION.md),
[validation](VALIDATION.md) and [comparison](COMPARISON.md).
