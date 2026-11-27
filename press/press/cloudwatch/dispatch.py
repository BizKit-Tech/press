# Copyright (c) 2026, Frappe and Contributors
# For license information, please see license.txt

"""Cached CloudWatch-backed responses for the Site Analytics API.

Everything that touches ``frappe.db``, ``frappe.cache``, ``frappe.get_roles`` or ``get_plan_config``
runs in the request thread. Only the chart functions run in worker threads, using the boto3 clients
from the context built up front.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor
from typing import TYPE_CHECKING

import frappe

from press.api.analytics import DURATIONS
from press.press.cloudwatch.client import cache_ttl, cached, get_context
from press.press.cloudwatch.infra_health import get_infrastructure_health as get_infra_health
from press.press.cloudwatch.site_analytics import (
	get_background_job_by_method,
	get_request_by_,
	get_slow_logs,
	get_usage,
)
from press.press.cloudwatch.uptime import get_uptime
from press.press.doctype.site_plan.site_plan import get_plan_config

if TYPE_CHECKING:
	from collections.abc import Callable

MAX_WORKERS = 8


def _cache_key(endpoint: str, site: str, duration: str, timezone: str) -> str:
	return f"cloudwatch:{endpoint}:{site}:{duration}:{timezone}"


def _run_concurrently(calls: dict[str, Callable[[], object]]) -> dict[str, object]:
	with ThreadPoolExecutor(max_workers=MAX_WORKERS) as executor:
		futures = {name: executor.submit(fn) for name, fn in calls.items()}
		return {name: future.result() for name, future in futures.items()}


def get_analytics(site: str, timezone: str, duration: str) -> dict:
	timespan, timegrain = DURATIONS[duration]

	def build():
		ctx = get_context(site)
		plan = frappe.get_cached_doc("Site", site).plan
		plan_limit = get_plan_config(plan).get("rate_limit", {}).get("limit") if plan else 0

		results = _run_concurrently(
			{
				"usage": lambda: get_usage(ctx, "request", timezone, timespan, timegrain),
				"uptime": lambda: get_uptime(ctx, "ProbeSuccess", timezone, timespan, timegrain),
				"homepage": lambda: get_uptime(ctx, "HomepageSuccess", timezone, timespan, timegrain),
			}
		)
		request_data = results["usage"]
		return {
			"usage_counter": [{"value": r.max, "date": r.date} for r in request_data],
			"request_count": [{"value": r.count, "date": r.date} for r in request_data],
			"request_cpu_time": [{"value": r.duration, "date": r.date} for r in request_data],
			"uptime": (results["uptime"] + [{}] * 60)[:60],
			"homepage_uptime": (results["homepage"] + [{}] * 60)[:60],
			"plan_limit": plan_limit,
		}

	return cached(_cache_key("analytics", site, duration, timezone), cache_ttl(duration), build)


def get_advanced_analytics(site: str, timezone: str, duration: str) -> dict:
	timespan, timegrain = DURATIONS[duration]

	def build():
		ctx = get_context(site)
		args = (timezone, timespan, timegrain)
		results = _run_concurrently(
			{
				"job_data": lambda: get_usage(ctx, "job", *args),
				"request_count_by_path": lambda: get_request_by_(ctx, "count", *args),
				"request_duration_by_path": lambda: get_request_by_(ctx, "duration", *args),
				"average_request_duration_by_path": lambda: get_request_by_(ctx, "average_duration", *args),
				"background_job_count_by_method": lambda: get_background_job_by_method(ctx, "count", *args),
				"background_job_duration_by_method": lambda: get_background_job_by_method(
					ctx, "duration", *args
				),
				"average_background_job_duration_by_method": lambda: get_background_job_by_method(
					ctx, "average_duration", *args
				),
				"slow_logs_by_count": lambda: get_slow_logs(ctx, "count", *args),
				"slow_logs_by_duration": lambda: get_slow_logs(ctx, "duration", *args),
			}
		)
		job_data = results.pop("job_data")
		return {
			**results,
			"job_count": [{"value": r.count, "date": r.date} for r in job_data],
			"job_cpu_time": [{"value": r.duration, "date": r.date} for r in job_data],
		}

	return cached(_cache_key("advanced", site, duration, timezone), cache_ttl(duration), build)


def get_infrastructure_health(site: str, timezone: str, duration: str) -> dict:
	timespan, timegrain = DURATIONS[duration]

	def build():
		ctx = get_context(site)
		return _run_concurrently({"health": lambda: get_infra_health(ctx, timezone, timespan, timegrain)})[
			"health"
		]

	return cached(_cache_key("infrastructure_health", site, duration, timezone), cache_ttl(duration), build)
