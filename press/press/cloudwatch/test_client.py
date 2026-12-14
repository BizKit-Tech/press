# Copyright (c) 2026, Frappe and Contributors
# See license.txt

from __future__ import annotations

from unittest.mock import MagicMock, Mock, patch

import frappe
from frappe.tests.utils import FrappeTestCase

from press.press.cloudwatch.client import (
	cache_ttl,
	cached,
	get_site_resources,
	uses_cloudwatch,
)
from press.press.doctype.agent_job.agent_job import AgentJob
from press.press.doctype.database_server.test_database_server import (
	create_test_database_server,
)
from press.press.doctype.server.server import BaseServer
from press.press.doctype.server.test_server import create_test_server
from press.press.doctype.site.test_site import create_test_site
from press.press.doctype.site_domain.site_domain import SiteDomain
from press.press.doctype.virtual_machine.test_virtual_machine import (
	create_test_virtual_machine,
)


@patch.object(AgentJob, "after_insert", new=Mock())
@patch("press.press.doctype.site.site._change_dns_record", new=Mock())
@patch("press.utils.dns._change_dns_record", new=Mock())
@patch.object(BaseServer, "after_insert", new=Mock())
class TestCloudWatchClient(FrappeTestCase):
	def tearDown(self):
		frappe.db.rollback()

	def _site(self, db_provider: str | None = None, db_ip: str | None = None, **db_fields):
		db_server = create_test_database_server(ip=db_ip)
		if db_provider:
			db_fields["provider"] = db_provider
		if db_fields:
			frappe.db.set_value("Database Server", db_server.name, db_fields)
		server = create_test_server(database_server=db_server.name)
		site = create_test_site(server=server.name)
		return site, server, db_server

	def test_uses_cloudwatch_follows_server_flag(self):
		site, server, _ = self._site()
		self.assertFalse(uses_cloudwatch(site.name))
		frappe.db.set_value("Server", server.name, "cloudwatch_agent_installed", 1)
		self.assertTrue(uses_cloudwatch(site.name))

	def test_site_resources_paths(self):
		site, server, _ = self._site()
		frappe.db.set_value("Cluster", server.cluster, "region", "")
		res = get_site_resources(site.name)
		self.assertEqual(res.monitor_log_group, f"/press/{server.name}/frappe-monitor")
		self.assertEqual(res.nginx_log_group, f"/press/{server.name}/nginx-access")
		self.assertEqual(res.region, "ap-southeast-1")

	def test_rds_identifier_from_endpoint_then_abbr(self):
		site, _, db_server = self._site(
			db_provider="AWS RDS", db_ip="abc-db.xyz.ap-southeast-1.rds.amazonaws.com"
		)
		res = get_site_resources(site.name)
		self.assertEqual(res.rds_identifier, "abc-db")
		self.assertEqual(res.rds_slowquery_log_group, "/aws/rds/instance/abc-db/slowquery")

		frappe.db.set_value(
			"Database Server", db_server.name, {"ip": "", "hostname_abbreviation": "abc"}
		)
		self.assertEqual(get_site_resources(site.name).rds_identifier, "abc-db")

		frappe.db.set_value("Database Server", db_server.name, "provider", "Generic")
		res = get_site_resources(site.name)
		self.assertIsNone(res.rds_identifier)
		self.assertIsNone(res.rds_slowquery_log_group)

	def test_hosts_include_custom_domains(self):
		site, _, _ = self._site()
		with patch.object(SiteDomain, "create_tls_certificate"):
			frappe.get_doc(
				{
					"doctype": "Site Domain",
					"site": site.name,
					"domain": "shop.example.com",
					"dns_type": "CNAME",
					"status": "Active",
				}
			).insert(ignore_permissions=True, ignore_mandatory=True)
		res = get_site_resources(site.name)
		self.assertEqual(res.hosts, [site.name, "shop.example.com"])

	def test_hosts_include_site_url_host(self):
		# nginx logs $host, which is the site_url's domain when the site name is an internal label
		site, _, _ = self._site()
		frappe.db.set_value("Site", site.name, "site_url", "https://ERP.Example.com:443/app")
		self.assertEqual(get_site_resources(site.name).hosts, [site.name, "erp.example.com"])

		frappe.db.set_value("Site", site.name, "site_url", f"https://{site.name}/")
		self.assertEqual(get_site_resources(site.name).hosts, [site.name])

		frappe.db.set_value("Site", site.name, "site_url", "shop.example.com")
		self.assertEqual(get_site_resources(site.name).hosts, [site.name, "shop.example.com"])

		frappe.db.set_value("Site", site.name, "site_url", "not a url")
		self.assertEqual(get_site_resources(site.name).hosts, [site.name])

	def test_instance_id_falls_back_to_virtual_machine(self):
		site, server, _ = self._site()
		vm = create_test_virtual_machine()
		frappe.db.set_value("Virtual Machine", vm.name, "instance_id", "i-from-vm")
		frappe.db.set_value("Server", server.name, {"virtual_machine": vm.name, "instance_id": ""})
		self.assertEqual(get_site_resources(site.name).instance_id, "i-from-vm")

		frappe.db.set_value("Server", server.name, "instance_id", "i-direct")
		self.assertEqual(get_site_resources(site.name).instance_id, "i-direct")

	def test_cache_ttl(self):
		self.assertEqual(cache_ttl("1h"), 300)
		self.assertEqual(cache_ttl("6h"), 300)
		self.assertEqual(cache_ttl("24h"), 900)
		self.assertEqual(cache_ttl("15d"), 900)

	def test_cached_calls_fn_once(self):
		store = {}
		cache = MagicMock()
		cache.get_value.side_effect = lambda k: store.get(k)
		cache.set_value.side_effect = lambda k, v, expires_in_sec=None: store.__setitem__(k, v)
		fn = Mock(return_value={"a": 1})
		with patch("press.press.cloudwatch.client.frappe.cache", return_value=cache):
			first = cached("k", 60, fn)
			second = cached("k", 60, fn)
		self.assertEqual(first, second)
		self.assertEqual(fn.call_count, 1)
