"""Validate the application's visible storage contract, without cloud calls."""

from types import SimpleNamespace
from unittest.mock import Mock

import pytest
from databricks.sdk.service.sql import StatementState
from databricks.sdk.service.vectorsearch import IndexStatus

from scripts import validate_data
from src.edms_ingestion.processing import CHUNK_SCHEMA
from src.edms_ingestion.runner import STATUS_SCHEMA


def metadata():
    tables = [[name] for name in validate_data.EXPECTED_COLUMNS]
    columns = [[table, name, data_type.split("<")[0], data_type]
               for table, fields in validate_data.EXPECTED_COLUMNS.items()
               for name, data_type in fields.items()]
    return tables, columns, []


def good_report():
    return {
        "storage_policy": {"violations": []}, "source_table": "catalog.edms.document_chunks",
        "data": {"documents": 2, "chunks": 3, "unique_chunks": 3, "invalid_page_references": 0,
                 "invalid_text_rows": 0, "invalid_api_source_rows": 0, "invalid_version_rows": 0,
                 "metadata_error_rows": 0, "invalid_identity_rows": 0},
        "chunks_per_document": {"doc-001": 2, "doc-002": 1},
        "latest_document_statuses": {"doc-001": {"status": "ready", "chunk_count": 2},
                                     "doc-002": {"status": "already_indexed", "chunk_count": None}},
        "index": {"ready": True, "detailed_state": "ONLINE_NO_PENDING_UPDATE",
                  "indexed_row_count": 3, "source_table": "catalog.edms.document_chunks"},
    }


def test_validator_contract_matches_both_actual_writer_schemas():
    def fields(ddl):
        return dict(piece.strip().split(None, 1) for piece in ddl.strip().split(","))
    assert fields(CHUNK_SCHEMA) == validate_data.EXPECTED_COLUMNS["document_chunks"]
    assert fields(STATUS_SCHEMA) == validate_data.EXPECTED_COLUMNS["document_ingestion_status"]
    report = validate_data.storage_policy_report(*metadata())
    assert not report["violations"]
    assert "opaque" in report["limitation"] and "STRING" in report["limitation"]


@pytest.mark.parametrize("table", [
    "bronze_documents", "parsed_documents", "prepared_documents", "raw_pdfs", "evaluation_questions",
])
def test_obsolete_or_raw_document_tables_are_rejected(table):
    tables, columns, volumes = metadata()
    tables.append([table])
    assert f"Unexpected table in dedicated schema: {table}" in validate_data.storage_policy_report(
        tables, columns, volumes)["violations"]


@pytest.mark.parametrize("data_type,full_type", [
    ("BINARY", "BINARY"), ("ARRAY", "ARRAY<BINARY>"), ("STRUCT", "STRUCT<payload:BINARY>"),
])
def test_binary_types_are_detected_including_nested_columns(data_type, full_type):
    tables, columns, volumes = metadata()
    tables.append(["document_index"])
    columns.append(["document_index", "unexpected_payload", data_type, full_type])
    failures = validate_data.storage_policy_report(tables, columns, volumes)["violations"]
    assert any("Binary-capable column" in failure for failure in failures)


def test_extra_encoded_payload_column_is_rejected_even_if_typed_string():
    tables, columns, volumes = metadata()
    columns.append(["document_chunks", "pdf_base64", "STRING", "STRING"])
    assert "Unexpected writable column: document_chunks.pdf_base64" in validate_data.storage_policy_report(
        tables, columns, volumes)["violations"]


def test_only_this_index_pipeline_managed_objects_are_allowed():
    tables, columns, volumes = metadata()
    pipeline = "7ddcab9f-c27e-474b-a37a-7db4ed3b5c10"
    suffix = pipeline.replace("-", "_")
    managed = [f"event_log_{suffix}", f"__{suffix}___online_index_view"]
    tables.extend([[name] for name in managed])
    report = validate_data.storage_policy_report(tables, columns, volumes, pipeline)
    assert not report["violations"]
    assert report["managed_index_objects"] == sorted(managed)
    assert validate_data.storage_policy_report(tables, columns, volumes)["violations"]
    columns.append([managed[0], "payload", "BINARY", "BINARY"])
    assert any("Binary-capable" in x for x in validate_data.storage_policy_report(
        tables, columns, volumes, pipeline)["violations"])


@pytest.mark.parametrize("column", ["content", "chunk_to_retrieve", "pdf_base64", "summary"])
def test_genie_catalogue_is_restricted_to_document_metadata(column):
    tables, columns, volumes = metadata()
    columns.append(["document_catalog", column, "STRING", "STRING"])
    assert f"Unexpected writable column: document_catalog.{column}" in validate_data.storage_policy_report(
        tables, columns, volumes)["violations"]


