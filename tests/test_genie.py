"""Native Genie configuration and benchmarks, without live model calls."""

import hashlib
import json
from pathlib import Path

import pytest

from src.genie_search.configuration import (
    CATALOG_COLUMNS, benchmark_identity, build_space, document_catalog_sql,
    load_benchmark, question_parts, search_function_sql, sql_string_literal, static_reference_sql,
)


BENCHMARK = Path(__file__).resolve().parents[1] / "evaluation/benchmark.jsonl"


def test_original_twenty_question_seed_is_byte_identical():
    assert hashlib.sha256(BENCHMARK.read_bytes()).hexdigest() == "c4c9644551f4027071bd975e940e04a6f0527434e59dacff49bc7d8a99f5b591"
    assert len(load_benchmark(BENCHMARK)) == 20


def test_function_uses_bounded_hybrid_search_with_source_metadata():
    ddl = search_function_sql("customer-catalog", "docs")
    assert "`customer-catalog`.`docs`.`search_documents`" in ddl
    assert "query_type => 'HYBRID', num_results => 6" in ddl
    assert "results.chunk_to_retrieve AS content" in ddl
    assert "evidence_json" not in ddl
    for field in ["source_url", "requested_version", "resolved_version", "versioning"]:
        assert field in ddl
    with pytest.raises(ValueError):
        search_function_sql("c", "s", num_results=101)


def test_agent_attaches_catalogue_and_index_dependency_with_held_out_benchmarks():
    rows = load_benchmark(BENCHMARK)
    space = build_space("c", "s", rows)
    sources = space["data_sources"]["tables"]
    assert len(sources) == 2
    assert sources[0]["identifier"] == "c.s.document_catalog"
    assert "no passage text" in sources[0]["description"][0].lower()
    columns = sources[0]["column_configs"]
    assert [column["column_name"] for column in columns] == sorted(CATALOG_COLUMNS)
    assert all(column["description"] for column in columns)
    assert sources[1]["identifier"] == "c.s.document_index"
    assert "search_documents function" in sources[1]["description"][0]
    assert not any(source["identifier"] == "c.s.document_chunks" for source in sources)
    assert space["instructions"]["sql_functions"][0]["identifier"] == "c.s.search_documents"
    instructions = json.dumps(space["instructions"])
    for row in rows:
        assert row["expectations"]["expected_response"] not in instructions
    native = {item["question"][-1]: item for item in space["benchmarks"]["questions"]}
    assert len(native) == 20
    for row in rows:
        item = native[row["inputs"]["query"]]
        assert item["answer"] == [{"format": "SQL", "content": [static_reference_sql(row["expectations"])]}]
        assert row["expectations"]["expected_response"] in item["evaluation_note"][0]
        if row["inputs"].get("history"):
            assert len(item["question"]) == 2
            for turn in row["inputs"]["history"]:
                assert turn["content"] in item["question"][0]
        else:
            assert item["question"] == [row["inputs"]["query"]]
    assert space == build_space("c", "s", rows)


def test_catalog_view_has_an_explicit_metadata_only_projection():
    ddl = document_catalog_sql("customer-catalog", "docs")
    assert "CREATE OR REPLACE VIEW `customer-catalog`.`docs`.`document_catalog`" in ddl
    assert "FROM `customer-catalog`.`docs`.`document_chunks` AS chunks" in ddl
    projection = ddl.split("AS SELECT DISTINCT ", 1)[1].split("\nFROM", 1)[0]
    assert projection.split(", ") == [f"chunks.`{name}`" for name in CATALOG_COLUMNS]
    assert set(CATALOG_COLUMNS) == {"document_id", "filename", "source_url", "requested_version",
                                    "resolved_version", "versioning", "title", "page_count"}
    assert not any(name in ddl for name in ["chunk_to_retrieve", "chunk_to_embed", "summary", "topics", "BINARY"])


def test_history_is_not_regenerated_or_mixed_with_reference_answers():
    history = [{"role": "user", "content": "Earlier question"},
               {"role": "assistant", "content": "The fixed earlier answer"}]
    parts = question_parts("And what next?", history)
    assert parts[-1] == "And what next?"
    assert "ASSISTANT: The fixed earlier answer" in parts[0]



def test_benchmark_identity_preserves_original_question_ids():
    rows = load_benchmark(BENCHMARK)
    identity = benchmark_identity(BENCHMARK, rows)
    space = build_space("c", "s", rows)
    assert identity["benchmark_sha256"] == hashlib.sha256(BENCHMARK.read_bytes()).hexdigest()
    assert set(identity["question_ids"]) == {row["id"] for row in rows}
    assert set(identity["question_ids"].values()) == {item["id"] for item in space["benchmarks"]["questions"]}
    assert "experiment_id" not in identity


def test_static_reference_is_the_original_answer_without_live_retrieval():
    expected = {
        "expected_response": "The customer's path is C:\\PDFs\\latest.\nUse the original answer.",
        "expected_facts": ["Don't invent facts", "Unicode café"],
        "evidence": [{"filename": "author's guide.pdf", "pages": [2, 3]}],
        "answerable": False,
    }
    sql = static_reference_sql(expected)
    assert sql.startswith("SELECT 'The customer\\'s path is C:\\\\PDFs\\\\latest.\n")
    assert "       FALSE AS answerable" in sql
    assert sql_string_literal(json.dumps(expected["expected_facts"], ensure_ascii=False)) + " AS expected_facts" in sql
    assert sql_string_literal(json.dumps(expected["evidence"], ensure_ascii=False)) + " AS evidence" in sql
    assert "FROM " not in sql and "vector_search" not in sql and "SELECT 1" not in sql


def test_all_twenty_references_are_constant_rows_with_original_answerability():
    for record in load_benchmark(BENCHMARK):
        sql = static_reference_sql(record["expectations"])
        assert "FROM " not in sql and "vector_search" not in sql and "document_index" not in sql
        expected_boolean = "TRUE" if record["expectations"]["answerable"] else "FALSE"
        assert sql.endswith(f"{expected_boolean} AS answerable")
