"""Unit tests for crawl_staging BigQuery streaming buffer checks."""

from datetime import datetime, timezone
from pathlib import Path
import sys
from types import ModuleType, SimpleNamespace
import unittest
from unittest.mock import MagicMock, call

DAGS_DIR = Path(__file__).resolve().parent.parent / "airflow" / "dags"
if str(DAGS_DIR) not in sys.path:
    sys.path.insert(0, str(DAGS_DIR))

try:
    from google.cloud import bigquery as _bigquery  # noqa: F401
except (ModuleNotFoundError, ImportError):
    google_mod = sys.modules.setdefault("google", ModuleType("google"))
    cloud_mod = sys.modules.setdefault("google.cloud", ModuleType("google.cloud"))
    bigquery_mod = ModuleType("google.cloud.bigquery")
    bigquery_mod.Client = MagicMock
    cloud_mod.bigquery = bigquery_mod
    google_mod.cloud = cloud_mod
    sys.modules["google.cloud.bigquery"] = bigquery_mod

from common.crawl_copy import are_staging_streaming_buffers_empty  # noqa: E402


class TestAreStagingStreamingBuffersEmpty(unittest.TestCase):
    def setUp(self) -> None:
        self.client = MagicMock()

    def test_returns_true_when_all_streaming_buffers_are_none(self) -> None:
        self.client.get_table.return_value = SimpleNamespace(streaming_buffer=None)

        ready = are_staging_streaming_buffers_empty(
            project_id="httparchive",
            client=self.client,
        )

        self.assertTrue(ready)
        self.assertEqual(
            self.client.get_table.call_args_list,
            [
                call("httparchive.crawl_staging.pages"),
                call("httparchive.crawl_staging.requests"),
                call("httparchive.crawl_staging.parsed_css"),
            ],
        )

    def test_returns_false_when_requests_has_buffered_rows(self) -> None:
        oldest = datetime(2026, 12, 14, 19, 15, 32, tzinfo=timezone.utc)

        def _get_table(table_ref: str) -> SimpleNamespace:
            if table_ref.endswith(".requests"):
                return SimpleNamespace(
                    streaming_buffer=SimpleNamespace(
                        estimated_rows=14467,
                        estimated_bytes=207000000,
                        oldest_entry_time=oldest,
                    )
                )
            return SimpleNamespace(streaming_buffer=None)

        self.client.get_table.side_effect = _get_table

        ready = are_staging_streaming_buffers_empty(
            project_id="httparchive",
            client=self.client,
        )

        self.assertFalse(ready)

    def test_returns_false_when_estimated_bytes_nonzero(self) -> None:
        def _get_table(table_ref: str) -> SimpleNamespace:
            if table_ref.endswith(".requests"):
                return SimpleNamespace(
                    streaming_buffer=SimpleNamespace(
                        estimated_rows=0,
                        estimated_bytes=1024,
                        oldest_entry_time=None,
                    )
                )
            return SimpleNamespace(streaming_buffer=None)

        self.client.get_table.side_effect = _get_table

        ready = are_staging_streaming_buffers_empty(
            project_id="httparchive",
            client=self.client,
        )

        self.assertFalse(ready)

    def test_returns_true_when_streaming_buffer_fields_are_empty(self) -> None:
        def _get_table(table_ref: str) -> SimpleNamespace:
            if table_ref.endswith(".requests"):
                return SimpleNamespace(
                    streaming_buffer=SimpleNamespace(
                        estimated_rows=0,
                        estimated_bytes=0,
                        oldest_entry_time=None,
                    )
                )
            return SimpleNamespace(streaming_buffer=None)

        self.client.get_table.side_effect = _get_table

        ready = are_staging_streaming_buffers_empty(
            project_id="httparchive",
            client=self.client,
        )

        self.assertTrue(ready)


if __name__ == "__main__":
    unittest.main()
