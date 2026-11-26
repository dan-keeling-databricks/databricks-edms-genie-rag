"""Validate derived search data and the visible UC storage contract.

This checks the application's dedicated schema, not opaque managed-compute
transport buffers, internal spills, other schemas, or the existing source PDFs.
It reads metadata and aggregate counts; it never downloads or writes a PDF.
"""

import argparse
import json
import re
import time

from databricks.sdk import WorkspaceClient
from databricks.sdk.service.sql import Disposition, Format


EXPECTED_COLUMNS = {
    "document_chunks": {
        "chunk_id": "STRING", "document_id": "STRING", "source_path": "STRING",
        "source_url": "STRING", "filename": "STRING", "requested_version": "STRING",
        "resolved_version": "STRING", "versioning": "STRING", "content_sha256": "STRING",
        "file_size_bytes": "BIGINT", "ingested_at": "TIMESTAMP", "chunk_position": "INT",
        "chunk_to_retrieve": "STRING", "chunk_to_embed": "STRING", "page_count": "INT",
        "page_start": "INT", "page_end": "INT", "title": "STRING", "summary": "STRING",
        "topics": "ARRAY<STRING>", "extraction_error": "STRING",
    },
    "document_ingestion_status": {
        "document_id": "STRING", "filename": "STRING", "source_url": "STRING",
        "requested_version": "STRING", "resolved_version": "STRING", "versioning": "STRING",
        "status": "STRING", "chunk_count": "BIGINT", "error_stage": "STRING",
        "error_type": "STRING", "attempted_at": "TIMESTAMP", "elapsed_seconds": "DOUBLE",
    },
    "document_catalog": {
        "document_id": "STRING", "filename": "STRING", "source_url": "STRING",
        "requested_version": "STRING", "resolved_version": "STRING", "versioning": "STRING",
        "title": "STRING", "page_count": "INT",
    },
}
# Genie keeps its benchmarks natively. This schema holds only the two derived
# text/metadata tables, a metadata-only catalogue view, and the search index.
ALLOWED_TABLES = set(EXPECTED_COLUMNS) | {"document_index"}


def statement(workspace, warehouse_id, sql):
    result = workspace.statement_execution.execute_statement(
        warehouse_id=warehouse_id, statement=sql, wait_timeout="30s",
        format=Format.JSON_ARRAY, disposition=Disposition.INLINE,
    )
    deadline = time.monotonic() + 90
    while result.status.state.value in {"PENDING", "RUNNING"} and time.monotonic() < deadline:
        time.sleep(2)
        result = workspace.statement_execution.get_statement(result.statement_id)
    if result.status.state.value != "SUCCEEDED":
        raise RuntimeError(str(result.status.as_dict()))
    if result.manifest and result.manifest.truncated:
        raise RuntimeError("Validation query results were truncated; no partial audit will be accepted")
    rows = (result.result.data_array or []) if result.result else []
    if result.manifest and result.manifest.total_row_count not in {None, len(rows)}:
        raise RuntimeError("Validation query returned only part of its result; no partial audit will be accepted")
    return rows


