import time
from pathlib import Path

import requests
from azure.core.credentials import TokenCredential

FABRIC_API = "https://api.fabric.microsoft.com/v1"
FABRIC_SCOPE = "https://api.fabric.microsoft.com/.default"


class RestFabricGateway:
    """FabricGateway backed by the Fabric REST API and fabric-cicd."""

    def __init__(self, credential: TokenCredential, timeout_seconds: int = 60) -> None:
        self._credential = credential
        self._timeout = timeout_seconds
        self._lookup_attempts = 5
        self._lookup_delay_seconds = 5

    def resolve_workspace_id(self, name: str) -> str:
        for workspace in self._get_paged(f"{FABRIC_API}/workspaces"):
            if workspace["displayName"] == name:
                return str(workspace["id"])
        raise LookupError(f"Workspace '{name}' not found or not accessible by the deployment identity")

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
        from fabric_cicd import FabricWorkspace, publish_all_items

        workspace = FabricWorkspace(
            workspace_id=workspace_id,
            repository_directory=str(staged_dir),
            item_type_in_scope=list(item_types),
            environment=environment,
            token_credential=self._credential,
        )
        publish_all_items(workspace)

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

    def _headers(self) -> dict[str, str]:
        return {"Authorization": f"Bearer {self._credential.get_token(FABRIC_SCOPE).token}"}
