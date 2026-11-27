# Copyright (c) 2026, Frappe and Contributors
# See license.txt

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from unittest import TestCase
from unittest.mock import MagicMock, patch

from botocore.exceptions import ClientError

from press.api.analytics import get_rounded_boundaries
from press.press.cloudwatch.insights import (
	INSIGHTS_BIN_SECONDS,
	InsightsQuery,
	build_labels,
	insights_bin,
	label_index,
	quote_list,
	run_queries,
)

UTC = timezone.utc


def make_query(group="/press/f1/nginx-access"):
	end = datetime(2026, 1, 1, tzinfo=UTC)
	return InsightsQuery(group, "fields @timestamp", end - timedelta(hours=1), end)


@patch("press.press.cloudwatch.insights.log_error")
class TestInsights(TestCase):
	def test_run_queries_starts_all_before_polling(self, _log_error):
		logs = MagicMock()
		logs.start_query.side_effect = [{"queryId": "q1"}, {"queryId": "q2"}]
		logs.get_query_results.return_value = {"status": "Complete", "results": []}

		run_queries(logs, [make_query(), make_query()], poll_interval=0)

		names = [c[0] for c in logs.method_calls]
		first_get = names.index("get_query_results")
		self.assertEqual(names[:first_get], ["start_query", "start_query"])
		self.assertEqual(names.count("start_query"), 2)

	def test_run_queries_converts_rows(self, _log_error):
		logs = MagicMock()
		logs.start_query.return_value = {"queryId": "q1"}
		logs.get_query_results.return_value = {
			"status": "Complete",
			"results": [[{"field": "c", "value": "3"}, {"field": "@ptr", "value": "x"}]],
		}
		self.assertEqual(run_queries(logs, [make_query()], poll_interval=0), [[{"c": "3"}]])

	def test_missing_log_group_returns_none(self, log_error):
		logs = MagicMock()
		logs.start_query.side_effect = ClientError(
			{"Error": {"Code": "ResourceNotFoundException"}}, "StartQuery"
		)
		self.assertEqual(run_queries(logs, [make_query()], poll_interval=0), [None])
		logs.get_query_results.assert_not_called()
		log_error.assert_called()

	def test_failed_query_returns_none(self, log_error):
		logs = MagicMock()
		logs.start_query.return_value = {"queryId": "q1"}
		logs.get_query_results.return_value = {"status": "Failed", "results": []}
		self.assertEqual(run_queries(logs, [make_query()], poll_interval=0), [None])
		log_error.assert_called()

	def test_timeout_stops_query(self, log_error):
		logs = MagicMock()
		logs.start_query.return_value = {"queryId": "q1"}
		logs.get_query_results.return_value = {"status": "Running", "results": []}
		result = run_queries(logs, [make_query()], timeout=0.01, poll_interval=0.001)
		self.assertEqual(result, [None])
		logs.stop_query.assert_called_with(queryId="q1")
		log_error.assert_called()

	def test_half_hour_timezone_buckets(self, _log_error):
		timegrain = 10800
		start, end = get_rounded_boundaries(604800, timegrain, "Asia/Kolkata")
		labels = build_labels(start, end, timegrain)
		self.assertEqual(insights_bin(timegrain), 1800)
		self.assertEqual(insights_bin(60), 60)
		self.assertEqual(INSIGHTS_BIN_SECONDS, 1800)
		for i, label in enumerate(labels):
			label_utc = label.astimezone(UTC)
			for k in range(timegrain // INSIGHTS_BIN_SECONDS):
				b = label_utc + timedelta(seconds=k * INSIGHTS_BIN_SECONDS)
				self.assertEqual(label_index(labels, b.strftime("%Y-%m-%d %H:%M:%S.000"), timegrain), i)

	def test_label_index_out_of_range(self, _log_error):
		start = datetime(2026, 1, 1, tzinfo=UTC)
		labels = build_labels(start, start + timedelta(hours=6), 3600)
		self.assertEqual(len(labels), 7)
		self.assertIsNone(label_index(labels, "2025-12-31 23:30:00.000", 3600))
		self.assertIsNone(label_index(labels, "2026-01-01 07:00:00.000", 3600))

	def test_quote_list_escapes(self, _log_error):
		self.assertEqual(quote_list(["/a", 'x"y', "b\\c"]), '["/a", "x\\"y", "b\\\\c"]')