def storage_policy_report(tables, columns, volumes, index_pipeline_id=None):
    """Inspect visible UC objects and enforce the two application write schemas."""
    names = {row[0] for row in tables}
    volume_names = [row[0] for row in volumes]
    # AI Search creates its own event log and online view in the index schema.
    # Allow only names tied to this index's actual backing pipeline, rather
    # than treating every similarly named table as an approved internal object.
    managed_objects = set()
    if index_pipeline_id and re.fullmatch(r"[a-f0-9-]{36}", index_pipeline_id):
        suffix = index_pipeline_id.replace("-", "_")
        managed_objects = {f"event_log_{suffix}", f"__{suffix}___online_index_view"}
    violations = []
    for name in sorted(names - ALLOWED_TABLES - managed_objects):
        violations.append(f"Unexpected table in dedicated schema: {name}")
    for name in sorted(set(EXPECTED_COLUMNS) - names):
        violations.append(f"Missing derived table: {name}")
    observed = {name: {} for name in EXPECTED_COLUMNS}
    for table, column, data_type, full_data_type in columns:
        full_type = (full_data_type or data_type or "").upper().replace(" ", "")
        if re.search(r"\bBINARY\b", full_type):
            violations.append(f"Binary-capable column: {table}.{column} ({full_type})")
        if table in observed:
            observed[table][column] = full_type
    for table, expected in EXPECTED_COLUMNS.items():
        actual = observed[table]
        for name in sorted(set(expected) - set(actual)):
            violations.append(f"Missing expected column: {table}.{name}")
        for name in sorted(set(actual) - set(expected)):
            violations.append(f"Unexpected writable column: {table}.{name}")
        for name in sorted(set(expected) & set(actual)):
            if expected[name] != actual[name]:
                violations.append(f"Unexpected column type: {table}.{name} ({actual[name]}; expected {expected[name]})")
    for name in volume_names:
        violations.append(f"Volume present in derived-only schema: {name}")
    return {
        "scope": "Visible Unity Catalog tables, column types, and volumes in the dedicated derived schema only",
        "tables": sorted(names), "checked_columns": len(columns), "volumes": sorted(volume_names),
        "managed_index_objects": sorted(names & managed_objects),
        "violations": violations,
        "limitation": "Does not audit opaque managed-compute buffers/spills, other schemas, or prove arbitrary STRING values cannot encode bytes",
    }


def data_violations(report, expected_documents):
    failures = list(report["storage_policy"]["violations"])
    if failures:
        return failures
    counts = report["data"]
    if counts["documents"] != expected_documents:
        failures.append(f"Expected {expected_documents} indexed document IDs, found {counts['documents']}")
    if counts["chunks"] < 1 or counts["chunks"] != counts["unique_chunks"]:
        failures.append("Search chunks are missing or chunk IDs are duplicated/null")
    for key in ("invalid_page_references", "invalid_text_rows", "invalid_api_source_rows",
                "invalid_version_rows", "metadata_error_rows", "invalid_identity_rows"):
        if counts[key]:
            failures.append(f"Derived chunk validation failed: {key}={counts[key]}")
    per_document = report["chunks_per_document"]
    statuses = report["latest_document_statuses"]
    if set(statuses) != set(per_document):
        failures.append("Latest status IDs do not match indexed document IDs")
    for identifier, status in statuses.items():
        if status["status"] not in {"ready", "already_indexed"}:
            failures.append(f"Document needs attention: {identifier} ({status['status']})")
        if status["status"] == "ready" and status["chunk_count"] != per_document.get(identifier):
            failures.append(f"Saved ready chunk count does not match current text rows: {identifier}")
    index = report["index"]
    if not index["ready"] or index["detailed_state"] in {"OFFLINE_FAILED", "ONLINE_PIPELINE_FAILED"}:
        failures.append("Search index is not healthy and queryable")
    if index["indexed_row_count"] != counts["chunks"]:
        failures.append("Index row count does not match the derived chunk table")
    if index["source_table"] != report["source_table"]:
        failures.append("Search index points to a different source table")
    return failures


