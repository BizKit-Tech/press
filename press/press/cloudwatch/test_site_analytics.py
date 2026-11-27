# Copyright (c) 2026, Frappe and Contributors
# See license.txt

from datetime import datetime, timezone
from unittest import TestCase
from unittest.mock import MagicMock, patch

from press.press.cloudwatch.client import CloudWatchContext, SiteResources
from press.press.cloudwatch.insights import build_labels
from press.press.cloudwatch.site_analytics import (
	get_background_job_by_method,
	get_request_by_,
	get_usage,
)

MODULE = "press.press.cloudwatch.site_analytics"
TZ = "UTC"
TIMEGRAIN = 10800
TIMESPAN = 86400


def make_ctx():
	res = SiteResources(
		site="test.example.com",
		server="n1.example.com",
		region="ap-southeast-1",
		instance_id="i-123",
		monitor_log_group="/press/n1.example.com/frappe-monitor",
		nginx_log_group="/press/n1.example.com/nginx-access",
		hosts=["test.example.com"],
		database_name=None,
		rds_identifier=None,
		rds_slowquery_log_group=None,
	)
	return CloudWatchContext(res=res, logs=MagicMock(), cloudwatch=MagicMock())


def boundaries():
	# Fixed window aligned to the 3h grain
	start = datetime(2026, 1, 1, 0, 0, tzinfo=timezone.utc)
	end = datetime(2026, 1, 2, 0, 0, tzinfo=timezone.utc)
	return start, end


def patched_boundaries():
	return patch(f"{MODULE}.get_rounded_boundaries", return_value=boundaries())


class TestSiteAnalytics(TestCase):
	def test_usage_folds_bins_into_labels(self):
		rows = [
			{"t": "2026-01-01 03:00:00.000", "count": "2", "duration": "100", "max": "5"},
			{"t": "2026-01-01 03:30:00.000", "count": "3", "duration": "50", "max": "9"},
		]
		with patched_boundaries(), patch(f"{MODULE}.run_queries", return_value=[rows]):
			result = get_usage(make_ctx(), "request", TZ, TIMESPAN, TIMEGRAIN)
		start, end = boundaries()
		self.assertEqual(len(result), len(build_labels(start, end, TIMEGRAIN)))
		bucket = result[1]
		self.assertEqual(bucket["date"], datetime(2026, 1, 1, 3, 0))
		self.assertEqual((bucket["count"], bucket["duration"], bucket["max"]), (5, 150, 9))
		self.assertEqual((result[0]["count"], result[0]["duration"], result[0]["max"]), (0, 0, 0))

	def _run_two_rounds(self, fn, query_type, round1, round2):
		with (
			patched_boundaries(),
			patch(f"{MODULE}.run_queries", side_effect=[[round1], [round2]]) as run,
		):
			result = fn(make_ctx(), query_type, TZ, TIMESPAN, TIMEGRAIN)
		return result, run

	def test_request_count_shape_matches_es(self):
		round1 = [{"request.path": "/b", "v": "9"}, {"request.path": "/a", "v": "4"}]
		round2 = [
			{"t": "2026-01-01 03:00:00.000", "request.path": "/a", "c": "4", "s": "10"},
			{"t": "2026-01-01 06:00:00.000", "request.path": "/b", "c": "9", "s": "10"},
		]
		result, _ = self._run_two_rounds(get_request_by_, "count", round1, round2)
		self.assertEqual(set(result), {"datasets", "labels"})
		self.assertEqual([d["path"] for d in result["datasets"]], ["/b", "/a"])
		for d in result["datasets"]:
			self.assertEqual(set(d), {"path", "values", "stack"})
			self.assertEqual(d["stack"], "path")
			self.assertEqual(len(d["values"]), len(result["labels"]))
		self.assertEqual(result["datasets"][0]["values"][2], 9)
		self.assertEqual(result["labels"][0], datetime(2026, 1, 1))

	def test_request_duration_divides_by_1e6(self):
		round1 = [{"request.path": "/a", "v": "2500000"}]
		round2 = [{"t": "2026-01-01 00:00:00.000", "request.path": "/a", "c": "1", "s": "2500000"}]
		result, _ = self._run_two_rounds(get_request_by_, "duration", round1, round2)
		self.assertEqual(result["datasets"][0]["values"][0], 2.5)

	def test_average_duration_weighted(self):
		round1 = [{"request.path": "/a", "v": "2500000"}]
		round2 = [
			{"t": "2026-01-01 00:00:00.000", "request.path": "/a", "c": "1", "s": "1000000"},
			{"t": "2026-01-01 00:30:00.000", "request.path": "/a", "c": "3", "s": "9000000"},
		]
		result, _ = self._run_two_rounds(get_request_by_, "average_duration", round1, round2)
		self.assertEqual(result["datasets"][0]["values"][0], 2.5)

	def test_job_method_grouping(self):
		round1 = [{"job.method": "m.x", "v": "1"}]
		round2 = [{"t": "2026-01-01 00:00:00.000", "job.method": "m.x", "c": "1", "s": "1"}]
		result, run = self._run_two_rounds(get_background_job_by_method, "count", round1, round2)
		self.assertEqual(result["datasets"][0]["path"], "m.x")
		query = run.call_args_list[0].args[1][0].query
		self.assertIn('transaction_type = "job"', query)
		self.assertNotIn("/api/method/ping", query)

	def test_ping_path_excluded(self):
		_, run = self._run_two_rounds(get_request_by_, "count", [], [])
		query = run.call_args_list[0].args[1][0].query
		self.assertIn('request.path != "/api/method/ping"', query)
		self.assertIn('site = "test.example.com"', query)
		self.assertIn('transaction_type = "request"', query)

	def test_top10_filter_escapes_quotes(self):
		path = '/api/method/x"y'
		round1 = [{"request.path": path, "v": "1"}]
		round2 = [{"t": "2026-01-01 00:00:00.000", "request.path": path, "c": "1", "s": "1"}]
		_, run = self._run_two_rounds(get_request_by_, "count", round1, round2)
		query = run.call_args_list[1].args[1][0].query
		self.assertIn('["/api/method/x\\"y"]', query)

	def test_failed_query_returns_empty_shape(self):
		ctx = make_ctx()
		with patched_boundaries(), patch(f"{MODULE}.run_queries", return_value=[None]):
			self.assertEqual(
				get_request_by_(ctx, "count", TZ, TIMESPAN, TIMEGRAIN), {"datasets": [], "labels": []}
			)
			self.assertEqual(get_usage(ctx, "request", TZ, TIMESPAN, TIMEGRAIN), [])
