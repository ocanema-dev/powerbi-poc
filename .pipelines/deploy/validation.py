import logging
import shutil
from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass, field
from pathlib import Path

import yaml

from deploy.orchestrator import ENVIRONMENTS
from deploy.projects import (
    PARAMETER_FILE,
    Project,
    ProjectSettings,
    binding_problems,
    discover_projects,
    load_settings,
    referenced_model_name,
    staging,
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

    Reports must reference their semantic model with a local byPath; every deployment.yml must be valid; every
    parameter.yml must pass fabric-cicd's parameter validation for each environment and, unless the Project disables
    binding and refresh, bind every semantic model for each environment. Unfilled placeholders are allowed here:
    the deployment refuses them for the environment being deployed.
    """
    report = ValidationReport()
    try:
        projects = discover_projects(repo_root)
    except ValueError as error:
        report.problems.append(Problem(".", str(error)))
        return report
    for project in projects:
        for item in project.reports:
            try:
                referenced_model_name(item)
            except ValueError as error:
                report.problems.append(Problem(_relative(item / "definition.pbir", repo_root), str(error)))
        try:
            settings = load_settings(project)
        except ValueError as error:
            assert project.settings_file is not None  # defaults never fail
            report.problems.append(Problem(_relative(project.settings_file, repo_root), str(error)))
            settings = ProjectSettings()
        if project.parameter_file:
            report.problems.extend(
                _parameter_problems(project, project.parameter_file, repo_root, settings.bind_and_refresh)
            )
    return report


def _parameter_problems(project: Project, parameter_file: Path, repo_root: Path, bind: bool) -> list[Problem]:
    path = _relative(parameter_file, repo_root)
    messages: list[str] = []
    for env in ENVIRONMENTS:
        errors = _fabric_cicd_errors(project, parameter_file, env)
        messages += [f"fabric-cicd parameter validation failed for {env}: {error}" for error in errors]
    if not messages and bind:  # only a file fabric-cicd accepts is safe to inspect further
        parameters = yaml.safe_load(parameter_file.read_text(encoding="utf-8")) or {}
        for env in ENVIRONMENTS:
            messages += binding_problems(parameters, project.semantic_models, env)
    return [Problem(path, message) for message in dict.fromkeys(messages)]


def _fabric_cicd_errors(project: Project, parameter_file: Path, env: str) -> list[str]:
    """Run fabric-cicd's offline validation on a staged copy, as the deployment would; empty when valid."""
    from fabric_cicd._parameter._utils import validate_parameter_file

    with staging() as staged_dir, _captured_errors("fabric_cicd") as errors:
        shutil.copy2(parameter_file, staged_dir / PARAMETER_FILE)
        for model in project.semantic_models:
            shutil.copytree(model, staged_dir / model.name)
        valid = validate_parameter_file(str(staged_dir), ["SemanticModel"], env)
    return [] if valid else (errors or ["see the log above"])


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
