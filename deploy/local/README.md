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
