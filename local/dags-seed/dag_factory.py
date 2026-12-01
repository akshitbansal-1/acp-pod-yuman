"""Generates the lab DAGs: report_00..report_07 (default_pool) and train_00..train_01 (ml_pool).

Sized for the 6 CPU / 10 GB lab VM; 30 + 5 DAGs saturated it (see PROGRESS.md 10.1).

Fault injection: Airflow Variable FAULT_<dag_id> = "slow" (sleeps x6) or "fail" (raises).
"""
import random
import time
from datetime import datetime, timedelta

from airflow import DAG
from airflow.models import Variable
from airflow.operators.python import PythonOperator

# (task_id, min seconds, max seconds)
REPORT_TASKS = [("extract", 30, 60), ("transform", 30, 90), ("load", 20, 20)]
TRAIN_TASKS = [("prepare", 30, 60), ("train", 60, 120), ("publish", 20, 20)]


def work(dag_id: str, lo: int, hi: int) -> None:
    fault = Variable.get(f"FAULT_{dag_id}", default_var="none")
    if fault == "fail":
        raise RuntimeError(f"injected failure for {dag_id}")
    secs = random.uniform(lo, hi)
    time.sleep(secs * (6 if fault == "slow" else 1))


def make_dag(dag_id: str, schedule: str, pool: str, tasks: list) -> DAG:
    with DAG(dag_id, schedule=schedule, start_date=datetime(2026, 1, 1), catchup=False,
             max_active_runs=1, tags=["lab"],
             default_args={"retries": 1, "retry_delay": timedelta(seconds=20),
                           "pool": pool}) as dag:
        prev = None
        for task_id, lo, hi in tasks:
            t = PythonOperator(task_id=task_id, python_callable=work,
                               op_args=[dag_id, lo, hi])
            if prev:
                prev >> t
            prev = t
    return dag


# Every 10 min, with start minutes spread so the DAGs do not all start at once.
for i in range(8):
    name = f"report_{i:02d}"
    globals()[name] = make_dag(name, f"{i % 10}-59/10 * * * *", "default_pool", REPORT_TASKS)
for i in range(2):
    name = f"train_{i:02d}"
    globals()[name] = make_dag(name, f"{i * 2}-59/10 * * * *", "ml_pool", TRAIN_TASKS)
