"""Prepare a governed search function and native Genie Agent; apply after review.

By default this writes a local review draft only. ``--apply`` executes the SQL
function DDL and creates/updates the explicitly selected Genie Agent.
"""

import argparse
import json
from pathlib import Path
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from src.genie_search.configuration import (
    benchmark_identity, build_space, document_catalog_sql, load_benchmark, search_function_sql,
)


def execute_sql(workspace, warehouse_id, sql, timeout_seconds=180):
    response = workspace.statement_execution.execute_statement(
        warehouse_id=warehouse_id, statement=sql, wait_timeout="30s"
    )
    deadline = time.monotonic() + timeout_seconds
    while str(response.status.state.value) in {"PENDING", "RUNNING"}:
        if time.monotonic() >= deadline:
            raise TimeoutError(f"SQL statement is still running: {response.statement_id}")
        time.sleep(1)
        response = workspace.statement_execution.get_statement(response.statement_id)
    if response.status.state.value != "SUCCEEDED":
        raise RuntimeError(f"SQL function setup failed: {response.status.error}")
    return response


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ["profile", "catalog", "schema", "warehouse-id"]:
        parser.add_argument(f"--{name}", required=True)
    parser.add_argument("--title", default="EDMS PDF search")
    parser.add_argument("--space-id", help="Explicit existing Agent to update; otherwise reuse this project's saved ID.")
    parser.add_argument("--benchmark", default=str(ROOT / "evaluation/benchmark.jsonl"))
    parser.add_argument("--state-file", default=str(ROOT / ".local/genie-state.json"))
    parser.add_argument("--apply", action="store_true", help="Apply the reviewed function and Agent configuration.")
    args = parser.parse_args(argv)
    records = load_benchmark(args.benchmark)
    if len(records) != 20 or len({row["id"] for row in records}) != 20:
        raise ValueError("The native Genie benchmark requires the original twenty distinct questions.")
    state_file = Path(args.state_file)
    state_file.parent.mkdir(parents=True, exist_ok=True)
    draft = build_space(args.catalog, args.schema, records)
    sql = search_function_sql(args.catalog, args.schema, num_results=6)
    catalog_sql = document_catalog_sql(args.catalog, args.schema)
    identity = benchmark_identity(args.benchmark, records)
    draft_file = state_file.with_name("genie-draft.json")
    sql_file = state_file.with_name("search_documents.sql")
    catalog_sql_file = state_file.with_name("document_catalog.sql")
    draft_file.write_text(json.dumps(draft, indent=2, ensure_ascii=False))
    sql_file.write_text(sql)
    catalog_sql_file.write_text(catalog_sql)
    print(json.dumps({"draft": str(draft_file), "function_sql": str(sql_file),
                      "metadata_view_sql": str(catalog_sql_file),
                      "applied": False, **identity}, indent=2), flush=True)
    if not args.apply:
        return

    from databricks.sdk import WorkspaceClient
    workspace = WorkspaceClient(profile=args.profile)
    # Do not apply a function against a partially deployed source schema.
    table = workspace.tables.get(f"{args.catalog}.{args.schema}.document_chunks")
    required = {"chunk_id", "document_id", "chunk_to_retrieve", "filename", "page_start", "page_end",
                "source_path", "source_url", "requested_version", "resolved_version", "versioning", "title", "page_count"}
    missing = required - {column.name for column in table.columns}
    if missing:
        raise ValueError(f"The document chunk table is missing required fields: {sorted(missing)}")
    execute_sql(workspace, args.warehouse_id, sql)
    execute_sql(workspace, args.warehouse_id, catalog_sql)
    existing = json.loads(state_file.read_text()) if state_file.exists() else {}
    space_id = args.space_id or existing.get("space_id")
    description = (
        "Search and explain PDF document content through a governed Unity Catalog AI Search function. "
        "Cite filenames, physical pages and document API links; mock EDMS version metadata is labelled."
    )
    if space_id:
        current = workspace.genie.get_space(space_id, include_serialized_space=True)
        result = workspace.genie.update_space(
            space_id, warehouse_id=args.warehouse_id, title=args.title, description=description,
            serialized_space=json.dumps(draft, ensure_ascii=False), etag=current.etag,
        )
    else:
        # Genie requires an attached data source. Attach the metadata-only view;
        # passage content remains available through the search function.
        result = workspace.genie.create_space(
            warehouse_id=args.warehouse_id, title=args.title, description=description,
            serialized_space=json.dumps(draft, ensure_ascii=False),
        )
    space_id = result.space_id or space_id
    if not space_id:
        raise RuntimeError("Genie did not return the created Agent ID.")
    state = {"space_id": space_id,
             "url": f"{workspace.config.host.rstrip('/')}/genie/rooms/{space_id}",
             "catalog": args.catalog, "schema": args.schema, "warehouse_id": args.warehouse_id,
             "function_name": f"{args.catalog}.{args.schema}.search_documents",
             "metadata_view": f"{args.catalog}.{args.schema}.document_catalog",
             **identity,
             "native_benchmark_mode": "Agent-mode reference SQL and notes; SQL-shape checks can affect grades, so review final answers."}
    state_file.write_text(json.dumps(state, indent=2))
    print(json.dumps(state, indent=2), flush=True)


if __name__ == "__main__":
    main()
