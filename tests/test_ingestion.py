"""Document API transport, provenance, retry behavior, and text-only write schemas.

These unit tests check application behavior; they cannot establish how managed
Spark infrastructure handles its internal transport buffers or memory spills.
"""

from copy import deepcopy
import hashlib
from io import BytesIO
from pathlib import Path
import sys
from types import ModuleType, SimpleNamespace
from unittest.mock import Mock

import pytest

from src.edms_ingestion.client import Document, DocumentApi, DownloadedDocument
from src.edms_ingestion.processing import (
    CHUNK_SCHEMA, DocumentProcessingError, rows_from_results,
)
from src.edms_ingestion.runner import run_ingestion, table_name


BASE_URL = "https://edms-document-api-123.azure.databricksapps.com"


def download(identifier="doc-001"):
    return DownloadedDocument(
        document=Document(identifier, "example.pdf"),
        source_url=BASE_URL + f"/documents/{identifier}?version=latest",
        requested_version="latest", resolved_version="latest", versioning="mock",
        content=b"%PDF-1.7\nexample bytes stay in memory",
    )


def results():
    return (
        {"document": {"pages": [{"id": 0}, {"id": 1}, {"id": 2}]}, "error_status": []},
        {"document": {"contents": [{
            "chunk_position": 0, "chunk_to_retrieve": "  Original source text.\n",
            "chunk_to_embed": "Document: Example\n  Original source text.\n",
            "pages": [{"page_id": 0}, {"page_id": 2}],
        }]}, "error_status": {}},
        {"response": {"title": "Example", "summary": "A short summary.", "topics": ["topic"]},
         "error_message": None},
    )


def test_manifest_and_pdf_use_authenticated_sdk_requests_not_manifest_urls():
    client = Mock()
    body = BytesIO(download().content)
    client.do.side_effect = [
        {"documents": [{"document_id": "doc-001", "filename": "example.pdf",
                        "api_path": "https://untrusted.invalid/not-followed"}]},
        {"contents": body, "Content-Type": "application/pdf",
         "X-Document-Resolved-Version": "latest", "X-Document-Versioning": "mock"},
    ]
    api = DocumentApi(SimpleNamespace(api_client=client), BASE_URL)
    item = api.download_latest(api.list_documents()[0])
    assert item.content == download().content and body.closed
    assert item.requested_version == item.resolved_version == "latest"
    assert item.versioning == "mock" and item.source_url.endswith("?version=latest")
    call = client.do.call_args_list[-1].kwargs
    assert call["url"] == BASE_URL + "/documents/doc-001"
    assert call["query"] == {"version": "latest"} and call["raw"] is True
    assert call["headers"] == {"Accept": "application/pdf"}


@pytest.mark.parametrize("url", [
    "http://example.databricksapps.com", "https://untrusted.invalid",
    "https://example.databricksapps.com/unexpected", "https://user@example.databricksapps.com",
])
def test_api_authentication_destination_is_constrained(url):
    with pytest.raises(ValueError, match="HTTPS root"):
        DocumentApi(SimpleNamespace(api_client=Mock()), url)


def test_duplicate_manifest_ids_are_rejected_before_download():
    row = {"document_id": "doc-001", "filename": "example.pdf"}
    client = Mock()
    client.do.return_value = {"documents": [row, row]}
    with pytest.raises(ValueError, match="duplicate"):
        DocumentApi(SimpleNamespace(api_client=client), BASE_URL).list_documents()
    assert client.do.call_count == 1


@pytest.mark.parametrize("change", [
    {"Content-Type": "text/html"}, {"X-Document-Versioning": "real"},
    {"X-Document-Resolved-Version": "1"},
])
def test_pdf_response_contract_failures_close_stream_without_printing_payload(change):
    stream = BytesIO(download().content)
    client = Mock()
    client.do.return_value = {
        "contents": stream, "Content-Type": "application/pdf",
        "X-Document-Resolved-Version": "latest", "X-Document-Versioning": "mock", **change,
    }
    with pytest.raises(ValueError) as failure:
        DocumentApi(SimpleNamespace(api_client=client), BASE_URL).download_latest(Document("doc-001", "example.pdf"))
    assert stream.closed
    assert "example bytes" not in str(failure.value)


def test_download_object_repr_does_not_include_pdf_bytes():
    assert "example bytes" not in repr(download())
    assert download().content_sha256 == hashlib.sha256(download().content).hexdigest()


