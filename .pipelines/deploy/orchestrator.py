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

from deploy.gateway import FabricGateway, PublishFailed
from deploy.projects import (
    PARAMETER_FILE,
    REPORT,
    SEMANTIC_MODEL,
    SETTINGS_FILE,
    Project,
    discover_projects,
    display_name,
    has_hidden_folder,
    ProjectSettings,
    binding_problems,
    load_parameters,
    load_settings,
    referenced_model_name,
    staging,
    without_binding,
)

_ENV_CODES = {"TEST": "T", "PROD": "P"}
ENVIRONMENTS = tuple(_ENV_CODES)
DEFAULT_REFRESH_TIMEOUT_SECONDS = 60 * 60
# Exact types this module raises with a self-explanatory message; anything else (including subclasses such as
# KeyError or JSONDecodeError, which signal bugs or unexpected input) is reported with its type and traceback.
_EXPECTED_ERRORS = (LookupError, ValueError, RuntimeError)
# git's well-known empty tree: diffing a root commit against it lists every file of that commit.
_EMPTY_TREE = "4b825dc642cb6eb9a060e54bf8d69288fbee4904"
# '<...>' for free text, the all-zero GUID where fabric-cicd requires a GUID (e.g. connection ids).
_PLACEHOLDER = re.compile(r"<[^<>]+>|00000000-0000-0000-0000-000000000000")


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
    skipped: str | None = None
    """Why an unchanged Project with items missing from the service was not deployed (not a failure)."""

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
            result = "FAILED (see below)" if not project.succeeded else "SKIPPED (see below)" if project.skipped else "OK"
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
        skipped = [project for project in self.projects if project.skipped]
        if skipped:
            lines += ["", "Skipped:", *(f"{project.label}: {project.skipped}" for project in skipped)]
        return "\n".join(lines)


