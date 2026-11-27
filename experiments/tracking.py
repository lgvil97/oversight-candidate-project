"""MLflow tracking for the classifier experiment: one MLflow run per variant and repetition.

The MLflow server is the local one started by ``deploy/local/up.sh``. Its database is not
committed; ``outputs/experiments.json`` is the committed summary, and the whole MLflow record
can be rebuilt offline from the committed cache with ``python -m experiments.run --offline``.
"""

import json

TRACKING_URI = "http://127.0.0.1:5000"
EXPERIMENT = "classifier-experiment"


class Tracker:
    def __init__(self, tracking_uri: str = TRACKING_URI, experiment: str = EXPERIMENT):
        import mlflow

        self.mlflow = mlflow
        mlflow.set_tracking_uri(tracking_uri)
        try:
            mlflow.set_experiment(experiment)
        except Exception as error:
            raise SystemExit(
                f"MLflow is not reachable at {tracking_uri} ({type(error).__name__}). "
                "Start it with deploy/local/up.sh, or pass --no-mlflow."
            ) from error

    def log_run(
        self, variant: str, repetition: int, params: dict, run: dict, rows: list[dict], confusion: dict
    ) -> None:
        """Parameters, metrics, the result file and the confusion matrix of one repetition."""
        mlflow = self.mlflow
        with mlflow.start_run(run_name=f"{variant}-repetition-{repetition}"):
            mlflow.log_params({"variant": variant, "repetition": repetition, **params})
            mlflow.log_metrics({name: float(value) for name, value in run["metrics"].items()})
            mlflow.log_metrics(
                {
                    "calls": run["calls"],
                    "tokens_in": run["tokens_in"],
                    "tokens_out": run["tokens_out"],
                    "cost_usd": run["cost_usd"],
                    "invalid_answers": run["invalid_answers"],
                    "items_left_uncertain": run["items_left_uncertain"],
                }
            )
            results = "\n".join(json.dumps(row, ensure_ascii=False) for row in rows) + "\n"
            mlflow.log_text(results, "results.jsonl")
            mlflow.log_dict(confusion, "confusion_matrix.json")
