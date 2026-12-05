import yaml

from deploy import run_deployment
from fakes import assert_failed, template_gateway

PROJECT_DIR = "Template/Anagrafica Cliente PEP"
MODEL = "Anagrafica Clienti PEP"
PARAMETERS = """find_replace:
  - find_value: 'expression ws_id = "([0-9a-fA-F-]{36})"'
    replace_value:
      TEST: "11111111-1111-1111-1111-111111111111"
    is_regex: "true"
semantic_model_binding:
  models:
    - semantic_model_name: "Anagrafica Clienti PEP"
      connection_id:
        TEST: "00000000-0000-0000-0000-000000000000"
"""


def _project(repo, settings: str | None) -> None:
    repo.add_semantic_model("Template", "Anagrafica Cliente PEP", MODEL)
    repo.add_report("Template", "Anagrafica Cliente PEP", MODEL, MODEL)
    repo.write(f"{PROJECT_DIR}/parameter.yml", PARAMETERS)
    if settings is not None:
        repo.write(f"{PROJECT_DIR}/deployment.yml", settings)
    repo.commit()


def test_a_project_can_disable_binding_and_refresh_and_still_deploys_model_and_report(repo):
    _project(repo, "bind_and_refresh: false\n")
    gateway = template_gateway()

    summary = run_deployment("TEST", repo.root, gateway)

    assert summary.succeeded, [p.error for p in summary.projects]
    assert gateway.refreshes == []
    assert [call.item_types for call in gateway.publishes] == [("SemanticModel",), ("Report",)]
    staged_parameters = yaml.safe_load(gateway.publishes[0].staged["parameter.yml"])
    assert "semantic_model_binding" not in staged_parameters
    assert staged_parameters["find_replace"][0]["replace_value"] == {"TEST": "11111111-1111-1111-1111-111111111111"}
    assert [(i.item_type, i.refresh) for i in summary.deployed] == [("SemanticModel", "Disabled"), ("Report", None)]
    assert "deployment.yml" not in gateway.publishes[0].staged


def test_binding_and_refresh_stay_enabled_without_a_settings_file(repo):
    _project(repo, None)
    gateway = template_gateway()

    summary = run_deployment("TEST", repo.root, gateway)

    assert_failed(summary, "unfilled TEST placeholder values: 00000000-0000-0000-0000-000000000000")


def test_an_invalid_settings_file_fails_its_project_before_anything_is_published(repo):
    _project(repo, "bind_and_refresh: nope\nrefresh: false\n")
    gateway = template_gateway()

    summary = run_deployment("TEST", repo.root, gateway)

    assert_failed(summary, r"deployment\.yml.*bind_and_refresh must be true or false.*unknown setting 'refresh'")
    assert gateway.publishes == []


def test_changing_only_the_settings_file_redeploys_the_projects_models(repo):
    _project(repo, "bind_and_refresh: false\n")
    repo.write(f"{PROJECT_DIR}/deployment.yml", "bind_and_refresh: false\n# keep disabled until #10\n")
    repo.commit("touch settings")
    gateway = template_gateway()
    gateway.reports[("rp-t-template-id", MODEL)] = "report-id"  # already deployed, so only the change counts

    summary = run_deployment("TEST", repo.root, gateway)

    assert [(i.item_type, i.name) for i in summary.deployed] == [("SemanticModel", MODEL)]


def test_a_parameter_file_with_only_a_binding_is_not_staged_when_binding_is_disabled(repo):
    _project(repo, "bind_and_refresh: false\n")
    repo.write(f"{PROJECT_DIR}/parameter.yml", PARAMETERS[PARAMETERS.index("semantic_model_binding:") :])
    repo.commit("binding-only parameters")
    gateway = template_gateway()

    summary = run_deployment("TEST", repo.root, gateway)

    assert summary.succeeded, [p.error for p in summary.projects]
    assert "parameter.yml" not in gateway.publishes[0].staged


def test_the_legacy_gateway_binding_key_is_also_dropped_when_binding_is_disabled(repo):
    _project(repo, "bind_and_refresh: false\n")
    legacy = PARAMETERS[: PARAMETERS.index("semantic_model_binding:")] + (
        'gateway_binding:\n  - gateway_id: "22222222-2222-2222-2222-222222222222"\n    dataset_name: ["Anagrafica Clienti PEP"]\n'
    )
    repo.write(f"{PROJECT_DIR}/parameter.yml", legacy)
    repo.commit("legacy binding")
    gateway = template_gateway()

    run_deployment("TEST", repo.root, gateway)

    assert "gateway_binding" not in yaml.safe_load(gateway.publishes[0].staged["parameter.yml"])


def test_a_parameter_file_that_is_not_a_mapping_fails_its_project_clearly(repo):
    _project(repo, None)
    repo.write(f"{PROJECT_DIR}/parameter.yml", "- find_replace\n")
    repo.commit("list parameters")

    summary = run_deployment("TEST", repo.root, template_gateway())

    assert_failed(summary, r"parameter\.yml.*must be a mapping")


def test_the_model_id_is_reported_when_refresh_is_disabled(repo):
    _project(repo, "bind_and_refresh: false\n")

    summary = run_deployment("TEST", repo.root, template_gateway(model_id="the-model-id"))

    assert [(i.item_type, i.id) for i in summary.deployed][0] == ("SemanticModel", "the-model-id")
