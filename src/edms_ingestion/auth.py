"""App-audience OAuth exchange for notebook-to-App API calls.

The existing runtime client reads workspace metadata. A separate SDK client uses
an audience-scoped credential held only in this closure's memory and refreshed
before expiry. No credential is written, logged, or returned to notebook code.
"""

import math
import threading
import time

import requests
from databricks.sdk import WorkspaceClient
from databricks.sdk.credentials_provider import credentials_strategy


def app_workspace_client(dbutils, app_name, workspace=None):
    """Use the documented notebook-to-App flow with SDK-managed request headers."""
    runtime = workspace if workspace is not None else WorkspaceClient()
    audience = runtime.apps.get(app_name).oauth2_app_client_id
    if not audience:
        raise RuntimeError("The document App has no OAuth client ID")
    host = runtime.config.host.rstrip("/")
    state = {"token": None, "refresh_at": 0}
    lock = threading.Lock()

    def authorize():
        with lock:
            if state["token"] is None or time.monotonic() >= state["refresh_at"]:
                try:
                    original = (dbutils.notebook.entry_point.getDbutils().notebook()
                                .getContext().apiToken().get())
                    if not isinstance(original, str) or not original:
                        raise ValueError("Missing notebook credential")
                    response = requests.post(
                        host + "/oidc/v1/token",
                        data={"grant_type": "urn:ietf:params:oauth:grant-type:token-exchange",
                              "subject_token": original,
                              "subject_token_type": "urn:databricks:params:oauth:token-type:personal-access-token",
                              "requested_token_type": "urn:ietf:params:oauth:token-type:access_token",
                              "scope": "all-apis", "audience": audience},
                        timeout=(10, 30), allow_redirects=False,
                    )
                    try:
                        if response.status_code != 200:
                            raise ValueError("OAuth endpoint rejected the exchange")
                        payload = response.json()
                        token = payload["access_token"]
                        lifetime = float(payload["expires_in"])
                        if (not isinstance(token, str) or not token or not math.isfinite(lifetime)
                                or lifetime <= 0 or payload.get("token_type", "Bearer").lower() != "bearer"):
                            raise ValueError("Invalid OAuth response")
                    finally:
                        response.close()
                    state.update(token=token, refresh_at=time.monotonic() + lifetime - min(60, lifetime / 2))
                except Exception:
                    # Never include request/response bodies, credential values,
                    # or a chained HTTP exception in a job error or notebook output.
                    raise RuntimeError("Document App OAuth exchange failed; check the App audience and caller access") from None
            return {"Authorization": "Bearer " + state["token"]}

    @credentials_strategy("notebook-app-oauth", ["host"], supports_group=False)
    def credentials(_):
        return authorize

    return WorkspaceClient(host=host, credentials_provider=credentials, debug_headers=False)
