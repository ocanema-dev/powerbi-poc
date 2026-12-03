import time
from pathlib import Path

import requests
from azure.core.credentials import TokenCredential

from deploy.gateway import RefreshResult

FABRIC_API = "https://api.fabric.microsoft.com/v1"
FABRIC_SCOPE = "https://api.fabric.microsoft.com/.default"
POWERBI_API = "https://api.powerbi.com/v1.0/myorg"
POWERBI_SCOPE = "https://analysis.windows.net/powerbi/api/.default"


class RestFabricGateway:
    """FabricGateway backed by the Fabric REST API and fabric-cicd."""

    def __init__(self, credential: TokenCredential, timeout_seconds: int = 60) -> None:
        self._credential = credential
        self._timeout = timeout_seconds
        self._lookup_attempts = 5
        self._lookup_delay_seconds = 5
        self._refresh_poll_seconds = 30

    def resolve_workspace_id(self, name: str) -> str | None:
        for workspace in self._get_paged(f"{FABRIC_API}/workspaces"):
            if workspace["displayName"] == name:
                return str(workspace["id"])
        return None

    def find_semantic_model_id(self, workspace_id: str, name: str) -> str | None:
        # A model created moments ago by fabric-cicd may take a few seconds to show up in the listing.
        for attempt in range(self._lookup_attempts):
            for model in self._get_paged(f"{FABRIC_API}/workspaces/{workspace_id}/semanticModels"):
                if model["displayName"] == name:
                    return str(model["id"])
            if attempt < self._lookup_attempts - 1:
                time.sleep(self._lookup_delay_seconds)
        return None

    def publish(self, workspace_id: str, staged_dir: Path, item_types: tuple[str, ...], environment: str) -> None:
        from fabric_cicd import FabricWorkspace, append_feature_flag, publish_all_items

        # Fail the deployment when semantic_model_binding cannot bind a model to its connection.
        append_feature_flag("enable_strict_semantic_model_binding")
        workspace = FabricWorkspace(
            workspace_id=workspace_id,
            repository_directory=str(staged_dir),
            item_type_in_scope=list(item_types),
            environment=environment,
            token_credential=self._credential,
        )
        publish_all_items(workspace)

    def refresh_semantic_model(self, workspace_id: str, model_id: str, timeout_seconds: int) -> RefreshResult:
        refreshes = f"{POWERBI_API}/groups/{workspace_id}/datasets/{model_id}/refreshes"
        started = requests.post(
            refreshes, headers=self._headers(POWERBI_SCOPE), json={"notifyOption": "NoNotification"}, timeout=self._timeout
        )
        started.raise_for_status()
        request_id = started.headers.get("RequestId") or started.headers.get("x-ms-request-id")

        deadline = time.monotonic() + timeout_seconds
        while time.monotonic() < deadline:
            time.sleep(self._refresh_poll_seconds)
            response = requests.get(
                refreshes, headers=self._headers(POWERBI_SCOPE), params={"$top": "10"}, timeout=self._timeout
            )
            response.raise_for_status()
            history = response.json().get("value", [])
            if request_id:
                ours = next((r for r in history if r.get("requestId") == request_id), None)
            else:
                ours = history[0] if history else None  # the newest entry is the refresh just started
            status = (ours or {}).get("status", "Unknown")
            if status == "Completed":
                return RefreshResult("Completed")
            if status in ("Failed", "Cancelled", "Disabled"):
                return RefreshResult("Failed", (ours or {}).get("serviceExceptionJson") or status)
        return RefreshResult("TimedOut")

    def _get_paged(self, url: str) -> list[dict]:
        items: list[dict] = []
        params: dict[str, str] = {}
        while True:
            response = requests.get(url, headers=self._headers(), params=params, timeout=self._timeout)
            response.raise_for_status()
            body = response.json()
            items.extend(body.get("value", []))
            token = body.get("continuationToken")
            if not token:
                return items
            params = {"continuationToken": token}

    def _headers(self, scope: str = FABRIC_SCOPE) -> dict[str, str]:
        return {"Authorization": f"Bearer {self._credential.get_token(scope).token}"}
