# Copyright (c) 2026, Frappe and Contributors
# For license information, please see license.txt

"""Cached CloudWatch-backed responses for the Site Analytics API.

Everything that touches ``frappe.db``, ``frappe.cache``, ``frappe.get_roles`` or ``get_plan_config``
runs in the request thread. Only the chart functions run in worker threads, using the boto3 clients
from the context built up front. Workers never log: they record ``(title, details)`` on
``ctx.errors``, and the request thread logs those once the pool is done.
"""

from __future__ import annotations

import time
import traceback
from concurrent.futures import ThreadPoolExecutor
from typing import TYPE_CHECKING

import frappe

from press.api.analytics import DURATIONS
from press.press.cloudwatch.client import cache_ttl, cached, get_context
from press.press.cloudwatch.infra_health import empty_infrastructure_health
from press.press.cloudwatch.infra_health import get_infrastructure_health as get_infra_health
from press.press.cloudwatch.site_analytics import (
	get_background_job_by_method,
	get_request_by_,
	get_slow_logs,
	get_usage,
)
from press.press.cloudwatch.uptime import get_uptime
from press.press.doctype.site_plan.site_plan import get_plan_config
from press.utils import log_error

if TYPE_CHECKING:
	from collections.abc import Callable

	from press.press.cloudwatch.client import CloudWatchContext

# One worker per job: get_advanced_analytics submits nine.
MAX_WORKERS = 9
# Overall budget for every CloudWatch call of one request, shared through ctx.deadline.
REQUEST_TIMEOUT = 20.0


def _cache_key(endpoint: str, site: str, duration: str, timezone: str) -> str:
	return f"cloudwatch:{endpoint}:{site}:{duration}:{timezone}"


def _empty_list() -> list:
	return []


def _empty_chart() -> dict:
	return {"datasets": [], "labels": []}


def _new_context(site: str) -> CloudWatchContext:
	ctx = get_context(site)
	ctx.deadline = time.monotonic() + REQUEST_TIMEOUT
	return ctx


def _guarded(ctx: CloudWatchContext, name: str, fn: Callable[[], object], empty: Callable[[], object]):
	"""Wrap a worker job so an unexpected exception is recorded and yields ``empty()``."""

	def run():
		try:
			return fn()
		except Exception:
			ctx.errors.append(
				(
					"CloudWatch analytics chart failed",
					{"site": ctx.res.site, "chart": name, "traceback": traceback.format_exc()},
				)
			)
			return empty()

	return run


def _run_concurrently(
	ctx: CloudWatchContext, calls: dict[str, tuple[Callable[[], object], Callable[[], object]]]
) -> dict[str, object]:
	"""Run ``{name: (fn, empty)}`` in worker threads and return ``{name: result}``.

	A job that raises yields its ``empty()`` shape. Errors recorded by the workers are logged here,
	in the request thread, where frappe.local is bound.
	"""
	with ThreadPoolExecutor(max_workers=MAX_WORKERS) as executor:
		futures = {
			name: executor.submit(_guarded(ctx, name, fn, empty)) for name, (fn, empty) in calls.items()
		}
		results = {name: future.result() for name, future in futures.items()}
	for title, details in ctx.errors:
		log_error(title, **details)
	return results


def _cached_build(endpoint: str, site: str, duration: str, timezone: str, build: Callable[[], dict]):
	"""Cache ``build()``'s result unless the build recorded an error (so it is retried next time)."""
	failed = []

	def tracked_build():
		result, errors = build()
		failed.extend(errors)
		return result

	return cached(
		_cache_key(endpoint, site, duration, timezone),
		cache_ttl(duration),
		tracked_build,
		cache_if=lambda _value: not failed,
	)


def get_analytics(site: str, timezone: str, duration: str) -> dict:
	timespan, timegrain = DURATIONS[duration]

	def build():
		ctx = _new_context(site)
		plan = frappe.get_cached_doc("Site", site).plan
		plan_limit = get_plan_config(plan).get("rate_limit", {}).get("limit") if plan else 0

		results = _run_concurrently(
			ctx,
			{
				"usage": (
					lambda: get_usage(ctx, "request", timezone, timespan, timegrain),
					_empty_list,
				),
				"uptime": (
					lambda: get_uptime(ctx, "ProbeSuccess", timezone, timespan, timegrain),
					_empty_list,
				),
				"homepage": (
					lambda: get_uptime(ctx, "HomepageSuccess", timezone, timespan, timegrain),
					_empty_list,
				),
			},
		)
		request_data = results["usage"]
		return {
			"usage_counter": [{"value": r.max, "date": r.date} for r in request_data],
			"request_count": [{"value": r.count, "date": r.date} for r in request_data],
			"request_cpu_time": [{"value": r.duration, "date": r.date} for r in request_data],
			# full series, newest slot included; padding to 60 would cut the 1h/6h/15d tails
			"uptime": results["uptime"],
			"homepage_uptime": results["homepage"],
			"plan_limit": plan_limit,
		}, ctx.errors

	return _cached_build("analytics", site, duration, timezone, build)


def get_advanced_analytics(site: str, timezone: str, duration: str) -> dict:
	timespan, timegrain = DURATIONS[duration]

	def build():
		ctx = _new_context(site)
		args = (timezone, timespan, timegrain)
		results = _run_concurrently(
			ctx,
			{
				"job_data": (lambda: get_usage(ctx, "job", *args), _empty_list),
				"request_count_by_path": (lambda: get_request_by_(ctx, "count", *args), _empty_chart),
				"request_duration_by_path": (lambda: get_request_by_(ctx, "duration", *args), _empty_chart),
				"average_request_duration_by_path": (
					lambda: get_request_by_(ctx, "average_duration", *args),
					_empty_chart,
				),
				"background_job_count_by_method": (
					lambda: get_background_job_by_method(ctx, "count", *args),
					_empty_chart,
				),
				"background_job_duration_by_method": (
					lambda: get_background_job_by_method(ctx, "duration", *args),
					_empty_chart,
				),
				"average_background_job_duration_by_method": (
					lambda: get_background_job_by_method(ctx, "average_duration", *args),
					_empty_chart,
				),
				"slow_logs_by_count": (lambda: get_slow_logs(ctx, "count", *args), _empty_chart),
				"slow_logs_by_duration": (lambda: get_slow_logs(ctx, "duration", *args), _empty_chart),
			},
		)
		job_data = results.pop("job_data")
		return {
			**results,
			"job_count": [{"value": r.count, "date": r.date} for r in job_data],
			"job_cpu_time": [{"value": r.duration, "date": r.date} for r in job_data],
		}, ctx.errors

	return _cached_build("advanced", site, duration, timezone, build)


def get_infrastructure_health(site: str, timezone: str, duration: str) -> dict:
	timespan, timegrain = DURATIONS[duration]

	def build():
		ctx = _new_context(site)
		results = _run_concurrently(
			ctx,
			{
				"health": (
					lambda: get_infra_health(ctx, timezone, timespan, timegrain),
					empty_infrastructure_health,
				)
			},
		)
		return results["health"], ctx.errors

	return _cached_build("infrastructure_health", site, duration, timezone, build)
