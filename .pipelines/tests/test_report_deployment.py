import json

import pytest

from deploy import DeployedItem, run_deployment
from fakes import assert_failed, template_gateway

PROJECT = ("Template", "Anagrafica Cliente PEP")
MODEL = "Anagrafica Clienti PEP"
REPORT = "Anagrafica Clienti PEP"



def test_report_is_published_to_the_report_workspace_bound_by_connection_to_the_model_in_the_data_workspace(repo):
    repo.add_semantic_model(*PROJECT, MODEL)
    repo.add_report(*PROJECT, REPORT, MODEL)
    repo.commit()
    gateway = template_gateway()

    run_deployment("TEST", repo.root, gateway)

    report_call = next(call for call in gateway.publishes if call.item_types == ("Report",))
    assert report_call.workspace_id == "rp-t-template-id"
    assert report_call.environment == "TEST"
    pbir = json.loads(report_call.staged[f"{REPORT}.Report/definition.pbir"])
    assert pbir["datasetReference"] == {
        "byConnection": {
            "connectionString": "Data Source=powerbi://api.powerbi.com/v1.0/myorg/DS-T TEMPLATE;"
            "initial catalog=Anagrafica Clienti PEP;access mode=readonly;integrated security=ClaimsToken;"
            "semanticmodelid=11111111-2222-3333-4444-555555555555"
        }
    }


def test_model_is_published_before_its_report_and_the_report_is_staged_without_the_model(repo):
    repo.add_semantic_model(*PROJECT, MODEL)
    repo.add_report(*PROJECT, REPORT, MODEL)
    repo.commit()
    gateway = template_gateway()

    run_deployment("TEST", repo.root, gateway)

    assert [(call.workspace_id, call.item_types) for call in gateway.publishes] == [
        ("ds-t-template-id", ("SemanticModel",)),
        ("rp-t-template-id", ("Report",)),
    ]
    assert {path.split("/")[0] for path in gateway.publishes[1].staged_files} == {f"{REPORT}.Report"}


def test_a_report_whose_model_is_missing_from_the_data_workspace_fails_clearly_and_is_not_published(repo):
    repo.add_semantic_model(*PROJECT, MODEL)
    repo.add_report(*PROJECT, REPORT, MODEL)
    repo.commit()
    gateway = template_gateway()
    gateway.unlisted_models.add(MODEL)

    summary = run_deployment("TEST", repo.root, gateway)

    assert_failed(summary, "'Anagrafica Clienti PEP'.*not found in workspace 'DS-T TEMPLATE'")

    assert all(call.item_types != ("Report",) for call in gateway.publishes)


def test_the_committed_report_keeps_its_local_by_path_reference(repo):
    repo.add_semantic_model(*PROJECT, MODEL)
    repo.add_report(*PROJECT, REPORT, MODEL)
    repo.commit()

    run_deployment("TEST", repo.root, template_gateway())

    committed = json.loads((repo.root / "Template/Anagrafica Cliente PEP/Anagrafica Clienti PEP.Report/definition.pbir").read_text())
    assert committed["datasetReference"] == {"byPath": {"path": "../Anagrafica Clienti PEP.SemanticModel"}}
    assert repo.status() == ""


def test_the_deployment_report_lists_the_report_in_its_report_workspace(repo):
    repo.add_semantic_model(*PROJECT, MODEL)
    repo.add_report(*PROJECT, REPORT, MODEL)
    repo.commit()

    report = run_deployment("TEST", repo.root, template_gateway())

    assert (
        DeployedItem("Template", "Anagrafica Cliente PEP", REPORT, "Report", "RP-T TEMPLATE", id="Anagrafica Clienti PEP report id")
        in report.deployed
    )


def test_a_committed_report_without_a_local_by_path_reference_fails_clearly_and_is_not_published(repo):
    repo.add_semantic_model(*PROJECT, MODEL)
    repo.write(
        "Template/Anagrafica Cliente PEP/Anagrafica Clienti PEP.Report/definition.pbir",
        json.dumps({"version": "4.0", "datasetReference": {"byConnection": {"connectionString": "Data Source=..."}}}),
    )
    repo.write(
        "Template/Anagrafica Cliente PEP/Anagrafica Clienti PEP.Report/.platform",
        json.dumps({"metadata": {"type": "Report", "displayName": REPORT}}),
    )
    repo.commit()
    gateway = template_gateway()

    summary = run_deployment("TEST", repo.root, gateway)

    assert_failed(summary, "'Anagrafica Clienti PEP.Report'.*byPath")

    assert all(call.item_types != ("Report",) for call in gateway.publishes)


def test_a_report_whose_by_path_target_is_not_a_semantic_model_in_the_repo_fails_clearly(repo):
    repo.add_report(*PROJECT, REPORT, "Does Not Exist")
    repo.commit()

    summary = run_deployment("TEST", repo.root, template_gateway())

    assert_failed(summary, "'Anagrafica Clienti PEP.Report'.*Does Not Exist.SemanticModel")
