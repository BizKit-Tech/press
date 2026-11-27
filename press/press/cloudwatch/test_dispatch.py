# Copyright (c) 2026, Frappe and Contributors
# See license.txt

from __future__ import annotations

import threading
from unittest.mock import MagicMock, Mock, patch

import frappe
from frappe.tests.utils import FrappeTestCase

from press.api import analytics
from press.press.cloudwatch import dispatch
from press.press.cloudwatch.client import CloudWatchContext, SiteResources
from press.press.doctype.agent_job.agent_job import AgentJob
from press.press.doctype.server.server import BaseServer
from press.press.doctype.server.test_server import create_test_server
from press.press.doctype.site.test_site import create_test_site

MODULE = "press.press.cloudwatch.dispatch"
SITE = "dispatch-test.example.com"
TIMEZONE = "UTC"
EMPTY_CHART = {"datasets": [], "labels": []}

ANALYTICS_KEYS = {
	"usage_counter",
	"request_count",
	"request_cpu_time",
	"uptime",
	"plan_limit",
	"homepage_uptime",
}
ADVANCED_KEYS = {
	"request_count_by_path",
	"request_duration_by_path",
	"average_request_duration_by_path",
	"background_job_count_by_method",
	"background_job_duration_by_method",
	"average_background_job_duration_by_method",
	"slow_logs_by_count",
	"slow_logs_by_duration",
	"job_count",
	"job_cpu_time",
}


def _context() -> CloudWatchContext:
	res = SiteResources(
		site=SITE,
		server="f1-test.example.com",
		region="ap-southeast-1",
		instance_id="i-123",
		monitor_log_group="/press/f1/frappe-monitor",
		nginx_log_group="/press/f1/nginx-access",
		hosts=[SITE],
		database_name="_db",
		rds_identifier=None,
		rds_slowquery_log_group=None,
	)
	return CloudWatchContext(res=res, logs=MagicMock(), cloudwatch=MagicMock())


def _chart_patches(**overrides):
	targets = {
		"get_usage": [],
		"get_uptime": [],
		"get_request_by_": EMPTY_CHART,
		"get_background_job_by_method": EMPTY_CHART,
		"get_slow_logs": EMPTY_CHART,
		"get_infra_health": {},
	}
	patches = [
		patch(f"{MODULE}.get_context", return_value=_context()),
		patch(f"{MODULE}.frappe.get_cached_doc", return_value=Mock(plan=None)),
	]
	mocks = {}
	for name, value in targets.items():
		mock = overrides.get(name) or Mock(return_value=value)
		mocks[name] = mock
		patches.append(patch(f"{MODULE}.{name}", new=mock))
	return patches, mocks


class _ChartPatched(FrappeTestCase):
	def setUp(self):
		super().setUp()
		self._clear_cache()
		self.addCleanup(self._clear_cache)
		self.addCleanup(frappe.set_user, "Administrator")

	def _clear_cache(self):
		for endpoint in ("analytics", "advanced", "infrastructure_health"):
			for duration in ("1h", "7d"):
				frappe.cache().delete_value(f"cloudwatch:{endpoint}:{SITE}:{duration}:{TIMEZONE}")

	def _start(self, **overrides):
		patches, mocks = _chart_patches(**overrides)
		for p in patches:
			p.start()
			self.addCleanup(p.stop)
		return mocks


class TestDispatch(_ChartPatched):
	def test_cloudwatch_get_has_same_keys_as_es(self):
		self._start()
		self.assertEqual(set(dispatch.get_analytics(SITE, TIMEZONE, "7d")), ANALYTICS_KEYS)
		self.assertEqual(set(dispatch.get_advanced_analytics(SITE, TIMEZONE, "7d")), ADVANCED_KEYS)

	def test_results_cached(self):
		mocks = self._start()
		dispatch.get_advanced_analytics(SITE, TIMEZONE, "1h")
		calls = {name: mock.call_count for name, mock in mocks.items()}
		dispatch.get_advanced_analytics(SITE, TIMEZONE, "1h")
		self.assertEqual({name: mock.call_count for name, mock in mocks.items()}, calls)
		self.assertEqual(mocks["get_usage"].call_count, 1)

	def test_chart_functions_run_without_frappe_db(self):
		"""Chart functions are asserted to run off the main thread with no frappe.db bound.

		A new thread gets a fresh frappe.local, so ``frappe.local.db`` is unset there; if dispatch
		ever ran a chart function in the request thread, or leaked the request's frappe.local, the
		assertions below raise inside the worker and the exception propagates to the caller.
		"""
		main = threading.current_thread()
		self.assertIsNotNone(getattr(frappe.local, "db", None))
		seen = []

		def check(value):
			def fn(*args, **kwargs):
				assert threading.current_thread() is not main, "chart function ran in request thread"
				assert getattr(frappe.local, "db", None) is None, "frappe.db visible in worker thread"
				seen.append(1)
				return value

			return fn

		self._start(
			get_usage=check([]),
			get_request_by_=check(EMPTY_CHART),
			get_background_job_by_method=check(EMPTY_CHART),
			get_slow_logs=check(EMPTY_CHART),
		)
		result = dispatch.get_advanced_analytics(SITE, TIMEZONE, "7d")
		self.assertEqual(set(result), ADVANCED_KEYS)
		self.assertEqual(len(seen), 9)


