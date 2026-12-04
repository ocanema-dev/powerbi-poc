import json
import re
import shutil
import subprocess
import sys
import tempfile
import traceback
from collections.abc import Callable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field, replace
from pathlib import Path, PurePosixPath
from typing import Any

import yaml

from deploy.gateway import FabricGateway

_ENV_CODES = {"TEST": "T", "PROD": "P"}
ENVIRONMENTS = tuple(_ENV_CODES)
DEFAULT_REFRESH_TIMEOUT_SECONDS = 60 * 60
_SEMANTIC_MODEL = "SemanticModel"
_REPORT = "Report"
_PARAMETER_FILE = "parameter.yml"
# Exact types this module raises with a self-explanatory message; anything else (including subclasses such as
# KeyError or JSONDecodeError, which signal bugs or unexpected input) is reported with its type and traceback.
_EXPECTED_ERRORS = (LookupError, ValueError, RuntimeError)
# git's well-known empty tree: diffing a root commit against it lists every file of that commit.
_EMPTY_TREE = "4b825dc642cb6eb9a060e54bf8d69288fbee4904"
# '<...>' for free text, the all-zero GUID where fabric-cicd requires a GUID (e.g. connection ids).
_PLACEHOLDER = re.compile(r"<[^<>]+>|00000000-0000-0000-0000-000000000000")


@dataclass(frozen=True)
class Project:
    area: str
    name: str
    semantic_models: tuple[Path, ...]
    reports: tuple[Path, ...]
    parameter_file: Path | None

    @property
    def relative_dir(self) -> PurePosixPath:
        return PurePosixPath(self.area, self.name)


@dataclass(frozen=True)
class Workspace:
    name: str
    id: str


@dataclass
class DeployedItem:
    area: str
    project: str
    name: str
    item_type: str
    workspace: str
    id: str | None = None
    refresh: str | None = None
    """Refresh status of a semantic model ("Completed", "Failed", "TimedOut"); None if not refreshed."""


@dataclass
class ProjectOutcome:
    area: str
    project: str
    data_workspace: str
    report_workspace: str | None
    items: list[DeployedItem] = field(default_factory=list)
    """Items published by this run, even if a later step of the Project failed."""
    error: str | None = None

    @property
    def succeeded(self) -> bool:
        return self.error is None

    @property
    def label(self) -> str:
        return f"{self.area}/{self.project}"


@dataclass
class DeploymentReport:
    projects: list[ProjectOutcome] = field(default_factory=list)

    @property
    def succeeded(self) -> bool:
        return all(project.succeeded for project in self.projects)

    @property
    def deployed(self) -> list[DeployedItem]:
        return [item for project in self.projects for item in project.items]

    def to_table(self) -> str:
        """Summary table, one row per published item (or per Project if nothing was published), then full errors."""
        header = ("Project", "Item", "Type", "Workspace", "Id", "Refresh", "Result")
        rows: list[tuple[str, ...]] = []
        for project in self.projects:
            result = "OK" if project.succeeded else "FAILED (see below)"
            if not project.items:
                targets = ", ".join(w for w in (project.data_workspace, project.report_workspace) if w)
                rows.append((project.label, "-", "-", targets, "-", "-", result))
            for item in project.items:
                rows.append(
                    (project.label, item.name, item.item_type, item.workspace, item.id or "-", item.refresh or "-", result)
                )
        widths = [max(len(row[i]) for row in (header, *rows)) for i in range(len(header))]

        def line(row: tuple[str, ...]) -> str:
            return " | ".join(cell.ljust(width) for cell, width in zip(row, widths)).rstrip()

        lines = [line(header), "-+-".join("-" * width for width in widths), *map(line, rows)]
        failed = [project for project in self.projects if not project.succeeded]
        if failed:
            lines += ["", "Errors:", *(f"{project.label}: {project.error}" for project in failed)]
        return "\n".join(lines)


