"""Databricks Apps entry point for the read-only mock EDMS document API."""

from src.document_api.api import create_app

app = create_app()
