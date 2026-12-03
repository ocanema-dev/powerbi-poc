# PBIP deployment pipeline

Deploys the Power BI projects in this repository to the Power BI Service with
[fabric-cicd](https://microsoft.github.io/fabric-cicd/), driven by `azure-pipelines.yml` at the repo root.

## Conventions

- **Area**: top-level folder (e.g. `Template`). Its semantic models are deployed to `DS-T <AREA>` and its reports
  to `RP-T <AREA>`, where `<AREA>` is the folder name in upper case. (PROD workspaces follow in a later iteration.)
- **Project**: folder under an Area (`<Area>/<Project>/`) containing `*.SemanticModel` and/or `*.Report` items.
  Hidden folders (starting with `.`) are ignored; an item outside `<Area>/<Project>/` fails the run.
- **Report binding**: in git, reports keep `byPath` to their local semantic model so Power BI Desktop keeps working.
  On the agent, the staged copy is rewritten to `byConnection` pointing at the model in `DS-T <AREA>`;
  each Project's models are published before its reports. A report whose model is not found in the data workspace
  fails the run.
- Items are staged flat in a temporary directory, so they land at the workspace root.
  The checked-out repository is never modified: the pipeline fails if `git status` is not clean after deploying.

## One-time setup

1. Create an Entra app registration (service principal) with a client secret and enable the tenant setting
   *Service principals can use Fabric APIs*.
2. Add the service principal as Member or Admin of the target workspaces (e.g. `DS-T TEMPLATE`, `RP-T TEMPLATE`).
3. In Azure DevOps:
   - create a GitHub service connection and a pipeline from `azure-pipelines.yml`;
   - create the variable group `fabric-test` with `AZURE_TENANT_ID`, `AZURE_CLIENT_ID` and the secret
     `AZURE_CLIENT_SECRET`, and authorize the pipeline to use it.

## Local development

```sh
python3 -m venv .venv
.venv/bin/pip install -r .pipelines/requirements-dev.txt
cd .pipelines
../.venv/bin/pytest -q
../.venv/bin/mypy
```

Dependencies are fully pinned in `constraints.txt` (resolved for Python 3.12 on Linux); regenerate it when changing
`requirements*.txt`.

Tests drive `run_deployment` with an in-memory `FakeFabricGateway` against a throw-away git repository;
nothing talks to the Power BI Service.
