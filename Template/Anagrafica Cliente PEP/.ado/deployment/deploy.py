import argparse
import os
from pathlib import Path

import requests
import yaml
from azure.identity import ClientSecretCredential
from fabric_cicd import deploy_with_config


MODEL_NAME = "Anagrafica Clienti PEP"
REQUIRED_ENV = ("TENANT_ID", "CLIENT_ID", "CLIENT_SECRET")


def set_semantic_model_id(environment, credential, config_path):
    if not environment.startswith("RP-"):
        return

    model_environment = environment.replace("RP-", "DS-", 1)
    workspace_id = yaml.safe_load(config_path.read_text())["core"]["workspace_id"][model_environment]
    token = credential.get_token("https://api.fabric.microsoft.com/.default").token
    response = requests.get(
        f"https://api.fabric.microsoft.com/v1/workspaces/{workspace_id}/items",
        headers={"Authorization": f"Bearer {token}"},
        timeout=30,
    )
    response.raise_for_status()
    models = [
        item
        for item in response.json().get("value", [])
        if item.get("type") == "SemanticModel" and item.get("displayName") == MODEL_NAME
    ]
    if len(models) != 1:
        raise RuntimeError(f"expected one semantic model named '{MODEL_NAME}' in {model_environment}")
    os.environ["SEMANTIC_MODEL_ID"] = models[0]["id"]


def main(argv=None):
    parser = argparse.ArgumentParser(description="Deploy PBIP items using config.yml")
    parser.add_argument("environment", choices=("DS-T", "RP-T", "DS-P", "RP-P"))
    args = parser.parse_args(argv)

    missing = [name for name in REQUIRED_ENV if not os.environ.get(name)]
    if missing:
        parser.error(f"missing environment variables: {', '.join(missing)}")

    credential = ClientSecretCredential(
        tenant_id=os.environ["TENANT_ID"],
        client_id=os.environ["CLIENT_ID"],
        client_secret=os.environ["CLIENT_SECRET"],
    )
    config_path = Path(__file__).with_name("config.yml")
    set_semantic_model_id(args.environment, credential, config_path)
    result = deploy_with_config(
        config_file_path=str(config_path),
        token_credential=credential,
        environment=args.environment,
    )
    print(result.message)


if __name__ == "__main__":
    main()
