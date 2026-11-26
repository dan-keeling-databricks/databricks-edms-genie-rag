# Prepare documents from the API

The `ingest_documents` job runs a serverless processing notebook, then updates
the AI Search index. Its input is an authenticated API response. The fixed
source manifest contains 29 existing PDFs.

## What the job does

1. Call `GET /documents` for the allowlisted IDs and filenames.
2. Skip IDs already present in the derived `document_chunks` table.
3. Request each remaining PDF with `GET /documents/{id}?version=latest`.
4. Read its bytes in memory and check the PDF signature and 100 MB limit.
5. Pass a typed, transient binary DataFrame to `ai_parse_document`.
6. Start a separate plan from the parsed textual JSON. Run `ai_prep_search` for
   passages and `ai_extract` for title, summary and topics.
7. Append that document's text/metadata rows to Delta and record its status.
8. Synchronize the managed-embedding Delta Sync AI Search index.

The application's no-copy boundary is **no application-created durable PDF
copies**: API and ingestion code do not write PDFs, binary/base64 table columns,
raw response artifacts or local PDF caches. Tests can check those explicit code
paths and storage writes. They cannot prove the internal caching, transport or
spill behavior of every managed platform component. Derived text, layout JSON,
metadata, embeddings and excerpts are allowed to be stored; this is not a claim
that document-derived information is transient.

## Saved tables

Both tables live in the deployment's derived-data schema, default `edms_genie_rag`.

| Table | What is saved |
| --- | --- |
| `document_chunks` | Search passages, embedding text, metadata, provenance and content hash. Delta change data feed is enabled. |
| `document_ingestion_status` | Append-only attempts: document ID, outcome, chunk count, timing and safe error stage/type. |

Genie setup also defines `document_catalog`, a metadata-only view over the
prepared documents. It lists document identity, source URL, version fields,
title and page count. Genie attaches this inventory view and the existing
`document_index`, which is required for query authorization and appears in Unity
Catalog as a `FOREIGN` table. The configured passage-search route is the
`search_documents` function; underlying data permissions govern access to the
attached index too.

Useful passage fields:

| Field | Meaning |
| --- | --- |
| `document_id`, `filename` | The API's allowlisted identity and source filename. |
| `chunk_id` | Stable hash of document ID and chunk position for this bootstrap. |
| `chunk_to_embed` | Context-enriched passage used to generate embeddings. |
| `chunk_to_retrieve` | Passage returned for answering and evidence inspection. |
| `page_start`, `page_end` | Physical PDF pages, counting from 1 including the cover. |
| `source_url`, `source_path` | The source API PDF link, including `version=latest`. |
| `requested_version`, `resolved_version`, `versioning` | Explicit mock/latest version provenance. |
| `content_sha256`, `file_size_bytes` | Identity and size metadata; not the PDF bytes. |
| `title`, `summary`, `topics`, `extraction_error` | Extracted metadata and any metadata failure detail. |

AI Search uses `chunk_id` as its primary key and managed embeddings over
`chunk_to_embed`. The UC search function returns the retrievable content and
provenance for Genie. A successful table write alone is not proof that the index
has finished updating; check the index-update task too.

## Status and retries

`ready` means searchable passages and metadata were prepared.
`ready_with_metadata_error` means passages were saved but metadata extraction
reported a problem. `failed` records a safe error stage and class name, rather
than a raw payload or PDF-containing exception. `already_indexed` records an ID
skipped on a later run.

The job permits one run at a time. A document's chunk append is one Delta write.
Rerunning retries IDs without saved chunks and skips IDs already indexed. Inspect
statuses and actual chunks together when diagnosing an interrupted run.

## Deliberate lifecycle limit

This is a one-time/bootstrap pattern for a fixed corpus. It does not refresh
changed versions, replace existing IDs or propagate deletion. Asking for another
API version returns the same mock file and does not trigger ingestion. Do not
change a file behind an indexed ID and expect the index to update automatically.
Production revision and deletion flows are described in [hardening](HARDENING.md).
