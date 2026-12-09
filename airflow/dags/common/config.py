"""Shared configuration and default settings for HTTP Archive Airflow pipelines."""

from datetime import timedelta
import os
from typing import Any, Dict, Mapping, Optional
from airflow.models import Variable

# GCP & Dataform defaults (can be overridden via Airflow Variables or environment variables)
PROJECT_ID = Variable.get("GCP_PROJECT", default_var=os.environ.get("GCP_PROJECT", "httparchive"))
DATAFORM_REGION = Variable.get("DATAFORM_REGION", default_var="us-central1")
DATAFORM_REPOSITORY = Variable.get("DATAFORM_REPOSITORY", default_var="crawl-data")
DATAFORM_RELEASE_CONFIG = Variable.get("DATAFORM_RELEASE_CONFIG", default_var="production")

# Pub/Sub defaults
CRAWL_COMPLETE_SUBSCRIPTION = Variable.get(
    "CRAWL_COMPLETE_SUBSCRIPTION", default_var="airflow-crawl-complete"
)

# Cloud Run export job and Cloud CDN defaults
BIGQUERY_EXPORT_JOB = Variable.get("BIGQUERY_EXPORT_JOB", default_var="bigquery-export")
BIGQUERY_EXPORT_REGION = Variable.get("BIGQUERY_EXPORT_REGION", default_var="us-central1")
CDN_URL_MAP = Variable.get("CDN_URL_MAP", default_var="httparchive-load-balancer")
CDN_HOST = Variable.get("CDN_HOST", default_var="cdn.httparchive.org")
REPORT_API_CACHE_SETTLE_SECONDS = int(
    Variable.get("REPORT_API_CACHE_SETTLE_SECONDS", default_var="310")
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
    ti = context["task_instance"]
    return {
        **(existing_labels or {}),
        "airflow-dag": ti.dag_id.lower(),
        "airflow-task": ti.task_id.lower().replace(".", "-"),  # dots are not allowed in labels
    }
