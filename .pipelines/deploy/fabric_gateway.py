import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import requests
from azure.core.credentials import TokenCredential

from deploy.gateway import PublishFailed, RefreshResult
from deploy.projects import REPORT, SEMANTIC_MODEL

FABRIC_API = "https://api.fabric.microsoft.com/v1"
FABRIC_SCOPE = "https://api.fabric.microsoft.com/.default"
POWERBI_API = "https://api.powerbi.com/v1.0/myorg"
POWERBI_SCOPE = "https://analysis.windows.net/powerbi/api/.default"
_LIST_PATHS = {SEMANTIC_MODEL: "semanticModels", REPORT: "reports"}


def _find_refresh(history: list[dict], request_id: str | None, requested_at: datetime) -> dict | None:
    """The refresh started by this run: matched by request id, else the newest one started after the request."""
    if request_id:
        return next((r for r in history if r.get("requestId") == request_id), None)
    recent = [r for r in history if r.get("startTime") and datetime.fromisoformat(r["startTime"]) >= requested_at]
    return recent[0] if recent else None


class RestFabricGateway:
    """FabricGateway backed by the Fabric REST API and fabric-cicd."""

    def __init__(self, credential: TokenCredential, timeout_seconds: int = 60) -> None:
        self._credential = credential
        self._timeout = timeout_seconds
        self._lookup_attempts = 5
        self._lookup_delay_seconds = 5
        self._refresh_poll_seconds = 30

    def resolve_workspace_id(self, name: str) -> str | None:
        # Fabric workspace names are unique case-insensitively, so their casing may change freely in the service
        for workspace in self._get_paged(f"{FABRIC_API}/workspaces"):
            if workspace["displayName"].casefold() == name.casefold():
                return str(workspace["id"])
        return None

    def find_semantic_model_id(self, workspace_id: str, name: str) -> str | None:
        return self._find_item_id(self._list_url(workspace_id, SEMANTIC_MODEL), name)

    def find_report_id(self, workspace_id: str, name: str) -> str | None:
        return self._find_item_id(self._list_url(workspace_id, REPORT), name)

    def item_names(self, workspace_id: str, item_type: str) -> set[str]:
        try:
            items = self._get_paged(self._list_url(workspace_id, item_type))
        except requests.HTTPError as error:
            response = error.response
            detail = f"HTTP {response.status_code}: {response.text}" if response is not None else str(error)
            raise RuntimeError(f"Listing {item_type} items of workspace '{workspace_id}' failed: {detail}") from error
        return {str(item["displayName"]) for item in items}

    @staticmethod
    def _list_url(workspace_id: str, item_type: str) -> str:
        return f"{FABRIC_API}/workspaces/{workspace_id}/{_LIST_PATHS[item_type]}"

    def _find_item_id(self, list_url: str, name: str) -> str | None:
        # An item created moments ago by fabric-cicd may take a few seconds to show up in the listing.
        for attempt in range(self._lookup_attempts):
            for item in self._get_paged(list_url):
                if item["displayName"] == name:
                    return str(item["id"])
            if attempt < self._lookup_attempts - 1:
                time.sleep(self._lookup_delay_seconds)
        return None

    def publish(self, workspace_id: str, staged_dir: Path, item_types: tuple[str, ...], environment: str) -> None:
        import fabric_cicd
        from fabric_cicd._common._exceptions import BaseCustomError, PublishError

        try:
            workspace = fabric_cicd.FabricWorkspace(
                workspace_id=workspace_id,
                repository_directory=str(staged_dir),
                item_type_in_scope=list(item_types),
                environment=environment,
                token_credential=self._credential,
            )
            fabric_cicd.publish_all_items(workspace)
        except PublishError as error:
            # Its own message only lists item names; the service's explanation is on each item's exception.
            reasons = [f"'{name}': {cause}" for name, cause in error.errors]
            if error.post_publish_error is not None:
                reasons.append(f"post-publish step: {error.post_publish_error}")
            raise PublishFailed("; ".join(reasons)) from error
        except BaseCustomError as error:
            raise PublishFailed(str(error)) from error

    def refresh_semantic_model(self, workspace_id: str, model_id: str, timeout_seconds: int) -> RefreshResult:
        refreshes = f"{POWERBI_API}/groups/{workspace_id}/datasets/{model_id}/refreshes"
        requested_at = datetime.now(timezone.utc) - timedelta(minutes=1)  # tolerate clock skew with the service
        started = requests.post(
            refreshes, headers=self._headers(POWERBI_SCOPE), json={"notifyOption": "NoNotification"}, timeout=self._timeout
        )
        if not started.ok:
            return RefreshResult("Failed", f"could not start the refresh (HTTP {started.status_code}): {started.text}")
        request_id = started.headers.get("RequestId") or started.headers.get("x-ms-request-id")

        deadline = time.monotonic() + timeout_seconds
        while (remaining := deadline - time.monotonic()) > 0:
            time.sleep(min(self._refresh_poll_seconds, remaining))
            response = requests.get(
                refreshes, headers=self._headers(POWERBI_SCOPE), params={"$top": "10"}, timeout=self._timeout
            )
            if response.status_code == 429 or response.status_code >= 500:
                continue  # transient; keep polling until the deadline
            response.raise_for_status()
            ours = _find_refresh(response.json().get("value", []), request_id, requested_at)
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