def run_deployment(
    env: str,
    repo_root: Path,
    gateway: FabricGateway,
    *,
    deploy_all: bool = False,
    refresh_timeout_seconds: int = DEFAULT_REFRESH_TIMEOUT_SECONDS,
) -> DeploymentReport:
    """Deploy what the last commit changed (HEAD's first parent..HEAD) plus any item missing from its target
    workspace, or every Project with deploy_all."""
    env_code = _ENV_CODES[env]
    summary = DeploymentReport()
    resolved: dict[str, Workspace | None] = {}
    existing: dict[tuple[str, str], set[str]] = {}

    def find_workspace(prefix: str, area: str) -> Workspace | None:
        name = _workspace_name(prefix, env_code, area)
        if name not in resolved:
            workspace_id = gateway.resolve_workspace_id(name)
            resolved[name] = Workspace(name, workspace_id) if workspace_id else None
        return resolved[name]

    def workspace(prefix: str, area: str) -> Workspace:
        found = find_workspace(prefix, area)
        if found is None:
            name = _workspace_name(prefix, env_code, area)
            raise LookupError(f"Workspace '{name}' was not found or is not accessible by the deployment identity")
        return found

    def absent(items: tuple[Path, ...], item_type: str, target: Workspace | None) -> tuple[Path, ...]:
        """Items not (yet) in the target workspace; none when the workspace itself does not exist."""
        if target is None or not items:
            return ()
        key = (target.id, item_type)
        if key not in existing:
            existing[key] = gateway.item_names(target.id, item_type)
        return tuple(item for item in items if display_name(item) not in existing[key])

    def missing_items(project: Project) -> Project:
        """The Project's items missing from their target workspaces, plus the reports of a missing model
        (they must be rebound to the newly created model)."""
        models = absent(project.semantic_models, SEMANTIC_MODEL, find_workspace("DS", project.area))
        new_models = {display_name(model) for model in models}
        report_workspace = find_workspace("RP", project.area)
        reports = absent(project.reports, REPORT, report_workspace)
        rebound = tuple(r for r in project.reports if report_workspace and referenced_model_name(r) in new_models)
        return _union(project, replace(project, semantic_models=models, reports=reports + rebound))

    def publish(outcome: ProjectOutcome, items: tuple[Path, ...], item_type: str, target: Workspace,
                prepare: Callable[[Path, Path], None] | None = None,
                parameters: str | None = None) -> list[DeployedItem]:
        if not items:
            return []
        names = [display_name(item) for item in items]  # fail on malformed metadata before publishing anything
        with staging() as staged_dir:
            if parameters is not None:
                (staged_dir / PARAMETER_FILE).write_text(parameters, encoding="utf-8")
            for item in items:
                shutil.copytree(item, staged_dir / item.name)
                if prepare:
                    prepare(item, staged_dir / item.name)
            try:
                gateway.publish(target.id, staged_dir, (item_type,), env)
            except PublishFailed as error:
                raise RuntimeError(f"Publishing {item_type} to workspace '{target.name}' failed: {error}") from error
        published = [DeployedItem(outcome.area, outcome.project, name, item_type, target.name) for name in names]
        outcome.items.extend(published)
        return published

    settings: dict[Project, ProjectSettings] = {}

    def check(project: Project) -> None:
        settings[project] = load_settings(project)
        if project.parameter_file and project.semantic_models:  # reports never use parameter.yml
            parameters = _deployable_parameters(project, settings[project].bind_and_refresh) or {}
            _check_parameters(project.parameter_file, parameters, project.semantic_models, env)
        workspace("DS", project.area)
        if project.reports:
            workspace("RP", project.area)

    def deploy(project: Project, outcome: ProjectOutcome) -> None:
        data_workspace = workspace("DS", project.area)
        models = (
            publish(
                outcome,
                project.semantic_models,
                SEMANTIC_MODEL,
                data_workspace,
                parameters=_staged_parameters(project, settings[project]),
            )
            if project.semantic_models
            else []
        )
        for model in models:
            if settings[project].bind_and_refresh:
                _refresh(model, data_workspace, gateway, refresh_timeout_seconds)
            else:
                model.id = gateway.find_semantic_model_id(data_workspace.id, model.name)
                model.refresh = "Disabled"
        if project.reports:
            report_workspace = workspace("RP", project.area)
            reports = publish(
                outcome,
                project.reports,
                REPORT,
                report_workspace,
                lambda source, staged: _bind_to_semantic_model(source, staged, data_workspace, gateway),
            )
            for report in reports:
                report.id = gateway.find_report_id(report_workspace.id, report.name)

    selected: dict[Project, Project] = {}

    def select(project: Project, changed_items: Project) -> None:
        """Add to a Project's changed items those missing from the target workspaces."""
        selected[project] = _union(project, changed_items, missing_items(project))

    def outcome_for(project: Project) -> ProjectOutcome:
        return ProjectOutcome(
            project.area,
            project.name,
            data_workspace=_workspace_name("DS", env_code, project.area),
            report_workspace=_workspace_name("RP", env_code, project.area) if project.reports else None,
        )

    discovered = discover_projects(repo_root)
    projects: list[Project] = discovered
    # Projects selected only because items are missing from the service: one that cannot be prepared for this
    # environment (e.g. placeholders, broken metadata) is skipped with a warning instead of failing every run.
    catch_up: set[Project] = set()
    if not deploy_all:
        changed = _changed_paths(repo_root)
        projects = []
        for project in discovered:
            changed_items = _only_changed_items(project, _owned_by(project, discovered, changed))
            unchanged = not (changed_items.semantic_models or changed_items.reports)
            outcome = outcome_for(project)
            if not _attempt(outcome, select, project, changed_items):
                summary.projects.append(_as_skipped(outcome) if unchanged else outcome)
            elif (narrowed := selected[project]).semantic_models or narrowed.reports:
                projects.append(narrowed)
                if unchanged:
                    catch_up.add(narrowed)

    # Check every Project before publishing anything, so a misconfigured Project never half-deploys;
    # a failing Project is reported and skipped while the others carry on.
    ready: list[tuple[Project, ProjectOutcome]] = []
    for project in projects:
        outcome = outcome_for(project)
        summary.projects.append(outcome)
        if _attempt(outcome, check, project):
            ready.append((project, outcome))
        elif project in catch_up:
            _as_skipped(outcome)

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


