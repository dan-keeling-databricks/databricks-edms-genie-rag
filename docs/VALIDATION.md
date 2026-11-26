# Validation record

Validated on **26 November 2026** in Azure Classic Stable using the existing
29-PDF mock EDMS source. The original solution was left unchanged.

## Live results

| Check | Observed result |
| --- | --- |
| Document API | Authenticated manifest returned all 29 allowlisted documents. The serverless job fetched PDFs through the API. |
| Mock versions | Requests for `latest`, `1` and `2099` returned the same 827,237-byte PDF for `doc-017`, with identical SHA-256 hashes, `application/pdf`, mock/latest headers and `Cache-Control: no-store`. Responses were hashed in memory. |
| Processing | The serverless ingestion job completed successfully: 29 documents, 447 unique passages, no failed document statuses or metadata errors. |
| Corpus identity | All 29 stored document hashes matched the original solution's document metadata. No PDF bytes were selected for this comparison. |
| Passage data | No invalid text, identity, physical page ranges, source API URLs or mock-version fields were found. |
| AI Search | Final fresh synchronization completed; index was healthy and queryable with 447 rows, matching the source table. |
| UC search function | `search_documents` returned six matching passages with filenames, page ranges and API source links. |
| Native Genie Agent | Agent mode called `search_documents` and returned a document answer containing filename/page citations and source PDF API links. |
| Native benchmarks | All 20 question texts, reference notes and fixed follow-up histories were verified after reading the saved Agent configuration back from Genie. |

The successful [ingestion run](https://adb-7405617409436848.8.azuredatabricks.net/jobs/739377540567587/runs/474350266829335)
processed the full corpus and performed the final index update. Open the
[Genie Agent](https://adb-7405617409436848.8.azuredatabricks.net/genie/rooms/01f1e9840c8c1d42826f22acadfd0e9d)
to ask questions and inspect its configured benchmarks.

The live Q&A check demonstrates retrieval and a cited response; it is not a
formal assessment of every generated claim. The references remain author-derived
and need customer review.

## Native benchmark assessment

The first native Agent-mode run completed all twenty questions on 26 November
2026: **13 Good and 7 Needs review**. Its run ID is
`01f1e990c4dd11c5839f8be8ea37f1d1`. All seven review results included
`EMPTY_GOOD_SQL`. Six also included judge concerns such as incomplete output or
instruction compliance. These results establish neither seven incorrect answers
nor a fully resolved accuracy score.

Reference notes alone were insufficient for an unambiguous automatic assessment
of every question. A candidate format now returns each existing reference
answer, facts, evidence and answerability as one static SQL row. All twenty
queries executed successfully on the workspace warehouse and returned the
original reference content exactly. The source benchmark file is unchanged.
These queries do not retrieve from the index or derive ground truth from the
agent being tested.

The Auto Loader file-tracking question (`q07`) was tested first in a native
Agent-mode pilot launched through the workspace UI. Run
`01f1e994b8a21501a329a110b982500b` completed with **1 Good, 0 Needs review** and
no `EMPTY_GOOD_SQL` warning. Its reference SQL also executed successfully.

All twenty live benchmark entries now include static reference SQL. After the
update, the saved SQL was read back from Genie and executed on the warehouse:
all answers, facts, evidence and answerability values matched the original
benchmark exactly. Questions, fixed histories and runtime instructions were
preserved. The original evaluation run and its assessments are unchanged.

The following full Agent-mode run, `01f1e995845316ca970bd2968d3ac3ac`, completed
with **11 Good and 9 Bad**. Every Bad result included `RESULT_MISSING_COLUMNS`
alongside a judge concern. For example, the LLM-definition question retrieved
passages with twelve source/content columns, while the SQL reference returned
four grading-reference columns. Its final narrative contained a definition, but
the assessment still carried the schema-mismatch reason. The single passing
pilot did not establish that the method reliably assessed semantic equivalence.
Do not interpret this run as a validated 55% semantic accuracy result, or assume
that every Bad result is a false positive: unsupported additions and citation
quality also need review.

## Controlled grading-note trial

Run `01f1e997cae5175bb33dabe5974c5e47` completed three alternative evaluation-note
formulations on the LLM-definition and open-source-hosting questions. It contained
the twenty unchanged original entries plus six temporary copies. Copies retained
the original question and SQL answer; only the evaluation-note preamble changed.
Runtime instructions and the source benchmark file remained unchanged.

The formulations emphasize final text (A), distinguish the two output contracts
(B), or prescribe fact-and-evidence assessment steps (C). They retain the
original reference facts, citations and abstention requirements.

| Question | Original notes | A | B | C |
| --- | --- | --- | --- | --- |
| LLM definition | Good | Good | Good | Bad |
| Self-hosting and fine-tuning benefits | Bad | Bad | Bad | Bad |

Every Bad result in this table still included `RESULT_MISSING_COLUMNS` and a
judge concern about instruction compliance or business logic. A and B did not
outperform the same-run controls; C performed worse. Every final narrative in
these eight cases was different, so the trial cannot isolate note-only effects.
Several narratives also added broad claims about proprietary customization,
ownership or costs that need evidence review. Core-fact coverage does not prove
that the entire answer is grounded, and not every Bad label can be attributed
solely to SQL shape.

The unchanged original twenty entries received 13 Good and 7 Bad in this run.
The six diagnostic entries received 2 Good and 4 Bad, and are excluded from the
original benchmark denominator. The aggregate 26-entry result is not a semantic
accuracy measure. **No alternative note was adopted.** All six temporary copies
were removed after inspection, and the twenty original questions, SQL answers,
grading notes and runtime instructions were verified unchanged.

The public evaluation API supports Chat-mode creation; this native Agent-mode
trial was launched through the workspace UI.

## Saved-data checks

The [storage validator](../scripts/validate_data.py) checked visible objects,
column types, aggregate data quality, processing statuses and index counts in
`classic_stable_dankeeling.edms_genie_rag`.

The schema contains the two application text/metadata tables, the metadata-only
`document_catalog` view and the AI Search index. AI Search also creates its own
pipeline event log and online index view. The validator recognizes only the
internal names belonging to this index's actual backing pipeline and continues
to check visible column types. It found no binary-capable columns or volumes.

Genie attaches the index explicitly for query authorization, alongside the
metadata catalogue and search function. Without the index attachment, the same
user's function call worked directly in SQL but received HTTP 403 through Genie.
Adding the existing index as a source resolved that error without broadening
Unity Catalog grants. The SQL wrapper is a configured retrieval interface;
it is not an independent security boundary.

## Authentication and local checks

Notebook-to-App calls use the App-audience OAuth exchange in
[auth.py](../src/edms_ingestion/auth.py). A workspace SDK client reads the App's
OAuth client ID; a separate client applies credentials kept and refreshed in
memory. The caller still needs App access. The App's own managed identity reads
the existing source volume. Credentials are not saved or logged by this code.

**112 local tests passed**, covering API streaming/cleanup and versions,
API-only ingestion and textual writes, authentication/refresh/error handling,
Genie configuration and benchmark separation, visible storage validation, and
initial index provisioning followed by a fresh sync, and static-reference SQL
encoding. Authentication unit tests
use invented credentials and mocked responses; live job success separately
verifies the notebook-to-App flow. Strict bundle validation also passed.

## Limits

Checks cover application code and visible durable resources in the dedicated
schema. They cannot certify retention inside opaque platform transport buffers,
internal spill mechanisms or service infrastructure. The existing volume remains
the mock EDMS source; no additional durable PDF copy is written by this
application. Production contractual assurances require platform-level review.
