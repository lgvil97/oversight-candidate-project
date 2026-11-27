# Local platform

Two services in Docker, both reachable on `127.0.0.1` only:

| Service | Address | What it is for |
|---|---|---|
| AWS Emulator | `https://127.0.0.1:9297` | Runs the AWS design locally: S3, Secrets Manager and DynamoDB |
| MLflow | `http://127.0.0.1:5000` | Tracks the classifier experiment runs |

## Start and stop

```bash
./deploy/local/up.sh                                  # build, start, wait until healthy
docker compose -f deploy/local/compose.yaml down      # stop
```

`up.sh` writes the connection settings to `~/.aws/emulator/9297.env`. Use them in a subshell or a script, never in your interactive shell, so that real AWS credentials and the emulator never mix:

```bash
( . ~/.aws/emulator/9297.env && aws sts get-caller-identity )   # the account must be 000000000000
```

Any other account number means the command went to real AWS: stop and check the variables.

## The validator deployed locally

```bash
./deploy/local/up.sh
uv run --extra deploy python deploy/local/deploy.py     # create the resources (after every emulator start)
uv run --extra deploy python deploy/local/smoke.py      # send receipts through and check the results
```

What runs:

```
smoke.py --> handler.py --+--> S3              versioned bucket: the rule catalogue and the 9 policy documents
                          +--> Secrets Manager the model key
                          +--> DynamoDB        results, indexed by employee and date, trip, approval reference
```

On every request the handler downloads the catalogue and the documents from S3 and checks one against the other. It then reads the key from Secrets Manager, runs the same pipeline as `python -m validator run`, stores each result and returns the rows. The smoke test checks three things:

1. RCP-001, RCP-014 and RCP-028 come back `pass`, `flag` and `review`.
2. Each result is in DynamoDB and can be found by employee and date.
3. After a policy document is uploaded with one threshold changed (the meal cap, $75 to $80), the next request fails and names the rule (`MEAL-01`); with the original restored, requests succeed again.

It uses the cached model responses, so it costs nothing and needs no key. By default `deploy.py` stores a placeholder in the secret; `--with-key` stores the real key from `.env`.

### What is not run locally, and why

**The handler runs in this process, not inside an emulator Lambda behind an HTTP API.** The emulator's Python Lambda runtime cannot load native extension modules, and the validator's data types use pydantic, whose core is one. This was checked before any deployment code was written, in the emulator release's own compatibility report and with a live probe (`No module named 'pydantic_core._pydantic_core'`). The emulator does support creating and invoking a pure-Python Lambda, an HTTP API with a Lambda proxy integration, and function URLs; they were verified and are simply not usable for this handler.

So what the local run proves is the handler's own logic and its use of S3, Secrets Manager and DynamoDB. It does not prove the API Gateway and Lambda wiring. On AWS the handler would be packaged as a container image, where pydantic loads normally; `handler.handler(event, context)` already has the Lambda signature and accepts an HTTP API event.

Each DynamoDB index is keyed on a single attribute with every attribute projected, and is queried by equality. That is the form the emulator's report verifies, and it is also all the lookups need: `employee_date` is one string such as `E-1156#2026-04-11`.

## Things to know

- **The emulator's state is in memory only.** Stopping it loses every bucket, secret and table. There is no reset: restart it for a clean state.
- **The emulator is built from the latest AWS Emulator package** at image build time and is not pinned to a version. Rebuild with `docker compose -f deploy/local/compose.yaml build --pull --no-cache` to pick up a new release.
- **Telemetry is off** (`EMULATOR_TELEMETRY=off` in the compose file).
- **The files the emulator writes at start** (`config`, `emulator_credentials`, `ca.pem`) live under `~/.aws/emulator/9297/`, outside this repository. They change at every start and must never be committed. TLS verification is never disabled; clients trust that `ca.pem`.
- **MLflow keeps its SQLite database and its artifacts on a Docker volume** (`mlflow-data`), so they survive a restart. `docker compose -f deploy/local/compose.yaml down -v` deletes them. The MLflow database is not committed; a summary of the runs is exported to `outputs/experiments.json`.
- **MLflow's artifacts are not stored in the emulator's S3.** A restart of the emulator would leave the MLflow database pointing at artifacts that no longer exist.
- Port 5000 or 9297 already in use makes `up.sh` fail at start; stop whatever holds the port.

## Limits of the emulator

These hold for every build of the emulator, and they bound what a local run can show:

- One account (`000000000000`) and one Region; it does not keep resources apart by either.
- It does not enforce IAM. A local run says nothing about the authentication or permission design.
- It is not for production data or traffic.
- Function code it runs is not isolated from the machine.
