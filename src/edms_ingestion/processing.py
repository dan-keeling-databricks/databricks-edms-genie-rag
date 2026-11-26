"""Prepare one API response in memory; return only textual rows and metadata.

PDF bytes are submitted through a typed ephemeral DataFrame, never interpolated
into SQL text, saved as a file/table, cached, or logged as an artifact.
"""

from datetime import datetime, timezone
import hashlib
import json


DEFAULT_EXTRACTION_SCHEMA = json.dumps({
    "title": {"type": "string", "description": "The document title."},
    "summary": {"type": "string", "description": "A brief factual summary of the document in two sentences."},
    "topics": {"type": "array", "items": {"type": "string"},
               "description": "Up to five short subject labels supported by the document."},
})

CHUNK_SCHEMA = """
chunk_id STRING, document_id STRING, source_path STRING, source_url STRING,
filename STRING, requested_version STRING, resolved_version STRING, versioning STRING,
content_sha256 STRING, file_size_bytes BIGINT, ingested_at TIMESTAMP,
chunk_position INT, chunk_to_retrieve STRING, chunk_to_embed STRING, page_count INT,
page_start INT, page_end INT, title STRING, summary STRING, topics ARRAY<STRING>,
extraction_error STRING
"""


class DocumentProcessingError(RuntimeError):
    """A safe stage label; never include service payloads or PDF bytes in errors."""

    def __init__(self, stage):
        self.stage = stage
        super().__init__(f"Document processing failed at stage: {stage}")


def has_error(value):
    return value not in (None, "", "null", "[]", "{}", [], {})


def _string(value):
    return value if isinstance(value, str) else None


def rows_from_results(download, parsed, prepared, extracted, ingested_at=None):
    """Project the same prep-search text and page conventions as the original RAG."""
    if not isinstance(parsed, dict) or has_error(parsed.get("error_status")):
        raise DocumentProcessingError("parse")
    if not isinstance(prepared, dict) or has_error(prepared.get("error_status")):
        raise DocumentProcessingError("prepare_search")
    if not isinstance(extracted, dict):
        extracted = {}
        extraction_error = "Metadata extraction returned no result"
    else:
        value = extracted.get("error_message")
        extraction_error = (
            value if isinstance(value, str) else json.dumps(value, ensure_ascii=False)
        ) if has_error(value) else None
    metadata = extracted.get("response") or {}
    if not isinstance(metadata, dict):
        metadata = {}
    topics = metadata.get("topics")
    if not isinstance(topics, list) or not all(isinstance(topic, str) for topic in topics):
        topics = None
    page_count = len((parsed.get("document") or {}).get("pages") or [])
    document_id = download.document.document_id
    base = {
        "document_id": document_id, "source_path": download.source_url,
        "source_url": download.source_url, "filename": download.document.filename,
        "requested_version": download.requested_version, "resolved_version": download.resolved_version,
        "versioning": download.versioning, "content_sha256": download.content_sha256,
        "file_size_bytes": len(download.content), "ingested_at": ingested_at or datetime.now(timezone.utc),
        "page_count": page_count,
        "title": _string(metadata.get("title")) if metadata.get("title") is not None else download.document.filename,
        "summary": _string(metadata.get("summary")), "topics": topics, "extraction_error": extraction_error,
    }
    rows, positions = [], set()
    for chunk in (prepared.get("document") or {}).get("contents") or []:
        position = chunk.get("chunk_position")
        retrieve, embed = chunk.get("chunk_to_retrieve"), chunk.get("chunk_to_embed")
        if type(position) is not int or not isinstance(retrieve, str) or not retrieve.strip():
            continue
        if not isinstance(embed, str) or not embed.strip():
            continue
        if position in positions:
            raise DocumentProcessingError("duplicate_chunk_position")
        positions.add(position)
        page_numbers = [page["page_id"] + 1 for page in chunk.get("pages") or []
                        if type(page.get("page_id")) is int]
        rows.append({
            **base,
            "chunk_id": hashlib.sha256(f"{document_id}\n{position}".encode()).hexdigest(),
            "chunk_position": position, "chunk_to_retrieve": retrieve, "chunk_to_embed": embed,
            "page_start": min(page_numbers) if page_numbers else None,
            "page_end": max(page_numbers) if page_numbers else None,
        })
    if not rows:
        raise DocumentProcessingError("no_searchable_chunks")
    return rows


def prepare_document(spark, download, extraction_schema=DEFAULT_EXTRACTION_SCHEMA):
    """Execute each AI function once and materialize only textual results locally."""
    from pyspark.sql import functions as F

    json.loads(extraction_schema)
    # This is the only DataFrame that contains PDF bytes. It has no persistence
    # or write operation. The one action returns the parser's textual JSON only.
    try:
        parsed_result = (
            spark.createDataFrame([(download.content,)], "content BINARY")
            .select(F.expr("CAST(ai_parse_document(content, map('version', '2.0')) AS STRING)").alias("parsed_json"))
            .collect()[0]["parsed_json"]
        )
        parsed = json.loads(parsed_result) if parsed_result else None
        if not isinstance(parsed, dict) or has_error(parsed.get("error_status")):
            raise DocumentProcessingError("parse")
    except DocumentProcessingError:
        raise
    except Exception:
        raise DocumentProcessingError("parse") from None

    # Start a new plan containing only the extracted text/layout JSON. The raw
    # binary DataFrame is not an ancestor of any final Delta write.
    try:
        result = (
            spark.createDataFrame([(parsed_result,)], "parsed_json STRING")
            .withColumn("parsed", F.expr("parse_json(parsed_json)"))
            .select(
                F.expr("CAST(ai_prep_search(parsed, map('version', '2.0')) AS STRING)").alias("prepared_json"),
                F.call_function("ai_extract", F.col("parsed"), F.lit(extraction_schema),
                                F.create_map(F.lit("version"), F.lit("2.0")))
                .cast("string").alias("extracted_json"),
            ).collect()[0]
        )
        prepared = json.loads(result["prepared_json"]) if result["prepared_json"] else None
        extracted = json.loads(result["extracted_json"]) if result["extracted_json"] else None
        return rows_from_results(download, parsed, prepared, extracted)
    except DocumentProcessingError:
        raise
    except Exception:
        raise DocumentProcessingError("prepare_search_or_extract") from None
