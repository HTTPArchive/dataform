"""Shared configuration and default settings for HTTP Archive Airflow pipelines."""

from datetime import timedelta
import os
from typing import Any, Dict, Mapping, Optional
from airflow.sdk import Variable

# GCP & Dataform defaults (can be overridden via Airflow Variables or environment variables)
PROJECT_ID = str(Variable.get("GCP_PROJECT", default=os.environ.get("GCP_PROJECT", "httparchive")))
DATAFORM_REGION = str(Variable.get("DATAFORM_REGION", default="us-central1"))
DATAFORM_REPOSITORY = str(Variable.get("DATAFORM_REPOSITORY", default="crawl-data"))
DATAFORM_RELEASE_CONFIG = str(Variable.get("DATAFORM_RELEASE_CONFIG", default="production"))

# Pub/Sub defaults
CRAWL_COMPLETE_SUBSCRIPTION = str(
    Variable.get("CRAWL_COMPLETE_SUBSCRIPTION", default="airflow-crawl-complete")
)

# Cloud Run export job and Cloud CDN defaults
BIGQUERY_EXPORT_JOB = str(Variable.get("BIGQUERY_EXPORT_JOB", default="bigquery-export"))
BIGQUERY_EXPORT_REGION = str(Variable.get("BIGQUERY_EXPORT_REGION", default="us-central1"))
CDN_URL_MAP = str(Variable.get("CDN_URL_MAP", default="httparchive-load-balancer"))
CDN_HOST = str(Variable.get("CDN_HOST", default="cdn.httparchive.org"))
REPORT_API_CACHE_SETTLE_SECONDS = int(
    Variable.get("REPORT_API_CACHE_SETTLE_SECONDS", default="310")
)

DEFAULT_DAG_ARGS = {
    "owner": "httparchive",
    "depends_on_past": False,
    "email_on_failure": False,
    "email_on_retry": False,
    "retries": 2,
    "retry_delay": timedelta(minutes=5),
}


def build_bq_labels(
    context: Mapping[str, Any],
    existing_labels: Optional[Dict[str, str]] = None,
) -> Dict[str, str]:
    """Build BigQuery job labels matching Airflow DAG and task identifiers."""
    ti = context.get("task_instance") or context["ti"]
    return {
        **(existing_labels or {}),
        "airflow-dag": ti.dag_id.lower(),
        "airflow-task": ti.task_id.lower().replace(".", "-"),  # dots are not allowed in labels
    }
