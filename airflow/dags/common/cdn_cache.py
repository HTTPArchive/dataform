"""Utilities to wait for BigQuery-to-Firestore exports and invalidate Cloud CDN cache."""

from datetime import datetime, timedelta, timezone
import logging
from typing import Any, Dict, List, Optional, Sequence

logger = logging.getLogger(__name__)

DEFAULT_CDN_INVALIDATION_RULES: tuple[Dict[str, Any], ...] = (
    {"tags": ["report-api"]},
    {"path": "/v1/static/reports/*"},
    {"path": "/reports/*"},
)


def _to_utc(dt: Optional[datetime]) -> Optional[datetime]:
    """Normalize a datetime (or protobuf DatetimeWithNanoseconds) to UTC-aware datetime."""
    if dt is None:
        return None
    if dt.tzinfo is None:
        return dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc)


def _is_execution_active(execution: Any) -> bool:
    """Return True if a Cloud Run Job execution has not finished yet."""
    return (
        getattr(execution, "completion_time", None) is None
        or getattr(execution, "running_count", 0) > 0
        or bool(getattr(execution, "reconciling", False))
    )


def are_bigquery_exports_ready(
    project_id: str,
    region: str,
    job_name: str,
    run_started_at: datetime,
    fallback_completed_at: Optional[datetime] = None,
    settle_seconds: int = 310,
    client: Optional[Any] = None,
    now: Optional[datetime] = None,
) -> bool:
    """Return True once all BigQuery export executions finish and report-api caches settle.

    Raises RuntimeError if any export execution started during this DAG run failed.
    """
    if client is None:
        from google.cloud import run_v2

        client = run_v2.ExecutionsClient()

    parent = f"projects/{project_id}/locations/{region}/jobs/{job_name}"
    executions = list(client.list_executions(parent=parent))

    active = [e for e in executions if _is_execution_active(e)]
    if active:
        logger.info(
            "Waiting for %d active %s execution(s) to finish.",
            len(active),
            job_name,
        )
        return False

    started_utc = _to_utc(run_started_at)
    recent_executions = []
    for execution in executions:
        create_time = _to_utc(getattr(execution, "create_time", None))
        if create_time is not None and started_utc is not None and create_time >= started_utc:
            recent_executions.append(execution)

    failed = [e for e in recent_executions if getattr(e, "failed_count", 0) > 0]
    if failed:
        failed_names = ", ".join(getattr(e, "name", "<unknown>") for e in failed)
        raise RuntimeError(f"BigQuery export execution(s) failed: {failed_names}")

    if recent_executions:
        completion_times = [
            t
            for e in recent_executions
            if (t := _to_utc(getattr(e, "completion_time", None))) is not None
        ]
        latest_completion = max(completion_times) if completion_times else _to_utc(fallback_completed_at)
    else:
        latest_completion = _to_utc(fallback_completed_at) or started_utc

    now_utc = _to_utc(now) or datetime.now(timezone.utc)
    if settle_seconds > 0 and latest_completion is not None:
        settle_until = latest_completion + timedelta(seconds=settle_seconds)
        if now_utc < settle_until:
            remaining = int((settle_until - now_utc).total_seconds())
            logger.info(
                "BigQuery exports completed at %s; waiting %ds for report-api in-memory caches to settle.",
                latest_completion.isoformat(),
                remaining,
            )
            return False

    logger.info(
        "BigQuery exports are ready (%d execution(s) in this run) and report-api caches have settled.",
        len(recent_executions),
    )
    return True


def wait_for_bigquery_exports_sensor(
    project_id: str,
    region: str,
    job_name: str,
    settle_seconds: int = 310,
    **context: Any,
) -> bool:
    """Airflow PythonSensor callable that checks bigquery-export readiness for the current DAG run."""
    dag_run = context["dag_run"]
    run_started_at = (
        getattr(dag_run, "start_date", None)
        or context.get("logical_date")
        or datetime.now(timezone.utc)
    )

    ti = context.get("task_instance") or context.get("ti")
    if ti is not None:
        started_iso = ti.xcom_pull(
            task_ids=ti.task_id,
            key="exports_check_started_at",
        )
        if started_iso:
            fallback_completed_at: Optional[datetime] = datetime.fromisoformat(started_iso)
        else:
            fallback_completed_at = datetime.now(timezone.utc)
            ti.xcom_push(
                key="exports_check_started_at",
                value=fallback_completed_at.isoformat(),
            )
    else:
        fallback_completed_at = None

    return are_bigquery_exports_ready(
        project_id=project_id,
        region=region,
        job_name=job_name,
        run_started_at=run_started_at,
        fallback_completed_at=fallback_completed_at,
        settle_seconds=settle_seconds,
    )


def invalidate_cdn_cache(
    project_id: str,
    url_map: str,
    host: str,
    rules: Optional[Sequence[Dict[str, Any]]] = None,
    timeout: int = 300,
    client: Optional[Any] = None,
    rule_factory: Optional[Any] = None,
) -> List[Dict[str, Any]]:
    """Invalidate Cloud CDN cache entries on a URL map and wait for completion."""
    if client is None or rule_factory is None:
        from google.cloud import compute_v1

        if client is None:
            client = compute_v1.UrlMapsClient()
        if rule_factory is None:
            rule_factory = compute_v1.CacheInvalidationRule

    target_rules = list(rules) if rules is not None else list(DEFAULT_CDN_INVALIDATION_RULES)
    completed: List[Dict[str, Any]] = []

    for rule_spec in target_rules:
        rule = rule_factory(host=host, **rule_spec)
        logger.info(
            "Invalidating Cloud CDN cache on %s (host=%s, rule=%s)...",
            url_map,
            host,
            rule_spec,
        )
        operation = client.invalidate_cache(
            project=project_id,
            url_map=url_map,
            cache_invalidation_rule_resource=rule,
        )
        operation.result(timeout=timeout)
        completed.append({"host": host, **rule_spec})
        logger.info("Completed Cloud CDN cache invalidation for %s.", rule_spec)

    return completed
