import pytest

from deploy import run_deployment
from fakes import RefreshCall, template_gateway
from deploy.gateway import RefreshResult

PROJECT = ("Template", "Anagrafica Cliente PEP")
MODEL = "Anagrafica Clienti PEP"
MODEL_ID = "11111111-2222-3333-4444-555555555555"


def test_a_deployed_semantic_model_is_refreshed_in_its_data_workspace_right_after_it_is_published(repo):
    repo.add_semantic_model(*PROJECT, MODEL)
    repo.add_report(*PROJECT, "Anagrafica Clienti PEP", MODEL)
    repo.commit()
    gateway = template_gateway(MODEL_ID)

    run_deployment("TEST", repo.root, gateway)

    assert gateway.refreshes == [RefreshCall("ds-t-template-id", MODEL_ID, timeout_seconds=3600)]
    assert gateway.events == ["publish SemanticModel", f"refresh {MODEL_ID}", "publish Report"]


def test_a_failed_refresh_fails_the_deployment_with_the_service_error_and_the_report_is_not_published(repo):
    repo.add_semantic_model(*PROJECT, MODEL)
    repo.add_report(*PROJECT, "Anagrafica Clienti PEP", MODEL)
    repo.commit()
    gateway = template_gateway(MODEL_ID)
    gateway.refresh_results[MODEL_ID] = RefreshResult("Failed", "Credentials are missing for the data source")

    with pytest.raises(RuntimeError, match="'Anagrafica Clienti PEP'.*'DS-T TEMPLATE' failed: Credentials are missing"):
        run_deployment("TEST", repo.root, gateway)

    assert all(call.item_types != ("Report",) for call in gateway.publishes)


def test_a_refresh_that_does_not_finish_in_time_fails_the_deployment(repo):
    repo.add_semantic_model(*PROJECT, MODEL)
    repo.commit()
    gateway = template_gateway(MODEL_ID)
    gateway.refresh_results[MODEL_ID] = RefreshResult("TimedOut")

    with pytest.raises(RuntimeError, match="'Anagrafica Clienti PEP'.*did not finish within 15 minutes"):
        run_deployment("TEST", repo.root, gateway, refresh_timeout_seconds=15 * 60)

    assert gateway.refreshes[0].timeout_seconds == 900


def test_only_published_semantic_models_are_refreshed_not_the_models_reports_point_to(repo):
    repo.add_semantic_model("Template", "Modelli", MODEL)
    repo.add_report("Template", "Solo Report", "Report Esterno", MODEL, model_path=f"../../Modelli/{MODEL}.SemanticModel")
    repo.commit()
    gateway = template_gateway(MODEL_ID)

    run_deployment("TEST", repo.root, gateway)

    assert gateway.refreshes == [RefreshCall("ds-t-template-id", MODEL_ID, timeout_seconds=3600)]
