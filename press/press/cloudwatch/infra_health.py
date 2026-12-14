# Copyright (c) 2026, Frappe and Contributors
# For license information, please see license.txt

"""Server, database and nginx health series from CloudWatch.

Runs in a worker thread: nothing here may touch frappe.db, frappe.local, frappe.cache or
frappe.get_doc. Everything comes in through ``ctx``.
"""

from __future__ import annotations

import traceback
from datetime import datetime
from typing import TYPE_CHECKING

import frappe

from press.api.analytics import get_rounded_boundaries
from press.press.cloudwatch.insights import (
	InsightsQuery,
	build_labels,
	insights_bin_expr,
	label_index,
	quote_list,
	run_queries,
)
from press.press.cloudwatch.site_analytics import PING_PATH, _naive, _quote

if TYPE_CHECKING:
	from press.press.cloudwatch.client import CloudWatchContext

GB = 1024**3
STATUS_CLASSES = ("2xx", "3xx", "4xx", "5xx")

NGINX_PATTERN = (
	r"^(?<ts>\S+) (?<method>\S+) (?<uri>\S+) status=(?<status>\d+) request_time=(?<rt>\S+)"
	r" upstream_time=(?<ut>\S+) upstream_addr=(?<ua>\S+) host=(?<host>\S+)"
)

# (key, namespace, metric, dimension, stat, divisor)
EC2_METRICS = [
	("server_cpu", "AWS/EC2", "CPUUtilization", "InstanceId", "Average", 1),
	("server_memory", "CWAgent", "mem_used_percent", "InstanceId", "Average", 1),
	("server_disk", "CWAgent", "disk_used_percent", "InstanceId", "Average", 1),
]
RDS_METRICS = [
	("db_cpu", "AWS/RDS", "CPUUtilization", "DBInstanceIdentifier", "Average", 1),
	("db_connections", "AWS/RDS", "DatabaseConnections", "DBInstanceIdentifier", "Maximum", 1),
	("db_read_iops", "AWS/RDS", "ReadIOPS", "DBInstanceIdentifier", "Average", 1),
	("db_write_iops", "AWS/RDS", "WriteIOPS", "DBInstanceIdentifier", "Average", 1),
	("db_free_storage", "AWS/RDS", "FreeStorageSpace", "DBInstanceIdentifier", "Average", GB),
]


def _fetch_metrics(ctx: CloudWatchContext, queries: list[dict], start, end) -> dict | None:
	"""Run get_metric_data, following NextToken. Returns {id: {timestamp: value}}, None on failure.

	Runs in worker threads, so a failure is recorded on ``ctx.errors`` (logged later by dispatch from
	the request thread) rather than logged here.
	"""
	points: dict[str, dict[datetime, float]] = {}
	if not queries:
		return points
	try:
		token = None
		while True:
			kwargs = {
				"MetricDataQueries": queries,
				"StartTime": start,
				"EndTime": end,
				"ScanBy": "TimestampAscending",
			}
			if token:
				kwargs["NextToken"] = token
			response = ctx.cloudwatch.get_metric_data(**kwargs)
			for result in response.get("MetricDataResults", []):
				series = points.setdefault(result["Id"], {})
				for ts, value in zip(result.get("Timestamps", []), result.get("Values", []), strict=False):
					series[ts] = value
			token = response.get("NextToken")
			if not token:
				break
	except Exception:
		ctx.errors.append(
			(
				"CloudWatch GetMetricData failed",
				{
					"site": ctx.res.site,
					"instance_id": ctx.res.instance_id,
					"traceback": traceback.format_exc(),
				},
			)
		)
		return None
	return points


def _series(labels: list[datetime], points: dict, timegrain: int, divisor: float) -> list:
	values: list[float | None] = [None] * len(labels)
	for ts, value in points.items():
		index = int((ts - labels[0]).total_seconds() // timegrain)
		if 0 <= index < len(labels):
			values[index] = value / divisor
	return [frappe._dict(date=_naive(label), value=v) for label, v in zip(labels, values, strict=True)]


def _nginx_health(ctx: CloudWatchContext, start, end, timegrain: int) -> tuple[dict, list]:
	labels = build_labels(start, end, timegrain)
	query = (
		f"parse @message /{NGINX_PATTERN}/"
		f" | filter host in {quote_list(ctx.res.hosts)} and uri != {_quote(PING_PATH)}"
		' | fields concat(substr(status, 0, 1), "xx") as cls'
		f" | stats count(*) as c by bin({insights_bin_expr(timegrain)}) as t, cls"
	)
	(rows,) = run_queries(
		ctx.logs,
		[InsightsQuery(ctx.res.nginx_log_group, query, start, end)],
		errors=ctx.errors,
		deadline=ctx.deadline,
	)
	if rows is None:
		return {"datasets": [], "labels": []}, []

	counts = {cls: [0.0] * len(labels) for cls in STATUS_CLASSES}
	for row in rows:
		i = label_index(labels, row["t"], timegrain)
		if row.get("cls") not in counts or i is None:
			continue
		counts[row["cls"]][i] += float(row.get("c") or 0)

	chart = {
		"datasets": [frappe._dict(path=cls, values=counts[cls], stack="path") for cls in STATUS_CLASSES],
		"labels": [_naive(label) for label in labels],
	}
	errors = [frappe._dict(date=_naive(label), value=counts["5xx"][i]) for i, label in enumerate(labels)]
	return chart, errors


def empty_infrastructure_health() -> dict:
	"""The response shape when nothing could be fetched."""
	out: dict = {key: [] for key, *_ in EC2_METRICS + RDS_METRICS}
	out["nginx_status"], out["nginx_5xx"] = {"datasets": [], "labels": []}, []
	return out


def get_infrastructure_health(
	ctx: CloudWatchContext, timezone: str, timespan: int, timegrain: int
) -> dict:
	start, end = get_rounded_boundaries(timespan, timegrain, timezone)
	labels = build_labels(start, end, timegrain)
	res = ctx.res

	specs = []
	if res.instance_id:
		specs += [(*spec, res.instance_id) for spec in EC2_METRICS]
	if res.rds_identifier:
		specs += [(*spec, res.rds_identifier) for spec in RDS_METRICS]

	queries = [
		{
			"Id": key,
			"MetricStat": {
				"Metric": {
					"Namespace": namespace,
					"MetricName": metric,
					"Dimensions": [{"Name": dimension, "Value": value}],
				},
				"Period": timegrain,
				"Stat": stat,
			},
			"ReturnData": True,
		}
		for key, namespace, metric, dimension, stat, _divisor, value in specs
	]
	points = _fetch_metrics(ctx, queries, start, end)

	out = empty_infrastructure_health()
	for key, _ns, _metric, _dim, _stat, divisor, _value in specs:
		if points is not None:
			out[key] = _series(labels, points.get(key, {}), timegrain, divisor)

	out["nginx_status"], out["nginx_5xx"] = _nginx_health(ctx, start, end, timegrain)
	return out