def run_deployment(
    env: str,
    repo_root: Path,
    gateway: FabricGateway,
    *,
    deploy_all: bool = False,
    refresh_timeout_seconds: int = DEFAULT_REFRESH_TIMEOUT_SECONDS,
) -> DeploymentReport:
    """Deploy the Projects changed by the last commit (HEAD's first parent..HEAD), or every Project with deploy_all."""
    env_code = _ENV_CODES[env]
    summary = DeploymentReport()
    resolved: dict[str, Workspace] = {}

    def workspace(prefix: str, area: str) -> Workspace:
        name = _workspace_name(prefix, env_code, area)
        if name not in resolved:
            workspace_id = gateway.resolve_workspace_id(name)
            if workspace_id is None:
                raise LookupError(f"Workspace '{name}' was not found or is not accessible by the deployment identity")
            resolved[name] = Workspace(name, workspace_id)
        return resolved[name]

    def publish(outcome: ProjectOutcome, items: tuple[Path, ...], item_type: str, target: Workspace,
                prepare: Callable[[Path, Path], None] | None = None,
                parameter_file: Path | None = None) -> list[DeployedItem]:
        if not items:
            return []
        names = [_display_name(item) for item in items]  # fail on malformed metadata before publishing anything
        with _staging() as staged_dir:
            if parameter_file:
                shutil.copy2(parameter_file, staged_dir / _PARAMETER_FILE)
            for item in items:
                shutil.copytree(item, staged_dir / item.name)
                if prepare:
                    prepare(item, staged_dir / item.name)
            gateway.publish(target.id, staged_dir, (item_type,), env)
        published = [DeployedItem(outcome.area, outcome.project, name, item_type, target.name) for name in names]
        outcome.items.extend(published)
        return published

    def check(project: Project) -> None:
        if project.parameter_file and project.semantic_models:
            _check_parameter_file(project.parameter_file, project.semantic_models, env)
        workspace("DS", project.area)
        if project.reports:
            workspace("RP", project.area)

    def deploy(project: Project, outcome: ProjectOutcome) -> None:
        data_workspace = workspace("DS", project.area)
        models = publish(
            outcome, project.semantic_models, _SEMANTIC_MODEL, data_workspace, parameter_file=project.parameter_file
        )
        for model in models:
            _refresh(model, data_workspace, gateway, refresh_timeout_seconds)
        if project.reports:
            report_workspace = workspace("RP", project.area)
            reports = publish(
                outcome,
                project.reports,
                _REPORT,
                report_workspace,
                lambda source, staged: _bind_to_semantic_model(source, staged, data_workspace, gateway),
            )
            for report in reports:
                report.id = gateway.find_report_id(report_workspace.id, report.name)

    projects = _discover_projects(repo_root)
    if not deploy_all:
        changed = _changed_paths(repo_root)
        projects = [
            narrowed
            for project in projects
            if (narrowed := _only_changed_items(project, _owned_by(project, projects, changed))).semantic_models
            or narrowed.reports
        ]

    # Check every Project before publishing anything, so a misconfigured Project never half-deploys;
    # a failing Project is reported and skipped while the others carry on.
    ready: list[tuple[Project, ProjectOutcome]] = []
    for project in projects:
        outcome = ProjectOutcome(
            project.area,
            project.name,
            data_workspace=_workspace_name("DS", env_code, project.area),
            report_workspace=_workspace_name("RP", env_code, project.area) if project.reports else None,
        )
        summary.projects.append(outcome)
        if _attempt(outcome, check, project):
            ready.append((project, outcome))

    for project, outcome in ready:
        _attempt(outcome, deploy, project, outcome)

    return summary


def _attempt(outcome: ProjectOutcome, step: Callable[..., None], *args: Any) -> bool:
    """Run one step of a Project, recording any failure on its outcome so the other Projects carry on."""
    try:
        step(*args)
        return True
    except Exception as error:
        if type(error) in _EXPECTED_ERRORS:
            outcome.error = str(error)
        else:  # unexpected (bug or service/library error): keep its type and traceback
            traceback.print_exc(file=sys.stderr)
            outcome.error = f"{type(error).__name__}: {error}"
        return False


def _workspace_name(prefix: str, env_code: str, area: str) -> str:
    return f"{prefix}-{env_code} {area.upper()}"


def _display_name(item: Path) -> str:
    platform = item / ".platform"
    try:
        return str(json.loads(platform.read_text(encoding="utf-8"))["metadata"]["displayName"])
    except (OSError, ValueError, KeyError, TypeError) as error:
        raise ValueError(f"'{item.name}/.platform' has no metadata.displayName ({type(error).__name__}: {error})")


