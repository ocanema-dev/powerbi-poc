import shutil
import tempfile
from dataclasses import dataclass
from pathlib import Path

from deploy.gateway import FabricGateway

_ENV_CODES = {"TEST": "T"}
_SKIPPED_DIRS = {".git", ".venv", ".pipelines"}


@dataclass(frozen=True)
class Project:
    area: str
    path: Path
    semantic_models: tuple[Path, ...]


def run_deployment(env: str, repo_root: Path, gateway: FabricGateway) -> None:
    env_code = _ENV_CODES[env]
    for project in _discover_projects(repo_root):
        if not project.semantic_models:
            continue
        workspace_id = gateway.resolve_workspace_id(f"DS-{env_code} {project.area.upper()}")
        with tempfile.TemporaryDirectory(prefix="stage-") as stage:
            staged_dir = Path(stage)
            for item in project.semantic_models:
                shutil.copytree(item, staged_dir / item.name)
            gateway.publish(workspace_id, staged_dir, ("SemanticModel",), env)


def _discover_projects(repo_root: Path) -> list[Project]:
    models_by_project: dict[Path, list[Path]] = {}
    for item in sorted(repo_root.rglob("*.SemanticModel")):
        relative = item.relative_to(repo_root)
        if not item.is_dir() or any(part in _SKIPPED_DIRS for part in relative.parts):
            continue
        models_by_project.setdefault(item.parent, []).append(item)
    return [
        Project(area=project.relative_to(repo_root).parts[0], path=project, semantic_models=tuple(models))
        for project, models in models_by_project.items()
    ]