def validate(workspace, catalog, schema, warehouse_id, expected_documents=29):
    for part in (catalog, schema):
        if not re.fullmatch(r"[A-Za-z0-9_-]+", part):
            raise ValueError("Catalog and schema must be plain Unity Catalog identifiers")
    if expected_documents < 1:
        raise ValueError("expected_documents must be positive")
    prefix = f"`{catalog}`.`{schema}`"
    information = f"`{catalog}`.information_schema"
    tables = statement(workspace, warehouse_id,
                       f"SELECT table_name FROM {information}.tables WHERE table_schema = '{schema}'")
    columns = statement(workspace, warehouse_id, f"""
      SELECT table_name, column_name, data_type, full_data_type
      FROM {information}.columns WHERE table_schema = '{schema}'
    """)
    volumes = statement(workspace, warehouse_id,
                        f"SELECT volume_name FROM {information}.volumes WHERE volume_schema = '{schema}'")
    index_name = f"{catalog}.{schema}.document_index"
    index = workspace.vector_search_indexes.get_index(index_name) if any(
        row[0] == "document_index" for row in tables) else None
    pipeline_id = index.delta_sync_index_spec.pipeline_id if index and index.delta_sync_index_spec else None
    report = {"source_table": f"{catalog}.{schema}.document_chunks",
              "expected_documents": expected_documents,
              "storage_policy": storage_policy_report(tables, columns, volumes, pipeline_id)}
    # Stop at an invalid schema rather than query missing or unexpected tables.
    if report["storage_policy"]["violations"]:
        report["violations"] = report["storage_policy"]["violations"]
        return report
    values = statement(workspace, warehouse_id, f"""
      SELECT count(*) AS chunks, count(DISTINCT chunk_id) AS unique_chunks,
        count(DISTINCT document_id) AS documents,
        count_if(page_start IS NULL OR page_end IS NULL OR page_count IS NULL
                 OR page_start < 1 OR page_end < page_start OR page_end > page_count) AS bad_pages,
        count_if(chunk_to_retrieve IS NULL OR length(trim(chunk_to_retrieve)) = 0
                 OR chunk_to_embed IS NULL OR length(trim(chunk_to_embed)) = 0) AS bad_text,
        count_if(source_path IS NULL OR source_url IS NULL OR source_path <> source_url
                 OR NOT regexp_like(source_url,
                   '^https://[A-Za-z0-9.-]+[.]databricksapps[.]com(:443)?/documents/[A-Za-z0-9._-]+[?]version=latest$')) AS bad_source,
        count_if(requested_version IS NULL OR resolved_version IS NULL OR versioning IS NULL
                 OR requested_version <> 'latest' OR resolved_version <> 'latest' OR versioning <> 'mock') AS bad_version,
        count_if(extraction_error IS NOT NULL OR title IS NULL OR summary IS NULL OR topics IS NULL) AS bad_metadata,
        count_if(document_id IS NULL OR length(trim(document_id)) = 0 OR chunk_position IS NULL
                 OR chunk_position < 0 OR filename IS NULL OR length(trim(filename)) = 0
                 OR content_sha256 IS NULL OR NOT regexp_like(content_sha256, '^[a-f0-9]{{64}}$')
                 OR file_size_bytes IS NULL OR file_size_bytes <= 0 OR file_size_bytes > 100000000) AS bad_identity
      FROM {prefix}.document_chunks
    """)[0]
    keys = ("chunks", "unique_chunks", "documents", "invalid_page_references", "invalid_text_rows",
            "invalid_api_source_rows", "invalid_version_rows", "metadata_error_rows", "invalid_identity_rows")
    report["data"] = {key: int(value or 0) for key, value in zip(keys, values)}
    per_document = statement(workspace, warehouse_id,
                             f"SELECT document_id, count(*) FROM {prefix}.document_chunks GROUP BY document_id")
    report["chunks_per_document"] = {name: int(count) for name, count in per_document}
    statuses = statement(workspace, warehouse_id, f"""
      SELECT document_id, status, chunk_count
      FROM {prefix}.document_ingestion_status
      QUALIFY row_number() OVER (PARTITION BY document_id ORDER BY attempted_at DESC) = 1
    """)
    report["latest_document_statuses"] = {
        name: {"status": status, "chunk_count": int(count) if count is not None else None}
        for name, status, count in statuses
    }
    index = index or workspace.vector_search_indexes.get_index(index_name)
    status = index.status
    detail = status.detailed_state if status else None
    report["index"] = {
        "ready": bool(status and status.ready),
        "detailed_state": detail.value if hasattr(detail, "value") else detail,
        "indexed_row_count": status.indexed_row_count if status else None,
        "source_table": index.delta_sync_index_spec.source_table if index.delta_sync_index_spec else None,
    }
    report["violations"] = data_violations(report, expected_documents)
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("profile", "catalog", "warehouse-id"):
        parser.add_argument(f"--{name}", required=True)
    parser.add_argument("--schema", default="edms_genie_rag")
    parser.add_argument("--expected-documents", type=int, default=29)
    args = parser.parse_args()
    report = validate(WorkspaceClient(profile=args.profile), args.catalog, args.schema,
                      args.warehouse_id, args.expected_documents)
    print(json.dumps(report, indent=2))
    if report["violations"]:
        raise SystemExit("Validation failed; inspect violations in the report above")


if __name__ == "__main__":
    main()
