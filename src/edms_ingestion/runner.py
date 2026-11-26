"""Single-writer bootstrap ingestion; final Delta appends contain no PDF bytes."""

from datetime import datetime, timezone
import json
import time

from .processing import CHUNK_SCHEMA, DEFAULT_EXTRACTION_SCHEMA, DocumentProcessingError, prepare_document


STATUS_SCHEMA = """
document_id STRING, filename STRING, source_url STRING, requested_version STRING,
resolved_version STRING, versioning STRING, status STRING, chunk_count BIGINT,
error_stage STRING, error_type STRING, attempted_at TIMESTAMP, elapsed_seconds DOUBLE
"""


def table_name(catalog, schema, table):
    parts = (catalog, schema, table)
    if any(not isinstance(part, str) or not part for part in parts):
        raise ValueError("Catalog, schema, and table names must be nonempty")
    return ".".join("`" + part.replace("`", "``") + "`" for part in parts)


def initialize_tables(spark, catalog, schema):
    chunks = table_name(catalog, schema, "document_chunks")
    statuses = table_name(catalog, schema, "document_ingestion_status")
    spark.sql(f"CREATE TABLE IF NOT EXISTS {chunks} ({CHUNK_SCHEMA}) USING DELTA "
              "TBLPROPERTIES ('delta.enableChangeDataFeed' = 'true')")
    spark.sql(f"CREATE TABLE IF NOT EXISTS {statuses} ({STATUS_SCHEMA}) USING DELTA")
    return chunks, statuses


def run_ingestion(spark, api, catalog, schema, extraction_schema=DEFAULT_EXTRACTION_SCHEMA,
                  processor=prepare_document):
    """Call the API for each new ID and atomically append one document's text.

    Run with max_concurrent_runs=1. Existing document IDs are skipped; revision
    refresh, updates, and deletion are deliberately outside this bootstrap.
    Status history is append-only and holds metadata rather than PDF payloads.
    """
    json.loads(extraction_schema)
    chunk_table, status_table = initialize_tables(spark, catalog, schema)
    existing = {row["document_id"] for row in spark.table(chunk_table).select("document_id").distinct().collect()}
    documents = api.list_documents()
    summary = {"manifest_documents": len(documents), "indexed_documents": 0,
               "skipped_documents": 0, "failed_documents": 0, "appended_chunks": 0}
    for document in documents:
        start = time.monotonic()
        status = {
            "document_id": document.document_id, "filename": document.filename,
            "source_url": None, "requested_version": "latest", "resolved_version": None,
            "versioning": "mock", "status": "already_indexed", "chunk_count": None,
            "error_stage": None, "error_type": None, "attempted_at": datetime.now(timezone.utc),
        }
        download = None
        stage = "download"
        try:
            if document.document_id in existing:
                summary["skipped_documents"] += 1
            else:
                download = api.download_latest(document)
                status.update({"source_url": download.source_url,
                               "resolved_version": download.resolved_version,
                               "versioning": download.versioning})
                stage = "prepare_document"
                rows = processor(spark, download, extraction_schema)
                stage = "append_chunks"
                # Only textual passages and metadata cross this write boundary.
                # A failed transaction cannot leave half a document indexed.
                spark.createDataFrame(rows, CHUNK_SCHEMA).write.mode("append").saveAsTable(chunk_table)
                existing.add(document.document_id)
                summary["indexed_documents"] += 1
                summary["appended_chunks"] += len(rows)
                status.update({"status": "ready_with_metadata_error" if any(
                    row["extraction_error"] for row in rows) else "ready", "chunk_count": len(rows)})
        except Exception as error:
            summary["failed_documents"] += 1
            # Exception text and tracebacks may contain HTTP/body/plan details.
            # Persist only an allowlisted stage and the exception's class name.
            status.update({"status": "failed", "error_stage": error.stage if isinstance(
                error, DocumentProcessingError) else stage,
                           "error_type": type(error).__name__})
        finally:
            download = None
        status["elapsed_seconds"] = time.monotonic() - start
        spark.createDataFrame([status], STATUS_SCHEMA).write.mode("append").saveAsTable(status_table)
        print(f"Document {document.document_id}: {status['status']}", flush=True)
    if summary["failed_documents"]:
        raise RuntimeError(
            f"{summary['failed_documents']} document(s) failed; inspect document_ingestion_status "
            "for safe stage/type metadata, then rerun to retry IDs not yet indexed."
        ) from None
    return summary
