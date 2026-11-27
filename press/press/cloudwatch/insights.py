# Copyright (c) 2026, Frappe and Contributors
# See license.txt

from __future__ import annotations

import time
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


def run_queries(
	logs, queries: list[InsightsQuery], timeout: float = 20.0, poll_interval: float = 0.5
) -> list[list[dict[str, str]] | None]:
	"""Run all queries concurrently. A failed or timed-out query yields None. Never raises."""
	results: list[list[dict[str, str]] | None] = [None] * len(queries)
	pending: dict[int, str] = {}
	deadline = time.monotonic() + timeout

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
			log_error("CloudWatch Insights query failed to start", log_group=q.log_group)

	while pending:
		for i, query_id in list(pending.items()):
			try:
				response = logs.get_query_results(queryId=query_id)
			except Exception:
				log_error("CloudWatch Insights poll failed", log_group=queries[i].log_group)
				del pending[i]
				continue
			status = response.get("status")
			if status == "Complete":
				results[i] = _rows(response)
				del pending[i]
			elif status in _DONE:
				log_error(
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
		log_error("CloudWatch Insights query timed out", log_group=queries[i].log_group)
		try:
			logs.stop_query(queryId=query_id)
		except Exception:
			log_error("CloudWatch Insights stop_query failed", log_group=queries[i].log_group)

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


def quote_list(values: list[str]) -> str:
	def quote(v: str) -> str:
		return '"' + v.replace("\\", "\\\\").replace('"', '\\"') + '"'

	return "[" + ", ".join(quote(v) for v in values) + "]"
