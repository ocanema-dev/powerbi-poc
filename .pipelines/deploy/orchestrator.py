import json
import shutil
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path

from deploy.gateway import FabricGateway

_ENV_CODES = {"TEST": "T"}
_ITEM_SUFFIXES = (".SemanticModel", ".Report")


@dataclass(frozen=True)
class Project:
    area: str
    name: str
    semantic_models: tuple[Path, ...]
    reports: tuple[Path, ...]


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

    def workspace_id(name: str) -> str:
        if name not in workspace_ids:
            workspace_ids[name] = gateway.resolve_workspace_id(name)
        return workspace_ids[name]

    for project in _discover_projects(repo_root):
        data_workspace = f"DS-{env_code} {project.area.upper()}"
        report_workspace = f"RP-{env_code} {project.area.upper()}"

        if project.semantic_models:
            with _staging() as staged_dir:
                for item in project.semantic_models:
                    shutil.copytree(item, staged_dir / item.name)
                gateway.publish(workspace_id(data_workspace), staged_dir, ("SemanticModel",), env)
            report.deployed.extend(_deployed(project, item, data_workspace) for item in project.semantic_models)

        if project.reports:
            with _staging() as staged_dir:
                for item in project.reports:
                    shutil.copytree(item, staged_dir / item.name)
                    _bind_to_data_workspace(item, staged_dir / item.name, data_workspace, workspace_id(data_workspace), gateway)
                gateway.publish(workspace_id(report_workspace), staged_dir, ("Report",), env)
            report.deployed.extend(_deployed(project, item, report_workspace) for item in project.reports)

    return report


def _bind_to_data_workspace(
    source: Path, staged: Path, data_workspace: str, data_workspace_id: str, gateway: FabricGateway
) -> None:
    """Rewrite the staged report's byPath reference into a byConnection to the model in the data workspace."""
    pbir_path = staged / "definition.pbir"
    pbir = json.loads(pbir_path.read_text())
    model_dir = (source / pbir["datasetReference"]["byPath"]["path"]).resolve()
    model_name = json.loads((model_dir / ".platform").read_text())["metadata"]["displayName"]
    model_id = gateway.find_semantic_model_id(data_workspace_id, model_name)
    if model_id is None:
        raise LookupError(
            f"Report '{source.name}' references semantic model '{model_name}', "
            f"which was not found in workspace '{data_workspace}'"
        )
    pbir["datasetReference"] = {
        "byConnection": {
            "connectionString": f"Data Source=powerbi://api.powerbi.com/v1.0/myorg/{data_workspace};"
            f"initial catalog={model_name};access mode=readonly;integrated security=ClaimsToken;"
            f"semanticmodelid={model_id}"
        }
    }
    pbir_path.write_text(json.dumps(pbir, indent=2))


@contextmanager
def _staging() -> Iterator[Path]:
    with tempfile.TemporaryDirectory(prefix="stage-") as stage:
        yield Path(stage)


def _deployed(project: Project, item: Path, workspace: str) -> DeployedItem:
    name, item_type = item.name.rsplit(".", 1)
    return DeployedItem(project.area, project.name, name, item_type, workspace)


def _discover_projects(repo_root: Path) -> list[Project]:
    items_by_project: dict[tuple[str, ...], list[Path]] = {}
    for item in sorted(p for suffix in _ITEM_SUFFIXES for p in repo_root.rglob(f"*{suffix}")):
        relative = item.relative_to(repo_root)
        if not item.is_dir() or any(part.startswith(".") for part in relative.parts):
            continue
        if len(relative.parts) < 3:
            raise ValueError(f"'{relative}' is not inside a Project: expected <Area>/<Project>/{item.name}")
        items_by_project.setdefault(relative.parts[:-1], []).append(item)
    return [
        Project(
            area=parts[0],
            name="/".join(parts[1:]),
            semantic_models=tuple(i for i in items if i.suffix == ".SemanticModel"),
            reports=tuple(i for i in items if i.suffix == ".Report"),
        )
        for parts, items in sorted(items_by_project.items())
    ]
