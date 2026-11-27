"""Send receipts through the deployed validator on the local emulator and check the results.

    uv run --extra deploy python deploy/local/smoke.py

1. RCP-001, RCP-014 and RCP-028 must come back pass, flag and review.
2. Each result must be in DynamoDB and findable by employee and date.
3. A policy document uploaded with one threshold changed must make the next request fail and
   name the rule; restoring the document must make it work again.

It uses cached model responses, so it costs nothing.
"""

import json
import os
import tempfile
from pathlib import Path

import emulator

import deploy
from validator.engine.catalogue import DOCS_DIR
from validator.llm import LLMClient

RECEIPTS_PATH = Path(__file__).resolve().parents[2] / "data" / "receipts.jsonl"
EXPECTED = {"RCP-001": "pass", "RCP-014": "flag", "RCP-028": "review"}
MEALS = "meals-and-entertainment-policy.md"


def check(condition: bool, what: str) -> None:
    print(f"  {'ok  ' if condition else 'FAIL'} {what}")
    if not condition:
        raise SystemExit(1)


def main() -> None:
    emulator.connect()
    os.environ.update(
        {
            "POLICY_BUCKET": emulator.POLICY_BUCKET,
            "MODEL_KEY_SECRET": emulator.KEY_SECRET,
            "RESULTS_TABLE": emulator.RESULTS_TABLE,
            "VALIDATOR_OFFLINE": "1",
        }
    )
    import boto3
    from handler import handler

    s3, dynamodb = boto3.client("s3"), boto3.client("dynamodb")
    spent_before = LLMClient().spent_usd()
    records = [json.loads(line) for line in RECEIPTS_PATH.read_text(encoding="utf-8").splitlines()]
    event = {"body": json.dumps([record for record in records if record["receipt_id"] in EXPECTED])}

    print("1. Three receipts through the handler")
    response = handler(event, None)
    check(response["statusCode"] == 200, "the request succeeds")
    rows = {row["receipt_id"]: row for row in json.loads(response["body"])}
    for receipt_id, disposition in EXPECTED.items():
        check(rows[receipt_id]["disposition"] == disposition, f"{receipt_id} is {disposition}")

    print("2. Results stored in DynamoDB and found through an index")
    stored = dynamodb.get_item(TableName=emulator.RESULTS_TABLE, Key={"receipt_id": {"S": "RCP-014"}}).get(
        "Item"
    )
    check(
        stored is not None and stored["disposition"] == {"S": "flag"},
        "RCP-014 is stored with its disposition",
    )
    found = dynamodb.query(
        TableName=emulator.RESULTS_TABLE,
        IndexName="by-employee-date",
        KeyConditionExpression="employee_date = :key",
        ExpressionAttributeValues={":key": stored["employee_date"]},
    )
    check(
        [item["receipt_id"]["S"] for item in found["Items"]] == ["RCP-014"],
        f"found by employee and date ({stored['employee_date']['S']})",
    )

    print("3. A policy document that no longer matches the catalogue stops the validator")
    original = (DOCS_DIR / MEALS).read_text(encoding="utf-8")
    with tempfile.TemporaryDirectory() as folder:
        changed = Path(folder) / MEALS
        changed.write_text(
            original.replace("$75 per person per day", "$80 per person per day"), encoding="utf-8"
        )
        version = s3.put_object(
            Bucket=emulator.POLICY_BUCKET, Key=f"policy/policy-docs/{MEALS}", Body=changed.read_bytes()
        )["VersionId"]
    check(bool(version), f"uploaded a changed {MEALS} as a new object version")
    refused = handler(event, None)
    error = json.loads(refused["body"]).get("error", "")
    check(refused["statusCode"] == 500 and "MEAL-01" in error, "the next request fails and names MEAL-01")
    print(f"       {error[:150]}")
    deploy.upload_policy(s3)
    check(
        handler(event, None)["statusCode"] == 200,
        "with the original document restored, requests succeed again",
    )

    check(LLMClient().spent_usd() == spent_before, "no model spend: every response came from the cache")
    print("All checks passed.")


if __name__ == "__main__":
    main()
