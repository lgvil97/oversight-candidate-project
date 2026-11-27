"""The validator behind an AWS-shaped handler.

    handler(event, context)   the Lambda entry point: reads its settings from the environment
    handle(event, ...)        the same logic with the three AWS clients passed in (tested)

Per request it loads the policy documents and the rule catalogue from S3 and checks one
against the other (a policy document that no longer matches the catalogue fails the request
and names the rule), reads the model key from Secrets Manager, runs the pipeline, stores each
result in DynamoDB under the keys related receipts are looked up by, and returns the rows.
"""

import json
import os
import tempfile
from dataclasses import dataclass
from datetime import UTC, datetime
from decimal import Decimal
from pathlib import Path

import yaml

from validator.classifier import DirectClassifier
from validator.engine.catalogue import Policy, PolicyError, load_policy
from validator.llm import BudgetExceeded, CacheMiss, LLMClient
from validator.loader import receipt_from_record
from validator.models import Receipt
from validator.pipeline import run_pipeline

POLICY_PREFIX = "policy"


@dataclass(frozen=True)
class Settings:
    policy_bucket: str
    key_secret: str
    results_table: str
    offline: bool  # use cached model responses only: no key is used and nothing is spent

    @classmethod
    def from_environment(cls) -> "Settings":
        return cls(
            policy_bucket=os.environ["POLICY_BUCKET"],
            key_secret=os.environ["MODEL_KEY_SECRET"],
            results_table=os.environ["RESULTS_TABLE"],
            offline=os.environ.get("VALIDATOR_OFFLINE", "1") == "1",
        )


def handler(event: dict, context) -> dict:
    """Lambda entry point."""
    import boto3

    return handle(
        event,
        s3=boto3.client("s3"),
        secrets=boto3.client("secretsmanager"),
        dynamodb=boto3.client("dynamodb"),
        settings=Settings.from_environment(),
    )


def handle(event: dict, *, s3, secrets, dynamodb, settings: Settings) -> dict:
    try:
        receipts = _receipts(event)
    except ValueError as error:
        return _response(400, {"error": f"bad request: {error}"})

    try:
        policy = _policy_from_s3(s3, settings.policy_bucket)
    except PolicyError as error:
        # The documents and the catalogue disagree: no decision made now could be trusted.
        return _response(500, {"error": f"policy check failed, nothing was evaluated: {error}"})

    # The key is fetched on every request, so a rotated secret is picked up without a deploy.
    # It is handed straight to the model client, and only for a paid run: it is never put in
    # the environment, a file or a log.
    key = secrets.get_secret_value(SecretId=settings.key_secret)["SecretString"]
    llm = LLMClient(offline=settings.offline, api_key=None if settings.offline else key)
    try:
        rows = run_pipeline(receipts, llm=llm, policy=policy, classifier=DirectClassifier(llm, policy))
    except ValueError as error:
        return _response(400, {"error": f"bad request: {error}"})
    except (BudgetExceeded, CacheMiss) as error:
        return _response(503, {"error": f"model unavailable, nothing was stored: {error}"})

    by_id = {receipt.receipt_id: receipt for receipt in receipts}
    for row in rows:
        dynamodb.put_item(TableName=settings.results_table, Item=_item(by_id[row["receipt_id"]], row))
    return _response(200, rows)


def _receipts(event: dict) -> list[Receipt]:
    """The receipts in the request body: one receipt or a list of them."""
    body = event.get("body")
    if isinstance(body, str):
        try:
            body = json.loads(body, parse_float=Decimal)
        except json.JSONDecodeError as error:
            raise ValueError(f"the body is not valid JSON: {error.msg}") from error
    records = body if isinstance(body, list) else [body]
    if not records:
        raise ValueError("the body holds no receipt")
    receipts = []
    for position, record in enumerate(records, start=1):
        try:
            receipts.append(receipt_from_record(record))
        except ValueError as error:
            raise ValueError(f"receipt {position} is not a valid receipt: {error}") from error
    return receipts


def _policy_from_s3(s3, bucket: str) -> Policy:
    """Download the catalogue and the documents it names, then load them with every check."""
    with tempfile.TemporaryDirectory() as folder:
        config_path = Path(folder) / "policy.yaml"
        docs_dir = Path(folder) / "policy-docs"
        docs_dir.mkdir()
        config_path.write_bytes(_get(s3, bucket, f"{POLICY_PREFIX}/policy.yaml"))
        try:
            catalogue = yaml.safe_load(config_path.read_text(encoding="utf-8"))
            documents = sorted({entry["doc"] for entry in catalogue["rules"].values()})
        except (yaml.YAMLError, AttributeError, KeyError, TypeError) as error:
            raise PolicyError(f"policy.yaml in the bucket cannot be read: {error}") from error
        for name in documents:
            (docs_dir / name).write_bytes(_get(s3, bucket, f"{POLICY_PREFIX}/policy-docs/{name}"))
        return load_policy(config_path=config_path, docs_dir=docs_dir)


def _get(s3, bucket: str, key: str) -> bytes:
    return s3.get_object(Bucket=bucket, Key=key)["Body"].read()


def _item(receipt: Receipt, row: dict) -> dict:
    """A DynamoDB item for one result.

    Besides the receipt ID it carries the three keys a related receipt is found by: employee
    and date, trip, and approval reference. Each has an index. A receipt with no trip or no
    reference leaves that attribute out and so stays out of that index.
    """
    item = {
        "receipt_id": {"S": receipt.receipt_id},
        "disposition": {"S": row["disposition"]},
        "policy_version": {"S": row["policy_version"]},
        "stored_at": {"S": datetime.now(UTC).isoformat(timespec="seconds")},
        "result": {"S": json.dumps(row, ensure_ascii=False)},
    }
    if receipt.transaction_datetime is not None:
        item["employee_date"] = {
            "S": f"{receipt.employee_id}#{receipt.transaction_datetime.date().isoformat()}"
        }
    if receipt.trip_id:
        item["trip_id"] = {"S": receipt.trip_id}
    if receipt.pre_approval_ref:
        item["pre_approval_ref"] = {"S": receipt.pre_approval_ref}
    return item


def _response(status: int, body) -> dict:
    return {
        "statusCode": status,
        "headers": {"content-type": "application/json"},
        "body": json.dumps(body, ensure_ascii=False),
    }
