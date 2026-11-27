# AWS design

How the validator would run on AWS. The parts marked **run locally** were deployed and exercised on the AWS Emulator (`deploy/local/`); the rest is design.

## 1. Architecture

```
expense platform --> API Gateway (HTTP API, IAM auth) --> Lambda: intake --> SQS queue --> Lambda: validator
                              |                                                             |   |   |
                              +--> Lambda: read result <-- DynamoDB: results <--------------+   |   +--> model (HTTPS)
                                                                             S3: policy <-------+
                                                                             Secrets Manager: model key
```

| Part | Role | Run locally |
|---|---|---|
| Lambda: validator (container image) | The handler in `deploy/local/handler.py`: check the policy, run the pipeline, store results | yes, in-process |
| S3, versioned | The rule catalogue and the nine policy documents | yes |
| Secrets Manager | The model key | yes |
| DynamoDB, on demand | One item per receipt, with an index each for employee and date, trip, and approval reference | yes |
| API Gateway, intake Lambda, SQS with a dead-letter queue | Accept a batch, return at once, smooth bursts, retry | no |
| CloudWatch logs, metrics, alarms | Queue age, error rate, dead letters, spend | no |

A receipt can change the decision on an earlier one (a day's meals, a trip's medication, a split). The validator therefore looks up related receipts through the three indexes and evaluates them together, updating their stored results. Classified items are stored with each result, so re-evaluation needs no new model call.

The validator is a container image because its data types use pydantic, whose compiled core the emulator's Lambda runtime could not load; that is also why the handler ran in-process locally.

## 2. Policy documents and updates

The documents and `policy.yaml` are versioned objects in S3. An update is a pull request that changes a document and, where a number or a sentence changed, the catalogue. CI is the gate: the catalogue check fails if a rule ID, evidence quote, severity or threshold sentence no longer matches the documents, and the engine's tests must pass. Only then does the deploy step upload the new objects. The handler repeats the check at run time and refuses to evaluate on a mismatch (shown locally: a meal cap changed from $75 to $80 stopped the validator and named `MEAL-01`). Every result carries `policy_version`, a hash of the documents and the catalogue, and S3 versioning gives rollback.

## 3. Authentication and secrets

**IAM authorization on the HTTP API.** The caller is another internal service, not a person, so it signs requests with its IAM role. There are no tokens to issue or rotate, each caller gets least-privilege access to specific routes, and the access log records the role behind every call. The validator's own role may read the policy prefix, read one secret, use the results table and consume the queue, and nothing else.

**Secrets Manager** holds the model key, read at run time and cached for a few minutes, so rotation needs no deploy. It is never in code, an environment variable or a log.

## 4. Monthly cost at 50,000 receipts a day

1.5 million receipts a month. List prices for US East (N. Virginia), read 2026-11-27 from AWS's pricing pages and price list files; free tiers ignored.

| Line | Working | USD a month |
|---|---|---|
| **Model, input** | 1.5M × 2,980.5 tokens = 4,470.8M × $0.10 per million | 447.08 |
| **Model, output** | 1.5M × 224.3 tokens = 336.5M × $0.50 per million | 168.23 |
| Lambda validator, duration | 1.5M × 4 s × 0.5 GB = 3.0M GB-s × $0.0000166667 | 50.00 |
| Lambda, requests (three functions) | 4.5M × $0.20 per million | 0.90 |
| Lambda intake and read, duration | 1.5M × (0.1 + 0.05) s × 0.125 GB = 28,125 GB-s × $0.0000166667 | 0.47 |
| DynamoDB, writes | 1.5M × 10.74 write units = 16.1M × $0.625 per million | 10.07 |
| DynamoDB, reads | 1.5M × 2 read units = 3.0M × $0.125 per million | 0.38 |
| DynamoDB, storage | 16.1 GB added a month × $0.25 | 4.03 |
| API Gateway | 2 requests a receipt = 3.0M × $1.00 per million | 3.00 |
| SQS | 3 requests a receipt = 4.5M × $0.40 per million | 1.80 |
| CloudWatch | 3 GB of logs × $0.50, plus 5 alarms × $0.10 | 2.00 |
| Secrets Manager and S3 | 1 secret × $0.40, cached reads | 0.80 |
| **Total** | | **about 689** |

**The model dominates: $615 of $689, or 89%.** Token counts are the measured mean per receipt from `outputs/spend_ledger.jsonl` (37 calls over 32 receipts), at the model's listed price. Two assumptions are not measured: 4 seconds of validator time per receipt, almost all of it waiting for the model (each extra second adds $12.50), and a 4 KB result item, which costs 4 write units for the table plus 4 for each index it appears in (10.74 on this dataset's mix). Stored results grow by about $4 a month until archived. Most of the input tokens are the same text sent with every receipt (the instructions, the taxonomy and the answer schema); prompt caching is the first cost lever.

## 5. Before production

1. **Personal data and where model calls run.** Line text can name people, and today it goes to OpenRouter and on to whichever provider it routes to. Before production the model call moves to Amazon Bedrock in the company's own account and Region, with model invocation logging on, so the data stays under the company's AWS agreement.
2. **Model outages.** The queue retries with backoff and moves a receipt to the dead-letter queue after repeated failures. A receipt is never passed because the model was unavailable: nothing is stored until it is evaluated, and a prolonged outage sends receipts to manual review.
3. **False positives on real traffic.** Record every auditor decision that overturns a flag or a review, alarm on that rate, and audit a sample of passed receipts to estimate what is missed. The 28 test receipts cannot give this number.

**Later, when several services share model access.** Amazon Bedrock already governs model calls: IAM permissions per model, application inference profiles for cost by team, guardrails enforced for the whole account, and invocation logging. If one endpoint in front of several providers is needed, AgentCore Gateway routes model traffic as well as agent tools. Neither documents a spending cap, so the in-code budget check stays, with a budget alarm on the cost-allocation tag beside it. A self-hosted proxy such as LiteLLM was considered and rejected as one more service to run. Experiment tracking would move from the local container to managed MLflow on Amazon SageMaker AI.