def test_volume_and_missing_or_changed_columns_fail_visible_schema_audit():
    tables, columns, _ = metadata()
    columns = [row for row in columns if row[1] != "topics"]
    columns[0] = ["document_chunks", "chunk_id", "INT", "INT"]
    failures = validate_data.storage_policy_report(tables, columns, [["new_pdf_landing"]])["violations"]
    assert any("Volume present" in failure for failure in failures)
    assert "Missing expected column: document_chunks.topics" in failures
    assert any("Unexpected column type: document_chunks.chunk_id" in failure for failure in failures)


def test_ready_and_repeat_ingestion_skip_statuses_are_valid_with_correct_data():
    assert validate_data.data_violations(good_report(), expected_documents=2) == []


@pytest.mark.parametrize("field", [
    "invalid_page_references", "invalid_text_rows", "invalid_api_source_rows",
    "invalid_version_rows", "metadata_error_rows", "invalid_identity_rows",
])
def test_bad_chunk_metadata_or_content_is_not_hidden_by_ready_status(field):
    report = good_report()
    report["data"][field] = 1
    assert any(field in failure for failure in validate_data.data_violations(report, 2))


def test_status_id_sets_and_saved_counts_must_match_actual_derived_documents():
    report = good_report()
    report["latest_document_statuses"]["doc-001"]["chunk_count"] = 3
    report["latest_document_statuses"]["wrong-id"] = report["latest_document_statuses"].pop("doc-002")
    failures = validate_data.data_violations(report, 2)
    assert any("status IDs" in failure for failure in failures)
    assert any("Saved ready chunk count" in failure for failure in failures)


def test_duplicate_chunk_ids_wrong_expected_count_and_failed_index_are_rejected():
    report = good_report()
    report["data"]["unique_chunks"] = 2
    report["index"].update({"indexed_row_count": 2, "detailed_state": "ONLINE_PIPELINE_FAILED"})
    failures = validate_data.data_violations(report, 29)
    assert any("29 indexed document IDs" in failure for failure in failures)
    assert any("duplicated" in failure for failure in failures)
    assert any("not healthy" in failure for failure in failures)
    assert any("Index row count" in failure for failure in failures)


def test_read_only_collection_queries_latest_status_and_all_storage_metadata(monkeypatch):
    tables, columns, volumes = metadata()
    queries = []
    replies = iter([tables, columns, volumes, [["3", "3", "2", "0", "0", "0", "0", "0", "0"]],
                    [["doc-001", "2"], ["doc-002", "1"]],
                    [["doc-001", "ready", "2"], ["doc-002", "already_indexed", None]]])

    def run(_, warehouse_id, sql):
        assert warehouse_id == "warehouse"
        queries.append(sql)
        return next(replies)

    monkeypatch.setattr(validate_data, "statement", run)
    workspace = Mock()
    workspace.vector_search_indexes.get_index.return_value = SimpleNamespace(
        status=SimpleNamespace(ready=True, detailed_state=IndexStatus.ONLINE_NO_PENDING_UPDATE, indexed_row_count=3),
        delta_sync_index_spec=SimpleNamespace(source_table="catalog.edms.document_chunks"),
    )
    report = validate_data.validate(workspace, "catalog", "edms", "warehouse", 2)
    assert not report["violations"]
    assert any("information_schema.columns" in sql and "full_data_type" in sql for sql in queries)
    assert any("information_schema.volumes" in sql for sql in queries)
    assert any("row_number()" in sql and "attempted_at DESC" in sql for sql in queries)
    assert any("^[a-f0-9]{64}$" in sql for sql in queries)
    assert all(sql.lstrip().startswith("SELECT") for sql in queries)
    assert not any("bronze_documents" in sql or "parsed_documents" in sql for sql in queries)
    workspace.vector_search_indexes.get_index.assert_called_once_with("catalog.edms.document_index")


def test_invalid_schema_stops_before_reading_missing_data_tables_or_index(monkeypatch):
    calls = Mock(side_effect=[[], [], []])
    monkeypatch.setattr(validate_data, "statement", calls)
    workspace = Mock()
    report = validate_data.validate(workspace, "catalog", "edms", "warehouse")
    assert report["violations"] and calls.call_count == 3
    workspace.vector_search_indexes.get_index.assert_not_called()


@pytest.mark.parametrize("truncated,total_rows", [(True, 1), (False, 2)])
def test_partial_metadata_query_results_do_not_pass_as_a_complete_audit(truncated, total_rows):
    workspace = Mock()
    workspace.statement_execution.execute_statement.return_value = SimpleNamespace(
        status=SimpleNamespace(state=StatementState.SUCCEEDED),
        manifest=SimpleNamespace(truncated=truncated, total_row_count=total_rows),
        result=SimpleNamespace(data_array=[["one row"]]),
    )
    with pytest.raises(RuntimeError, match="partial audit"):
        validate_data.statement(workspace, "warehouse", "SELECT table_name")
