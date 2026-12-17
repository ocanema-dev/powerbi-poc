import logging

import fabric_cicd
import pytest
import requests
from fabric_cicd._common._exceptions import InputError, PublishError

from deploy.fabric_gateway import RestFabricGateway
from deploy.gateway import PublishFailed


class _NoCredential:
    def get_token(self, *scopes, **kwargs):
        raise AssertionError("no service calls expected")


def _publish_raising(monkeypatch, tmp_path, error: Exception) -> PublishFailed:
    monkeypatch.setattr(fabric_cicd, "FabricWorkspace", lambda **kwargs: object())

    def publish_all_items(workspace):
        raise error

    monkeypatch.setattr(fabric_cicd, "publish_all_items", publish_all_items)
    with pytest.raises(PublishFailed) as raised:
        RestFabricGateway(_NoCredential()).publish("ws-id", tmp_path, ("SemanticModel",), "PROD")  # type: ignore[arg-type]
    return raised.value


def test_a_publish_error_is_translated_with_each_items_own_message(monkeypatch, tmp_path):
    logger = logging.getLogger("test")
    error = PublishError(
        [("Model A", Exception("Unhandled error occurred calling POST. Message: The caller does not have sufficient permissions")),
         ("Model B", Exception("boom"))],
        logger,
    )

    failure = _publish_raising(monkeypatch, tmp_path, error)

    assert str(failure) == (
        "'Model A': Unhandled error occurred calling POST. Message: The caller does not have sufficient permissions; "
        "'Model B': boom"
    )


def test_other_fabric_cicd_errors_are_translated_with_their_message(monkeypatch, tmp_path):
    failure = _publish_raising(monkeypatch, tmp_path, InputError("bad parameter file", logging.getLogger("test")))

    assert str(failure) == "bad parameter file"


def test_a_failed_item_listing_is_reported_with_the_service_status_and_message(monkeypatch):
    response = requests.Response()
    response.status_code = 403
    response._content = b'{"message": "forbidden"}'

    def failing_get(*args, **kwargs):
        return response

    monkeypatch.setattr(requests, "get", failing_get)
    gateway = RestFabricGateway(_TokenCredential())  # type: ignore[arg-type]

    with pytest.raises(RuntimeError, match=r"Listing SemanticModel items of workspace 'ws-id' failed: HTTP 403: .*forbidden"):
        gateway.item_names("ws-id", "SemanticModel")


def test_workspaces_are_resolved_regardless_of_the_casing_of_their_name(monkeypatch):
    response = requests.Response()
    response.status_code = 200
    response._content = b'{"value": [{"displayName": "DS-T Template", "id": "ds-t-template-id"}]}'
    monkeypatch.setattr(requests, "get", lambda *args, **kwargs: response)
    gateway = RestFabricGateway(_TokenCredential())  # type: ignore[arg-type]

    assert gateway.resolve_workspace_id("DS-T TEMPLATE") == "ds-t-template-id"


class _TokenCredential:
    def get_token(self, *scopes, **kwargs):
        return type("Token", (), {"token": "t"})()
