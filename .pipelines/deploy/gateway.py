from dataclasses import dataclass
from pathlib import Path
from typing import Literal, Protocol


@dataclass(frozen=True)
class RefreshResult:
    status: Literal["Completed", "Failed", "TimedOut"]
    error: str | None = None


class PublishFailed(Exception):
    """The service rejected a publish; the message carries its explanation for each failed item."""


class FabricGateway(Protocol):
    """The only boundary between the deployment and Fabric / Power BI Service."""

    def resolve_workspace_id(self, name: str) -> str | None: ...

    def find_semantic_model_id(self, workspace_id: str, name: str) -> str | None: ...

    def find_report_id(self, workspace_id: str, name: str) -> str | None: ...

    def item_names(self, workspace_id: str, item_type: str) -> set[str]:
        """Display names of the items of one type currently in the workspace (a single listing, no waiting)."""
        ...

    def publish(self, workspace_id: str, staged_dir: Path, item_types: tuple[str, ...], environment: str) -> None:
        """Publish the staged items; raises PublishFailed when the service rejects them."""
        ...

    def refresh_semantic_model(self, workspace_id: str, model_id: str, timeout_seconds: int) -> RefreshResult:
        """Start a refresh and wait until it completes, fails, or the timeout elapses."""
        ...
