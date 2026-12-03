import json

import pytest

from deploy import run_deployment
from fakes import FakeFabricGateway, assert_failed, template_gateway

MODEL_ID = "99999999-8888-7777-6666-555555555555"


def test_prod_deploys_each_area_to_its_prod_data_and_report_workspaces(repo):
    repo.add_semantic_model("Template", "Anagrafica Cliente PEP", "Anagrafica Clienti PEP")
    repo.add_report("Template", "Anagrafica Cliente PEP", "Anagrafica Clienti PEP", "Anagrafica Clienti PEP")
    repo.add_semantic_model("Finance", "Bilancio", "Bilancio")
    repo.add_report("Finance", "Bilancio", "Bilancio", "Bilancio")
    repo.commit()
    gateway = FakeFabricGateway(
        workspaces={
            "DS-P TEMPLATE": "ds-p-template-id",
            "RP-P TEMPLATE": "rp-p-template-id",
            "DS-P FINANCE": "ds-p-finance-id",
            "RP-P FINANCE": "rp-p-finance-id",
        },
        semantic_models={("ds-p-template-id", "Anagrafica Clienti PEP"): MODEL_ID, ("ds-p-finance-id", "Bilancio"): "b"},
    )

    summary = run_deployment("PROD", repo.root, gateway)

    assert sorted((item.workspace, item.item_type, item.name) for item in summary.deployed) == [
        ("DS-P FINANCE", "SemanticModel", "Bilancio"),
        ("DS-P TEMPLATE", "SemanticModel", "Anagrafica Clienti PEP"),
        ("RP-P FINANCE", "Report", "Bilancio"),
        ("RP-P TEMPLATE", "Report", "Anagrafica Clienti PEP"),
    ]
    assert {call.environment for call in gateway.publishes} == {"PROD"}
    template_report = next(c for c in gateway.publishes if c.workspace_id == "rp-p-template-id")
    connection = json.loads(template_report.staged["Anagrafica Clienti PEP.Report/definition.pbir"])["datasetReference"]
    assert connection["byConnection"]["connectionString"] == (
        "Data Source=powerbi://api.powerbi.com/v1.0/myorg/DS-P TEMPLATE;initial catalog=Anagrafica Clienti PEP;"
        f"access mode=readonly;integrated security=ClaimsToken;semanticmodelid={MODEL_ID}"
    )


def test_a_missing_or_inaccessible_target_workspace_fails_clearly_before_anything_is_published(repo):
    repo.add_semantic_model("Template", "Anagrafica Cliente PEP", "Anagrafica Clienti PEP")
    repo.commit()
    gateway = FakeFabricGateway(workspaces={"DS-T TEMPLATE": "ds-t-template-id"})

    summary = run_deployment("PROD", repo.root, gateway)

    assert_failed(summary, "Workspace 'DS-P TEMPLATE' was not found or is not accessible")

    assert gateway.publishes == []


def test_the_project_parameter_file_is_staged_at_the_root_of_the_semantic_model_publish_only(repo):
    repo.add_semantic_model("Template", "Anagrafica Cliente PEP", "Anagrafica Clienti PEP")
    repo.add_report("Template", "Anagrafica Cliente PEP", "Anagrafica Clienti PEP", "Anagrafica Clienti PEP")
    parameters = "find_replace:\n  - find_value: 'x'\n    replace_value:\n      TEST: 'y'\n"
    repo.write("Template/Anagrafica Cliente PEP/parameter.yml", parameters)
    repo.commit()
    gateway = template_gateway()

    run_deployment("TEST", repo.root, gateway)

    model_call, report_call = gateway.publishes
    assert model_call.staged["parameter.yml"] == parameters
    assert "parameter.yml" not in report_call.staged


def test_a_project_without_a_parameter_file_is_published_without_one(repo):
    repo.add_semantic_model("Template", "Anagrafica Cliente PEP", "Anagrafica Clienti PEP")
    repo.commit()
    gateway = template_gateway()

    run_deployment("TEST", repo.root, gateway)

    assert "parameter.yml" not in gateway.publishes[0].staged


def test_a_project_whose_workspace_is_missing_publishes_nothing_while_other_projects_deploy(repo):
    repo.add_semantic_model("Template", "Anagrafica Cliente PEP", "Anagrafica Clienti PEP")
    repo.add_report("Template", "Anagrafica Cliente PEP", "Anagrafica Clienti PEP", "Anagrafica Clienti PEP")
    repo.add_semantic_model("Zeta", "Progetto", "Modello")
    repo.add_report("Zeta", "Progetto", "Report", "Modello")
    repo.commit()
    gateway = template_gateway()
    gateway.workspaces["DS-T ZETA"] = "ds-t-zeta-id"

    summary = run_deployment("TEST", repo.root, gateway)

    zeta = assert_failed(summary, "Workspace 'RP-T ZETA' was not found")
    assert zeta.items == []
    assert "ds-t-zeta-id" not in {call.workspace_id for call in gateway.publishes}
    assert {call.workspace_id for call in gateway.publishes} == {"ds-t-template-id", "rp-t-template-id"}


