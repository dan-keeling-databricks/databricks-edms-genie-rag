# Check answers with native Genie benchmarks

This deployment uses native Genie benchmarks. The same 20 questions and reference
answers from the original solution are retained; no separate judge model,
evaluation job or external runner is added.

## Identical question set

[`evaluation/benchmark.jsonl`](../evaluation/benchmark.jsonl) has SHA-256:

```text
c4c9644551f4027071bd975e940e04a6f0527434e59dacff49bc7d8a99f5b591
```

It is byte-for-byte identical to the original benchmark: 13 factual questions,
three combining documents, two fixed-history follow-ups and two questions the
corpus cannot answer. The references remain author-derived and await customer
review. They test faithful reading of the sample PDFs, not current product facts.

## How setup configures them

`src/genie_search/configuration.py` builds the native Agent benchmark entries.
Each includes the question, reference answer, required facts, evidence pages and
grading notes. No canonical SQL is fabricated for an open-ended PDF answer:
the SQL answer entries are empty and the evaluation notes carry the references.

The two follow-up tests supply the exact fixed previous turns as explicit request
context alongside the unchanged final question. They are not silently converted
into a new conversation with generated earlier answers. Reference facts, source
quotes and grading notes stay out of the ordinary answering instructions and
search prompts.

`scripts/setup_genie.py` writes a reviewable configuration draft, then creates or
updates the selected Agent when `--apply` is used. Deployment runs that apply step
after the search index exists. Preserve manual Agent edits before intentionally
reapplying generated configuration.

## Run and inspect in Genie

1. Open the Genie URL printed by deployment.
2. Open its native **Benchmarks** area and review the 20 configured questions.
3. Use the Agent/reference-grading workflow supported by your workspace.
4. Inspect generated answers, document/page citations, source links and grading
   explanations, including the two insufficient-evidence cases.

An empty SQL reference is not a meaningful exact-SQL-match target. If the available
UI or API supports only SQL matching, do not present that result as document-answer
accuracy. See [validation](VALIDATION.md) and [comparison](COMPARISON.md) for the
native capabilities actually checked and any resulting scoring limits.

Configuration is not execution: installing 20 benchmarks does not prove that a
scored run completed. New measured results should be reported only after an
actual native benchmark run.

## Compare with the original solution

Use the same questions and review the answers side by side with the original
results. Note changes in retrieved evidence, source/page references, synthesis,
follow-up handling and appropriate abstention. The original repository and its
results are left unchanged.

Native Genie grades and the original implementation's metrics can use different
methods and execution conditions. Identical questions help a manual comparison,
but do not make different scores directly interchangeable. Report the grading
method and available evidence with each result rather than claiming an automatic
like-for-like metric conversion. See [comparison](COMPARISON.md).

## Adapt for the customer

Have subject-matter experts review the reference answers and evidence before
using them as approved truth. Add representative customer questions, keep the
seed/version under source control and intentionally regenerate the native Agent
configuration. Review failures and disagreements, then agree suitable quality and
latency expectations. This reference enables no automatic monitoring schedule
or release gate.
