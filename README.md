# Ask questions of documents through Genie

This reference answers questions about PDFs from a document API, without making
a new landing copy of those PDFs. **Databricks Genie is the question-and-answer
interface.** A small FastAPI app serves the documents.

The API stands in for an electronic document management system (EDMS). Its fixed
manifest links to 29 existing PDFs in
`/Volumes/classic_stable_dankeeling/agentic_rag/source_documents`. This existing
source is the explicit mock-EDMS exception; setup creates no new PDF volume.

**Start with the [deployment quickstart](docs/QUICKSTART.md).**

## How it works

1. **Read the API.** List document IDs, then stream each PDF from its existing
   location using the app's managed Databricks identity.
2. **Prepare useful text.** A notebook reads one PDF response in memory.
   `ai_parse_document` reads the pages, `ai_prep_search` prepares search passages,
   and `ai_extract` captures a title, summary and topics.
3. **Save the search material.** Delta tables store derived text, metadata and
   processing status. Their change data feed tracks saved text changes.
4. **Build AI Search.** A managed-embedding Delta Sync index makes passages
   searchable by meaning and keywords.
5. **Connect Genie.** A Unity Catalog SQL table-valued function wraps
   `vector_search()`. The native Genie Agent uses it to retrieve evidence and
   answer with document/page citations and source API links. Genie also attaches
   the metadata-only `document_catalog` view for inventory and `document_index`
   for query authorization. The function is the configured passage-search route;
   underlying data permissions still apply.
6. **Check answers in Genie.** The same 20 benchmark questions and reference
   grading notes are configured in the Agent's native benchmark area. The generator
   also supplies fixed reference-answer rows. Native assessment has flagged
   SQL-column differences, so these grades need review before being interpreted
   as semantic answer accuracy. See [evaluation](docs/EVALUATION.md).

A **table-valued function** is a named SQL function returning rows: here, matching
passages and their source details. **RAG** means finding evidence before asking
a model to answer.

Both connections are authenticated: the processing notebook uses temporary,
App-specific credentials held in memory to call the API, and the API uses its
own managed identity to read the existing volume. See
[configuration](docs/CONFIGURATION.md) for the OAuth exchange.

## Deliberately simple

- Document IDs and filenames are hard-coded in
  [the manifest](src/document_api/manifest.py). The existing source-volume path
  has a default and an optional override.
- Versioning is a mock: `version=latest`, `version=1` and any other accepted
  version string return the same file. Response headers disclose that behavior.
- The API has no upload, refresh, deletion, local PDF cache or chatbot. Databricks
  Apps handles sign-in and access to the shared API.
- Genie manages its own answering model and native benchmarks. The deployment
  needs no separate judge model, custom comparison agent or evaluation service.

## Deploy your copy

After completing the [quickstart prerequisites](docs/QUICKSTART.md#before-you-start):

```bash
python scripts/deploy.py --profile YOUR_PROFILE --catalog YOUR_CATALOG --warehouse-id YOUR_WAREHOUSE_ID
```

Setup creates the API, derived-data schema and search endpoint; processes the
PDFs; builds the index; creates the UC search function; and configures Genie with
20 native benchmark questions. It prints the API and Genie links. The original
repository, deployment and results remain untouched.

The sample path is intentionally specific to this mock corpus. For another
workspace, choose an accessible existing source with the same filenames or adapt
the small API/manifest to your own document system. See
[configuration](docs/CONFIGURATION.md).

## Read and adapt

| Guide | What it explains |
| --- | --- |
| [Quickstart](docs/QUICKSTART.md) | Deployment, your first Genie question and native benchmarks. |
| [Architecture](docs/ARCHITECTURE.md) | API, processing, AI Search function and native Genie Agent. |
| [Document processing](docs/PIPELINE.md) | Transient data, saved tables and retries. |
| [Configuration](docs/CONFIGURATION.md) | Workspace settings, fixed manifest and deployment variables. |
| [Evaluation](docs/EVALUATION.md) | Identical benchmark questions, reference grading and manual comparison. |
| [Operations](docs/OPERATIONS.md) | Reruns, permissions, troubleshooting and cleanup. |
| [Hardening](docs/HARDENING.md) | Production access control, document lifecycle and reliability work. |
| [Validation](docs/VALIDATION.md) | Checks actually performed and their limits. |
| [Comparison](docs/COMPARISON.md) | Observed capabilities and results, including scoring differences. |

Reference answers were derived from sample PDFs and still need customer review.
Benchmark configuration alone is not a measured score. All authorized readers
share the collection; production document-level permissions remain follow-on work.
