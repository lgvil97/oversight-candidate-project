"""The deployment handler, with stand-ins for the three AWS clients.

It runs the same pipeline offline against the committed cache, so these tests need no AWS,
no network and no key.
"""

import io
import json

import pytest
from handler import Settings, handle

from validator.engine.catalogue import CONFIG_PATH, DOCS_DIR

SETTINGS = Settings(
    policy_bucket="policy-bucket", key_secret="model-key", results_table="results", offline=True
)
SECRET = "sk-or-v1-NOT-A-REAL-KEY"


class FakeS3:
    def __init__(self):
        self.objects = {"policy/policy.yaml": CONFIG_PATH.read_bytes()}
        for path in DOCS_DIR.glob("*.md"):
            self.objects[f"policy/policy-docs/{path.name}"] = path.read_bytes()
        self.requested = []

    def get_object(self, Bucket, Key):  # noqa: N803 - boto3's argument names
        assert Bucket == "policy-bucket"
        self.requested.append(Key)
        return {"Body": io.BytesIO(self.objects[Key]), "VersionId": "v1"}


class FakeSecrets:
    def __init__(self):
        self.calls = 0

    def get_secret_value(self, SecretId):  # noqa: N803
        assert SecretId == "model-key"
        self.calls += 1
        return {"SecretString": SECRET}


class FakeDynamo:
    def __init__(self):
        self.items = []

    def put_item(self, TableName, Item):  # noqa: N803
        assert TableName == "results"
        self.items.append(Item)


@pytest.fixture
def aws():
    return {"s3": FakeS3(), "secrets": FakeSecrets(), "dynamodb": FakeDynamo()}


def raw_receipts(*receipt_ids):
    """Receipts as they are in the data file, answers included, as a client would post them."""
    from conftest import RECEIPTS_PATH

    records = [json.loads(line) for line in RECEIPTS_PATH.read_text(encoding="utf-8").splitlines()]
    return [record for record in records if record["receipt_id"] in receipt_ids]


def call(aws, body):
    response = handle({"body": json.dumps(body)}, settings=SETTINGS, **aws)
    return response["statusCode"], json.loads(response["body"])


def test_pass_flag_and_review_receipts(aws):
    status, rows = call(aws, raw_receipts("RCP-001", "RCP-014", "RCP-028"))
    assert status == 200
    assert [(row["receipt_id"], row["disposition"]) for row in rows] == [
        ("RCP-001", "pass"),
        ("RCP-014", "flag"),
        ("RCP-028", "review"),
    ]
    assert [e["rule_id"] for e in rows[1]["exceptions"]] == ["ALC-03", "DOC-03", "HOUSE-01"]


def test_a_single_receipt_is_accepted(aws):
    status, rows = call(aws, raw_receipts("RCP-001")[0])
    assert status == 200 and [row["receipt_id"] for row in rows] == ["RCP-001"]


def test_event_body_may_already_be_parsed(aws):
    response = handle({"body": raw_receipts("RCP-001")}, settings=SETTINGS, **aws)
    assert response["statusCode"] == 200


def test_policy_is_loaded_from_s3(aws):
    call(aws, raw_receipts("RCP-001"))
    assert "policy/policy.yaml" in aws["s3"].requested
    assert sum(key.startswith("policy/policy-docs/") for key in aws["s3"].requested) == 9


def test_tampered_policy_document_fails_the_request_naming_the_rule(aws):
    key = "policy/policy-docs/meals-and-entertainment-policy.md"
    text = aws["s3"].objects[key].decode("utf-8")
    aws["s3"].objects[key] = text.replace("$75 per person per day", "$80 per person per day").encode("utf-8")
    status, body = call(aws, raw_receipts("RCP-001"))
    assert status == 500
    assert "MEAL-01" in body["error"]
    assert aws["dynamodb"].items == []  # nothing is stored when the policy cannot be trusted


def test_each_result_is_stored_with_its_lookup_keys(aws):
    call(aws, raw_receipts("RCP-002", "RCP-030"))
    first, second = aws["dynamodb"].items
    assert first["receipt_id"] == {"S": "RCP-002"}
    assert first["employee_date"] == {"S": "E-1042#2026-04-16"}
    assert first["trip_id"] == {"S": "TRIP-0091"}
    assert first["pre_approval_ref"] == {"S": "PA-2026-0412"}
    assert first["disposition"] == {"S": "pass"}
    assert json.loads(first["result"]["S"])["receipt_id"] == "RCP-002"
    # A receipt with no trip and no reference has neither key, so it stays out of those indexes.
    assert "trip_id" not in second and "pre_approval_ref" not in second
    assert second["employee_date"] == {"S": "E-1156#2026-05-09"}


def test_answer_fields_posted_with_a_receipt_never_reach_the_output(aws):
    status, rows = call(aws, raw_receipts("RCP-014"))
    text = json.dumps(rows) + json.dumps(aws["dynamodb"].items)
    assert status == 200
    assert '"labels"' not in text and "Trap:" not in text and "expected_exceptions" not in text


def test_model_key_is_read_from_secrets_manager_and_never_leaves(aws):
    status, rows = call(aws, raw_receipts("RCP-001"))
    assert aws["secrets"].calls == 1
    assert SECRET not in json.dumps(rows) and SECRET not in json.dumps(aws["dynamodb"].items)


@pytest.mark.parametrize("body", ["not json", "[]", '{"receipt_id": "R-1"}', "42"])
def test_bad_request_bodies_are_rejected_clearly(aws, body):
    response = handle({"body": body}, settings=SETTINGS, **aws)
    assert response["statusCode"] == 400
    assert "error" in json.loads(response["body"])
    assert aws["dynamodb"].items == []


def test_receipts_in_one_request_are_evaluated_together(aws):
    _, rows = call(aws, raw_receipts("RCP-020", "RCP-021"))
    assert all([e["rule_id"] for e in row["exceptions"]] == ["TIME-03"] for row in rows)


def test_a_paid_run_gets_the_key_directly_and_never_through_the_environment(aws, monkeypatch):
    import os

    import handler

    captured = {}

    class Capturing(handler.LLMClient):
        def __init__(self, *args, **kwargs):
            captured.update(kwargs)
            super().__init__(offline=True)  # still no paid call in a test

    monkeypatch.setattr(handler, "LLMClient", Capturing)
    monkeypatch.delenv("OPENROUTER_API_KEY", raising=False)
    online = Settings(
        policy_bucket="policy-bucket", key_secret="model-key", results_table="results", offline=False
    )
    response = handle({"body": json.dumps(raw_receipts("RCP-001"))}, settings=online, **aws)
    assert response["statusCode"] == 200
    assert captured["api_key"] == SECRET
    assert "OPENROUTER_API_KEY" not in os.environ
