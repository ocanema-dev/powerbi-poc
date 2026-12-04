import argparse
import os
import sys
from pathlib import Path

from deploy.orchestrator import ENVIRONMENTS, run_deployment


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Deploy PBIP projects to Power BI Service with fabric-cicd")
    parser.add_argument("--env", required=True, choices=ENVIRONMENTS)
    parser.add_argument("--repo-root", type=Path, default=Path.cwd())
    args = parser.parse_args(argv)

    from azure.identity import ClientSecretCredential

    from deploy.fabric_gateway import RestFabricGateway

    credential = ClientSecretCredential(
        tenant_id=os.environ["AZURE_TENANT_ID"],
        client_id=os.environ["AZURE_CLIENT_ID"],
        client_secret=os.environ["AZURE_CLIENT_SECRET"],
    )
    report = run_deployment(args.env, args.repo_root.resolve(), RestFabricGateway(credential))
    for item in report.deployed:
        print(f"Deployed {item.item_type} '{item.name}' ({item.area}/{item.project}) -> {item.workspace}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
