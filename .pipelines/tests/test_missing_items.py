from deploy import run_deployment
from fakes import FakeFabricGateway

PEP = ("Template", "Anagrafica Cliente PEP")
MODEL = "Anagrafica Clienti PEP"
BIL = ("Finance", "Bilancio")
WORKSPACES = {"DS-T TEMPLATE": "ds-t-template-id", "RP-T TEMPLATE": "rp-t-template-id"}


def _deployed(summary):
    return sorted((item.workspace, item.item_type, item.name) for item in summary.deployed)


def _pep(repo):
    repo.add_semantic_model(*PEP, MODEL)
    repo.add_report(*PEP, MODEL, MODEL)
    repo.write("Template/Anagrafica Cliente PEP/parameter.yml", "find_replace: []\n")
    repo.commit("initial")
    repo.write("README.md", "unrelated\n")
    repo.commit("unrelated change")


def test_an_unchanged_report_missing_from_its_workspace_is_deployed(repo):
    _pep(repo)
    gateway = FakeFabricGateway(workspaces=WORKSPACES, semantic_models={("ds-t-template-id", MODEL): "model-id"})

    summary = run_deployment("TEST", repo.root, gateway)

    assert summary.succeeded, [p.error for p in summary.projects]
    assert _deployed(summary) == [("RP-T TEMPLATE", "Report", MODEL)]
    assert gateway.refreshes == []


def test_an_unchanged_model_missing_from_its_workspace_is_deployed_with_the_reports_that_use_it(repo):
    _pep(repo)
    gateway = FakeFabricGateway(workspaces=WORKSPACES, reports={("rp-t-template-id", MODEL): "report-id"})

    summary = run_deployment("TEST", repo.root, gateway)

    assert summary.succeeded, [p.error for p in summary.projects]
    assert _deployed(summary) == [("DS-T TEMPLATE", "SemanticModel", MODEL), ("RP-T TEMPLATE", "Report", MODEL)]
    assert [r.model_id for r in gateway.refreshes] == [f"{MODEL} id"]


def test_nothing_is_deployed_when_every_unchanged_item_already_exists(repo):
    _pep(repo)
    gateway = FakeFabricGateway(
        workspaces=WORKSPACES,
        semantic_models={("ds-t-template-id", MODEL): "model-id"},
        reports={("rp-t-template-id", MODEL): "report-id"},
    )

    summary = run_deployment("TEST", repo.root, gateway)

    assert summary.projects == []
    assert gateway.publishes == []


def test_an_unchanged_project_whose_workspaces_do_not_exist_is_left_alone(repo):
    _pep(repo)
    repo.add_semantic_model(*BIL, "Bilancio")
    repo.commit("add Bilancio")
    repo.write("README.md", "unrelated again\n")
    repo.commit("unrelated change")
    gateway = FakeFabricGateway(
        workspaces=WORKSPACES,
        semantic_models={("ds-t-template-id", MODEL): "model-id"},
        reports={("rp-t-template-id", MODEL): "report-id"},
    )

    summary = run_deployment("TEST", repo.root, gateway)

    assert summary.projects == []
