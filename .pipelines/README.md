# PBIP deployment pipeline

Deploys the Power BI projects in this repository to the Power BI Service with
[fabric-cicd](https://microsoft.github.io/fabric-cicd/), driven by `azure-pipelines.yml` at the repo root.

## Conventions

- **Environment**: branch `test` deploys to `TEST`, branch `main` deploys to `PROD`.
- **Area**: top-level folder (e.g. `Template`). Its semantic models are deployed to `DS-<E> <AREA>` and its reports
  to `RP-<E> <AREA>`, where `<E>` is `T` (TEST) or `P` (PROD) and `<AREA>` is the folder name in upper case.
  All target workspaces are checked first: a missing or inaccessible one fails the run before anything is published.
- **Project**: folder under an Area (`<Area>/<Project>/`) containing `*.SemanticModel` and/or `*.Report` items.
  Hidden folders (starting with `.`) are ignored; an item outside `<Area>/<Project>/` fails the run.
- **What gets deployed**: only what the last commit changed (`HEAD^1..HEAD`, so a PR merge deploys everything it
  brought in). Each changed path belongs to its nearest Project. A change inside an item folder deploys just that item
  (a model's report keeps working: it is bound by the model's id, which does not change); a change to a Project's
  `parameter.yml` deploys its semantic models; any other file of a Project deploys the whole Project. Changes outside
  Projects (pipeline code, docs) and in hidden folders or hidden files at a Project root (`.agents`, `.gitignore`)
  deploy nothing; commits touching only `*.md`, `.agents` or `skills-lock.json` do not even trigger the pipeline.
  A report-only change publishes just the report, bound to the model already in the data workspace, without refreshing
  it or checking the Project's `parameter.yml`.
  - **Missing items are deployed too**: an unchanged model or report that does not exist yet in its target workspace
    (first deployment to an environment, or deleted in the service) is deployed in the same run, so a first deployment
    needs no **deployAll**. A missing model also redeploys the reports that use it, so they bind to the new model.
    Items are matched by display name; every run lists the items of each Area's workspaces. A Project whose target
    workspace does not exist is left alone unless it changed. An unchanged Project whose missing items cannot be
    deployed in this environment (placeholders left in `parameter.yml`, broken item metadata, a workspace that cannot
    be listed) is **skipped**: it is listed as `SKIPPED` with the reason and raised as a warning, without failing the
    run. Once a catch-up deployment starts publishing, a failure counts like any other.
  - Apart from missing items, only the **last commit** is considered: when a push contains several commits, or a
    previous run failed, earlier changes are not redeployed. Run the pipeline manually with **deployAll** to deploy every Project in that case,
    after a force-push, or to recover from drift.
    Diffing against the last successful deployment instead is tracked in #11.
  - Deleting or renaming an item, Project or Area does not remove the old item from the service; delete it there by hand.
  - The checkout needs full history (`fetchDepth: 0`); a shallow clone fails the run instead of deploying everything.
- **Report binding**: in git, reports keep `byPath` to their local semantic model so Power BI Desktop keeps working.
  On the agent, the staged copy is rewritten to `byConnection` pointing at the model in `DS-<E> <AREA>`;
  each Project's models are published before its reports. A report whose model is not found in the data workspace
  fails the run.
- **Environment values**: a Project may have a fabric-cicd `parameter.yml` next to its `.pbip`, with `TEST` / `PROD`
  values (e.g. the Gen1 dataflow GUIDs in the model's M parameters). It is copied to the root of the semantic model
  staging directory, so fabric-cicd applies it to every semantic model of the Project; the committed model keeps its
  DEV values for Power BI Desktop. A placeholder left as the value for the target environment (`<...>`, or the
  all-zero GUID where fabric-cicd requires a GUID, e.g. connection ids) fails the run before anything is published.
- **Project settings**: a Project may have a `deployment.yml` next to its `.pbip`, read only by the pipeline
  (fabric-cicd rejects unknown keys in `parameter.yml`). Today it has one setting:
  ```yaml
  bind_and_refresh: false   # default true
  ```
  With `false`, the Project's semantic models are published with `parameter.yml` minus its `semantic_model_binding`
  (and legacy `gateway_binding`) section, or without a parameter file if nothing else is left; they are not bound
  to a connection and are not refreshed (the summary shows refresh `Disabled`, with the model id); connection
  ids may stay placeholders and models need no binding entry. Reports are still published and bound to their model.
  Configure the connection and refresh in the service by hand. A change to `deployment.yml` redeploys the Project's
  semantic models; an invalid file fails its Project (and the PR validation).
- **Binding and refresh** (unless disabled in `deployment.yml`): after a Project's semantic models are published,
  fabric-cicd binds each one to the cloud
  connection set in `semantic_model_binding` of its `parameter.yml` (strict mode: a binding failure fails the run).
  Each published model is then refreshed through the Power BI REST API and the pipeline waits for it
  (`--refresh-timeout-minutes`, default 60; template parameter `refreshTimeoutMinutes`). A failed or timed-out refresh
  fails the run and the Project's reports are not published. Reports are published only after their model refreshed.
  - Before publishing, every semantic model of a Project with `semantic_model_binding` must have a connection for the
    target environment (listed by name, or via `default`; `_ALL_` counts), because fabric-cicd silently skips models
    without one. fabric-cicd also skips a model that has no data source connection yet; its refresh then fails.
  - Refreshes run one after another, so the job timeout (template parameter `jobTimeoutMinutes`, default 180) must
    exceed `refreshTimeoutMinutes` x the models refreshed in one run. Microsoft-hosted agents cap jobs at 60 minutes on
    the free tier of private projects.
  - A timed-out refresh is not cancelled: it keeps running in the service. Each deployment uses one refresh; on
    Pro (shared capacity) workspaces that counts against the 8 scheduled refreshes per day.
  - A failed refresh leaves that Project partly deployed: its new models are live while its reports keep the
    previous version.
- **Failures and summary**: every Project is checked first (workspaces, `parameter.yml`); a Project failing its checks
  publishes nothing. Then every remaining Project is deployed; a failure stops only that Project and the others carry
  on. When the service rejects a publish, the Project's error names the workspace and gives the service's message for
  each item (e.g. a missing workspace role: "The caller does not have sufficient permissions"), without a traceback.
  The log ends with a summary table (Project, item, type, workspace, id, refresh status, result), each failed
  Project is raised as an error annotation on the run, and the run fails if any Project failed. Problems that concern
  the whole repository (an item outside `<Area>/<Project>/`, a shallow clone) still fail the run up front.
  A malformed or incomplete `parameter.yml` therefore only skips its own Project; the PR validation pipeline is the
  place that rejects it before it reaches `test` / `main`. Full error texts are listed below the table.
- **PR validation** (`.pipelines/pr-validation.yml`): on every pull request to `test` or `main` it typechecks and
  tests these scripts, then runs `python -m deploy.validation`, which checks every Project without deploying or
  contacting the service, and without credentials:
  - every report references its semantic model with a local `byPath` that points to a model in the repository
    (catches a report rebound to the service in Power BI Desktop and committed by mistake);
  - every `parameter.yml` passes fabric-cicd's parameter validation for `TEST` and `PROD`, and binds every semantic
    model of its Project for each environment when it uses `semantic_model_binding` (unless the Project's
    `deployment.yml` disables binding and refresh);
  - every `deployment.yml` is valid;
  - every item sits in `<Area>/<Project>/`.

  Unfilled placeholders are allowed here; the deployment refuses them for the environment being deployed.
  Each problem names the offending file and is raised as an error annotation on the run.
- Items are staged flat in a temporary directory, so they land at the workspace root.
  The checked-out repository is never modified: the pipeline fails if `git status` is not clean after deploying.

## One-time setup

1. Create an Entra app registration (service principal) with a client secret and enable the tenant setting
   *Service principals can use Fabric APIs*.
2. Add the service principal as Member or Admin of the target workspaces (`DS-T`, `RP-T`, `DS-P`, `RP-P` + `<AREA>`).
3. In Azure DevOps:
   - create a GitHub service connection and a pipeline from `azure-pipelines.yml`;
   - create the variable groups `fabric-test` and `fabric-prod`, each with `AZURE_TENANT_ID`, `AZURE_CLIENT_ID` and the
     secret `AZURE_CLIENT_SECRET`, and authorize the pipeline to use them;
   - create the environments `powerbi-test` and `powerbi-prod` (add approvals/checks on `powerbi-prod` if desired).
4. For each environment, create a **cloud connection** of type *Power Platform Dataflows* (Manage connections and
   gateways). The connector only supports OAuth with an organizational account, so a user with access to that
   environment's dataflows must sign in, and the OAuth credentials must be renewed when they expire.
   Share the connection with the service principal (role *User*) and put its id in `semantic_model_binding`.
   Give the service principal access to the workspaces hosting the dataflows.
5. Protect `main` on GitHub so PROD changes only arrive through a PR from `test`.
6. Create a second Azure DevOps pipeline from `.pipelines/pr-validation.yml` (same GitHub service connection,
   preferably the Azure Pipelines GitHub App so it reports status checks). It needs no variable group. Open a PR once
   so GitHub learns the check name, then in GitHub → Settings → Branches add a protection rule for `test` and for
   `main` with *Require status checks to pass before merging* and select that check. Its name comes from the ADO
   pipeline and, with the GitHub App, may include the job, e.g. `<pipeline name> (Validate PBIP projects)`;
   pick the one that appears on the PR.
7. Fill in the `TEST` / `PROD` values of each Project's `parameter.yml`.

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
