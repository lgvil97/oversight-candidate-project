"""Create the validator's AWS resources on the local emulator.

    uv run --extra deploy python deploy/local/deploy.py

- S3: a versioned bucket holding the rule catalogue and the nine policy documents.
- Secrets Manager: the model key. A placeholder by default, because the local run uses cached
  model responses and needs no key; ``--with-key`` stores the real one from ``.env``.
- DynamoDB: the results table, with one index for each way a related receipt is looked up.

The emulator keeps state in memory, so this runs after every start of the emulator.
"""

import argparse
import time
from pathlib import Path

import emulator
from botocore.exceptions import ClientError

from validator.engine.catalogue import CONFIG_PATH, DOCS_DIR

# Index name -> the attribute it is keyed on. Each is hash-only with every attribute projected.
INDEXES = {"by-employee-date": "employee_date", "by-trip": "trip_id", "by-approval": "pre_approval_ref"}
PLACEHOLDER_KEY = "placeholder-no-key-needed-for-an-offline-run"


def _exists(error: ClientError, *codes: str) -> bool:
    return error.response["Error"]["Code"] in codes


def create_policy_bucket(s3) -> None:
    try:
        s3.create_bucket(Bucket=emulator.POLICY_BUCKET)
    except ClientError as error:
        if not _exists(error, "BucketAlreadyOwnedByYou", "BucketAlreadyExists"):
            raise
    s3.put_bucket_versioning(Bucket=emulator.POLICY_BUCKET, VersioningConfiguration={"Status": "Enabled"})
    upload_policy(s3)


def upload_policy(s3, docs_dir: Path = DOCS_DIR, config_path: Path = CONFIG_PATH) -> dict[str, str]:
    """Upload the catalogue and the documents; returns the version ID S3 gave each object."""
    versions = {}
    for key, path in [("policy/policy.yaml", config_path)] + [
        (f"policy/policy-docs/{path.name}", path) for path in sorted(docs_dir.glob("*.md"))
    ]:
        versions[key] = s3.put_object(Bucket=emulator.POLICY_BUCKET, Key=key, Body=path.read_bytes())[
            "VersionId"
        ]
    return versions


def create_key_secret(secrets, value: str) -> None:
    try:
        secrets.create_secret(Name=emulator.KEY_SECRET, SecretString=value)
    except ClientError as error:
        if not _exists(error, "ResourceExistsException"):
            raise


def create_results_table(dynamodb) -> None:
    attributes = ["receipt_id", *INDEXES.values()]
    try:
        dynamodb.create_table(
            TableName=emulator.RESULTS_TABLE,
            BillingMode="PAY_PER_REQUEST",
            KeySchema=[{"AttributeName": "receipt_id", "KeyType": "HASH"}],
            AttributeDefinitions=[{"AttributeName": name, "AttributeType": "S"} for name in attributes],
            GlobalSecondaryIndexes=[
                {
                    "IndexName": index,
                    "KeySchema": [{"AttributeName": attribute, "KeyType": "HASH"}],
                    "Projection": {"ProjectionType": "ALL"},
                }
                for index, attribute in INDEXES.items()
            ],
        )
    except ClientError as error:
        if not _exists(error, "ResourceInUseException"):
            raise
    for _ in range(60):  # a table is CREATING for a moment, as on AWS
        if dynamodb.describe_table(TableName=emulator.RESULTS_TABLE)["Table"]["TableStatus"] == "ACTIVE":
            return
        time.sleep(1)
    raise SystemExit(f"{emulator.RESULTS_TABLE} did not become ACTIVE")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--with-key", action="store_true", help="store the real model key from .env in the secret"
    )
    args = parser.parse_args()

    emulator.connect()
    import boto3

    create_policy_bucket(boto3.client("s3"))
    print(
        f"S3        s3://{emulator.POLICY_BUCKET}/policy/ (versioned): the catalogue and 9 policy documents"
    )

    if args.with_key:
        from validator.llm import _api_key

        create_key_secret(boto3.client("secretsmanager"), _api_key())
        print(f"Secrets   {emulator.KEY_SECRET}: the model key from .env")
    else:
        create_key_secret(boto3.client("secretsmanager"), PLACEHOLDER_KEY)
        print(f"Secrets   {emulator.KEY_SECRET}: a placeholder (the local run is offline and needs no key)")

    create_results_table(boto3.client("dynamodb"))
    print(f"DynamoDB  {emulator.RESULTS_TABLE}: indexes {', '.join(INDEXES)}")
    print("Next: uv run --extra deploy python deploy/local/smoke.py")


if __name__ == "__main__":
    main()
