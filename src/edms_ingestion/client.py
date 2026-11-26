"""Authenticated document API access without handling an OAuth token directly."""

from dataclasses import dataclass, field
import hashlib
import re
from urllib.parse import quote, urlencode, urlsplit


MAX_PDF_BYTES = 100_000_000


@dataclass(frozen=True)
class Document:
    document_id: str
    filename: str


@dataclass(frozen=True)
class DownloadedDocument:
    document: Document
    source_url: str
    requested_version: str
    resolved_version: str
    versioning: str
    # Prevent accidental object logging from printing the downloaded PDF.
    content: bytes = field(repr=False)

    @property
    def content_sha256(self):
        return hashlib.sha256(self.content).hexdigest()


class DocumentApi:
    def __init__(self, workspace, api_base_url):
        parsed = urlsplit(api_base_url)
        if (
            parsed.scheme != "https" or not parsed.hostname
            or not parsed.hostname.endswith(".databricksapps.com")
            or parsed.username or parsed.password or parsed.query or parsed.fragment
            or parsed.path not in {"", "/"} or parsed.port not in {None, 443}
        ):
            raise ValueError("api_base_url must be the HTTPS root URL of a Databricks App")
        self.base_url = api_base_url.rstrip("/")
        self.client = workspace.api_client

    def list_documents(self):
        payload = self.client.do(
            method="GET", url=self.base_url + "/documents", headers={"Accept": "application/json"},
        )
        if not isinstance(payload, dict) or not isinstance(payload.get("documents"), list):
            raise ValueError("The document API returned an invalid manifest")
        documents = []
        seen = set()
        for item in payload["documents"]:
            identifier, filename = item.get("document_id"), item.get("filename")
            if not isinstance(identifier, str) or not re.fullmatch(r"[A-Za-z0-9._-]+", identifier):
                raise ValueError("The document manifest contains an invalid document ID")
            if identifier in seen:
                raise ValueError("The document manifest contains duplicate document IDs")
            if not isinstance(filename, str) or not filename.lower().endswith(".pdf"):
                raise ValueError("The document manifest contains an invalid PDF filename")
            seen.add(identifier)
            documents.append(Document(identifier, filename))
        return documents

    def download_latest(self, document):
        # Construct our own same-origin path: manifest URLs are never followed.
        url = self.base_url + "/documents/" + quote(document.document_id, safe="")
        response = self.client.do(
            method="GET", url=url, query={"version": "latest"}, raw=True,
            headers={"Accept": "application/pdf"},
            response_headers=["Content-Type", "X-Document-Resolved-Version", "X-Document-Versioning"],
        )
        stream = response["contents"]
        try:
            content_type = (response.get("Content-Type") or "").split(";", 1)[0].strip().lower()
            if content_type != "application/pdf":
                raise ValueError("The document API did not return application/pdf")
            content = stream.read(MAX_PDF_BYTES + 1)
        finally:
            stream.close()
        if not content.startswith(b"%PDF-"):
            raise ValueError("The document API returned content without a PDF signature")
        if len(content) > MAX_PDF_BYTES:
            raise ValueError("The document exceeds the 100 MB parsing limit")
        resolved_version = response.get("X-Document-Resolved-Version")
        versioning = response.get("X-Document-Versioning")
        if resolved_version != "latest" or versioning != "mock":
            raise ValueError("The document API must report its mock/latest version contract")
        return DownloadedDocument(
            document=document, source_url=url + "?" + urlencode({"version": "latest"}),
            requested_version="latest", resolved_version=resolved_version, versioning=versioning,
            content=content,
        )
