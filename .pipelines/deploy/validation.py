import logging
import shutil
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path

import yaml

from deploy.orchestrator import (
    _PARAMETER_FILE,
    ENVIRONMENTS,
    Project,
    _discover_projects,
    _display_name,
    _referenced_model_name,
    _require_binding,
    _staging,
)


@dataclass(frozen=True)
class Problem:
    path: str
    """Repository-relative path of the offending file or folder."""
    message: str


@dataclass
class ValidationReport:
    problems: list[Problem] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return not self.problems


def validate_repository(repo_root: Path) -> ValidationReport:
    """Check every Project without deploying anything or contacting the service (for PR validation).

    Reports must reference their semantic model with a local byPath, and every parameter.yml must pass fabric-cicd's
    parameter validation for each environment and bind every semantic model for each environment. Unfilled
    placeholders are allowed here: the deployment refuses them for the environment being deployed.
    """
    report = ValidationReport()
    try:
        projects = _discover_projects(repo_root)
    except ValueError as error:
        report.problems.append(Problem(".", str(error)))
        return report
    for project in projects:
        for item in project.reports:
            try:
                _referenced_model_name(item)
            except ValueError as error:
                report.problems.append(Problem(_relative(item / "definition.pbir", repo_root), str(error)))
        if project.parameter_file:
            report.problems.extend(_parameter_problems(project, project.parameter_file, repo_root))
    return report


def _parameter_problems(project: Project, parameter_file: Path, repo_root: Path) -> list[Problem]:
    path = _relative(parameter_file, repo_root)
    for env in ENVIRONMENTS:
        errors = _fabric_cicd_errors(project, parameter_file, env)
        if errors is not None:
            return [Problem(path, f"fabric-cicd parameter validation failed for {env}: {errors}")]

    binding = (yaml.safe_load(parameter_file.read_text(encoding="utf-8")) or {}).get("semantic_model_binding")
    if binding is None:
        return []
    problems = []
    for model in project.semantic_models:
        for env in ENVIRONMENTS:
            try:
                _require_binding(binding or {}, _display_name(model), env)
            except ValueError as error:
                problems.append(Problem(path, str(error)))
    return problems


def _fabric_cicd_errors(project: Project, parameter_file: Path, env: str) -> str | None:
    """Run fabric-cicd's offline validation on a staged copy, as the deployment would; None when valid."""
    from fabric_cicd._parameter._utils import validate_parameter_file

    with _staging() as staged_dir, _captured_errors("fabric_cicd") as errors:
        shutil.copy2(parameter_file, staged_dir / _PARAMETER_FILE)
        for model in project.semantic_models:
            shutil.copytree(model, staged_dir / model.name)
        valid = validate_parameter_file(str(staged_dir), ["SemanticModel"], env)
    return None if valid else ("; ".join(errors) or "see the log above")


@contextmanager
def _captured_errors(logger_name: str) -> Iterator[list[str]]:
    messages: list[str] = []

    class Collect(logging.Handler):
        def emit(self, record: logging.LogRecord) -> None:
            messages.append(record.getMessage())

    handler = Collect(level=logging.ERROR)
    logger = logging.getLogger(logger_name)
    logger.addHandler(handler)
    try:
        yield messages
    finally:
        logger.removeHandler(handler)


def _relative(path: Path, repo_root: Path) -> str:
    return path.relative_to(repo_root).as_posix()


def main(argv: list[str] | None = None) -> int:
    import argparse

    from deploy.ado import log_error

    parser = argparse.ArgumentParser(description="Validate PBIP Projects for deployment without contacting the service")
    parser.add_argument("--repo-root", type=Path, default=Path.cwd())
    args = parser.parse_args(argv)

    result = validate_repository(args.repo_root.resolve())
    for problem in result.problems:
        log_error(f"{problem.path}: {problem.message}")
    print("Validation passed." if result.ok else f"Validation failed: {len(result.problems)} problem(s).")
    return 0 if result.ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