PLACEHOLDER_PARAMETERS = """find_replace:
  - find_value: 'expression ws_id = "([0-9a-f-]{36})"'
    replace_value:
      TEST: "11111111-1111-1111-1111-111111111111"
      PROD: "<PROD dataflow workspace id>"
    is_regex: "true"
"""


def test_unfilled_placeholders_for_the_target_environment_fail_before_anything_is_published(repo):
    repo.add_semantic_model("Template", "Anagrafica Cliente PEP", "Anagrafica Clienti PEP")
    repo.write("Template/Anagrafica Cliente PEP/parameter.yml", PLACEHOLDER_PARAMETERS)
    repo.commit()
    gateway = FakeFabricGateway(workspaces={"DS-P TEMPLATE": "ds-p-template-id"})

    summary = run_deployment("PROD", repo.root, gateway)

    assert_failed(summary, r"parameter.yml.*PROD.*<PROD dataflow workspace id>")

    assert gateway.publishes == []


def test_placeholders_of_other_environments_do_not_block_the_deployment(repo):
    repo.add_semantic_model("Template", "Anagrafica Cliente PEP", "Anagrafica Clienti PEP")
    repo.write("Template/Anagrafica Cliente PEP/parameter.yml", PLACEHOLDER_PARAMETERS)
    repo.commit()
    gateway = template_gateway()

    run_deployment("TEST", repo.root, gateway)

    assert len(gateway.publishes) == 1


def test_an_all_zero_connection_id_for_the_target_environment_counts_as_an_unfilled_placeholder(repo):
    repo.add_semantic_model("Template", "Anagrafica Cliente PEP", "Anagrafica Clienti PEP")
    repo.write(
        "Template/Anagrafica Cliente PEP/parameter.yml",
        """semantic_model_binding:
  models:
    - semantic_model_name: "Anagrafica Clienti PEP"
      connection_id:
        TEST: "00000000-0000-0000-0000-000000000000"
        PROD: "22222222-2222-2222-2222-222222222222"
""",
    )
    repo.commit()
    gateway = template_gateway()

    summary = run_deployment("TEST", repo.root, gateway)

    assert_failed(summary, "unfilled TEST placeholder values: 00000000-0000-0000-0000-000000000000")

    assert gateway.publishes == []


def _binding(models_block: str) -> str:
    return "semantic_model_binding:\n" + models_block


@pytest.mark.parametrize(
    "binding",
    [
        pytest.param(
            '  models:\n    - semantic_model_name: "Altro"\n      connection_id:\n        TEST: "22222222-2222-2222-2222-222222222222"\n',
            id="model-not-listed",
        ),
        pytest.param(
            '  models:\n    - semantic_model_name: "Anagrafica Clienti PEP"\n      connection_id:\n        PROD: "22222222-2222-2222-2222-222222222222"\n',
            id="no-value-for-target-environment",
        ),
    ],
)
def test_a_semantic_model_not_bound_for_the_target_environment_fails_before_anything_is_published(repo, binding):
    repo.add_semantic_model("Template", "Anagrafica Cliente PEP", "Anagrafica Clienti PEP")
    repo.write("Template/Anagrafica Cliente PEP/parameter.yml", _binding(binding))
    repo.commit()
    gateway = template_gateway()

    summary = run_deployment("TEST", repo.root, gateway)

    assert_failed(summary, "'Anagrafica Clienti PEP' has no TEST connection in semantic_model_binding")

    assert gateway.publishes == []


@pytest.mark.parametrize(
    "binding",
    [
        pytest.param(
            '  models:\n    - semantic_model_name: ["Altro", "Anagrafica Clienti PEP"]\n      connection_id:\n        _ALL_: "22222222-2222-2222-2222-222222222222"\n',
            id="listed-for-all-environments",
        ),
        pytest.param(
            '  default:\n    connection_id:\n      TEST: "22222222-2222-2222-2222-222222222222"\n',
            id="default-connection",
        ),
    ],
)
def test_a_semantic_model_bound_for_the_target_environment_is_deployed(repo, binding):
    repo.add_semantic_model("Template", "Anagrafica Cliente PEP", "Anagrafica Clienti PEP")
    repo.write("Template/Anagrafica Cliente PEP/parameter.yml", _binding(binding))
    repo.commit()
    gateway = template_gateway()

    run_deployment("TEST", repo.root, gateway)

    assert len(gateway.publishes) == 1
