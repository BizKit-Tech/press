# Copyright (c) 2026, Frappe and Contributors
# See license.txt

from __future__ import annotations

import time
from datetime import datetime, timezone
from unittest import TestCase
from unittest.mock import MagicMock, Mock, patch

import frappe
from frappe.tests.utils import FrappeTestCase

from press.press.cloudwatch.client import CloudWatchContext, SiteResources
from press.press.cloudwatch.uptime import (
	PROBE_USER_AGENT,
	ProbeTarget,
	get_probe_targets,
	get_uptime,
	probe_and_publish,
	probe_homepage_sites,
	probe_ping_sites,
)
from press.press.doctype.agent_job.agent_job import AgentJob
from press.press.doctype.server.server import BaseServer
from press.press.doctype.server.test_server import create_test_server
from press.press.doctype.site.test_site import create_test_site

MODULE = "press.press.cloudwatch.uptime"
START = datetime(2026, 1, 1, 0, 0, tzinfo=timezone.utc)
END = datetime(2026, 1, 1, 0, 10, tzinfo=timezone.utc)


@patch.object(AgentJob, "after_insert", new=Mock())
@patch("press.press.doctype.site.site._change_dns_record", new=Mock())
@patch("press.utils.dns._change_dns_record", new=Mock())
@patch.object(BaseServer, "after_insert", new=Mock())
class TestUptimeTargets(FrappeTestCase):
	def tearDown(self):
		frappe.db.rollback()

	def _site(self, flagged: bool, status: str = "Active"):
		server = create_test_server()
		frappe.db.set_value("Server", server.name, "cloudwatch_agent_installed", int(flagged))
		site = create_test_site(server=server.name)
		frappe.db.set_value("Site", site.name, {"status": status, "site_url": f"https://{site.name}"})
		return site

	def test_targets_only_active_on_flagged_servers(self):
		good = self._site(True)
		unflagged = self._site(False)
		stopped = self._site(True, "Inactive")
		broken = self._site(True, "Broken")

		ping = {t.site: t for t in get_probe_targets("ping")}
		self.assertIn(good.name, ping)
		for site in (unflagged, stopped, broken):
			self.assertNotIn(site.name, ping)
		self.assertTrue(ping[good.name].url.endswith("/api/method/ping"))

		home = {t.site: t for t in get_probe_targets("homepage")}
		self.assertEqual(home[good.name].url, f"https://{good.name}")

	def test_probe_never_changes_site_status(self):
		site = self._site(True)
		with (
			patch(f"{MODULE}.probe_site", return_value=(False, "502")),
			patch(f"{MODULE}.get_client"),
		):
			probe_ping_sites()
		self.assertEqual(frappe.db.get_value("Site", site.name, "status"), "Active")


def targets(n: int, region: str) -> list[ProbeTarget]:
	return [
		ProbeTarget(site=f"s{i}.{region}", url=f"https://s{i}.{region}/ping", region=region)
		for i in range(n)
	]


class TestUptimeProbing(TestCase):
	def test_publish_batches_and_regions(self):
		clients = {}

		def get_client(service, region):
			return clients.setdefault(region, MagicMock())

		def probe(url, **kwargs):
			return len(url) % 2 == 0, "x"

		with (
			patch(f"{MODULE}.probe_site", side_effect=probe),
			patch(f"{MODULE}.get_client", side_effect=get_client),
		):
			probe_and_publish([*targets(1500, "ap-southeast-1"), *targets(3, "us-east-1")], "ProbeSuccess")

		ap = clients["ap-southeast-1"].put_metric_data.call_args_list
		us = clients["us-east-1"].put_metric_data.call_args_list
		self.assertEqual([len(c.kwargs["MetricData"]) for c in ap], [1000, 500])
		self.assertEqual(len(us), 1)
		for call in ap + us:
			self.assertEqual(call.kwargs["Namespace"], "Press/Uptime")
			for point in call.kwargs["MetricData"]:
				self.assertIn(point["Value"], {0.0, 1.0})
				self.assertEqual(point["MetricName"], "ProbeSuccess")
				self.assertEqual(point["Dimensions"][0]["Name"], "Site")

	def test_failed_put_does_not_stop_other_chunks(self):
		client = MagicMock()
		client.put_metric_data.side_effect = [Exception("boom"), None]
		with (
			patch(f"{MODULE}.probe_site", return_value=(True, "200")),
			patch(f"{MODULE}.get_client", return_value=client),
			patch(f"{MODULE}.log_error") as log_error,
		):
			probe_and_publish(targets(1500, "ap-southeast-1"), "ProbeSuccess")
		self.assertEqual(client.put_metric_data.call_count, 2)
		log_error.assert_called_once()

	def test_hanging_probes_finish_within_interval(self):
		def probe(url, **kwargs):
			if "hang" in url:
				time.sleep(3)
			return True, "200"

		client = MagicMock()
		fast = targets(40, "ap-southeast-1")
		hung = [ProbeTarget(site=f"h{i}", url=f"https://hang{i}/", region="ap-southeast-1") for i in range(5)]
		start = time.monotonic()
		with (
			patch(f"{MODULE}.probe_site", side_effect=probe),
			patch(f"{MODULE}.get_client", return_value=client),
		):
			probe_and_publish([*fast, *hung], "ProbeSuccess", max_workers=50, deadline_seconds=0.5)
		self.assertLess(time.monotonic() - start, 1.5)
		published = [p for c in client.put_metric_data.call_args_list for p in c.kwargs["MetricData"]]
		sites = {p["Dimensions"][0]["Value"] for p in published}
		self.assertEqual(sites, {t.site for t in fast})

	def test_unexpected_probe_exception_publishes_down(self):
		def probe(url, **kwargs):
			if "bad" in url:
				raise ValueError("bad url")
			return True, "200"

		client = MagicMock()
		items = [
			ProbeTarget(site="bad", url="https://bad/", region="ap-southeast-1"),
			*targets(3, "ap-southeast-1"),
		]
		with (
			patch(f"{MODULE}.probe_site", side_effect=probe),
			patch(f"{MODULE}.get_client", return_value=client),
		):
			probe_and_publish(items, "ProbeSuccess")
		published = client.put_metric_data.call_args.kwargs["MetricData"]
		values = {p["Dimensions"][0]["Value"]: p["Value"] for p in published}
		self.assertEqual(len(values), 4)
		self.assertEqual(values["bad"], 0.0)
		self.assertTrue(all(v == 1.0 for k, v in values.items() if k != "bad"))

	def test_probe_uses_user_agent_and_timeout(self):
		with (
			patch(f"{MODULE}.probe_site", return_value=(True, "200")) as probe,
			patch(f"{MODULE}.get_client"),
		):
			probe_and_publish(targets(1, "ap-southeast-1"), "ProbeSuccess")
		probe.assert_called_once()
		self.assertEqual(probe.call_args.kwargs["user_agent"], PROBE_USER_AGENT)
		self.assertEqual(probe.call_args.kwargs["timeout"], 5)


