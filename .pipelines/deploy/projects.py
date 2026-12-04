"""PBIP repository layout: Areas, Projects and their items, shared by deployment and PR validation."""

import json
import tempfile
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any

import yaml

SEMANTIC_MODEL = "SemanticModel"
REPORT = "Report"
PARAMETER_FILE = "parameter.yml"
SETTINGS_FILE = "deployment.yml"
"""Optional per-Project deployment settings, read by the pipeline only (fabric-cicd rejects unknown keys in
parameter.yml, so they cannot live there)."""


@dataclass(frozen=True)
class ProjectSettings:
    bind_and_refresh: bool = True
    """Bind semantic models to their semantic_model_binding connection and refresh them after publishing.
    When False, both are skipped and the item's refresh status reads "Disabled"."""


@dataclass(frozen=True)
class Project:
    area: str
    name: str
    semantic_models: tuple[Path, ...]
    reports: tuple[Path, ...]
    parameter_file: Path | None
    settings_file: Path | None = None

    @property
    def relative_dir(self) -> PurePosixPath:
        return PurePosixPath(self.area, self.name)


def display_name(item: Path) -> str:
    platform = item / ".platform"
    try:
        return str(json.loads(platform.read_text(encoding="utf-8"))["metadata"]["displayName"])
    except (OSError, ValueError, KeyError, TypeError) as error:
        raise ValueError(f"'{item.name}/.platform' has no metadata.displayName ({type(error).__name__}: {error})")


def referenced_model_name(report: Path) -> str:
    """Display name of the semantic model the committed report points to through its local byPath reference."""
    try:
        pbir = json.loads((report / "definition.pbir").read_text(encoding="utf-8"))
        by_path = pbir["datasetReference"].get("byPath", {}).get("path")
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as error:
        raise ValueError(
            f"Report '{report.name}' has no readable definition.pbir with a datasetReference "
            f"({type(error).__name__}: {error})"
        )
    if not by_path:
        raise ValueError(
            f"Report '{report.name}' must reference its semantic model with a local byPath in git; "
            "rebind it to the local model in Power BI Desktop"
        )
    model = (report / by_path).resolve()
    if not (model / ".platform").is_file():
        raise ValueError(f"Report '{report.name}' byPath '{by_path}' does not point to a semantic model in the repository")
    return display_name(model)


def binding_problems(parameters: dict[str, Any], semantic_models: tuple[Path, ...], env: str) -> list[str]:
    """Semantic models left without a connection for `env` by a parameter file's semantic_model_binding.

    fabric-cicd silently skips such models, so deployment and PR validation refuse them up front.
    Parameter files without semantic_model_binding bind nothing and are not checked.
    """
    if "semantic_model_binding" not in parameters:
        return []
    binding = parameters["semantic_model_binding"] or {}
    return [
        f"Semantic model '{name}' has no {env} connection in semantic_model_binding"
        for name in map(display_name, semantic_models)
        if not _is_bound(binding, name, env)
    ]


def _is_bound(binding: dict[str, Any] | list[Any], model_name: str, env: str) -> bool:
    def names(entry: dict[str, Any]) -> list[Any]:
        value = entry.get("semantic_model_name")
        return value if isinstance(value, list) else [value]

    if isinstance(binding, list):  # legacy format: one connection per model, for every environment
        return any(isinstance(entry, dict) and model_name in names(entry) for entry in binding)

    def has_env(connection_id: Any) -> bool:
        return isinstance(connection_id, dict) and any(k in connection_id for k in (env, "_ALL_"))

    for entry in binding.get("models") or []:
        if isinstance(entry, dict) and model_name in names(entry) and has_env(entry.get("connection_id")):
            return True
    return has_env((binding.get("default") or {}).get("connection_id"))


def _project_file(project_dir: Path, name: str) -> Path | None:
    candidate = project_dir / name
    return candidate if candidate.is_file() else None


def load_settings(project: Project) -> ProjectSettings:
    """The Project's deployment settings; defaults when it has no settings file. Raises ValueError if invalid."""
    if project.settings_file is None:
        return ProjectSettings()
    try:
        raw = yaml.safe_load(project.settings_file.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as error:
        raise ValueError(f"'{SETTINGS_FILE}' of '{project.name}' cannot be read: {error}")
    raw = {} if raw is None else raw
    if not isinstance(raw, dict):
        raise ValueError(f"'{SETTINGS_FILE}' of '{project.name}' must be a mapping of settings")
    errors = [f"unknown setting '{key}'" for key in raw if key != "bind_and_refresh"]
    bind_and_refresh = raw.get("bind_and_refresh", True)
    if not isinstance(bind_and_refresh, bool):
        errors.insert(0, f"bind_and_refresh must be true or false, not {bind_and_refresh!r}")
    if errors:
        raise ValueError(f"'{SETTINGS_FILE}' of '{project.name}' is invalid: {'; '.join(errors)}")
    return ProjectSettings(bind_and_refresh=bind_and_refresh)


_BINDING_KEYS = ("semantic_model_binding", "gateway_binding")  # gateway_binding: fabric-cicd's legacy name


def load_parameters(parameter_file: Path) -> dict[str, Any]:
    """The parameter file as a mapping (empty if blank). Raises ValueError if it is not a YAML mapping."""
    try:
        parameters = yaml.safe_load(parameter_file.read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as error:
        raise ValueError(f"'{parameter_file}' cannot be read: {error}")
    if parameters is None:
        return {}
    if not isinstance(parameters, dict):
        raise ValueError(f"'{parameter_file}' must be a mapping of fabric-cicd parameters")
    return parameters


def without_binding(parameters: dict[str, Any]) -> dict[str, Any]:
    """Parameters as deployed when binding is disabled: every connection binding section removed."""
    return {key: value for key, value in parameters.items() if key not in _BINDING_KEYS}


def has_hidden_folder(folders: tuple[str, ...]) -> bool:
    return any(folder.startswith(".") for folder in folders)


@contextmanager
def staging() -> Iterator[Path]:
    with tempfile.TemporaryDirectory(prefix="stage-") as stage:
        yield Path(stage)


def discover_projects(repo_root: Path) -> list[Project]:
    items_by_project: dict[tuple[str, ...], list[Path]] = {}
    for item in sorted(p for t in (SEMANTIC_MODEL, REPORT) for p in repo_root.rglob(f"*.{t}")):
        relative = item.relative_to(repo_root)
        if not item.is_dir() or has_hidden_folder(relative.parts):
            continue
        if len(relative.parts) < 3:
            raise ValueError(f"'{relative}' is not inside a Project: expected <Area>/<Project>/{item.name}")
        items_by_project.setdefault(relative.parts[:-1], []).append(item)
    return [
        Project(
            area=parts[0],
            name="/".join(parts[1:]),
            semantic_models=tuple(i for i in items if i.suffix == f".{SEMANTIC_MODEL}"),
            reports=tuple(i for i in items if i.suffix == f".{REPORT}"),
            parameter_file=_project_file(repo_root.joinpath(*parts), PARAMETER_FILE),
            settings_file=_project_file(repo_root.joinpath(*parts), SETTINGS_FILE),
        )
        for parts, items in sorted(items_by_project.items())
    ]

