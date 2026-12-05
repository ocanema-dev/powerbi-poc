import json
import re
from dataclasses import dataclass, field
from pathlib import Path

from deploy import DeploymentReport, ProjectOutcome
from deploy.gateway import PublishFailed, RefreshResult
from deploy.projects import REPORT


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
class RefreshCall:
    workspace_id: str
    model_id: str
    timeout_seconds: int


@dataclass
class FakeFabricGateway:
    """In-memory stand-in for Fabric/Power BI. Workspaces are registered by name."""

    workspaces: dict[str, str] = field(default_factory=dict)
    semantic_models: dict[tuple[str, str], str] = field(default_factory=dict)
    """Semantic model ids keyed by (workspace id, display name), as they exist in the service.
    Publishing a semantic model adds it here (keeping a pre-registered id), like the real service does."""
    reports: dict[tuple[str, str], str] = field(default_factory=dict)
    """Report ids keyed by (workspace id, display name); publishing a report adds it here."""
    unlisted_models: set[str] = field(default_factory=set)
    """Display names the service never lists, e.g. to simulate a model missing from the data workspace."""
    publishes: list[PublishCall] = field(default_factory=list)
    listing_errors: dict[str, str] = field(default_factory=dict)
    """Message of the RuntimeError raised when listing the items of a workspace id."""
    publish_errors: dict[str, str] = field(default_factory=dict)
    """Message of the PublishFailed raised by every publish to a workspace id (nothing is published there)."""
    refresh_results: dict[str, RefreshResult] = field(default_factory=dict)
    """Outcome of refreshing a semantic model id; models not listed refresh successfully."""
    refreshes: list[RefreshCall] = field(default_factory=list)
    events: list[str] = field(default_factory=list)
    """Chronological log of publishes and refreshes, e.g. 'publish Report' or 'refresh <model id>'."""

    def resolve_workspace_id(self, name: str) -> str | None:
        return self.workspaces.get(name)

    def find_report_id(self, workspace_id: str, name: str) -> str | None:
        return self.reports.get((workspace_id, name))

    def item_names(self, workspace_id: str, item_type: str) -> set[str]:
        if workspace_id in self.listing_errors:
            raise RuntimeError(self.listing_errors[workspace_id])
        if item_type == REPORT:
            return {name for ws, name in self.reports if ws == workspace_id}
        return {name for ws, name in self.semantic_models if ws == workspace_id and name not in self.unlisted_models}

    def find_semantic_model_id(self, workspace_id: str, name: str) -> str | None:
        if name in self.unlisted_models:
            return None
        return self.semantic_models.get((workspace_id, name))

    def publish(self, workspace_id: str, staged_dir: Path, item_types: tuple[str, ...], environment: str) -> None:
        staged = {
            p.relative_to(staged_dir).as_posix(): p.read_text(errors="replace")
            for p in staged_dir.rglob("*")
            if p.is_file()
        }
        self.publishes.append(PublishCall(workspace_id, item_types, environment, staged))
        if workspace_id in self.publish_errors:
            raise PublishFailed(self.publish_errors[workspace_id])
        for path, content in staged.items():
            if path.endswith(".SemanticModel/.platform"):
                name = json.loads(content)["metadata"]["displayName"]
                self.semantic_models.setdefault((workspace_id, name), f"{name} id")
            if path.endswith(".Report/.platform"):
                name = json.loads(content)["metadata"]["displayName"]
                self.reports.setdefault((workspace_id, name), f"{name} report id")
        self.events.append(f"publish {','.join(item_types)}")

    def refresh_semantic_model(self, workspace_id: str, model_id: str, timeout_seconds: int) -> RefreshResult:
        self.refreshes.append(RefreshCall(workspace_id, model_id, timeout_seconds))
        self.events.append(f"refresh {model_id}")
        return self.refresh_results.get(model_id, RefreshResult("Completed"))


def template_gateway(model_id: str = "11111111-2222-3333-4444-555555555555") -> FakeFabricGateway:
    """TEST workspaces of the Template Area, with the 'Anagrafica Clienti PEP' model already in DS-T TEMPLATE."""
    return FakeFabricGateway(
        workspaces={"DS-T TEMPLATE": "ds-t-template-id", "RP-T TEMPLATE": "rp-t-template-id"},
        semantic_models={("ds-t-template-id", "Anagrafica Clienti PEP"): model_id},
    )


def assert_failed(summary: DeploymentReport, error_pattern: str) -> ProjectOutcome:
    """Assert the run failed because exactly one Project failed with an error matching the regex."""
    assert not summary.succeeded
    failed = [project for project in summary.projects if not project.succeeded]
    assert len(failed) == 1, [project.error for project in failed]
    assert re.search(error_pattern, failed[0].error or ""), failed[0].error
    return failed[0]