def _as_skipped(outcome: ProjectOutcome) -> ProjectOutcome:
    """Turn the failure of an unchanged Project's catch-up deployment into a skip."""
    outcome.skipped = f"unchanged, but its items missing from the service could not be deployed: {outcome.error}"
    outcome.error = None
    return outcome


def _workspace_name(prefix: str, env_code: str, area: str) -> str:
    return f"{prefix}-{env_code} {area.upper()}"


def _bind_to_semantic_model(source: Path, staged: Path, data_workspace: Workspace, gateway: FabricGateway) -> None:
    """Rewrite the staged report's byPath reference into a byConnection to the model in the data workspace."""
    model_name = referenced_model_name(source)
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


def _deployable_parameters(project: Project, bind_and_refresh: bool) -> dict[str, Any] | None:
    """The Project's fabric-cicd parameters as they will be deployed (binding removed when disabled)."""
    if project.parameter_file is None:
        return None
    parameters = load_parameters(project.parameter_file)
    return parameters if bind_and_refresh else without_binding(parameters)


def _check_parameters(parameter_file: Path, parameters: dict[str, Any], models: tuple[Path, ...], env: str) -> None:
    _reject_unfilled_placeholders(parameters, parameter_file, env)
    problems = binding_problems(parameters, models, env)
    if problems:
        raise ValueError("; ".join(problems))


def _staged_parameters(project: Project, settings: ProjectSettings) -> str | None:
    """parameter.yml content to publish the models with: verbatim, without binding sections when disabled,
    or None when there is nothing left (fabric-cicd rejects an empty parameter file)."""
    if project.parameter_file is None:
        return None
    if settings.bind_and_refresh:
        return project.parameter_file.read_text(encoding="utf-8")
    parameters = _deployable_parameters(project, bind_and_refresh=False)
    if not parameters:
        return None
    return yaml.safe_dump(parameters, sort_keys=False, allow_unicode=True)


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


def _union(project: Project, *selections: Project) -> Project:
    """The Project's items picked by any of the selections, in the Project's own order."""
    return replace(
        project,
        semantic_models=tuple(m for m in project.semantic_models if any(m in s.semantic_models for s in selections)),
        reports=tuple(r for r in project.reports if any(r in s.reports for s in selections)),
    )


def _only_changed_items(project: Project, changed: list[PurePosixPath]) -> Project:
    """Narrow a Project to the items touched by the change set.

    A change inside an item folder selects that item; the Project's parameter or settings file selects its
    semantic models; any other file of the Project selects the whole Project. Hidden folders, and hidden files at the Project root,
    never select anything.
    """
    models: set[str] = set()
    reports: set[str] = set()
    for path in changed:
        inside = path.relative_to(project.relative_dir).parts
        if has_hidden_folder(inside[:-1]) or (len(inside) == 1 and inside[0].startswith(".")):
            continue
        first = inside[0]
        if first.endswith(f".{SEMANTIC_MODEL}"):
            models.add(first)
        elif first.endswith(f".{REPORT}"):
            reports.add(first)
        elif first in (PARAMETER_FILE, SETTINGS_FILE):
            models.update(m.name for m in project.semantic_models)
        else:
            models.update(m.name for m in project.semantic_models)
            reports.update(r.name for r in project.reports)
    return replace(
        project,
        semantic_models=tuple(m for m in project.semantic_models if m.name in models),
        reports=tuple(r for r in project.reports if r.name in reports),
    )


