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
    if not report.deployed:
        print("Nothing to deploy: the last commit changed no Project.")
    for item in report.deployed:
        print(f"Deployed {item.item_type} '{item.name}' ({item.area}/{item.project}) -> {item.workspace}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
