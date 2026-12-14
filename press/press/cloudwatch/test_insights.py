# Copyright (c) 2026, Frappe and Contributors
# See license.txt

from __future__ import annotations

import json
import time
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
	insights_bin_expr,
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

	def test_bin_expr_stays_within_insights_unit_limits(self, _log_error):
		# Insights rejects bin(1800s): s and m cap at 60, h at 24
		self.assertEqual(insights_bin_expr(60), "60s")
		self.assertEqual(insights_bin_expr(300), "5m")
		self.assertEqual(insights_bin_expr(1800), "30m")
		self.assertEqual(insights_bin_expr(10800), "30m")
		self.assertEqual(insights_bin_expr(21600), "30m")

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

	def test_quote_list_escapes_control_characters(self, _log_error):
		value = 'SELECT *\nFROM `tabX`\tWHERE a = "b\\c"\r'
		quoted = quote_list([value])
		self.assertNotIn("\n", quoted)
		self.assertNotIn("\r", quoted)
		self.assertNotIn("\t", quoted)
		# These escapes are JSON's, so a JSON decode reverses them exactly
		self.assertEqual(json.loads(quoted), [value])

	def test_errors_list_records_instead_of_logging(self, log_error):
		logs = MagicMock()
		logs.start_query.side_effect = ClientError(
			{"Error": {"Code": "ResourceNotFoundException"}}, "StartQuery"
		)
		errors = []
		self.assertEqual(run_queries(logs, [make_query()], poll_interval=0, errors=errors), [None])
		log_error.assert_not_called()
		self.assertEqual(len(errors), 1)
		title, details = errors[0]
		self.assertEqual(title, "CloudWatch Insights query failed to start")
		self.assertEqual(details["log_group"], "/press/f1/nginx-access")
		self.assertIn("ResourceNotFoundException", details["traceback"])

	def test_errors_list_records_failed_and_timed_out(self, log_error):
		logs = MagicMock()
		logs.start_query.side_effect = [{"queryId": "q1"}, {"queryId": "q2"}]
		logs.get_query_results.side_effect = lambda queryId: {
			"status": "Failed" if queryId == "q1" else "Running",
			"results": [],
		}
		errors = []
		result = run_queries(
			logs, [make_query(), make_query()], timeout=0.01, poll_interval=0.001, errors=errors
		)
		self.assertEqual(result, [None, None])
		log_error.assert_not_called()
		titles = [title for title, _ in errors]
		self.assertIn("CloudWatch Insights query did not complete", titles)
		self.assertIn("CloudWatch Insights query timed out", titles)
		logs.stop_query.assert_called_with(queryId="q2")

	def test_shared_deadline_caps_timeout(self, _log_error):
		logs = MagicMock()
		logs.start_query.return_value = {"queryId": "q1"}
		logs.get_query_results.return_value = {"status": "Running", "results": []}
		started = time.monotonic()
		result = run_queries(
			logs, [make_query()], timeout=20, poll_interval=0.001, errors=[], deadline=started + 0.05
		)
		self.assertEqual(result, [None])
		self.assertLess(time.monotonic() - started, 1)
		logs.stop_query.assert_called_with(queryId="q1")

	def test_deadline_passed_before_start(self, log_error):
		logs = MagicMock()
		errors = []
		result = run_queries(logs, [make_query()], errors=errors, deadline=time.monotonic() - 1)
		self.assertEqual(result, [None])
		logs.start_query.assert_not_called()
		log_error.assert_not_called()
		self.assertEqual([title for title, _ in errors], ["CloudWatch Insights deadline passed before start"])
