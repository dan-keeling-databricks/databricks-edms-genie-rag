"""Read existing PDFs through the SDK; never upload, cache, or write PDF bytes."""

from collections.abc import Callable
import os
from typing import Annotated
from urllib.parse import quote

import anyio
from databricks.sdk import WorkspaceClient
from databricks.sdk.errors import NotFound, PermissionDenied
from fastapi import FastAPI, HTTPException, Query
from fastapi.responses import JSONResponse, StreamingResponse
from starlette.concurrency import run_in_threadpool

from .manifest import DOCUMENTS

DEFAULT_VOLUME = "/Volumes/classic_stable_dankeeling/agentic_rag/source_documents"
CHUNK_SIZE = 64 * 1024
MAX_VERSION_LENGTH = 128


def volume_path(value: str) -> str:
    """Accept the path or the FQN injected by a Databricks Apps volume resource."""
    value = value.rstrip("/")
    if not value.startswith("/Volumes/") and len(value.split(".")) == 3:
        value = "/Volumes/" + value.replace(".", "/")
    parts = value.split("/")
    if len(parts) != 5 or parts[:2] != ["", "Volumes"] or any(
        part in {"", ".", ".."} for part in parts[2:]
    ):
        raise ValueError("SOURCE_VOLUME must be /Volumes/catalog/schema/volume or catalog.schema.volume.")
    return value


def pdf_chunks(contents):
    while chunk := contents.read(CHUNK_SIZE):
        yield chunk


class ClosingPDFResponse(StreamingResponse):
    """Close the upstream SDK stream on success, read failure, or disconnect."""

    def __init__(self, contents, **kwargs):
        self.contents = contents
        super().__init__(pdf_chunks(contents), media_type="application/pdf", **kwargs)

    async def __call__(self, scope, receive, send):
        try:
            await super().__call__(scope, receive, send)
        finally:
            with anyio.CancelScope(shield=True):
                await run_in_threadpool(self.contents.close)


def create_app(workspace_factory: Callable = WorkspaceClient, source_volume: str | None = None):
    """Platform authentication supplies app identity; the corpus is shared."""
    source = volume_path(source_volume or os.getenv("SOURCE_VOLUME", DEFAULT_VOLUME))
    app = FastAPI(
        title="Mock EDMS document API",
        description=("Read-only links to 29 existing PDFs. Versioning is a mock: every version "
                     "request resolves to the same existing file. Databricks Apps controls access."),
        version="1.0.0",
    )

    @app.get("/health")
    def health():
        return {"status": "ok"}

    @app.get("/documents", summary="List the fixed document manifest")
    def documents():
        return JSONResponse({
            "documents": [
                {"document_id": key, "filename": filename,
                 "api_path": f"/documents/{key}", "version": "latest"}
                for key, filename in DOCUMENTS.items()
            ],
            "versioning": "mock",
            "resolved_version": "latest",
        }, headers={"Cache-Control": "no-store"})

    @app.get(
        "/documents/{document_id}",
        summary="Stream a PDF; all mock versions return the same file",
        response_class=StreamingResponse,
        responses={200: {"content": {"application/pdf": {}}},
                   404: {"description": "Unknown document or missing source file"}},
    )
    def document(document_id: str, version: Annotated[str, Query(max_length=MAX_VERSION_LENGTH)] = "latest"):
        filename = DOCUMENTS.get(document_id)
        if filename is None:
            raise HTTPException(status_code=404, detail="Unknown document ID.")
        try:
            download = workspace_factory().files.download(f"{source}/{filename}")
        except NotFound as error:
            raise HTTPException(status_code=404, detail="The allowlisted source PDF is missing.") from error
        except PermissionDenied as error:
            raise HTTPException(status_code=503, detail="The app cannot read its configured source volume.") from error
        except Exception as error:
            raise HTTPException(status_code=502, detail="The source PDF could not be downloaded.") from error
        if download.contents is None:
            raise HTTPException(status_code=502, detail="The source did not return a PDF stream.")
        headers = {
            "Cache-Control": "no-store",
            "Content-Disposition": f"inline; filename*=UTF-8''{quote(filename, safe='')}",
            "X-Document-Versioning": "mock",
            "X-Document-Requested-Version": quote(version, safe=""),
            "X-Document-Resolved-Version": "latest",
            "X-Document-Version-Encoding": "percent-encoded-utf8",
        }
        if download.content_length is not None:
            headers["Content-Length"] = str(download.content_length)
        return ClosingPDFResponse(download.contents, headers=headers)

    return app
