#!/usr/bin/env bash
# Start the local platform (AWS Emulator and MLflow) and wait until both are healthy.
set -euo pipefail
cd "$(dirname "$0")"

PORT=9297
STATE_DIR="$HOME/.aws/emulator/$PORT"
ENV_FILE="$HOME/.aws/emulator/$PORT.env"

# Created first: otherwise Docker creates it owned by root and the AWS CLI and SDKs cannot read it.
mkdir -p "$STATE_DIR"
export EMULATOR_UID EMULATOR_GID
EMULATOR_UID=$(id -u)
EMULATOR_GID=$(id -g)

docker compose up -d --build

wait_for() {  # wait_for <name> <command...>
  local name=$1; shift
  for _ in $(seq 60); do
    if "$@" >/dev/null 2>&1; then echo "$name: healthy"; return 0; fi
    sleep 1
  done
  echo "$name did not become healthy in 60 seconds. See: docker compose logs $name" >&2
  return 1
}

wait_for aws-emulator curl -sf --cacert "$STATE_DIR/ca.pem" "https://127.0.0.1:$PORT/__admin/health"
wait_for mlflow curl -sf http://127.0.0.1:5000/health

# Connection settings for the AWS CLI and SDKs. Sourced in a subshell or a script, never in the
# interactive shell, so real AWS credentials and the emulator never mix.
cat > "$ENV_FILE" <<ENV
export AWS_ENDPOINT_URL=https://127.0.0.1:$PORT
export AWS_SHARED_CREDENTIALS_FILE=\$HOME/.aws/emulator/$PORT/emulator_credentials
export AWS_CONFIG_FILE=\$HOME/.aws/emulator/$PORT/config
export AWS_EC2_METADATA_DISABLED=true
export AWS_REGION=us-east-1
export AWS_DEFAULT_REGION=us-east-1

# Environment credentials win over the credentials file: real keys would be sent and rejected.
unset AWS_ACCESS_KEY_ID AWS_SECRET_ACCESS_KEY AWS_SESSION_TOKEN AWS_PROFILE AWS_DEFAULT_PROFILE \\
  AWS_WEB_IDENTITY_TOKEN_FILE AWS_ROLE_ARN AWS_ROLE_SESSION_NAME AWS_CONTAINER_CREDENTIALS_RELATIVE_URI \\
  AWS_CONTAINER_CREDENTIALS_FULL_URI AWS_CONTAINER_AUTHORIZATION_TOKEN

# The emulator runs in Docker: the CA path in its generated config is a container path.
export AWS_CA_BUNDLE=\$HOME/.aws/emulator/$PORT/ca.pem
export AWS_PAGER=""
ENV

echo
echo "AWS Emulator:  https://127.0.0.1:$PORT   (telemetry off; state is in memory only)"
echo "MLflow:        http://127.0.0.1:5000"
echo "Connect with:  ( . $ENV_FILE && aws sts get-caller-identity )   # account must be 000000000000"
echo "Stop with:     docker compose -f $(pwd)/compose.yaml down"
