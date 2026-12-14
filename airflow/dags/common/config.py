"""Shared configuration and default settings for HTTP Archive Airflow pipelines."""

from datetime import timedelta
import os
from typing import Any, Dict, Mapping, Optional

try:
    from airflow.sdk import Variable as _AirflowVariable

    def _get_var(key: str, default: str) -> str:
        return str(_AirflowVariable.get(key, default=default))
except ImportError:
    from airflow.models import Variable as _AirflowVariable

    def _get_var(key: str, default: str) -> str:
        return str(_AirflowVariable.get(key, default_var=default))


# GCP & Dataform defaults (can be overridden via Airflow Variables or environment variables)
PROJECT_ID = _get_var("GCP_PROJECT", os.environ.get("GCP_PROJECT", "httparchive"))
DATAFORM_REGION = _get_var("DATAFORM_REGION", "us-central1")
DATAFORM_REPOSITORY = _get_var("DATAFORM_REPOSITORY", "crawl-data")
DATAFORM_RELEASE_CONFIG = _get_var("DATAFORM_RELEASE_CONFIG", "production")

# Pub/Sub defaults
CRAWL_COMPLETE_SUBSCRIPTION = _get_var(
    "CRAWL_COMPLETE_SUBSCRIPTION", "airflow-crawl-complete"
)

# Cloud Run export job and Cloud CDN defaults
BIGQUERY_EXPORT_JOB = _get_var("BIGQUERY_EXPORT_JOB", "bigquery-export")
BIGQUERY_EXPORT_REGION = _get_var("BIGQUERY_EXPORT_REGION", "us-central1")
CDN_URL_MAP = _get_var("CDN_URL_MAP", "httparchive-load-balancer")
CDN_HOST = _get_var("CDN_HOST", "cdn.httparchive.org")
REPORT_API_CACHE_SETTLE_SECONDS = int(
    _get_var("REPORT_API_CACHE_SETTLE_SECONDS", "310")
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
