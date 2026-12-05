import json
import subprocess

import pytest

from deploy import run_deployment
from fakes import FakeFabricGateway

PEP = ("Template", "Anagrafica Cliente PEP")
PEP_MODEL = "Anagrafica Clienti PEP"
BIL = ("Finance", "Bilancio")


@pytest.fixture
def two_areas(repo):
    """A repo whose first commit holds one Project in each of two Areas, each with a model and a report."""
    repo.add_semantic_model(*PEP, PEP_MODEL)
    repo.add_report(*PEP, PEP_MODEL, PEP_MODEL)
    repo.add_semantic_model(*BIL, "Bilancio")
    repo.add_report(*BIL, "Bilancio", "Bilancio")
    repo.write("Template/Anagrafica Cliente PEP/parameter.yml", "find_replace: []\n")
    repo.commit("initial")
    return repo


@pytest.fixture
def gateway():
    return FakeFabricGateway(
        workspaces={
            "DS-T TEMPLATE": "ds-t-template-id",
            "RP-T TEMPLATE": "rp-t-template-id",
            "DS-T FINANCE": "ds-t-finance-id",
            "RP-T FINANCE": "rp-t-finance-id",
        },
        semantic_models={("ds-t-template-id", PEP_MODEL): "pep-model-id", ("ds-t-finance-id", "Bilancio"): "bil-model-id"},
        reports={("rp-t-template-id", PEP_MODEL): "pep-report-id", ("rp-t-finance-id", "Bilancio"): "bil-report-id"},
    )


def _deployed(summary):
    return sorted((item.workspace, item.item_type, item.name) for item in summary.deployed)


def test_changing_one_project_deploys_only_that_project(two_areas, gateway):
    two_areas.write("Finance/Bilancio/Bilancio.SemanticModel/definition/model.tmdl", "model Model\n// changed\n")
    two_areas.write("Finance/Bilancio/Bilancio.Report/definition.pbir", two_areas.read("Finance/Bilancio/Bilancio.Report/definition.pbir") + "\n")
    two_areas.commit("change Bilancio")

    summary = run_deployment("TEST", two_areas.root, gateway)

    assert _deployed(summary) == [("DS-T FINANCE", "SemanticModel", "Bilancio"), ("RP-T FINANCE", "Report", "Bilancio")]
    assert [r.model_id for r in gateway.refreshes] == ["bil-model-id"]


def test_a_report_only_change_skips_the_model_and_refresh_and_binds_the_report_to_the_existing_model(two_areas, gateway):
    two_areas.write("Template/Anagrafica Cliente PEP/Anagrafica Clienti PEP.Report/definition/report.json", "{}")
    two_areas.commit("change PEP report")

    summary = run_deployment("TEST", two_areas.root, gateway)

    assert _deployed(summary) == [("RP-T TEMPLATE", "Report", PEP_MODEL)]
    assert gateway.refreshes == []
    staged_pbir = json.loads(gateway.publishes[0].staged[f"{PEP_MODEL}.Report/definition.pbir"])
    assert "semanticmodelid=pep-model-id" in staged_pbir["datasetReference"]["byConnection"]["connectionString"]


def test_a_parameter_file_only_change_deploys_and_refreshes_that_projects_models(two_areas, gateway):
    two_areas.write("Template/Anagrafica Cliente PEP/parameter.yml", "find_replace: []\nkey_value_replace: []\n")
    two_areas.commit("change PEP parameters")

    summary = run_deployment("TEST", two_areas.root, gateway)

    assert _deployed(summary) == [("DS-T TEMPLATE", "SemanticModel", PEP_MODEL)]
    assert [r.model_id for r in gateway.refreshes] == ["pep-model-id"]


