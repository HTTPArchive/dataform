"""Unit tests for Airflow BigQuery export readiness and Cloud CDN cache invalidation."""

from datetime import datetime, timedelta, timezone
from pathlib import Path
import sys
from types import SimpleNamespace
import unittest
from unittest.mock import MagicMock, patch

DAGS_DIR = Path(__file__).resolve().parent.parent / "airflow" / "dags"
if str(DAGS_DIR) not in sys.path:
    sys.path.insert(0, str(DAGS_DIR))

from common.cdn_cache import (  # noqa: E402
    are_bigquery_exports_ready,
    invalidate_cdn_cache,
    wait_for_bigquery_exports_sensor,
)


def _make_execution(
    name: str,
    create_time: datetime,
    completion_time: datetime | None = None,
    running_count: int = 0,
    failed_count: int = 0,
    reconciling: bool = False,
) -> SimpleNamespace:
    return SimpleNamespace(
        name=name,
        create_time=create_time,
        completion_time=completion_time,
        running_count=running_count,
        failed_count=failed_count,
        reconciling=reconciling,
    )


class TestAreBigQueryExportsReady(unittest.TestCase):
    def setUp(self) -> None:
        self.run_started_at = datetime(2026, 12, 8, 8, 0, 0, tzinfo=timezone.utc)
        self.client = MagicMock()

    def test_returns_false_when_execution_is_active(self) -> None:
        self.client.list_executions.return_value = [
            _make_execution(
                "exec-1",
                create_time=self.run_started_at + timedelta(minutes=5),
                completion_time=None,
                running_count=1,
            )
        ]

        ready = are_bigquery_exports_ready(
            project_id="httparchive",
            region="us-central1",
            job_name="bigquery-export",
            run_started_at=self.run_started_at,
            settle_seconds=310,
            client=self.client,
            now=self.run_started_at + timedelta(minutes=10),
        )

        self.assertFalse(ready)
        self.client.list_executions.assert_called_once_with(
            parent="projects/httparchive/locations/us-central1/jobs/bigquery-export"
        )

    def test_raises_when_recent_execution_failed(self) -> None:
        completed = self.run_started_at + timedelta(minutes=10)
        self.client.list_executions.return_value = [
            _make_execution(
                "exec-failed",
                create_time=self.run_started_at + timedelta(minutes=5),
                completion_time=completed,
                failed_count=1,
            )
        ]

        with self.assertRaises(RuntimeError) as ctx:
            are_bigquery_exports_ready(
                project_id="httparchive",
                region="us-central1",
                job_name="bigquery-export",
                run_started_at=self.run_started_at,
                settle_seconds=310,
                client=self.client,
                now=completed + timedelta(minutes=10),
            )

        self.assertIn("exec-failed", str(ctx.exception))

    def test_ignores_older_failed_execution_before_run_started(self) -> None:
        older_completion = self.run_started_at - timedelta(hours=1)
        recent_completion = self.run_started_at + timedelta(minutes=10)
        self.client.list_executions.return_value = [
            _make_execution(
                "exec-old-failed",
                create_time=self.run_started_at - timedelta(hours=2),
                completion_time=older_completion,
                failed_count=1,
            ),
            _make_execution(
                "exec-recent-ok",
                create_time=self.run_started_at + timedelta(minutes=2),
                completion_time=recent_completion,
            ),
        ]

        ready = are_bigquery_exports_ready(
            project_id="httparchive",
            region="us-central1",
            job_name="bigquery-export",
            run_started_at=self.run_started_at,
            settle_seconds=310,
            client=self.client,
            now=recent_completion + timedelta(seconds=315),
        )

        self.assertTrue(ready)

    def test_returns_false_during_settle_window(self) -> None:
        completed = self.run_started_at + timedelta(minutes=10)
        self.client.list_executions.return_value = [
            _make_execution(
                "exec-ok",
                create_time=self.run_started_at + timedelta(minutes=5),
                completion_time=completed,
            )
        ]

        ready = are_bigquery_exports_ready(
            project_id="httparchive",
            region="us-central1",
            job_name="bigquery-export",
            run_started_at=self.run_started_at,
            settle_seconds=310,
            client=self.client,
            now=completed + timedelta(seconds=120),
        )

        self.assertFalse(ready)

    def test_returns_true_after_settle_window(self) -> None:
        completed = self.run_started_at + timedelta(minutes=10)
        self.client.list_executions.return_value = [
            _make_execution(
                "exec-ok",
                create_time=self.run_started_at + timedelta(minutes=5),
                completion_time=completed,
            )
        ]

        ready = are_bigquery_exports_ready(
            project_id="httparchive",
            region="us-central1",
            job_name="bigquery-export",
            run_started_at=self.run_started_at,
            settle_seconds=310,
            client=self.client,
            now=completed + timedelta(seconds=310),
        )

        self.assertTrue(ready)

    def test_gcs_only_run_uses_fallback_completed_at_and_honors_settle_window(self) -> None:
        self.client.list_executions.return_value = []
        fallback_completed = self.run_started_at + timedelta(minutes=8)

        early = are_bigquery_exports_ready(
            project_id="httparchive",
            region="us-central1",
            job_name="bigquery-export",
            run_started_at=self.run_started_at,
            fallback_completed_at=fallback_completed,
            settle_seconds=310,
            client=self.client,
            now=fallback_completed + timedelta(seconds=60),
        )
        ready = are_bigquery_exports_ready(
            project_id="httparchive",
            region="us-central1",
            job_name="bigquery-export",
            run_started_at=self.run_started_at,
            fallback_completed_at=fallback_completed,
            settle_seconds=310,
            client=self.client,
            now=fallback_completed + timedelta(seconds=310),
        )

        self.assertFalse(early)
        self.assertTrue(ready)


