# Copyright (c) 2026, Frappe and Contributors
# For license information, please see license.txt

"""Site activity charts from the Frappe monitor log in CloudWatch Logs.

CloudWatch twins of the Elasticsearch functions in press.api.analytics. Output shapes and units
match them. These run in worker threads: nothing here may touch frappe.db, frappe.local,
frappe.cache or frappe.get_doc. Everything comes in through ``ctx``.
"""

from __future__ import annotations

import time
from datetime import datetime
from typing import TYPE_CHECKING

import frappe

from press.api.analytics import get_rounded_boundaries, normalize_datasets
from press.press.cloudwatch.insights import (
	InsightsQuery,
	build_labels,
	insights_bin_expr,
	label_index,
	quote_list,
	run_queries,
)

if TYPE_CHECKING:
	from press.press.cloudwatch.client import CloudWatchContext

MAX_NO_OF_PATHS = 10
PING_PATH = "/api/method/ping"

# Insights regex (Java-style named groups). [\s\S] spans the multi-line statement.
QUERY_TIME_PATTERN = r"Query_time: (?<query_time>[\d.]+)"
STATEMENT_PATTERN = r"SET timestamp=\d+;\s*(?<query>\S[\s\S]*?)\s*$"
# Slow queries are grouped on this many leading characters of the statement (as ``qkey``), so ten
# keys in round 2's ``in [...]`` stay well inside the 10,000-character Insights query limit.
SLOW_QUERY_KEY_LENGTH = 200


def _quote(value: str) -> str:
	return quote_list([value])[1:-1]


def _monitor_filter(site: str, transaction_type: str) -> str:
	expr = f"site = {_quote(site)} and transaction_type = {_quote(transaction_type)}"
	if transaction_type == "request":
		# Uptime probes: the ping path is excluded. The homepage probe's User-Agent
		# (PressUptimeProbe/1.0) is NOT filtered: Frappe's monitor log (frappe/monitor.py) records
		# only request ip, method and path, so there is no user-agent field to filter on.
		expr += f' and request.path != "{PING_PATH}"'
	return expr


def _empty_chart() -> dict:
	return {"datasets": [], "labels": []}


def _naive(dt: datetime) -> datetime:
	return dt.replace(tzinfo=None)


def _run(ctx: CloudWatchContext, query: InsightsQuery) -> list:
	"""Run one query under the request's shared deadline, recording errors on ``ctx``."""
	return run_queries(ctx.logs, [query], errors=ctx.errors, deadline=ctx.deadline)


def get_usage(ctx: CloudWatchContext, type: str, timezone: str, timespan: int, timegrain: int):
	start, end = get_rounded_boundaries(timespan, timegrain, timezone)
	labels = build_labels(start, end, timegrain)
	query = (
		f"filter {_monitor_filter(ctx.res.site, type)}"
		" | stats count(duration) as count, sum(duration) as duration, max(request.counter) as max"
		f" by bin({insights_bin_expr(timegrain)}) as t"
	)
	(rows,) = _run(ctx, InsightsQuery(ctx.res.monitor_log_group, query, start, end))
	if rows is None:
		return []

	count = [0] * len(labels)
	duration = [0] * len(labels)
	maximum = [0] * len(labels)
	for row in rows:
		i = label_index(labels, row["t"], timegrain)
		if i is None:
			continue
		count[i] += float(row.get("count") or 0)
		duration[i] += float(row.get("duration") or 0)
		maximum[i] = max(maximum[i], float(row.get("max") or 0))

	return [
		frappe._dict(date=_naive(label), count=count[i], duration=duration[i], max=maximum[i])
		for i, label in enumerate(labels)
	]


