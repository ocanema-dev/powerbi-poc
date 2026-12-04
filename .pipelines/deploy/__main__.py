import argparse
import os
import sys
from pathlib import Path

from deploy.orchestrator import DEFAULT_REFRESH_TIMEOUT_SECONDS, ENVIRONMENTS, run_deployment


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Deploy PBIP projects to Power BI Service with fabric-cicd")
    parser.add_argument("--env", required=True, choices=ENVIRONMENTS)
    parser.add_argument("--repo-root", type=Path, default=Path.cwd())
    parser.add_argument("--all", action="store_true", help="deploy every Project, not only those changed by HEAD")
    parser.add_argument(
        "--refresh-timeout-minutes",
        type=int,
        default=DEFAULT_REFRESH_TIMEOUT_SECONDS // 60,
        help="how long to wait for each semantic model refresh before failing",
    )
    args = parser.parse_args(argv)

    from azure.identity import ClientSecretCredential
    from fabric_cicd import append_feature_flag

    from deploy.fabric_gateway import RestFabricGateway

    # Fail the deployment when semantic_model_binding cannot bind a model to its connection.
    append_feature_flag("enable_strict_semantic_model_binding")
    credential = ClientSecretCredential(
        tenant_id=os.environ["AZURE_TENANT_ID"],
        client_id=os.environ["AZURE_CLIENT_ID"],
        client_secret=os.environ["AZURE_CLIENT_SECRET"],
    )
    report = run_deployment(
        args.env,
        args.repo_root.resolve(),
        RestFabricGateway(credential),
        deploy_all=args.all,
        refresh_timeout_seconds=args.refresh_timeout_minutes * 60,
    )
    if not report.projects:
        print("Nothing to deploy: the last commit changed no Project.")
        return 0
    for project in report.projects:
        if not project.succeeded:
            # Surfaces each failure as an error annotation on the Azure DevOps run.
            print(f"##vso[task.logissue type=error]{_logging_command_text(f'{project.label}: {project.error}')}")
    print("\nDeployment summary\n")
    print(report.to_table())
    return 0 if report.succeeded else 1


def _logging_command_text(message: str, limit: int = 500) -> str:
    """Escape text for an Azure DevOps logging command so service errors cannot end or inject commands."""
    if len(message) > limit:
        message = message[: limit - 1] + "…"
    return message.replace("%", "%AZP25").replace("\r", "%0D").replace("\n", "%0A")


if __name__ == "__main__":
    sys.exit(main())
