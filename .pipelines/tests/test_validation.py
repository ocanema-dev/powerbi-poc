import json

import pytest

from deploy.validation import validate_repository

PROJECT = ("Template", "Anagrafica Cliente PEP")
MODEL = "Anagrafica Clienti PEP"
PBIR = "Template/Anagrafica Cliente PEP/Anagrafica Clienti PEP.Report/definition.pbir"

VALID_PARAMETERS = """find_replace:
  - find_value: 'expression ws_id = "([0-9a-fA-F-]{36})"'
    replace_value:
      TEST: "<TEST dataflow workspace id>"
      PROD: "<PROD dataflow workspace id>"
    is_regex: "true"
    item_type: "SemanticModel"
    file_path: "**/definition/model.tmdl"
semantic_model_binding:
  models:
    - semantic_model_name: "Anagrafica Clienti PEP"
      connection_id:
        TEST: "00000000-0000-0000-0000-000000000000"
        PROD: "00000000-0000-0000-0000-000000000000"
"""


def _valid_project(repo) -> None:
    repo.add_semantic_model(*PROJECT, MODEL)
    repo.add_report(*PROJECT, MODEL, MODEL)
    repo.write("Template/Anagrafica Cliente PEP/parameter.yml", VALID_PARAMETERS)


def test_a_repository_that_respects_the_rules_passes_even_with_unfilled_placeholders(repo):
    _valid_project(repo)

    result = validate_repository(repo.root)

    assert result.problems == []
    assert result.ok


def test_a_report_bound_by_connection_fails_with_a_message_naming_the_file(repo):
    _valid_project(repo)
    repo.write(PBIR, json.dumps({"version": "4.0", "datasetReference": {"byConnection": {"connectionString": "Data Source=..."}}}))

    result = validate_repository(repo.root)

    assert not result.ok
    assert [p.path for p in result.problems] == [PBIR]
    assert "byPath" in result.problems[0].message


PARAMETER_FILE = "Template/Anagrafica Cliente PEP/parameter.yml"


@pytest.mark.parametrize(
    ("content", "expected"),
    [
        pytest.param("find_replace: [unclosed\n", "Error loading parameter.yml", id="not-yaml"),
        pytest.param("find_and_replace: []\n", "Invalid parameter name 'find_and_replace'", id="unknown-parameter"),
        pytest.param(
            VALID_PARAMETERS.replace("'expression ws_id = \"([0-9a-fA-F-]{36})\"'", "'expression ws_id = \"(unclosed'"),
            "Invalid regex",
            id="invalid-regex",
        ),
        pytest.param(VALID_PARAMETERS.replace('PROD: "00000000-0000-0000-0000-000000000000"', 'PROD: "not-a-guid"'), "is not a valid GUID", id="connection-not-a-guid"),
        pytest.param(
            VALID_PARAMETERS.replace('        PROD: "00000000-0000-0000-0000-000000000000"\n', ""),
            "no PROD connection",
            id="model-without-prod-connection",
        ),
    ],
)
def test_a_malformed_parameter_file_fails_with_a_message_naming_the_file(repo, content, expected):
    _valid_project(repo)
    repo.write(PARAMETER_FILE, content)

    result = validate_repository(repo.root)

    assert not result.ok
    assert {p.path for p in result.problems} == {PARAMETER_FILE}
    assert all(p.message for p in result.problems)
    assert any(expected in p.message for p in result.problems)


def test_a_report_whose_by_path_points_nowhere_fails_with_a_message_naming_the_file(repo):
    _valid_project(repo)
    repo.write(PBIR, json.dumps({"version": "4.0", "datasetReference": {"byPath": {"path": "../Renamed.SemanticModel"}}}))

    result = validate_repository(repo.root)

    assert [(p.path, "Renamed.SemanticModel" in p.message) for p in result.problems] == [(PBIR, True)]


def test_an_item_outside_an_area_project_folder_fails(repo):
    _valid_project(repo)
    repo.write("Loose.SemanticModel/.platform", "{}")

    result = validate_repository(repo.root)

    assert not result.ok
    assert "Loose.SemanticModel" in result.problems[0].message


def test_the_legacy_semantic_model_binding_list_format_is_accepted(repo):
    _valid_project(repo)
    legacy = VALID_PARAMETERS[: VALID_PARAMETERS.index("semantic_model_binding:")] + (
        "semantic_model_binding:\n"
        '  - connection_id: "22222222-2222-2222-2222-222222222222"\n'
        '    semantic_model_name: "Anagrafica Clienti PEP"\n'
    )
    repo.write(PARAMETER_FILE, legacy)

    result = validate_repository(repo.root)

    assert result.problems == []


def test_a_report_without_a_definition_file_is_reported_not_crashed_on(repo):
    _valid_project(repo)
    (repo.root / PBIR).unlink()

    result = validate_repository(repo.root)

    assert [p.path for p in result.problems] == [PBIR]
    assert "definition.pbir" in result.problems[0].message


def test_problems_are_reported_for_every_environment_without_duplicates(repo):
    _valid_project(repo)
    repo.write(PARAMETER_FILE, VALID_PARAMETERS.replace('PROD: "00000000-0000-0000-0000-000000000000"', 'PROD: "not-a-guid"'))

    result = validate_repository(repo.root)

    messages = [p.message for p in result.problems]
    assert len(messages) == len(set(messages))
    assert any("not a valid GUID" in m for m in messages)


SETTINGS_FILE = "Template/Anagrafica Cliente PEP/deployment.yml"


def test_an_invalid_settings_file_fails_with_a_message_naming_the_file(repo):
    _valid_project(repo)
    repo.write(SETTINGS_FILE, "bind_and_refresh: maybe\n")

    result = validate_repository(repo.root)

    assert [p.path for p in result.problems] == [SETTINGS_FILE]
    assert "bind_and_refresh must be true or false" in result.problems[0].message


def test_with_binding_disabled_models_need_no_connection(repo):
    _valid_project(repo)
    repo.write(SETTINGS_FILE, "bind_and_refresh: false\n")
    repo.write(PARAMETER_FILE, VALID_PARAMETERS.replace('        PROD: "00000000-0000-0000-0000-000000000000"\n', ""))

    result = validate_repository(repo.root)

    assert result.problems == []
