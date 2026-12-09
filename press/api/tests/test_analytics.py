from unittest.mock import MagicMock, patch

from frappe.tests.utils import FrappeTestCase

from press.api.analytics import get_usage


class TestGetUsage(FrappeTestCase):
	"""get_usage returns rows that callers iterate (r.max, r.count, r.duration, r.date)."""

	@patch("press.api.analytics.frappe.db.get_single_value", return_value=None)
	def test_no_log_server_returns_empty_rows(self, _):
		rows = get_usage("site1.example.com", "request", "UTC", 86400, 1800)
		self.assertEqual(rows, [])
		# What get / get_advanced_analytics / daily_usage do with the result must not raise.
		self.assertEqual([r.max for r in rows], [])

	@patch("press.api.analytics.get_decrypted_password", return_value="secret")
	@patch("press.api.analytics.frappe.db.get_single_value", return_value="log.example.com")
	@patch("press.api.analytics.requests.post")
	def test_no_aggregations_returns_empty_rows(self, post, *_):
		post.return_value = MagicMock(json=MagicMock(return_value={"hits": {"hits": []}}))
		rows = get_usage("site1.example.com", "request", "UTC", 86400, 1800)
		self.assertEqual(rows, [])