def _stacked_top10(
	ctx: CloudWatchContext,
	log_group: str,
	filter_expr: str,
	group_field: str,
	query_type: str,
	start: datetime,
	end: datetime,
	timegrain: int,
	count_expr: str = "count(*)",
	duration_expr: str = "duration",
	divisor: float = 1e6,
	parse: str = "",
) -> dict:
	"""Two-round top-10 stacked chart.

	Round 1 ranks groups by ``query_type``; round 2 fetches per-bin count and duration sum for
	those groups. Datasets keep round-1 ranking order. ``count_expr`` and ``duration_expr``
	choose the value source (slow logs pass their own). ``parse`` is optional Insights
	``parse``/``fields`` stages run after the filter, to derive ``group_field`` from ``@message``.
	Round 2 is skipped (empty shape, error recorded) if the request's deadline has already passed.
	"""
	pre = f" | {parse}" if parse else ""
	labels = build_labels(start, end, timegrain)
	out_labels = [_naive(label) for label in labels]

	ranking = {
		"count": count_expr,
		"duration": f"sum({duration_expr})",
		"average_duration": f"avg({duration_expr})",
	}.get(query_type)
	if ranking is None:
		return {"datasets": [], "labels": out_labels}

	round1 = (
		f"filter {filter_expr}{pre} | stats {ranking} as v by {group_field} | sort v desc"
		f" | limit {MAX_NO_OF_PATHS}"
	)
	(rows,) = _run(ctx, InsightsQuery(log_group, round1, start, end))
	if rows is None:
		return _empty_chart()
	top = [row[group_field] for row in rows if row.get(group_field) is not None]
	if not top:
		return {"datasets": [], "labels": out_labels}

	if ctx.deadline is not None and time.monotonic() >= ctx.deadline:
		ctx.errors.append(
			("CloudWatch Insights deadline passed before round 2", {"log_group": log_group})
		)
		return _empty_chart()

	in_top = f"{group_field} in {quote_list(top)}"
	# A parsed field exists only after the parse clause, so it needs its own filter stage.
	if parse:
		round2_filter = f"filter {filter_expr}{pre} | filter {in_top}"
	else:
		round2_filter = f"filter {filter_expr} and {in_top}"
	round2 = (
		f"{round2_filter}"
		f" | stats {count_expr} as c, sum({duration_expr}) as s"
		f" by bin({insights_bin_expr(timegrain)}) as t, {group_field}"
	)
	(rows,) = _run(ctx, InsightsQuery(log_group, round2, start, end))
	if rows is None:
		return _empty_chart()

	counts = {name: [0.0] * len(labels) for name in top}
	sums = {name: [0.0] * len(labels) for name in top}
	for row in rows:
		name = row.get(group_field)
		i = label_index(labels, row["t"], timegrain)
		if name not in counts or i is None:
			continue
		counts[name][i] += float(row.get("c") or 0)
		sums[name][i] += float(row.get("s") or 0)

	datasets = []
	for name in top:
		if query_type == "count":
			values = counts[name]
		elif query_type == "duration":
			values = [s / divisor for s in sums[name]]
		else:
			values = [s / c / divisor if c else 0 for c, s in zip(counts[name], sums[name], strict=True)]
		datasets.append(frappe._dict(path=name, values=values, stack="path"))
	return {"datasets": datasets, "labels": out_labels}


def get_request_by_(ctx: CloudWatchContext, query_type: str, timezone: str, timespan: int, timegrain: int):
	start, end = get_rounded_boundaries(timespan, timegrain, timezone)
	return _stacked_top10(
		ctx,
		ctx.res.monitor_log_group,
		_monitor_filter(ctx.res.site, "request"),
		"request.path",
		query_type,
		start,
		end,
		timegrain,
	)


def get_background_job_by_method(
	ctx: CloudWatchContext, query_type: str, timezone: str, timespan: int, timegrain: int
):
	start, end = get_rounded_boundaries(timespan, timegrain, timezone)
	return _stacked_top10(
		ctx,
		ctx.res.monitor_log_group,
		_monitor_filter(ctx.res.site, "job"),
		"job.method",
		query_type,
		start,
		end,
		timegrain,
	)


def get_slow_logs(
	ctx: CloudWatchContext,
	query_type: str,
	timezone: str,
	timespan: int,
	timegrain: int,
	normalize: bool = False,
):
	res = ctx.res
	if not res.rds_slowquery_log_group or not res.database_name:
		return _empty_chart()
	start, end = get_rounded_boundaries(timespan, timegrain, timezone)
	# Same filters as the ES version: this site's DB user, mysqldump's SQL_NO_CACHE reads excluded.
	filter_expr = (
		f"@message like {_quote(f'User@Host: {res.database_name}[')}"
		f" and @message not like {_quote('SQL_NO_CACHE')}"
	)
	# The statement is grouped on a bounded key (multi-line statements keep their newlines;
	# quote_list escapes them for round 2). The chart's ``path`` is that key.
	parse = (
		f"parse @message /{QUERY_TIME_PATTERN}/ | parse @message /{STATEMENT_PATTERN}/"
		f" | fields substr(query, 0, {SLOW_QUERY_KEY_LENGTH}) as qkey"
	)
	chart = _stacked_top10(
		ctx,
		res.rds_slowquery_log_group,
		filter_expr,
		"qkey",
		query_type,
		start,
		end,
		timegrain,
		duration_expr="query_time",
		divisor=1,  # Query_time is already in seconds
		parse=parse,
	)
	if normalize:
		chart["datasets"] = normalize_datasets(chart["datasets"])
	return chart
