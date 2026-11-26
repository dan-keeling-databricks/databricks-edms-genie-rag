"""The API streams allowlisted existing bytes without creating a local PDF copy."""

import asyncio
import builtins
import io
from pathlib import Path
from types import SimpleNamespace
from urllib.parse import quote

from databricks.sdk.errors import NotFound, PermissionDenied
from fastapi.testclient import TestClient
import pytest
from starlette.requests import ClientDisconnect

from src.document_api.api import CHUNK_SIZE, ClosingPDFResponse, create_app, volume_path
from src.document_api.manifest import DOCUMENTS


class TrackedStream(io.BytesIO):
    def __init__(self, value):
        super().__init__(value)
        self.read_sizes = []
        self.close_count = 0

    def read(self, size=-1):
        self.read_sizes.append(size)
        return super().read(size)

    def close(self):
        self.close_count += 1
        super().close()


class FakeFiles:
    def __init__(self, data=b"%PDF-1.7\nexisting bytes", error=None):
        self.data, self.error = data, error
        self.paths, self.streams = [], []

    def download(self, file_path):
        self.paths.append(file_path)
        if self.error:
            raise self.error
        stream = TrackedStream(self.data)
        self.streams.append(stream)
        return SimpleNamespace(contents=stream, content_length=len(self.data))


def client_for(files, volume="catalog.schema.pdfs"):
    return TestClient(create_app(lambda: SimpleNamespace(files=files), volume))


def test_manifest_health_and_openapi_need_no_storage_access():
    files = FakeFiles()
    client = client_for(files)
    assert client.get("/health").json() == {"status": "ok"}
    response = client.get("/documents")
    records = response.json()["documents"]
    assert len(records) == 29
    assert len({row["document_id"] for row in records}) == 29
    assert all(DOCUMENTS[row["document_id"]] == row["filename"] for row in records)
    assert all(row["api_path"] == f"/documents/{row['document_id']}" for row in records)
    assert response.headers["cache-control"] == "no-store"
    assert client.get("/openapi.json").status_code == 200
    assert files.paths == []


def test_pdf_is_streamed_in_bounded_chunks_and_closed():
    pdf = b"%PDF-1.7\n" + b"x" * (CHUNK_SIZE * 3)
    files = FakeFiles(pdf)
    response = client_for(files).get("/documents/doc-001")
    assert response.status_code == 200
    assert response.content == pdf
    assert response.headers["content-type"] == "application/pdf"
    assert response.headers["content-length"] == str(len(pdf))
    assert response.headers["cache-control"] == "no-store"
    assert "inline; filename*=" in response.headers["content-disposition"]
    assert files.paths == [f"/Volumes/catalog/schema/pdfs/{DOCUMENTS['doc-001']}"]
    assert files.streams[0].read_sizes == [CHUNK_SIZE] * 5
    assert files.streams[0].closed
    assert files.streams[0].close_count == 1


@pytest.mark.parametrize("version", ["latest", "draft-7", "1", "", "版本一", "\r\nInjected: yes"])
def test_arbitrary_bounded_mock_versions_return_the_same_file_safely(version):
    files = FakeFiles()
    response = client_for(files).get("/documents/doc-017", params={"version": version})
    assert response.status_code == 200
    assert response.content == files.data
    assert response.headers["x-document-versioning"] == "mock"
    assert response.headers["x-document-resolved-version"] == "latest"
    assert response.headers["x-document-requested-version"] == quote(version, safe="")
    assert response.headers["x-document-version-encoding"] == "percent-encoded-utf8"
    assert files.paths[0].endswith("/" + DOCUMENTS["doc-017"])


def test_unbounded_version_is_rejected_before_storage_access():
    files = FakeFiles()
    assert client_for(files).get("/documents/doc-001", params={"version": "x" * 129}).status_code == 422
    assert files.paths == []


@pytest.mark.parametrize("path", ["unknown", "doc-999", "..%2F..%2Fsecret", "%2FVolumes%2Fother", "..%252Fsecret"])
def test_unknown_ids_and_traversal_never_reach_storage(path):
    files = FakeFiles()
    assert client_for(files).get(f"/documents/{path}").status_code == 404
    assert files.paths == []


@pytest.mark.parametrize("error,status", [(NotFound("storage-internal-file-detail"), 404), (PermissionDenied("storage-internal-principal"), 503),
                                         (RuntimeError("upstream unavailable"), 502)])
def test_storage_failures_are_clear_http_errors_without_backend_details(error, status):
    response = client_for(FakeFiles(error=error)).get("/documents/doc-001")
    assert response.status_code == status
    assert str(error) not in response.text


@pytest.mark.parametrize("value", ["catalog.schema.pdfs", "/Volumes/catalog/schema/pdfs", "/Volumes/catalog/schema/pdfs/"])
def test_volume_resource_fqn_and_path_have_the_same_resolution(value):
    assert volume_path(value) == "/Volumes/catalog/schema/pdfs"


@pytest.mark.parametrize("value", ["/tmp/pdfs", "/Volumes/catalog/schema/../pdfs", "catalog.schema", "/Volumes/catalog//pdfs"])
def test_invalid_volume_configuration_is_rejected(value):
    with pytest.raises(ValueError):
        volume_path(value)


def test_client_disconnect_closes_the_sdk_stream():
    stream = TrackedStream(b"%PDF-test")
    response = ClosingPDFResponse(stream)

    async def receive():
        return {"type": "http.disconnect"}

    async def send(message):
        if message["type"] == "http.response.body":
            raise OSError("client disconnected")

    with pytest.raises(ClientDisconnect):
        asyncio.run(response({"type": "http", "asgi": {"spec_version": "2.4"}}, receive, send))
    assert stream.closed


def test_stream_read_error_closes_the_sdk_stream():
    class BrokenStream(TrackedStream):
        def read(self, size=-1):
            raise RuntimeError("upstream read failed")

    stream = BrokenStream(b"%PDF-test")
    response = ClosingPDFResponse(stream)

    async def receive():
        return {"type": "http.disconnect"}

    async def send(message):
        pass

    with pytest.raises(RuntimeError, match="upstream read failed"):
        asyncio.run(response({"type": "http", "asgi": {"spec_version": "2.4"}}, receive, send))
    assert stream.closed


def test_downloading_a_pdf_does_not_write_local_files(monkeypatch):
    client = client_for(FakeFiles())
    original_open = builtins.open

    def read_only_open(file, mode="r", *args, **kwargs):
        assert not any(flag in mode for flag in "wax+"), "PDF request attempted a local write"
        return original_open(file, mode, *args, **kwargs)

    def forbidden(*args, **kwargs):
        raise AssertionError("PDF request attempted a local write")

    with monkeypatch.context() as changes:
        changes.setattr(builtins, "open", read_only_open)
        changes.setattr(io, "open", read_only_open)
        changes.setattr(Path, "write_bytes", forbidden)
        changes.setattr(Path, "write_text", forbidden)
        import tempfile
        changes.setattr(tempfile, "NamedTemporaryFile", forbidden)
        changes.setattr(tempfile, "TemporaryFile", forbidden)
        changes.setattr(tempfile, "SpooledTemporaryFile", forbidden)
        response = client.get("/documents/doc-001")
    assert response.status_code == 200
