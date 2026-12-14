# Copyright (c) 2026, Frappe and Contributors
# For license information, please see license.txt

"""CloudWatch client helpers and per-site AWS resource resolution."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import TYPE_CHECKING, Any, TypeVar
from urllib.parse import urlparse

import boto3
import frappe

if TYPE_CHECKING:
	from collections.abc import Callable

T = TypeVar("T")

DEFAULT_REGION = "ap-southeast-1"


@dataclass
class SiteResources:
	site: str
	server: str
	region: str
	instance_id: str | None
	monitor_log_group: str
	nginx_log_group: str
	hosts: list[str]
	database_name: str | None
	rds_identifier: str | None
	rds_slowquery_log_group: str | None


@dataclass
class CloudWatchContext:
	res: SiteResources
	logs: Any
	cloudwatch: Any
	# (title, details) pairs recorded by worker threads, logged later from the request thread
	errors: list[tuple[str, dict]] = field(default_factory=list)
	# time.monotonic() value shared by every query of one request; None means no shared deadline
	deadline: float | None = None


def resolve_region(cluster: str | None) -> str:
	region = frappe.db.get_value("Cluster", cluster, "region") if cluster else None
	return region or DEFAULT_REGION


def _site_server(site: str) -> str:
	return frappe.db.get_value("Site", site, "server")


def uses_cloudwatch(site: str) -> bool:
	server = _site_server(site)
	if not server:
		return False
	return bool(frappe.db.get_value("Server", server, "cloudwatch_agent_installed"))


def _url_host(url: str | None) -> str | None:
	"""Lower-cased host of ``url`` without the port, or None if it has none. Accepts a bare domain."""
	if not url or not url.strip():
		return None
	url = url.strip()
	host = urlparse(url if "://" in url else f"//{url}").hostname
	return host if host and not any(c.isspace() for c in host) else None


def get_site_resources(site: str) -> SiteResources:
	server_name, database_name, site_url = frappe.db.get_value(
		"Site", site, ["server", "database_name", "site_url"]
	) or (None, None, None)
	if not server_name:
		frappe.throw(f"Site {site} has no server", frappe.ValidationError)
	server = frappe.db.get_value(
		"Server",
		server_name,
		["instance_id", "virtual_machine", "cluster", "database_server"],
		as_dict=True,
	)

	instance_id = server.instance_id
	if not instance_id and server.virtual_machine:
		instance_id = frappe.db.get_value("Virtual Machine", server.virtual_machine, "instance_id")

	# nginx logs $host: the site name, its Site Domains, and site_url's domain, which is the real
	# address when the site name is only an internal label
	domains = frappe.get_all("Site Domain", filters={"site": site}, pluck="domain", order_by="creation asc")
	hosts = [site]
	for host in [_url_host(site_url), *domains]:
		if host and host not in hosts:
			hosts.append(host)

	rds_identifier = None
	if server.database_server:
		db = frappe.db.get_value(
			"Database Server",
			server.database_server,
			["provider", "ip", "hostname_abbreviation"],
			as_dict=True,
		)
		if db and db.provider == "AWS RDS":
			if db.ip:
				rds_identifier = db.ip.split(".")[0]
			elif db.hostname_abbreviation:
				rds_identifier = f"{db.hostname_abbreviation}-db"

	return SiteResources(
		site=site,
		server=server_name,
		region=resolve_region(server.cluster),
		instance_id=instance_id or None,
		monitor_log_group=f"/press/{server_name}/frappe-monitor",
		nginx_log_group=f"/press/{server_name}/nginx-access",
		hosts=hosts,
		database_name=database_name,
		rds_identifier=rds_identifier,
		rds_slowquery_log_group=(
			f"/aws/rds/instance/{rds_identifier}/slowquery" if rds_identifier else None
		),
	)


def get_client(service: str, region: str):
	settings = frappe.get_single("Press Settings")
	return boto3.client(
		service,
		region_name=region,
		aws_access_key_id=settings.aws_access_key_id,
		aws_secret_access_key=settings.get_password("aws_secret_access_key"),
	)


def get_context(site: str) -> CloudWatchContext:
	res = get_site_resources(site)
	return CloudWatchContext(
		res=res,
		logs=get_client("logs", res.region),
		cloudwatch=get_client("cloudwatch", res.region),
	)


def cache_ttl(duration: str) -> int:
	return 300 if duration in ("1h", "6h") else 900


# Note: None results are not cached, nor results that ``cache_if`` rejects.
def cached(
	key: str, ttl: int, fn: Callable[[], T], cache_if: Callable[[T], bool] | None = None
) -> T:
	cache = frappe.cache()
	value = cache.get_value(key)
	if value is not None:
		return value
	value = fn()
	if cache_if is None or cache_if(value):
		cache.set_value(key, value, expires_in_sec=ttl)
	return value
