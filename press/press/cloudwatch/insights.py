# Copyright (c) 2026, Frappe and Contributors
# See license.txt

from __future__ import annotations

import time
import traceback
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone
from typing import TYPE_CHECKING

from press.utils import log_error

if TYPE_CHECKING:
	from typing import Any

# Insights bin size; always <= timegrain and aligned to any whole/half-hour offset
INSIGHTS_BIN_SECONDS = 1800

_DONE = {"Complete", "Failed", "Cancelled", "Timeout"}


@dataclass
class InsightsQuery:
	log_group: str
	query: str
	start: datetime  # tz-aware
	end: datetime


def _rows(response: dict[str, Any]) -> list[dict[str, str]]:
	return [
		{f["field"]: f["value"] for f in row if f["field"] != "@ptr"} for row in response.get("results", [])
	]


def _recorder(errors: list | None):
	"""Return ``record(title, in_except, **details)``.

	With ``errors`` given (worker threads, where frappe.local is unbound), the error is appended to
	it as ``(title, details)`` for the request thread to log. Otherwise it is logged right away.
	"""

	def record(title: str, in_except: bool = False, **details) -> None:
		if errors is None:
			log_error(title, **details)
			return
		if in_except:
			details["traceback"] = traceback.format_exc()
		errors.append((title, details))

	return record


def run_queries(
	logs,
	queries: list[InsightsQuery],
	timeout: float = 20.0,
	poll_interval: float = 0.5,
	errors: list | None = None,
	deadline: float | None = None,
) -> list[list[dict[str, str]] | None]:
	"""Run all queries concurrently. A failed or timed-out query yields None. Never raises.

	``deadline`` is an absolute ``time.monotonic()`` value shared across a request; the effective
	deadline is the earlier of it and ``timeout`` from now. With ``errors`` given, failures are
	appended to it instead of being logged (see ``_recorder``).
	"""
	record = _recorder(errors)
	results: list[list[dict[str, str]] | None] = [None] * len(queries)
	pending: dict[int, str] = {}
	own_deadline = time.monotonic() + timeout
	deadline = own_deadline if deadline is None else min(own_deadline, deadline)

	if time.monotonic() >= deadline:
		for q in queries:
			record("CloudWatch Insights deadline passed before start", log_group=q.log_group)
		return results

	for i, q in enumerate(queries):
		try:
			response = logs.start_query(
				logGroupName=q.log_group,
				startTime=int(q.start.timestamp()),
				endTime=int(q.end.timestamp()),
				queryString=q.query,
			)
			pending[i] = response["queryId"]
		except Exception:
			record("CloudWatch Insights query failed to start", True, log_group=q.log_group)

	while pending:
		for i, query_id in list(pending.items()):
			try:
				response = logs.get_query_results(queryId=query_id)
			except Exception:
				record("CloudWatch Insights poll failed", True, log_group=queries[i].log_group)
				del pending[i]
				continue
			status = response.get("status")
			if status == "Complete":
				results[i] = _rows(response)
				del pending[i]
			elif status in _DONE:
				record(
					"CloudWatch Insights query did not complete",
					log_group=queries[i].log_group,
					status=status,
				)
				del pending[i]
		if not pending:
			break
		remaining = deadline - time.monotonic()
		if remaining <= 0:
			break
		time.sleep(min(poll_interval, remaining))

	for i, query_id in pending.items():
		record("CloudWatch Insights query timed out", log_group=queries[i].log_group)
		try:
			logs.stop_query(queryId=query_id)
		except Exception:
			record("CloudWatch Insights stop_query failed", True, log_group=queries[i].log_group)

	return results


def build_labels(start: datetime, end: datetime, timegrain: int) -> list[datetime]:
	return [start + timedelta(seconds=i * timegrain) for i in range(int((end - start).total_seconds() // timegrain) + 1)]


def label_index(labels: list[datetime], bin_utc: str, timegrain: int) -> int | None:
	t = datetime.strptime(bin_utc[:19], "%Y-%m-%d %H:%M:%S").replace(tzinfo=timezone.utc)
	index = int((t - labels[0]).total_seconds() // timegrain)
	if 0 <= index < len(labels):
		return index
	return None


def insights_bin(timegrain: int) -> int:
	return min(timegrain, INSIGHTS_BIN_SECONDS)


def insights_bin_expr(timegrain: int) -> str:
	"""The bin() argument for ``timegrain``. Insights caps each unit (s and m at 60, h at 24), so
	bin(1800s) is rejected and must be written bin(30m)."""
	seconds = insights_bin(timegrain)
	if seconds <= 60:
		return f"{seconds}s"
	if seconds % 60 == 0 and seconds // 60 <= 60:
		return f"{seconds // 60}m"
	return f"{seconds // 3600}h"


def quote_list(values: list[str]) -> str:
	"""Insights string-literal list. Backslashes are escaped first, so the escapes added after
	(control characters, then double quotes) are not doubled."""

	def quote(v: str) -> str:
		v = v.replace("\\", "\\\\")
		v = v.replace("\n", "\\n").replace("\r", "\\r").replace("\t", "\\t")
		return '"' + v.replace('"', '\\"') + '"'

	return "[" + ", ".join(quote(v) for v in values) + "]"
