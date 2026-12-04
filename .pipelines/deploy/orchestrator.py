import shutil
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

from deploy.gateway import FabricGateway

_ENV_CODES = {"TEST": "T"}


@dataclass(frozen=True)
class Project:
    area: str
    name: str
    semantic_models: tuple[Path, ...]


@dataclass(frozen=True)
class DeployedItem:
    area: str
    project: str
    name: str
    item_type: str
    workspace: str


@dataclass
class DeploymentReport:
    deployed: list[DeployedItem] = field(default_factory=list)


def run_deployment(env: str, repo_root: Path, gateway: FabricGateway) -> DeploymentReport:
    env_code = _ENV_CODES[env]
    report = DeploymentReport()
    workspace_ids: dict[str, str] = {}
    for project in _discover_projects(repo_root):
        workspace = f"DS-{env_code} {project.area.upper()}"
        if workspace not in workspace_ids:
            workspace_ids[workspace] = gateway.resolve_workspace_id(workspace)
        with tempfile.TemporaryDirectory(prefix="stage-") as stage:
            staged_dir = Path(stage)
            for item in project.semantic_models:
                shutil.copytree(item, staged_dir / item.name)
            gateway.publish(workspace_ids[workspace], staged_dir, ("SemanticModel",), env)
        report.deployed.extend(
            DeployedItem(project.area, project.name, item.name.removesuffix(".SemanticModel"), "SemanticModel", workspace)
            for item in project.semantic_models
        )
    return report


def _discover_projects(repo_root: Path) -> list[Project]:
    models_by_project: dict[tuple[str, ...], list[Path]] = {}
    for item in sorted(repo_root.rglob("*.SemanticModel")):
        relative = item.relative_to(repo_root)
        if not item.is_dir() or any(part.startswith(".") for part in relative.parts):
            continue
        if len(relative.parts) < 3:
            raise ValueError(f"'{relative}' is not inside a Project: expected <Area>/<Project>/{item.name}")
        models_by_project.setdefault(relative.parts[:-1], []).append(item)
    return [
        Project(area=parts[0], name="/".join(parts[1:]), semantic_models=tuple(models))
        for parts, models in models_by_project.items()
    ]
