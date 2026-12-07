import json
import os
import unittest
from datetime import date, timedelta
from unittest.mock import MagicMock, patch
from urllib.error import URLError

from medsupply.data import Batch
from medsupply.engine import StockAlert
from medsupply.expiry import ExpiryRisk
from medsupply.explain import explain_alert, explain_expiry
from medsupply.llm import DEFAULT_TIMEOUT, numbers_preserved, rewrite_explanation


def _mock_response(text: str):
    payload = json.dumps(
        {"candidates": [{"content": {"parts": [{"text": text}]}}]}
    ).encode("utf-8")
    resp = MagicMock()
    resp.read.return_value = payload
    resp.__enter__.return_value = resp
    resp.__exit__.return_value = False
    return resp


class LLMExplanationTests(unittest.TestCase):
    def test_missing_api_key_returns_template_without_network(self):
        template = "Facility A has 5 units left (4 days of cover)."
        with patch.dict(os.environ, {}, clear=True):
            with patch("medsupply.llm.urllib.request.urlopen") as mock_open:
                result = rewrite_explanation(template)
        self.assertEqual(result, template)
        mock_open.assert_not_called()

    def test_valid_rewrite_preserves_numbers_and_uses_header_auth(self):
        template = (
            "Facility A may run out of Medicine X in about 4 days (around 2026-12-10). "
            "It holds 5 units and uses roughly 1.25 per day; demand is steady."
        )
        rewritten = (
            "Facility A holds 5 units of Medicine X (1.25/day, steady demand) "
            "and faces stockout in 4 days on 2026-12-10."
        )
        with patch.dict(os.environ, {"GEMINI_API_KEY": "fake-test-key"}, clear=False):
            with patch("medsupply.llm.urllib.request.urlopen", return_value=_mock_response(rewritten)) as mock_open:
                result = rewrite_explanation(template)
        self.assertEqual(result, rewritten)
        req = mock_open.call_args.args[0]
        self.assertNotIn("fake-test-key", req.full_url)
        self.assertEqual(req.get_header("X-goog-api-key"), "fake-test-key")
        self.assertEqual(mock_open.call_args.kwargs["timeout"], 10.0)
        self.assertEqual(DEFAULT_TIMEOUT, 10.0)

    def test_rejects_rewrite_when_numbers_change(self):
        template = "Facility A holds 5 units and needs 19 units transferred."
        altered = "Facility A holds 6 units and needs 19 units transferred."
        self.assertFalse(numbers_preserved(template, altered))
        with patch.dict(os.environ, {"GEMINI_API_KEY": "fake-test-key"}, clear=False):
            with patch("medsupply.llm.urllib.request.urlopen", return_value=_mock_response(altered)):
                result = rewrite_explanation(template)
        self.assertEqual(result, template)

    def test_network_error_and_bad_json_fall_back_to_template(self):
        template = "About 20 of 100 units will expire before 2027-01-15 (40 days)."
        with patch.dict(os.environ, {"GEMINI_API_KEY": "fake-test-key"}, clear=False):
            with patch("medsupply.llm.urllib.request.urlopen", side_effect=URLError("offline")):
                self.assertEqual(rewrite_explanation(template), template)

            with patch("medsupply.llm.urllib.request.urlopen", side_effect=TimeoutError("timed out")):
                self.assertEqual(rewrite_explanation(template), template)

            bad_resp = MagicMock()
            bad_resp.read.return_value = b"{not-json"
            bad_resp.__enter__.return_value = bad_resp
            bad_resp.__exit__.return_value = False
            with patch("medsupply.llm.urllib.request.urlopen", return_value=bad_resp):
                self.assertEqual(rewrite_explanation(template), template)

    def test_explain_alert_and_expiry_integrate_with_llm_and_fallback(self):
        alert = StockAlert(
            facility="A",
            facility_name="Facility A",
            medicine="Medicine X",
            stock=5,
            daily_demand=1.25,
            trend_ratio=1.0,
            days_cover=4.0,
            stockout_date="2026-12-10",
            severity="CRITICAL",
        )
        risk = ExpiryRisk(
            batch=Batch("Medicine X", "B", 100, date(2026, 12, 6) + timedelta(days=40)),
            days_to_expiry=40,
            projected_waste=20,
            action="TRANSFER_OR_PRIORITISE_USE",
        )
        with patch.dict(os.environ, {}, clear=True):
            offline_alert = explain_alert(alert, 5, [], [])
            offline_expiry = explain_expiry("Facility B", risk)
        self.assertIn("Facility A", offline_alert)
        self.assertIn("20", offline_expiry)

        rewritten_expiry = (
            "Facility B risks losing 20 of 100 units of Medicine X before 2027-01-15 "
            "(40 days left). Prioritise usage or transfer to a higher-demand site."
        )
        with patch.dict(os.environ, {"GEMINI_API_KEY": "fake-test-key"}, clear=False):
            with patch("medsupply.llm.urllib.request.urlopen", return_value=_mock_response(rewritten_expiry)):
                self.assertEqual(explain_expiry("Facility B", risk), rewritten_expiry)


if __name__ == "__main__":
    unittest.main()