@pytest.mark.parametrize(
    "path",
    [
        "README.md",
        ".pipelines/deploy/orchestrator.py",
        "Template/Anagrafica Cliente PEP/.agents/skills/tdd/SKILL.md",
        "Template/Anagrafica Cliente PEP/.agents/samples/Sample.SemanticModel/model.tmdl",
    ],
)
def test_a_commit_touching_only_non_project_files_deploys_nothing(two_areas, gateway, path):
    two_areas.write(path, "changed\n")
    two_areas.commit("housekeeping")

    summary = run_deployment("TEST", two_areas.root, gateway)

    assert summary.deployed == []
    assert gateway.publishes == []
    assert gateway.refreshes == []


def test_deploy_all_deploys_every_project_of_every_area_regardless_of_changes(two_areas, gateway):
    two_areas.write("README.md", "docs only\n")
    two_areas.commit("docs")

    summary = run_deployment("TEST", two_areas.root, gateway, deploy_all=True)

    assert _deployed(summary) == [
        ("DS-T FINANCE", "SemanticModel", "Bilancio"),
        ("DS-T TEMPLATE", "SemanticModel", PEP_MODEL),
        ("RP-T FINANCE", "Report", "Bilancio"),
        ("RP-T TEMPLATE", "Report", PEP_MODEL),
    ]
    assert sorted(r.model_id for r in gateway.refreshes) == ["bil-model-id", "pep-model-id"]


def test_a_merge_commit_deploys_what_the_merge_brought_in_from_its_second_parent(two_areas, gateway):
    two_areas.git("checkout", "-q", "-b", "feature")
    two_areas.write("Finance/Bilancio/Bilancio.Report/definition/report.json", "{}")
    two_areas.commit("feature work")
    two_areas.git("checkout", "-q", "test")
    two_areas.write("README.md", "unrelated\n")
    two_areas.commit("unrelated on test")
    two_areas.git("merge", "-q", "--no-ff", "-m", "merge feature", "feature")

    summary = run_deployment("TEST", two_areas.root, gateway)

    assert _deployed(summary) == [("RP-T FINANCE", "Report", "Bilancio")]


def test_a_hidden_file_at_the_project_root_deploys_nothing(two_areas, gateway):
    two_areas.write("Template/Anagrafica Cliente PEP/.gitignore", "**/.pbi/cache.abf\n")
    two_areas.commit("ignore cache")

    summary = run_deployment("TEST", two_areas.root, gateway)

    assert summary.deployed == []


def test_a_change_in_a_nested_project_deploys_only_the_nearest_project(two_areas, gateway):
    two_areas.add_semantic_model("Template", "Anagrafica Cliente PEP/Storico", "Storico")
    two_areas.commit("add nested project")
    two_areas.write("Template/Anagrafica Cliente PEP/Storico/Storico.SemanticModel/definition/model.tmdl", "changed\n")
    two_areas.commit("change nested project")

    summary = run_deployment("TEST", two_areas.root, gateway)

    assert _deployed(summary) == [("DS-T TEMPLATE", "SemanticModel", "Storico")]


def test_a_report_only_change_is_not_blocked_by_semantic_model_parameter_placeholders(two_areas, gateway):
    two_areas.write("Template/Anagrafica Cliente PEP/parameter.yml", "find_replace:\n  - find_value: 'x'\n    replace_value:\n      TEST: '<TEST value>'\n")
    two_areas.commit("parameters with placeholders")
    two_areas.write(f"Template/Anagrafica Cliente PEP/{PEP_MODEL}.Report/definition/report.json", "{}")
    two_areas.commit("change PEP report")

    summary = run_deployment("TEST", two_areas.root, gateway)

    assert _deployed(summary) == [("RP-T TEMPLATE", "Report", PEP_MODEL)]


def test_a_shallow_clone_fails_clearly_instead_of_deploying_everything(two_areas, gateway, tmp_path):
    two_areas.write("README.md", "second commit\n")
    two_areas.commit("second")
    shallow = tmp_path / "shallow"
    subprocess.run(["git", "clone", "-q", "--depth", "1", f"file://{two_areas.root}", str(shallow)], check=True)

    with pytest.raises(RuntimeError, match="shallow clone.*fetchDepth: 0"):
        run_deployment("TEST", shallow, gateway)

    assert gateway.publishes == []