def _bind_to_semantic_model(source: Path, staged: Path, data_workspace: Workspace, gateway: FabricGateway) -> None:
    """Rewrite the staged report's byPath reference into a byConnection to the model in the data workspace."""
    model_name = _referenced_model_name(source)
    model_id = _require_model_id(gateway, data_workspace, model_name, f"referenced by report '{source.name}'")
    pbir_path = staged / "definition.pbir"
    pbir = json.loads(pbir_path.read_text(encoding="utf-8"))
    pbir["datasetReference"] = {
        "byConnection": {
            "connectionString": f"Data Source=powerbi://api.powerbi.com/v1.0/myorg/{data_workspace.name};"
            f"initial catalog={model_name};access mode=readonly;integrated security=ClaimsToken;"
            f"semanticmodelid={model_id}"
        }
    }
    pbir_path.write_text(json.dumps(pbir, indent=2), encoding="utf-8")


def _refresh(model: DeployedItem, data_workspace: Workspace, gateway: FabricGateway, timeout_seconds: int) -> None:
    model.id = _require_model_id(gateway, data_workspace, model.name, "after publishing")
    result = gateway.refresh_semantic_model(data_workspace.id, model.id, timeout_seconds)
    model.refresh = result.status
    where = f"Refresh of semantic model '{model.name}' in workspace '{data_workspace.name}'"
    if result.status == "Failed":
        raise RuntimeError(f"{where} failed: {result.error or 'no error details returned'}")
    if result.status == "TimedOut":
        raise RuntimeError(f"{where} did not finish within {_duration(timeout_seconds)}")


def _require_model_id(gateway: FabricGateway, workspace: Workspace, name: str, context: str) -> str:
    model_id = gateway.find_semantic_model_id(workspace.id, name)
    if model_id is None:
        raise LookupError(f"Semantic model '{name}' ({context}) was not found in workspace '{workspace.name}'")
    return model_id


def _duration(seconds: int) -> str:
    minutes, rest = divmod(seconds, 60)
    return f"{minutes} minutes" if not rest else f"{seconds} seconds"


def _referenced_model_name(report: Path) -> str:
    """Display name of the semantic model the committed report points to through its local byPath reference."""
    pbir = json.loads((report / "definition.pbir").read_text(encoding="utf-8"))
    by_path = pbir.get("datasetReference", {}).get("byPath", {}).get("path")
    if not by_path:
        raise ValueError(
            f"Report '{report.name}' must reference its semantic model with a local byPath in git; "
            "rebind it to the local model in Power BI Desktop"
        )
    model = (report / by_path).resolve()
    if not (model / ".platform").is_file():
        raise ValueError(f"Report '{report.name}' byPath '{by_path}' does not point to a semantic model in the repository")
    return _display_name(model)


def _check_parameter_file(parameter_file: Path, semantic_models: tuple[Path, ...], env: str) -> None:
    parameters = yaml.safe_load(parameter_file.read_text(encoding="utf-8")) or {}
    _reject_unfilled_placeholders(parameters, parameter_file, env)
    if "semantic_model_binding" in parameters:
        for model in semantic_models:
            _require_binding(parameters["semantic_model_binding"] or {}, _display_name(model), env)


def _require_binding(binding: dict[str, Any], model_name: str, env: str) -> None:
    """fabric-cicd silently skips models without a connection for the environment; refuse that up front."""

    def has_env(connection_id: Any) -> bool:
        return isinstance(connection_id, dict) and any(k in connection_id for k in (env, "_ALL_"))

    for entry in binding.get("models") or []:
        names = entry.get("semantic_model_name")
        if model_name in (names if isinstance(names, list) else [names]):
            if has_env(entry.get("connection_id")):
                return
    if has_env((binding.get("default") or {}).get("connection_id")):
        return
    raise ValueError(f"Semantic model '{model_name}' has no {env} connection in semantic_model_binding")


def _reject_unfilled_placeholders(parameters: Any, parameter_file: Path, env: str) -> None:
    """Fail on placeholder values left for this environment, which would otherwise be deployed verbatim."""
    found: list[str] = []

    def walk(node: Any) -> None:
        if isinstance(node, dict):
            for key, value in node.items():
                if key in (env, "_ALL_") and isinstance(value, str) and _PLACEHOLDER.fullmatch(value.strip()):
                    found.append(value)
                walk(value)
        elif isinstance(node, list):
            for value in node:
                walk(value)

    walk(parameters)
    if found:
        raise ValueError(f"'{parameter_file}' has unfilled {env} placeholder values: {', '.join(found)}")


