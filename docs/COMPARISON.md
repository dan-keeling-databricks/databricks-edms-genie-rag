# Compare the document answers

The Genie agent contains the same twenty benchmark questions and reference
answers as the original custom agent. The portable source is
[evaluation/benchmark.jsonl](../evaluation/benchmark.jsonl), unchanged byte for
byte. Its SHA-256 is
`c4c9644551f4027071bd975e940e04a6f0527434e59dacff49bc7d8a99f5b591`.

The two follow-up questions include the original fixed conversation history as
request context before the unchanged final question. Previous assistant turns
are not regenerated. Reference answers, facts and evidence pages are held-out
Genie grading notes and static SQL reference rows, not runtime instructions or
examples.

Open **Benchmarks** in the Genie agent and use Agent-mode assessment. Document
questions do not have a single canonical passage-search SQL result. The generator
therefore encodes each existing reference answer, facts, evidence and answerability
as a fixed SQL result row. It does not search the index to create ground truth.
The original reference grading guidance remains in the evaluation notes.
This deployment uses Genie's native evaluation facilities; there is no external
evaluation service or separately configured grading model.

This format is for semantic assessment in **Agent mode**, not Chat-mode SQL or
result-table matching. A one-question pilot was assessed Good, but the following
full run returned 11 Good and 9 Bad, with `RESULT_MISSING_COLUMNS` on every Bad
result. This is evidence that SQL-result comparison can contaminate assessment
of the final narrative. It is not a validated 55% semantic accuracy score.

A controlled grading-note trial has completed. Its unchanged original twenty
entries received 13 Good and 7 Bad; six temporary copies tested three note
formulations on two questions with the same SQL references. A and B matched
the baseline on those two questions, while C performed worse. All eight final
narratives differed, so a causal note-only improvement was not established.
No alternative was adopted, and the temporary copies have been removed.

The original twenty controls changed ratings across runs despite unchanged
notes. This variation, ongoing SQL-shape flags and some questionable additional
claims in generated answers prevent a clean semantic-accuracy comparison.
Inspect actual facts and citations before interpreting an aggregate score.

For each question, inspect the actual search-function calls, retrieved passages,
answer, source pages and native assessment. Finding a reference page does not
ensure the passage includes every relevant diagram label, and a plausible answer
may still omit requested facts.

The [original custom agent's recorded benchmark](https://github.com/dan-keeling-databricks/databricks-agentic-rag/blob/main/docs/BASELINE.md)
completed twenty questions with 85% assessed correctness. Its scoring method is
different from native Genie assessment. Compare the individual answers and
retrieval evidence rather than treating the two headline percentages as
interchangeable. Reprocessing with AI functions can also change text or chunk
boundaries even when PDFs and function settings match.

Reference answers remain author-derived and await customer review. Twenty
questions over three source PDFs are a starting point, not a quality guarantee
for the customer's whole collection.
