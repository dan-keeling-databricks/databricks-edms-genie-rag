# Databricks notebook source
# MAGIC %md
# MAGIC # Prepare documents fetched from the document API
# MAGIC This notebook lists documents through the API and asks for `version=latest`.
# MAGIC Version selection is explicitly mocked by the API. It holds each response
# MAGIC in memory, calls the same three document AI functions as the original RAG,
# MAGIC and saves only searchable passages and metadata. It never opens the source
# MAGIC volume, creates a landing folder, or writes PDF bytes to a table or file.
# MAGIC
# MAGIC Use a single concurrent run. Repeating the job skips document IDs already
# MAGIC present in the search table. Failed IDs can be retried by rerunning the job.

# COMMAND ----------

import json
import logging
import sys
from pathlib import Path

root = Path(dbutils.widgets.get("source_root"))
sys.path.insert(0, str(root))

# Keep SDK HTTP debug output out of job logs. The notebook-to-App
# exchange keeps credentials only in memory and refreshes them before expiry.
logging.getLogger("databricks.sdk").setLevel(logging.WARNING)

from src.edms_ingestion.auth import app_workspace_client
from src.edms_ingestion.client import DocumentApi
from src.edms_ingestion.processing import DEFAULT_EXTRACTION_SCHEMA
from src.edms_ingestion.runner import run_ingestion

api_base_url = dbutils.widgets.get("api_base_url")
app_name = dbutils.widgets.get("app_name")
catalog = dbutils.widgets.get("catalog")
schema = dbutils.widgets.get("schema")
extraction_schema = dbutils.widgets.get("extraction_schema") or DEFAULT_EXTRACTION_SCHEMA

# COMMAND ----------
# MAGIC %md
# MAGIC ## Call the API and prepare new documents
# MAGIC The in-memory exchange scopes the job's OAuth credential to
# MAGIC this App's OAuth audience. A separate SDK client refreshes that credential
# MAGIC and applies request headers. Credentials are never saved or displayed.
# MAGIC The SDK sends OAuth-authenticated requests to the document App. PDF bytes
# MAGIC appear only in the in-memory API response and the temporary parsing input.
# MAGIC Parser output is converted to text before the final Delta write is built.
# MAGIC No application PDF cache, binary table, checkpoint, or PDF artifact is used.

# COMMAND ----------

summary = run_ingestion(
    spark=spark,
    api=DocumentApi(app_workspace_client(dbutils, app_name), api_base_url),
    catalog=catalog,
    schema=schema,
    extraction_schema=extraction_schema,
)
print(json.dumps(summary, indent=2))
