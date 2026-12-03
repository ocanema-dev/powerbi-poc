import json

import pytest

from deploy import DeployedItem, run_deployment
from fakes import FakeFabricGateway


def test_semantic_model_is_published_to_the_test_data_workspace_of_its_area(repo):
    repo.add_semantic_model("Template", "Anagrafica Cliente PEP", "Anagrafica Clienti PEP")
    repo.commit()
    gateway = FakeFabricGateway(workspaces={"DS-T TEMPLATE": "ds-t-template-id"})

    run_deployment("TEST", repo.root, gateway)

    assert len(gateway.publishes) == 1
    call = gateway.publishes[0]
    assert call.workspace_id == "ds-t-template-id"
    assert call.item_types == ("SemanticModel",)
    assert call.environment == "TEST"


def test_semantic_model_is_staged_flat_so_it_lands_at_the_workspace_root(repo):
    repo.add_semantic_model("Template", "Anagrafica Cliente PEP", "Anagrafica Clienti PEP")
    repo.add_report("Template", "Anagrafica Cliente PEP", "Anagrafica Clienti PEP", "Anagrafica Clienti PEP")
    repo.write("Template/Anagrafica Cliente PEP/Anagrafica Clienti PEP.pbip", "{}")
    repo.commit()
    gateway = _gateway_with_report_workspace()

    run_deployment("TEST", repo.root, gateway)

    assert gateway.publishes[0].staged_files == {
        "Anagrafica Clienti PEP.SemanticModel/.platform",
        "Anagrafica Clienti PEP.SemanticModel/definition.pbism",
        "Anagrafica Clienti PEP.SemanticModel/definition/model.tmdl",
    }


def test_every_project_of_every_area_is_published_to_its_own_area_workspace(repo):
    repo.add_semantic_model("Template", "Anagrafica Cliente PEP", "Anagrafica Clienti PEP")
    repo.add_semantic_model("Template", "Altro Progetto", "Altro Modello")
    repo.add_semantic_model("Finance", "Bilancio", "Bilancio")
    repo.commit()
    gateway = FakeFabricGateway(workspaces={"DS-T TEMPLATE": "ds-t-template-id", "DS-T FINANCE": "ds-t-finance-id"})

    run_deployment("TEST", repo.root, gateway)

    published = sorted((call.workspace_id, model) for call in gateway.publishes for model in _models(call.staged_files))
    assert published == [
        ("ds-t-finance-id", "Bilancio.SemanticModel"),
        ("ds-t-template-id", "Altro Modello.SemanticModel"),
        ("ds-t-template-id", "Anagrafica Clienti PEP.SemanticModel"),
    ]


def test_semantic_models_inside_hidden_folders_are_ignored(repo):
    repo.add_semantic_model("Template", "Anagrafica Cliente PEP", "Anagrafica Clienti PEP")
    repo.add_semantic_model("Template", "Anagrafica Cliente PEP/.agents/samples", "Sample")
    repo.add_semantic_model(".pipelines", "tests/fixtures", "Fixture")
    repo.commit()
    gateway = FakeFabricGateway(workspaces={"DS-T TEMPLATE": "ds-t-template-id"})

    run_deployment("TEST", repo.root, gateway)

    assert [sorted(_models(call.staged_files)) for call in gateway.publishes] == [["Anagrafica Clienti PEP.SemanticModel"]]


def test_deployment_leaves_the_checked_out_working_tree_untouched(repo):
    repo.add_semantic_model("Template", "Anagrafica Cliente PEP", "Anagrafica Clienti PEP")
    repo.add_report("Template", "Anagrafica Cliente PEP", "Anagrafica Clienti PEP", "Anagrafica Clienti PEP")
    repo.commit()
    gateway = _gateway_with_report_workspace()

    run_deployment("TEST", repo.root, gateway)

    assert repo.status() == ""


def test_existing_item_identity_is_preserved_in_what_gets_published(repo):
    logical_id = "bcaf022c-7aea-437d-85eb-c63b9f94ca9a"
    repo.add_semantic_model("Template", "Anagrafica Cliente PEP", "Anagrafica Clienti PEP", logical_id=logical_id)
    repo.commit()
    gateway = FakeFabricGateway(workspaces={"DS-T TEMPLATE": "ds-t-template-id"})

    run_deployment("TEST", repo.root, gateway)

    platform = json.loads(gateway.publishes[0].staged["Anagrafica Clienti PEP.SemanticModel/.platform"])
    assert platform["config"]["logicalId"] == logical_id


def test_a_semantic_model_outside_any_area_is_rejected_with_a_clear_error(repo):
    repo.write("Orphan.SemanticModel/.platform", "{}")
    repo.commit()
    gateway = FakeFabricGateway(workspaces={})

    with pytest.raises(ValueError, match="Orphan.SemanticModel.*<Area>/<Project>"):
        run_deployment("TEST", repo.root, gateway)

    assert gateway.publishes == []


def test_the_deployment_report_lists_each_deployed_semantic_model_and_its_workspace(repo):
    repo.add_semantic_model("Template", "Anagrafica Cliente PEP", "Anagrafica Clienti PEP")
    repo.add_semantic_model("Finance", "Bilancio", "Bilancio")
    repo.commit()
    gateway = FakeFabricGateway(workspaces={"DS-T TEMPLATE": "ds-t-template-id", "DS-T FINANCE": "ds-t-finance-id"})

    report = run_deployment("TEST", repo.root, gateway)

    assert sorted(report.deployed, key=lambda item: item.area) == [
        DeployedItem(area="Finance", project="Bilancio", name="Bilancio", item_type="SemanticModel", workspace="DS-T FINANCE"),
        DeployedItem(
            area="Template",
            project="Anagrafica Cliente PEP",
            name="Anagrafica Clienti PEP",
            item_type="SemanticModel",
            workspace="DS-T TEMPLATE",
        ),
    ]


def _gateway_with_report_workspace() -> FakeFabricGateway:
    return FakeFabricGateway(
        workspaces={"DS-T TEMPLATE": "ds-t-template-id", "RP-T TEMPLATE": "rp-t-template-id"},
        semantic_models={("ds-t-template-id", "Anagrafica Clienti PEP"): "model-id"},
    )


def _models(files: frozenset[str]) -> set[str]:
    return {f.split("/")[0] for f in files if f.split("/")[0].endswith(".SemanticModel")}
