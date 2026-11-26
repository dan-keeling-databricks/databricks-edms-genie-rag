"""Exercise the notebook-to-App OAuth exchange with invented credentials and no network."""

from types import SimpleNamespace
from unittest.mock import Mock

import pytest
import requests

from src.edms_ingestion import auth


def setup(monkeypatch, responses):
    runtime = SimpleNamespace(
        apps=SimpleNamespace(get=Mock(return_value=SimpleNamespace(oauth2_app_client_id="test-app-audience"))),
        config=SimpleNamespace(host="https://test-workspace.azuredatabricks.net/"),
    )
    read_credential = Mock(side_effect=["invented-internal-one", "invented-internal-two"])
    context = SimpleNamespace(apiToken=lambda: SimpleNamespace(get=read_credential))
    runtime_utils = SimpleNamespace(notebook=lambda: SimpleNamespace(getContext=lambda: context))
    dbutils = SimpleNamespace(notebook=SimpleNamespace(entry_point=SimpleNamespace(getDbutils=lambda: runtime_utils)))
    clients = []

    def client_factory(**kwargs):
        # Invoke the public SDK credential-strategy contract; capture no real credentials.
        provider = kwargs["credentials_provider"](SimpleNamespace(
            host=kwargs["host"], group_id=None, auth_type="notebook-app-oauth"))
        child = SimpleNamespace(authorize=provider)
        clients.append((child, kwargs))
        return child

    monkeypatch.setattr(auth, "WorkspaceClient", client_factory)
    post = Mock(side_effect=responses)
    monkeypatch.setattr(auth.requests, "post", post)
    clock = [100.0]
    monkeypatch.setattr(auth.time, "monotonic", lambda: clock[0])
    client = auth.app_workspace_client(dbutils, "document-api", workspace=runtime)
    return client, runtime, read_credential, post, clock, clients


def response(token="invented-app-one", lifetime=120, status=200, **fields):
    return SimpleNamespace(
        status_code=status, json=Mock(return_value={"access_token": token, "expires_in": lifetime,
                                                  "token_type": "Bearer", **fields}), close=Mock(),
    )


def test_exchange_uses_app_audience_and_keeps_workspace_client_separate(monkeypatch, capsys):
    reply = response()
    client, runtime, read, post, _, clients = setup(monkeypatch, [reply])
    assert client.authorize() == {"Authorization": "Bearer invented-app-one"}
    runtime.apps.get.assert_called_once_with("document-api")
    read.assert_called_once_with()
    request = post.call_args.kwargs
    assert post.call_args.args == ("https://test-workspace.azuredatabricks.net/oidc/v1/token",)
    assert request["data"] == {
        "grant_type": "urn:ietf:params:oauth:grant-type:token-exchange",
        "subject_token": "invented-internal-one",
        "subject_token_type": "urn:databricks:params:oauth:token-type:personal-access-token",
        "requested_token_type": "urn:ietf:params:oauth:token-type:access_token",
        "scope": "all-apis", "audience": "test-app-audience",
    }
    assert request["timeout"] == (10, 30) and request["allow_redirects"] is False
    assert clients[0][1]["debug_headers"] is False
    assert client is not runtime
    reply.close.assert_called_once_with()
    assert capsys.readouterr().out == ""


def test_refresh_reuses_valid_token_then_reads_current_runtime_credential(monkeypatch):
    client, _, read, post, clock, _ = setup(monkeypatch, [response(), response("invented-app-two")])
    assert client.authorize()["Authorization"].endswith("invented-app-one")
    clock[0] = 159.0
    assert client.authorize()["Authorization"].endswith("invented-app-one")
    assert post.call_count == read.call_count == 1
    clock[0] = 160.0  # Refresh a minute before the original two-minute expiry.
    assert client.authorize()["Authorization"].endswith("invented-app-two")
    assert post.call_count == read.call_count == 2
    assert post.call_args.kwargs["data"]["subject_token"] == "invented-internal-two"


@pytest.mark.parametrize("status", [302, 400, 401, 500])
def test_http_failure_does_not_follow_redirect_or_read_error_body(monkeypatch, capsys, status):
    reply = response(status=status)
    client, _, _, post, _, _ = setup(monkeypatch, [reply])
    with pytest.raises(RuntimeError, match="App OAuth exchange failed") as failure:
        client.authorize()
    assert "invented" not in str(failure.value)
    reply.json.assert_not_called()
    reply.close.assert_called_once_with()
    assert post.call_args.kwargs["allow_redirects"] is False
    assert capsys.readouterr().out == ""


@pytest.mark.parametrize("reply", [
    response(token=""), response(lifetime=0), response(lifetime=float("nan")),
    response(token_type="MAC"),
])
def test_malformed_credential_response_is_sanitized_and_closed(monkeypatch, reply):
    client, _, _, _, _, _ = setup(monkeypatch, [reply])
    with pytest.raises(RuntimeError, match="App OAuth exchange failed"):
        client.authorize()
    reply.close.assert_called_once_with()


def test_network_exception_does_not_disclose_request_credentials(monkeypatch, capsys):
    client, _, _, _, _, _ = setup(monkeypatch, [requests.ConnectionError("invented-internal-one in request")])
    with pytest.raises(RuntimeError) as failure:
        client.authorize()
    assert "invented-internal-one" not in str(failure.value)
    assert failure.value.__suppress_context__
    assert capsys.readouterr().out == ""
