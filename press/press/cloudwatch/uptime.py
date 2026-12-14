# Copyright (c) 2026, Frappe and Contributors
# For license information, please see license.txt

"""Ping and homepage uptime probes, published to CloudWatch, and the uptime series read back.

``get_uptime`` runs in a worker thread: it must not touch frappe.db, frappe.local or frappe.cache.
"""

from __future__ import annotations

from concurrent.futures import ThreadPoolExecutor, wait
from dataclasses import dataclass
from datetime import datetime, timezone
from typing import TYPE_CHECKING, Literal

import frappe

from press.api.analytics import get_rounded_boundaries
from press.press.cloudwatch.client import get_client, resolve_region
from press.press.cloudwatch.infra_health import _fetch_metrics, _series
from press.press.cloudwatch.insights import build_labels
from press.press.cloudwatch.site_analytics import PING_PATH, _naive
from press.press.doctype.site.site import probe_site
from press.utils import log_error

if TYPE_CHECKING:
	from press.press.cloudwatch.client import CloudWatchContext

PROBE_USER_AGENT = "PressUptimeProbe/1.0"
PROBE_TIMEOUT = 5
NAMESPACE = "Press/Uptime"
MAX_DATA_POINTS = 1000


@dataclass
class ProbeTarget:
	site: str
	url: str
	region: str


def get_probe_targets(kind: Literal["ping", "homepage"]) -> list[ProbeTarget]:
	servers = frappe.get_all(
		"Server", filters={"cloudwatch_agent_installed": 1}, fields=["name", "cluster"]
	)
	if not servers:
		return []

	regions: dict[str | None, str] = {}
	server_region = {}
	for server in servers:
		if server.cluster not in regions:
			regions[server.cluster] = resolve_region(server.cluster)
		server_region[server.name] = regions[server.cluster]

	sites = frappe.get_all(
		"Site",
		filters={"status": "Active", "server": ("in", list(server_region))},
		fields=["name", "server", "site_url"],
	)
	targets = []
	for site in sites:
		if not site.site_url:
			continue
		url = site.site_url.rstrip("/") + PING_PATH if kind == "ping" else site.site_url
		targets.append(ProbeTarget(site=site.name, url=url, region=server_region[site.server]))
	return targets


def probe_and_publish(
	targets: list[ProbeTarget], metric_name: str, max_workers: int = 50, deadline_seconds: float = 50
) -> None:
	def probe(target: ProbeTarget):
		probed_at = datetime.now(timezone.utc)
		try:
			up, _detail = probe_site(target.url, timeout=PROBE_TIMEOUT, user_agent=PROBE_USER_AGENT)
		except Exception:
			# Not logged per site: it would be too noisy every minute.
			up = False
		return target, up, probed_at

	pool = ThreadPoolExecutor(max_workers=max_workers)
	try:
		futures = [pool.submit(probe, target) for target in targets]
		done, _pending = wait(futures, timeout=deadline_seconds)
		# Probes still running are skipped for this cycle, not published as down.
		results = [future.result() for future in futures if future in done]
	finally:
		pool.shutdown(wait=False, cancel_futures=True)

	by_region: dict[str, list[dict]] = {}
	for target, up, probed_at in results:
		by_region.setdefault(target.region, []).append(
			{
				"MetricName": metric_name,
				"Dimensions": [{"Name": "Site", "Value": target.site}],
				"Timestamp": probed_at,
				"Value": 1.0 if up else 0.0,
				"Unit": "None",
			}
		)

	for region, points in by_region.items():
		for i in range(0, len(points), MAX_DATA_POINTS):
			try:
				get_client("cloudwatch", region).put_metric_data(
					Namespace=NAMESPACE, MetricData=points[i : i + MAX_DATA_POINTS]
				)
			except Exception:
				log_error("CloudWatch PutMetricData failed", region=region, metric=metric_name)


def probe_ping_sites() -> None:
	probe_and_publish(get_probe_targets("ping"), "ProbeSuccess", deadline_seconds=50)


def probe_homepage_sites() -> None:
	probe_and_publish(get_probe_targets("homepage"), "HomepageSuccess", deadline_seconds=240)


def get_uptime(
	ctx: CloudWatchContext, metric_name: str, timezone: str, timespan: int, timegrain: int
) -> list[frappe._dict]:
	start, end = get_rounded_boundaries(timespan, timegrain, timezone)
	labels = build_labels(start, end, timegrain)
	queries = [
		{
			"Id": "uptime",
			"MetricStat": {
				"Metric": {
					"Namespace": NAMESPACE,
					"MetricName": metric_name,
					"Dimensions": [{"Name": "Site", "Value": ctx.res.site}],
				},
				"Period": timegrain,
				"Stat": "Average",
			},
			"ReturnData": True,
		}
	]
	points = _fetch_metrics(ctx, queries, start, end)
	if points is None:
		return []
	series = _series(labels, points.get("uptime", {}), timegrain, 1)
	# keep empty slots so every bar covers the same span; [] when nothing was probed at all
	return series if any(row.value is not None for row in series) else []
