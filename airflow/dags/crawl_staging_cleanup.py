"""Airflow DAG to check crawl_staging cleanup readiness and trigger Dataform crawl_cleanup workflow."""

from datetime import datetime
import logging
import sys
from pathlib import Path
from typing import Any
from airflow.sdk import DAG

from airflow.providers.google.cloud.hooks.bigquery import BigQueryHook
from airflow.providers.google.cloud.operators.dataform import (
    DataformCreateCompilationResultOperator,
    DataformCreateWorkflowInvocationOperator,
)
from airflow.providers.google.cloud.sensors.dataform import DataformWorkflowInvocationStateSensor
from airflow.providers.standard.operators.python import ShortCircuitOperator
from google.cloud import bigquery
from google.cloud.dataform_v1beta1 import WorkflowInvocation

# Ensure DAG directory is in sys.path for Composer environment
sys.path.append(str(Path(__file__).parent))

from common.config import (
    DATAFORM_REGION,
    DATAFORM_RELEASE_CONFIG,
    DATAFORM_REPOSITORY,
    DEFAULT_DAG_ARGS,
    PROJECT_ID,
    build_bq_labels,
)

logger = logging.getLogger(__name__)

STAGING_RETENTION_DAYS = 7

CRAWL_STAGING_CLEANUP_READINESS_QUERY = f"""
WITH cutoff AS (
  SELECT TIMESTAMP_SUB(CURRENT_TIMESTAMP(), INTERVAL {STAGING_RETENTION_DAYS} DAY) AS ts
),
staging AS (
  SELECT
    table_name,
    partition_id,
    total_rows AS staging_rows,
    last_modified_time AS staging_last_modified
  FROM `{PROJECT_ID}.crawl_staging.INFORMATION_SCHEMA.PARTITIONS`
  WHERE table_name IN ('pages', 'requests', 'parsed_css')
    AND total_rows > 0
),
prod AS (
  SELECT
    table_name,
    partition_id,
    total_rows AS prod_rows,
    last_modified_time AS prod_last_modified
  FROM `{PROJECT_ID}.crawl.INFORMATION_SCHEMA.PARTITIONS`
  WHERE table_name IN ('pages', 'requests', 'parsed_css')
),
evaluated AS (
  SELECT
    s.table_name,
    s.staging_last_modified <= c.ts AS staging_age_ok,
    (
      p.prod_rows IS NOT NULL
      AND p.prod_rows = s.staging_rows
      AND p.prod_last_modified IS NOT NULL
      AND p.prod_last_modified >= s.staging_last_modified
    ) AS copied_ok,
    (
      p.prod_last_modified IS NOT NULL
      AND p.prod_last_modified <= c.ts
    ) AS copy_age_ok
  FROM staging AS s
  CROSS JOIN cutoff AS c
  LEFT JOIN prod AS p
    ON s.table_name = p.table_name
    AND s.partition_id = p.partition_id
),
per_table AS (
  SELECT
    table_name,
    COUNT(*) AS total_partitions,
    COUNTIF(
      NOT (copied_ok AND staging_age_ok AND copy_age_ok)
      AND NOT (staging_age_ok AND NOT copied_ok)
    ) AS waiting_count,
    COUNTIF(staging_age_ok AND NOT copied_ok) AS stale_count
  FROM evaluated
  GROUP BY table_name
)
SELECT COUNTIF(stale_count > 0 OR (total_partitions > 0 AND waiting_count = 0)) > 0 AS should_run_cleanup
FROM per_table;
"""


def check_cleanup_readiness(**context: Any) -> bool:
    """Short-circuit unless a crawl_staging table is ready to truncate or has stale unverified partitions."""
    logger.info("Checking if crawl_staging cleanup is ready to run...")
    hook = BigQueryHook(gcp_conn_id="google_cloud_default", use_legacy_sql=False)
    client = hook.get_client(project_id=PROJECT_ID, location="US")

    job_config = bigquery.QueryJobConfig(labels=build_bq_labels(context))
    query_job = client.query(
        CRAWL_STAGING_CLEANUP_READINESS_QUERY,
        job_config=job_config,
    )
    results = list(query_job.result())

    if not results:
        logger.info("No rows returned from cleanup readiness query. Short-circuiting.")
        return False

    should_run = bool(results[0].get("should_run_cleanup", False))
    logger.info("crawl_staging cleanup readiness evaluated to: %s", should_run)
    return should_run


with DAG(
    dag_id="crawl_staging_cleanup",
    default_args=DEFAULT_DAG_ARGS,
    description=(
        "Checks crawl_staging cleanup readiness and executes Dataform crawl_cleanup workflow"
    ),
    # 4th Tuesday falls on 22nd-28th (+ 4 days = up to 26th-31st or 1st-4th in shorter months)
    schedule="0 18 1-4,22-31 * *",
    start_date=datetime(2026, 1, 1),
    catchup=False,
    max_active_runs=1,
    tags=["dataform", "crawl", "cleanup"],
) as dag:
    check_cleanup_readiness_task = ShortCircuitOperator(
        task_id="check_crawl_staging_cleanup_readiness",
        python_callable=check_cleanup_readiness,
    )

    create_compilation_result = DataformCreateCompilationResultOperator(
        task_id="create_compilation_result",
        project_id=PROJECT_ID,
        region=DATAFORM_REGION,
        repository_id=DATAFORM_REPOSITORY,
        compilation_result={
            "release_config": (
                f"projects/{PROJECT_ID}/locations/{DATAFORM_REGION}"
                f"/repositories/{DATAFORM_REPOSITORY}/releaseConfigs/{DATAFORM_RELEASE_CONFIG}"
            )
        },
    )

    trigger_dataform_workflow = DataformCreateWorkflowInvocationOperator(
        task_id="trigger_dataform_workflow",
        project_id=PROJECT_ID,
        region=DATAFORM_REGION,
        repository_id=DATAFORM_REPOSITORY,
        asynchronous=True,
        retries=0,
        workflow_invocation={
            "compilation_result": (
                "{{ task_instance.xcom_pull('create_compilation_result')['name'] "
                "if task_instance.xcom_pull('create_compilation_result') is mapping "
                "else task_instance.xcom_pull('create_compilation_result') }}"
            ),
            "invocation_config": {
                "included_tags": ["crawl_cleanup"],
                "fully_refresh_incremental_tables_enabled": False,
                "transitive_dependencies_included": False,
                "transitive_dependents_included": False,
            },
        },
    )

    wait_for_dataform_workflow = DataformWorkflowInvocationStateSensor(
        task_id="wait_for_dataform_workflow",
        project_id=PROJECT_ID,
        region=DATAFORM_REGION,
        repository_id=DATAFORM_REPOSITORY,
        workflow_invocation_id=(
            "{{ (task_instance.xcom_pull('trigger_dataform_workflow')['name'] "
            "if task_instance.xcom_pull('trigger_dataform_workflow') is mapping "
            "else task_instance.xcom_pull('trigger_dataform_workflow')).split('/')[-1] }}"
        ),
        expected_statuses={WorkflowInvocation.State.SUCCEEDED},
        failure_statuses={
            WorkflowInvocation.State.FAILED,
            WorkflowInvocation.State.CANCELLED,
        },
        poke_interval=60,
        timeout=3600,
        mode="reschedule",
    )

    (
        check_cleanup_readiness_task
        >> create_compilation_result
        >> trigger_dataform_workflow
        >> wait_for_dataform_workflow
    )