def _parameter_file(project_dir: Path) -> Path | None:
    candidate = project_dir / _PARAMETER_FILE
    return candidate if candidate.is_file() else None


def _changed_paths(repo_root: Path) -> list[PurePosixPath]:
    def git(*args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(["git", *args], cwd=repo_root, capture_output=True, text=True, encoding="utf-8")

    if git("rev-parse", "--is-shallow-repository").stdout.strip() == "true":
        raise RuntimeError(
            "The repository is a shallow clone, so the last commit's changes cannot be computed; "
            "check out with full history (fetchDepth: 0) or deploy everything with --all"
        )
    has_parent = git("rev-parse", "--verify", "--quiet", "HEAD^1").returncode == 0
    base = "HEAD^1" if has_parent else _EMPTY_TREE
    diff = git("diff", "--name-only", "--no-renames", "-z", base, "HEAD")
    if diff.returncode != 0:
        raise RuntimeError(f"Could not compute the change set with git: {diff.stderr.strip()}")
    return [PurePosixPath(path) for path in diff.stdout.split("\0") if path]


def _owned_by(project: Project, projects: list[Project], changed: list[PurePosixPath]) -> list[PurePosixPath]:
    """Changed paths whose nearest enclosing Project is `project` (Projects may be nested)."""

    def owner(path: PurePosixPath) -> Project | None:
        enclosing = [p for p in projects if path.is_relative_to(p.relative_dir)]
        return max(enclosing, key=lambda p: len(p.relative_dir.parts), default=None)

    return [path for path in changed if owner(path) is project]


def _only_changed_items(project: Project, changed: list[PurePosixPath]) -> Project:
    """Narrow a Project to the items touched by the change set.

    A change inside an item folder selects that item; the Project's parameter file selects its semantic models;
    any other file of the Project selects the whole Project. Hidden folders, and hidden files at the Project root,
    never select anything.
    """
    models: set[str] = set()
    reports: set[str] = set()
    for path in changed:
        inside = path.relative_to(project.relative_dir).parts
        if _has_hidden_folder(inside[:-1]) or (len(inside) == 1 and inside[0].startswith(".")):
            continue
        first = inside[0]
        if first.endswith(f".{_SEMANTIC_MODEL}"):
            models.add(first)
        elif first.endswith(f".{_REPORT}"):
            reports.add(first)
        elif first == _PARAMETER_FILE:
            models.update(m.name for m in project.semantic_models)
        else:
            models.update(m.name for m in project.semantic_models)
            reports.update(r.name for r in project.reports)
    return replace(
        project,
        semantic_models=tuple(m for m in project.semantic_models if m.name in models),
        reports=tuple(r for r in project.reports if r.name in reports),
    )


def _has_hidden_folder(folders: tuple[str, ...]) -> bool:
    return any(folder.startswith(".") for folder in folders)


@contextmanager
def _staging() -> Iterator[Path]:
    with tempfile.TemporaryDirectory(prefix="stage-") as stage:
        yield Path(stage)


def _discover_projects(repo_root: Path) -> list[Project]:
    items_by_project: dict[tuple[str, ...], list[Path]] = {}
    for item in sorted(p for t in (_SEMANTIC_MODEL, _REPORT) for p in repo_root.rglob(f"*.{t}")):
        relative = item.relative_to(repo_root)
        if not item.is_dir() or _has_hidden_folder(relative.parts):
            continue
        if len(relative.parts) < 3:
            raise ValueError(f"'{relative}' is not inside a Project: expected <Area>/<Project>/{item.name}")
        items_by_project.setdefault(relative.parts[:-1], []).append(item)
    return [
        Project(
            area=parts[0],
            name="/".join(parts[1:]),
            semantic_models=tuple(i for i in items if i.suffix == f".{_SEMANTIC_MODEL}"),
            reports=tuple(i for i in items if i.suffix == f".{_REPORT}"),
            parameter_file=_parameter_file(repo_root.joinpath(*parts)),
        )
        for parts, items in sorted(items_by_project.items())
    ]