class TestInvalidateCdnCache(unittest.TestCase):
    def test_invalidates_default_rules_and_waits_for_operations(self) -> None:
        client = MagicMock()
        operations = [MagicMock(), MagicMock(), MagicMock()]
        client.invalidate_cache.side_effect = operations
        rule_factory = MagicMock(side_effect=lambda **kwargs: SimpleNamespace(**kwargs))

        completed = invalidate_cdn_cache(
            project_id="httparchive",
            url_map="httparchive-load-balancer",
            host="cdn.httparchive.org",
            timeout=120,
            client=client,
            rule_factory=rule_factory,
        )

        self.assertEqual(
            completed,
            [
                {"host": "cdn.httparchive.org", "tags": ["report-api"]},
                {"host": "cdn.httparchive.org", "path": "/v1/static/reports/*"},
                {"host": "cdn.httparchive.org", "path": "/reports/*"},
            ],
        )
        self.assertEqual(client.invalidate_cache.call_count, 3)
        for op in operations:
            op.result.assert_called_once_with(timeout=120)


class TestWaitForBigQueryExportsSensor(unittest.TestCase):
    def test_uses_xcom_fallback_without_dag_run_get_task_instance(self) -> None:
        run_started_at = datetime(2026, 12, 8, 8, 0, 0, tzinfo=timezone.utc)
        dag_run = SimpleNamespace(start_date=run_started_at)
        xcom_store: dict[str, str] = {}

        ti = MagicMock()
        ti.task_id = "wait_for_bigquery_exports"
        ti.xcom_pull.side_effect = lambda task_ids=None, key=None: xcom_store.get(key)
        ti.xcom_push.side_effect = lambda key=None, value=None: xcom_store.__setitem__(key, value)

        with patch("common.cdn_cache.are_bigquery_exports_ready", side_effect=[False, True]) as mock_ready:
            first = wait_for_bigquery_exports_sensor(
                project_id="httparchive",
                region="us-central1",
                job_name="bigquery-export",
                settle_seconds=310,
                dag_run=dag_run,
                task_instance=ti,
            )
            second = wait_for_bigquery_exports_sensor(
                project_id="httparchive",
                region="us-central1",
                job_name="bigquery-export",
                settle_seconds=310,
                dag_run=dag_run,
                task_instance=ti,
            )

        self.assertFalse(first)
        self.assertTrue(second)
        self.assertIn("exports_check_started_at", xcom_store)
        ti.xcom_push.assert_called_once()
        first_call = mock_ready.call_args_list[0].kwargs
        second_call = mock_ready.call_args_list[1].kwargs
        self.assertEqual(first_call["run_started_at"], run_started_at)
        self.assertEqual(
            first_call["fallback_completed_at"],
            datetime.fromisoformat(xcom_store["exports_check_started_at"]),
        )
        self.assertEqual(
            second_call["fallback_completed_at"],
            first_call["fallback_completed_at"],
        )


if __name__ == "__main__":
    unittest.main()