def test_download_read_is_bounded_and_rejects_oversized_response(monkeypatch):
    from src.edms_ingestion import client as api_client

    monkeypatch.setattr(api_client, "MAX_PDF_BYTES", 10)
    stream = Mock()
    stream.read.return_value = b"%PDF-" + b"x" * 6
    client = Mock()
    client.do.return_value = {"contents": stream, "Content-Type": "application/pdf"}
    with pytest.raises(ValueError, match="100 MB"):
        DocumentApi(SimpleNamespace(api_client=client), BASE_URL).download_latest(Document("doc-001", "example.pdf"))
    stream.read.assert_called_once_with(11)
    stream.close.assert_called_once()


def test_each_ai_stage_runs_once_and_preparation_starts_from_text_not_binary(monkeypatch):
    import json
    from src.edms_ingestion.processing import prepare_document

    functions = ModuleType("pyspark.sql.functions")
    sql_module = ModuleType("pyspark.sql")
    sql_module.functions = functions
    spark_module = ModuleType("pyspark")
    spark_module.sql = sql_module
    monkeypatch.setitem(sys.modules, "pyspark", spark_module)
    monkeypatch.setitem(sys.modules, "pyspark.sql", sql_module)
    expressions = []

    class Column:
        def alias(self, _):
            return self

        def cast(self, _):
            return self

    def expression(value):
        expressions.append(value)
        return Column()

    functions.expr = expression
    for name in ("col", "lit", "create_map", "call_function"):
        setattr(functions, name, lambda *args: expression(args))
    parsed, prepared, extracted = results()
    outputs = iter([
        [{"parsed_json": json.dumps(parsed)}],
        [{"prepared_json": json.dumps(prepared), "extracted_json": json.dumps(extracted)}],
    ])
    inputs, actions = [], []

    class Frame:
        def select(self, *_):
            return self

        def withColumn(self, *_):
            return self

        def collect(self):
            actions.append("collect")
            return next(outputs)

    def create(rows, schema):
        inputs.append((rows, schema))
        return Frame()

    rows = prepare_document(SimpleNamespace(createDataFrame=create), download())
    assert actions == ["collect", "collect"]
    assert inputs[0] == ([(download().content,)], "content BINARY")
    assert inputs[1] == ([(json.dumps(parsed),)], "parsed_json STRING")
    assert rows[0]["chunk_to_retrieve"] == prepared["document"]["contents"][0]["chunk_to_retrieve"]
    assert any("ai_parse_document" in str(value) for value in expressions)
    assert any("ai_prep_search" in str(value) for value in expressions)
    assert any("ai_extract" in str(value) for value in expressions)


def test_prepared_text_and_physical_page_provenance_match_original_conventions():
    parsed, prepared, extracted = results()
    row = rows_from_results(download(), parsed, prepared, extracted)[0]
    assert row["chunk_to_retrieve"] == prepared["document"]["contents"][0]["chunk_to_retrieve"]
    assert row["chunk_to_embed"] == prepared["document"]["contents"][0]["chunk_to_embed"]
    assert (row["page_start"], row["page_end"], row["page_count"]) == (1, 3, 3)
    assert row["source_path"] == row["source_url"] == download().source_url
    assert row["requested_version"] == row["resolved_version"] == "latest"
    assert row["versioning"] == "mock" and row["topics"] == ["topic"]
    assert not any(isinstance(value, (bytes, bytearray)) for value in row.values())
    assert "BINARY" not in CHUNK_SCHEMA.upper()


def test_chunk_identity_is_stable_and_separates_documents():
    one = rows_from_results(download(), *results())[0]["chunk_id"]
    assert one == rows_from_results(download(), *results())[0]["chunk_id"]
    assert one != rows_from_results(download("doc-002"), *results())[0]["chunk_id"]


def test_missing_page_provenance_is_not_invented():
    parsed, prepared, extracted = results()
    prepared["document"]["contents"][0]["pages"] = []
    row = rows_from_results(download(), parsed, prepared, extracted)[0]
    assert row["page_start"] is None and row["page_end"] is None


def test_metadata_failure_keeps_searchable_text_and_reports_safe_details():
    parsed, prepared, _ = results()
    row = rows_from_results(download(), parsed, prepared, {"error_message": "Metadata unavailable"})[0]
    assert row["title"] == "example.pdf"
    assert row["chunk_to_retrieve"].strip() and row["extraction_error"] == "Metadata unavailable"


@pytest.mark.parametrize("stage", ["parse", "prepare_search"])
def test_partial_document_ai_errors_block_all_chunks(stage):
    parsed, prepared, extracted = results()
    (parsed if stage == "parse" else prepared)["error_status"] = [{"error_message": "One page failed"}]
    with pytest.raises(DocumentProcessingError) as failure:
        rows_from_results(download(), parsed, prepared, extracted)
    assert failure.value.stage == stage
    assert "One page failed" not in str(failure.value)


