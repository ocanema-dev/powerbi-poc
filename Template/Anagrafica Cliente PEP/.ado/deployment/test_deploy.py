import os
import unittest
from unittest.mock import patch

import deploy


class DeployTest(unittest.TestCase):
    @patch("deploy.requests.get")
    @patch("deploy.deploy_with_config")
    @patch("deploy.ClientSecretCredential")
    def test_production_report_uses_production_model(self, credential, deploy_with_config, get):
        credential.return_value.get_token.return_value.token = "token"
        get.return_value.json.return_value = {
            "value": [{"type": "SemanticModel", "displayName": deploy.MODEL_NAME, "id": "prod-model-id"}]
        }
        deploy_with_config.return_value.message = "Deployment completed"

        with patch.dict(os.environ, {name: "value" for name in deploy.REQUIRED_ENV}, clear=True):
            deploy.main(["RP-P"])
            self.assertEqual(os.environ["SEMANTIC_MODEL_ID"], "prod-model-id")

        self.assertIn("7a9eb2ec-5e8d-4e62-ab25-ebb6d0457cbe", get.call_args.args[0])


if __name__ == "__main__":
    unittest.main()
