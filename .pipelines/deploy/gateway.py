from pathlib import Path
from typing import Protocol


class FabricGateway(Protocol):
    """The only boundary between the deployment and Fabric / Power BI Service."""

    def resolve_workspace_id(self, name: str) -> str | None: ...

    def find_semantic_model_id(self, workspace_id: str, name: str) -> str | None: ...

    def publish(self, workspace_id: str, staged_dir: Path, item_types: tuple[str, ...], environment: str) -> None: ...
