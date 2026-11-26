"""Deploy the API, ingest its PDFs, and configure AI Search and Genie.

The existing source volume is read-only. This script never downloads PDF bytes,
creates a source volume, uploads PDFs, or modifies the original solution.
"""

import argparse
import json
from pathlib import Path
import subprocess
import sys

from databricks.sdk import WorkspaceClient
from databricks.sdk.service.catalog import PermissionsChange, Privilege

ROOT = Path(__file__).resolve().parents[1]
OVERRIDES = ROOT / ".databricks/bundle/demo/variable-overrides.json"


def cli(profile, *arguments, capture=False):
    result = subprocess.run(
        ["databricks", *arguments, "--profile", profile], cwd=ROOT,
        text=True, stdout=subprocess.PIPE if capture else None, check=True,
    )
    return result.stdout if capture else None


def save_variables(changes):
    OVERRIDES.parent.mkdir(parents=True, exist_ok=True)
    previous = json.loads(OVERRIDES.read_text()) if OVERRIDES.exists() else {}
    OVERRIDES.write_text(json.dumps(previous | changes, indent=2) + "\n")


def grant(workspace, kind, name, principal, privileges):
    workspace.grants.update(
        securable_type=kind, full_name=name,
        changes=[PermissionsChange(principal=principal, add=privileges)],
    )


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--profile", required=True)
    parser.add_argument("--catalog", required=True)
    parser.add_argument("--warehouse-id", required=True)
    parser.add_argument("--schema", default="edms_genie_rag")
    parser.add_argument("--app-name", default="edms-document-api")
    parser.add_argument("--search-endpoint", default="edms-genie-rag-search")
    parser.add_argument("--source-volume", default="classic_stable_dankeeling.agentic_rag.source_documents")
    args = parser.parse_args()
    if len(args.source_volume.split(".")) != 3:
        parser.error("--source-volume must be catalog.schema.volume")
    workspace = WorkspaceClient(profile=args.profile)
    print(f"Deploying EDMS Genie reference into {workspace.config.host}, {args.catalog}.{args.schema}", flush=True)
    # Capability checks do not read or copy any source PDF.
    workspace.volumes.read(args.source_volume)
    preview = workspace.workspace_settings_v2.get_public_workspace_setting("ai_prep_search")
    if not preview.effective_boolean_val or not preview.effective_boolean_val.value:
        raise RuntimeError("Enable AI Prep Search in workspace Settings > Previews before deploying.")
    save_variables({
        "catalog": args.catalog, "schema": args.schema, "warehouse_id": args.warehouse_id,
        "app_name": args.app_name, "search_endpoint": args.search_endpoint,
        "source_volume": args.source_volume,
    })
    cli(args.profile, "bundle", "validate", "--strict", "-t", "demo")
    cli(args.profile, "bundle", "deploy", "-t", "demo", "--auto-approve")

    app = workspace.apps.get(args.app_name)
    principal = app.service_principal_client_id
    source_catalog, source_schema, _ = args.source_volume.split(".")
    # The API needs only the mock EDMS source, never the derived search tables.
    grant(workspace, "catalog", source_catalog, principal, [Privilege.USE_CATALOG])
    grant(workspace, "schema", f"{source_catalog}.{source_schema}", principal, [Privilege.USE_SCHEMA])
    grant(workspace, "volume", args.source_volume, principal, [Privilege.READ_VOLUME])
    cli(args.profile, "bundle", "run", "document_api", "-t", "demo")
    api_url = workspace.apps.get(args.app_name).url.rstrip("/")
    # Validate the App's real authenticated API before starting document AI work.
    sys.path.insert(0, str(ROOT))
    from src.edms_ingestion.client import DocumentApi
    manifest = DocumentApi(workspace, api_url).list_documents()
    if not manifest:
        raise RuntimeError("The document API returned an empty manifest.")
    print(f"Authenticated document API returned {len(manifest)} documents.", flush=True)
    save_variables({"api_base_url": api_url})
    cli(args.profile, "bundle", "deploy", "-t", "demo", "--auto-approve")
    cli(args.profile, "bundle", "run", "ingest_documents", "-t", "demo")

    # The UC function can be defined after its Delta Sync index exists.
    state_path = ROOT / ".local/genie-state.json"
    genie_args = [
        sys.executable, str(ROOT / "scripts/setup_genie.py"),
        "--profile", args.profile, "--catalog", args.catalog, "--schema", args.schema,
        "--warehouse-id", args.warehouse_id, "--apply",
    ]
    if state_path.exists():
        genie_args += ["--space-id", json.loads(state_path.read_text())["space_id"]]
    subprocess.run(genie_args, cwd=ROOT, check=True)
    state = json.loads(state_path.read_text())
    summary = json.loads(cli(args.profile, "bundle", "summary", "-t", "demo", "--output", "json", capture=True))
    destination = ROOT / ".local/deployment.json"
    destination.parent.mkdir(exist_ok=True)
    destination.write_text(json.dumps(summary, indent=2) + "\n")
    print(f"Document API: {api_url}\nGenie agent: {state['url']}", flush=True)
    print("The identical 20-question benchmark is attached. Open the Genie agent to run its native benchmarks.", flush=True)


if __name__ == "__main__":
    main()
