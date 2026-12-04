from dataclasses import dataclass, field
from pathlib import Path


@dataclass
class PublishCall:
    workspace_id: str
    item_types: tuple[str, ...]
    environment: str
    staged: dict[str, str]

    @property
    def staged_files(self) -> frozenset[str]:
        return frozenset(self.staged)


@dataclass
class FakeFabricGateway:
    """In-memory stand-in for Fabric/Power BI. Workspaces are registered by name."""

    workspaces: dict[str, str] = field(default_factory=dict)
    publishes: list[PublishCall] = field(default_factory=list)

    def resolve_workspace_id(self, name: str) -> str:
        if name not in self.workspaces:
            raise LookupError(f"workspace not found: {name}")
        return self.workspaces[name]

    def publish(self, workspace_id: str, staged_dir: Path, item_types: tuple[str, ...], environment: str) -> None:
        staged = {
            p.relative_to(staged_dir).as_posix(): p.read_text(errors="replace")
            for p in staged_dir.rglob("*")
            if p.is_file()
        }
        self.publishes.append(PublishCall(workspace_id, item_types, environment, staged))
