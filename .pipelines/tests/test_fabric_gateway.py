import logging

import fabric_cicd
import pytest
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