def uptime_resources() -> SiteResources:
	return SiteResources(
		site="test.example.com",
		server="n1.example.com",
		region="ap-southeast-1",
		instance_id="i-123",
		monitor_log_group="m",
		nginx_log_group="n",
		hosts=["test.example.com"],
		database_name=None,
		rds_identifier=None,
		rds_slowquery_log_group=None,
	)


class TestGetUptime(TestCase):
	def test_get_uptime_failure_recorded_on_ctx(self):
		cloudwatch = MagicMock()
		cloudwatch.get_metric_data.side_effect = Exception("throttled")
		ctx = CloudWatchContext(res=uptime_resources(), logs=MagicMock(), cloudwatch=cloudwatch)
		with patch(f"{MODULE}.get_rounded_boundaries", return_value=(START, END)):
			self.assertEqual(get_uptime(ctx, "ProbeSuccess", "UTC", 600, 300), [])
		self.assertEqual([title for title, _ in ctx.errors], ["CloudWatch GetMetricData failed"])

	def test_get_uptime_without_points_returns_empty(self):
		cloudwatch = MagicMock()
		cloudwatch.get_metric_data.return_value = {
			"MetricDataResults": [{"Id": "uptime", "Timestamps": [], "Values": []}]
		}
		ctx = CloudWatchContext(res=uptime_resources(), logs=MagicMock(), cloudwatch=cloudwatch)
		with patch(f"{MODULE}.get_rounded_boundaries", return_value=(START, END)):
			self.assertEqual(get_uptime(ctx, "ProbeSuccess", "UTC", 600, 300), [])

	def test_homepage_probe_deadline_leaves_headroom(self):
		with (
			patch(f"{MODULE}.get_probe_targets", return_value=[]),
			patch(f"{MODULE}.probe_and_publish") as publish,
		):
			probe_homepage_sites()
		self.assertEqual(publish.call_args.kwargs["deadline_seconds"], 240)

	def test_get_uptime_maps_metric(self):
		res = SiteResources(
			site="test.example.com",
			server="n1.example.com",
			region="ap-southeast-1",
			instance_id="i-123",
			monitor_log_group="m",
			nginx_log_group="n",
			hosts=["test.example.com"],
			database_name=None,
			rds_identifier=None,
			rds_slowquery_log_group=None,
		)
		cloudwatch = MagicMock()
		cloudwatch.get_metric_data.return_value = {
			"MetricDataResults": [
				{
					"Id": "uptime",
					"Timestamps": [START, datetime(2026, 1, 1, 0, 5, tzinfo=timezone.utc)],
					"Values": [1.0, 0.5],
				}
			]
		}
		ctx = CloudWatchContext(res=res, logs=MagicMock(), cloudwatch=cloudwatch)
		with patch(f"{MODULE}.get_rounded_boundaries", return_value=(START, END)):
			rows = get_uptime(ctx, "ProbeSuccess", "UTC", 600, 300)

		self.assertEqual(
			[(r.date, r.value) for r in rows],
			[
				(datetime(2026, 1, 1, 0, 0), 1.0),
				(datetime(2026, 1, 1, 0, 5), 0.5),
				(datetime(2026, 1, 1, 0, 10), None),
			],
		)
		query = cloudwatch.get_metric_data.call_args.kwargs["MetricDataQueries"][0]["MetricStat"]
		self.assertEqual(query["Stat"], "Average")
		self.assertEqual(query["Period"], 300)
		self.assertEqual(query["Metric"]["Namespace"], "Press/Uptime")
		self.assertEqual(query["Metric"]["MetricName"], "ProbeSuccess")
		self.assertEqual(query["Metric"]["Dimensions"], [{"Name": "Site", "Value": "test.example.com"}])