@patch.object(AgentJob, "after_insert", new=Mock())
@patch("press.press.doctype.site.site._change_dns_record", new=Mock())
@patch("press.utils.dns._change_dns_record", new=Mock())
@patch.object(BaseServer, "after_insert", new=Mock())
class TestAnalyticsRouting(FrappeTestCase):
	def tearDown(self):
		frappe.set_user("Administrator")
		frappe.db.rollback()

	def _site(self):
		server = create_test_server()
		return create_test_site(server=server.name), server

	def test_get_routes_by_server_flag(self):
		site, server = self._site()
		with (
			patch(f"{MODULE}.get_analytics", return_value={"cw": 1}) as cw,
			patch.object(analytics, "get_usage", return_value=[]),
			patch.object(analytics, "get_uptime", return_value=[]),
		):
			result = analytics.get(site.name, TIMEZONE, "1h")
			cw.assert_not_called()
			self.assertEqual(result["homepage_uptime"], [])

			frappe.db.set_value("Server", server.name, "cloudwatch_agent_installed", 1)
			result = analytics.get(site.name, TIMEZONE, "1h")
			cw.assert_called_once_with(site.name, TIMEZONE, "1h")
			self.assertEqual(result["cw"], 1)

	def test_can_view_flag_reflects_role(self):
		site, server = self._site()
		frappe.db.set_value("Server", server.name, "cloudwatch_agent_installed", 1)
		with patch(f"{MODULE}.get_analytics", side_effect=lambda *a: {}):
			with patch("press.api.analytics.frappe.get_roles", return_value=["Press Admin"]):
				self.assertTrue(analytics.get(site.name, TIMEZONE)["can_view_infrastructure_health"])
			with patch("press.api.analytics.frappe.get_roles", return_value=["Press Member"]):
				self.assertFalse(analytics.get(site.name, TIMEZONE)["can_view_infrastructure_health"])

	@staticmethod
	def _raw(fn):
		# Follow every __wrapped__ link (frappe.whitelist's functools.wraps and wrapt's @protected
		# proxy, in whichever order this Frappe version applies them) down to the undecorated function.
		while hasattr(fn, "__wrapped__"):
			fn = fn.__wrapped__
		return fn

	def test_infrastructure_health_requires_press_admin(self):
		site, server = self._site()
		raw = self._raw(analytics.get_infrastructure_health)
		self.assertEqual(raw.__name__, "get_infrastructure_health")
		self.assertNotIn("protected", raw.__qualname__)
		frappe.set_user("test@example.com")
		# frappe.only_for is a no-op while flags.in_test is set, so switch it off for this check.
		in_test = frappe.local.flags.in_test
		frappe.local.flags.in_test = False
		try:
			with (
				patch(f"{MODULE}.get_infrastructure_health", return_value={"cw": 1}) as health,
				patch("press.api.analytics.frappe.get_roles", return_value=["Press Member"]),
			):
				with self.assertRaises(frappe.PermissionError):
					raw(site.name, TIMEZONE, "1h")
				health.assert_not_called()

			# Press Admin passes the check; a site whose server has no agent gets {}.
			with patch("press.api.analytics.frappe.get_roles", return_value=["Press Admin"]):
				self.assertEqual(raw(site.name, TIMEZONE, "1h"), {})

			# And the role check is the call that is made, with "Press Admin".
			with (
				patch("press.api.analytics.frappe.only_for") as only_for,
				patch("press.api.analytics.frappe.get_roles", return_value=["Press Admin"]),
			):
				raw(site.name, TIMEZONE, "1h")
				only_for.assert_called_once_with("Press Admin")
		finally:
			frappe.local.flags.in_test = in_test