def test_duplicate_positions_do_not_create_duplicate_search_keys():
    parsed, prepared, extracted = results()
    prepared["document"]["contents"] *= 2
    with pytest.raises(DocumentProcessingError, match="duplicate_chunk_position"):
        rows_from_results(download(), parsed, prepared, extracted)


class FakeSpark:
    def __init__(self, existing=()):
        self.existing = existing
        self.writes = []
        self.statements = []

    def sql(self, statement):
        self.statements.append(statement)

    def table(self, _):
        return SimpleNamespace(select=lambda _: SimpleNamespace(distinct=lambda: SimpleNamespace(
            collect=lambda: [{"document_id": value} for value in self.existing])))

    def createDataFrame(self, rows, schema):
        def save(table):
            self.writes.append({"table": table, "schema": schema, "rows": deepcopy(rows)})
        writer = SimpleNamespace(mode=lambda _: SimpleNamespace(saveAsTable=save))
        return SimpleNamespace(write=writer)


def test_single_document_append_and_retry_skip_use_only_textual_output():
    spark = FakeSpark(existing=("doc-001",))
    api = Mock()
    api.list_documents.return_value = [Document("doc-001", "example.pdf"), Document("doc-002", "example.pdf")]
    api.download_latest.return_value = download("doc-002")
    processor = Mock(side_effect=lambda _, item, __: rows_from_results(item, *results()))
    result = run_ingestion(spark, api, "catalog", "schema", processor=processor)
    api.download_latest.assert_called_once_with(Document("doc-002", "example.pdf"))
    assert result["skipped_documents"] == result["indexed_documents"] == result["appended_chunks"] == 1
    writes = [write for write in spark.writes if write["table"].endswith("`document_chunks`")]
    assert len(writes) == 1 and len(writes[0]["rows"]) == 1
    for write in spark.writes:
        assert "BINARY" not in write["schema"].upper()
        assert not any(isinstance(value, (bytes, bytearray)) for row in write["rows"] for value in row.values())
    assert any("delta.enableChangeDataFeed" in statement for statement in spark.statements)


def test_processing_exception_message_and_payload_do_not_enter_status_log(capsys):
    spark, api = FakeSpark(), Mock()
    api.list_documents.return_value = [Document("doc-001", "example.pdf")]
    api.download_latest.return_value = download()
    processor = Mock(side_effect=ValueError("Sensitive payload %PDF-example"))
    with pytest.raises(RuntimeError, match="1 document"):
        run_ingestion(spark, api, "catalog", "schema", processor=processor)
    assert len(spark.writes) == 1
    saved = spark.writes[0]["rows"][0]
    assert saved["status"] == "failed" and saved["error_type"] == "ValueError"
    assert saved["error_stage"] == "prepare_document"
    assert "Sensitive payload" not in repr(saved) + capsys.readouterr().out


def test_catalog_names_are_quoted_without_changing_customer_identifiers():
    assert table_name("my-catalog", "schema", "table") == "`my-catalog`.`schema`.`table`"
    assert table_name("odd`catalog", "schema", "table").startswith("`odd``catalog`")


def test_job_notebook_uses_refreshing_sdk_oauth_for_app_requests(monkeypatch, capsys):
    import logging
    from src.edms_ingestion import auth, client, runner

    root = Path(__file__).resolve().parents[1]
    parameters = {"source_root": str(root), "api_base_url": BASE_URL,
                  "app_name": "edms-document-api", "catalog": "catalog",
                  "schema": "edms", "extraction_schema": ""}
    workspace = Mock()
    workspace_client = Mock(return_value=workspace)
    api = Mock()
    api_factory = Mock(return_value=api)
    ingest = Mock(return_value={"indexed_documents": 1})
    monkeypatch.setattr(auth, "app_workspace_client", workspace_client)
    monkeypatch.setattr(client, "DocumentApi", api_factory)
    monkeypatch.setattr(runner, "run_ingestion", ingest)
    monkeypatch.setattr(logging.getLogger("databricks.sdk"), "setLevel", Mock())
    monkeypatch.setattr(sys, "path", list(sys.path))
    spark = object()
    namespace = {"spark": spark, "dbutils": SimpleNamespace(widgets=SimpleNamespace(get=parameters.__getitem__))}
    source = root / "notebooks" / "ingest_documents.py"
    exec(compile(source.read_text(), str(source), "exec"), namespace)
    workspace_client.assert_called_once_with(namespace["dbutils"], "edms-document-api")
    api_factory.assert_called_once_with(workspace, BASE_URL)
    assert ingest.call_args.kwargs["spark"] is spark and ingest.call_args.kwargs["api"] is api
    assert '"indexed_documents": 1' in capsys.readouterr().out
