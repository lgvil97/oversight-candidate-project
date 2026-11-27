"""Connection to the local AWS Emulator, for the deployment scripts.

``connect()`` points the AWS SDK at the emulator and refuses to continue unless the account
that answers is the emulator's. Nothing in this folder can reach real AWS by accident.
"""

import os
import sys
from pathlib import Path

PORT = 9297
EMULATOR_ACCOUNT = "000000000000"

POLICY_BUCKET = "expense-validator-policy"
KEY_SECRET = "expense-validator/openrouter-api-key"
RESULTS_TABLE = "expense-validator-results"

# Environment credentials win over the credentials file: real keys would be sent and rejected.
_REAL_CREDENTIAL_VARIABLES = (
    "AWS_ACCESS_KEY_ID", "AWS_SECRET_ACCESS_KEY", "AWS_SESSION_TOKEN", "AWS_PROFILE", "AWS_DEFAULT_PROFILE",
    "AWS_WEB_IDENTITY_TOKEN_FILE", "AWS_ROLE_ARN", "AWS_ROLE_SESSION_NAME",
    "AWS_CONTAINER_CREDENTIALS_RELATIVE_URI", "AWS_CONTAINER_CREDENTIALS_FULL_URI",
    "AWS_CONTAINER_AUTHORIZATION_TOKEN",
)  # fmt: skip


def connect() -> None:
    """Set this process up to talk to the emulator only, and check that it does."""
    state = Path.home() / ".aws" / "emulator" / str(PORT)
    if not (state / "ca.pem").exists():
        sys.exit(f"The emulator is not running (no {state}/ca.pem). Start it with deploy/local/up.sh.")
    for name in _REAL_CREDENTIAL_VARIABLES:
        os.environ.pop(name, None)
    os.environ.update(
        {
            "AWS_ENDPOINT_URL": f"https://127.0.0.1:{PORT}",
            "AWS_SHARED_CREDENTIALS_FILE": str(state / "emulator_credentials"),
            "AWS_CONFIG_FILE": str(state / "config"),
            "AWS_EC2_METADATA_DISABLED": "true",
            "AWS_REGION": "us-east-1",
            "AWS_DEFAULT_REGION": "us-east-1",
            # The emulator runs in Docker: the CA path in its own config is a container path.
            # TLS verification stays on; this run's certificate authority is trusted instead.
            "AWS_CA_BUNDLE": str(state / "ca.pem"),
        }
    )
    import boto3

    account = boto3.client("sts").get_caller_identity()["Account"]
    if account != EMULATOR_ACCOUNT:
        sys.exit(f"Refusing to continue: the account that answered is {account}, not the emulator's.")
