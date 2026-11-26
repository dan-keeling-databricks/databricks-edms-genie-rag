# What to add before production

Choose production controls for the customer's source system, users and decisions.
The following are follow-on work, not features of this simple reference.

## Source integration and access

Replace the fixed serving adapter with the real EDMS API and managed
authentication. Restrict source URLs and document IDs. Keep credentials and PDF
bodies out of code and logs.

The sample has a shared corpus protected by Databricks API/App and Genie access.
If readers should see different documents, enforce authorization during download,
retrieval and answering. Hiding a PDF link does not prevent its contents entering
an answer. Test denial cases across users and document groups.

Genie attaches the metadata catalog and the search index as data sources. The
search wrapper is the configured retrieval route, not an authorization barrier
around that index. Apply production data restrictions to the underlying index
and source data as well as the function and Genie access.

Use dedicated identities and minimal permissions for ingestion, serving and
operations. Define retention, redaction, deletion and regional-processing policies
for derived text, embeddings and native conversation/benchmark records.

## Document lifecycle

Every API version resolves to the same mock file. A real integration needs stable
business IDs, revision identifiers, checksums, effective dates and an explicit
searchable-version policy. Add change detection, idempotent refresh and deletion
propagation across text tables and indexes. Do not treat a different request
string as proof of a different document version.

## Reliability and capacity

Add bounded retries, alerts, quarantine and recovery procedures. Test corrupt
files, scanned/large PDFs, API throttling, partial model-service outages,
interrupted jobs and index-update failures. Measure realistic document throughput,
latency, memory and concurrent user behavior.

Processing currently handles one document at a time. Select production batching
and concurrency from measurements. Monitor API compute, document AI calls,
embeddings, search, warehouse and Genie charges. A 29-file demonstration is not
a capacity guarantee for a larger customer corpus.

## Answer quality

Have experts review the native benchmark references and important customer
questions. Include ambiguous and conflicting documents, tables, follow-ups,
missing-evidence cases and malicious instructions inside PDFs. Inspect whether
cited pages support claims, not merely whether the page numbers exist.

Preserve the question/reference version, source hashes, search configuration,
Agent configuration and code revision when comparing results. Genie's managed
answering behavior and native grading can change over time. Review individual
outputs and grading explanations before setting release criteria.

The sample does not enable automatic production monitoring or a release gate.
Agree sampling, human review, incident ownership and live-service checks before
broadening access. Reference-answer grading is not available automatically for
every arbitrary live question.

## Deployment and ownership

Use separate development/test/production resources, reviewed deployment changes,
scoped identities, dependency checks and rollback procedures. Track beta-feature
requirements such as `ai_prep_search`. Assign owners for source errors,
permissions, benchmark review, upgrades and incidents. Exercise recovery and
cleanup while leaving the existing source system intact.
