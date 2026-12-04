from deploy import run_deployment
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
    gateway = FakeFabricGateway(workspaces={"DS-T TEMPLATE": "ds-t-template-id"})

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


def test_folders_that_are_not_projects_are_ignored(repo):
    repo.add_semantic_model("Template", "Anagrafica Cliente PEP", "Anagrafica Clienti PEP")
    repo.write("Template/Anagrafica Cliente PEP/.agents/skills/tdd/SKILL.md", "# skill")
    repo.write(".pipelines/tests/fixtures/Sample.SemanticModel/.platform", "{}")
    repo.commit()
    gateway = FakeFabricGateway(workspaces={"DS-T TEMPLATE": "ds-t-template-id"})

    run_deployment("TEST", repo.root, gateway)

    assert [sorted(_models(call.staged_files)) for call in gateway.publishes] == [["Anagrafica Clienti PEP.SemanticModel"]]


def test_deployment_leaves_the_checked_out_working_tree_untouched(repo):
    repo.add_semantic_model("Template", "Anagrafica Cliente PEP", "Anagrafica Clienti PEP")
    repo.add_report("Template", "Anagrafica Cliente PEP", "Anagrafica Clienti PEP", "Anagrafica Clienti PEP")
    repo.commit()
    gateway = FakeFabricGateway(workspaces={"DS-T TEMPLATE": "ds-t-template-id"})

    run_deployment("TEST", repo.root, gateway)

    assert repo.status() == ""


def _models(files: frozenset[str]) -> set[str]:
    return {f.split("/")[0] for f in files if f.split("/")[0].endswith(".SemanticModel")}
