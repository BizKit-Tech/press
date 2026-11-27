# Copyright (c) 2026, Frappe and Contributors
# See license.txt

from datetime import datetime, timezone
from unittest import TestCase
from unittest.mock import MagicMock, patch

from botocore.exceptions import ClientError

from press.press.cloudwatch import infra_health
from press.press.cloudwatch.client import CloudWatchContext, SiteResources
from press.press.cloudwatch.infra_health import empty_infrastructure_health, get_infrastructure_health

MODULE = "press.press.cloudwatch.infra_health"
TZ = "UTC"
TIMEGRAIN = 10800
TIMESPAN = 86400
START = datetime(2026, 1, 1, 0, 0, tzinfo=timezone.utc)
END = datetime(2026, 1, 2, 0, 0, tzinfo=timezone.utc)


def make_ctx(hosts=None, rds=True):
	res = SiteResources(
		site="test.example.com",
		server="n1.example.com",
		region="ap-southeast-1",
		instance_id="i-123",
		monitor_log_group="/press/n1.example.com/frappe-monitor",
		nginx_log_group="/press/n1.example.com/nginx-access",
		hosts=hosts or ["test.example.com"],
		database_name="_abc123",
		rds_identifier="db1" if rds else None,
		rds_slowquery_log_group=None,
	)
	cloudwatch = MagicMock()
	cloudwatch.get_metric_data.return_value = {"MetricDataResults": []}
	return CloudWatchContext(res=res, logs=MagicMock(), cloudwatch=cloudwatch)


def run(ctx, rows=None):
	with (
		patch(f"{MODULE}.get_rounded_boundaries", return_value=(START, END)),
		patch(f"{MODULE}.run_queries", return_value=[rows if rows is not None else []]) as rq,
	):
		out = get_infrastructure_health(ctx, TZ, TIMESPAN, TIMEGRAIN)
	return out, rq


def metric_result(queries, metric_name, values):
	"""Return a result for the query whose MetricName matches."""
	for q in queries:
		stat = q["MetricStat"]
		if stat["Metric"]["MetricName"] == metric_name:
			return {"Id": q["Id"], "Timestamps": [START for _ in values], "Values": values}
	raise AssertionError(metric_name)


class TestInfraHealth(TestCase):
	def test_metric_queries_use_dimensions(self):
		ctx = make_ctx()
		run(ctx)
		kwargs = ctx.cloudwatch.get_metric_data.call_args.kwargs
		by_ns = {}
		for q in kwargs["MetricDataQueries"]:
			metric = q["MetricStat"]["Metric"]
			self.assertEqual(q["MetricStat"]["Period"], TIMEGRAIN)
			self.assertEqual(len(metric["Dimensions"]), 1)
			by_ns.setdefault(metric["Namespace"], []).append(metric["Dimensions"][0])
		for ns in ("AWS/EC2", "CWAgent"):
			for dim in by_ns[ns]:
				self.assertEqual(dim, {"Name": "InstanceId", "Value": "i-123"})
		for dim in by_ns["AWS/RDS"]:
			self.assertEqual(dim, {"Name": "DBInstanceIdentifier", "Value": "db1"})

	def test_missing_points_are_none(self):
		ctx = make_ctx()
		queries = []

		def fake(**kwargs):
			queries.extend(kwargs["MetricDataQueries"])
			result = metric_result(queries, "CPUUtilization", [42.0])
			return {"MetricDataResults": [result]}

		ctx.cloudwatch.get_metric_data.side_effect = fake
		out, _ = run(ctx)
		values = [p["value"] for p in out["server_cpu"]]
		self.assertEqual(values[0], 42.0)
		self.assertTrue(all(v is None for v in values[1:]))
		self.assertEqual(len(values), 9)
		self.assertTrue(all(p["value"] is None for p in out["server_memory"]))

	def test_free_storage_in_gb(self):
		ctx = make_ctx()

		def fake(**kwargs):
			result = metric_result(kwargs["MetricDataQueries"], "FreeStorageSpace", [10737418240.0])
			return {"MetricDataResults": [result]}

		ctx.cloudwatch.get_metric_data.side_effect = fake
		out, _ = run(ctx)
		self.assertEqual(out["db_free_storage"][0]["value"], 10.0)

	def test_no_rds_omits_db_series(self):
		ctx = make_ctx(rds=False)
		out, _ = run(ctx)
		for key in (
			"db_cpu",
			"db_connections",
			"db_read_iops",
			"db_write_iops",
			"db_free_storage",
		):
			self.assertEqual(out[key], [])
		namespaces = {
			q["MetricStat"]["Metric"]["Namespace"]
			for q in ctx.cloudwatch.get_metric_data.call_args.kwargs["MetricDataQueries"]
		}
		self.assertNotIn("AWS/RDS", namespaces)

	def test_nginx_status_classes_fixed_order(self):
		ctx = make_ctx()
		rows = [{"t": "2026-01-01 03:00:00.000", "cls": "5xx", "c": "4"}]
		out, _ = run(ctx, rows)
		self.assertEqual([d["path"] for d in out["nginx_status"]["datasets"]], ["2xx", "3xx", "4xx", "5xx"])
		self.assertEqual(out["nginx_status"]["datasets"][3]["values"][1], 4.0)
		self.assertEqual(out["nginx_5xx"][1]["value"], 4.0)
		self.assertEqual(len(out["nginx_status"]["labels"]), 9)

	def test_nginx_filters_all_hosts(self):
		ctx = make_ctx(hosts=["a.test", "shop.example.com"])
		_, rq = run(ctx)
		query = rq.call_args.args[1][0].query
		self.assertIn('"a.test"', query)
		self.assertIn('"shop.example.com"', query)
		self.assertIn('uri != "/api/method/ping"', query)

	def test_metric_failure_recorded_on_ctx_not_logged(self):
		# Runs in a worker thread, where log_error can't work: the error goes to ctx.errors.
		self.assertFalse(hasattr(infra_health, "log_error"))
		ctx = make_ctx()
		ctx.cloudwatch.get_metric_data.side_effect = ClientError(
			{"Error": {"Code": "AccessDenied"}}, "GetMetricData"
		)
		out, rq = run(ctx)
		for key in ("server_cpu", "server_memory", "db_cpu", "db_free_storage"):
			self.assertEqual(out[key], [])
		self.assertEqual([title for title, _ in ctx.errors], ["CloudWatch GetMetricData failed"])
		self.assertIn("AccessDenied", ctx.errors[0][1]["traceback"])
		self.assertIs(rq.call_args.kwargs["errors"], ctx.errors)
		self.assertEqual(rq.call_args.kwargs["deadline"], ctx.deadline)

	def test_empty_shape_has_every_key(self):
		ctx = make_ctx()
		out, _ = run(ctx)
		self.assertEqual(set(out), set(empty_infrastructure_health()))
