import os
import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlencode

from medsupply.server import AppState, dispatch_get, dispatch_post, parse_server_args, render_page, resolve_scenario


class DashboardTests(unittest.TestCase):
    def setUp(self):
        self.state = AppState(seed=42)

    def _form(self, **fields):
        return parse_qs("&".join(f"{k}={v}" for k, v in fields.items()))

    def test_page_is_accessible_structure(self):
        page = render_page(self.state)
        self.assertIn('<html lang="en">', page)
        self.assertIn("Skip to main content", page)
        self.assertIn("<main", page)
        self.assertIn("<caption>", page)
        self.assertIn('scope="col"', page)
        self.assertIn('role="region"', page)

    def test_severity_is_conveyed_as_text_not_only_colour(self):
        page = render_page(self.state)
        self.assertIn(">Critical<", page)

    def test_dynamic_values_are_escaped(self):
        self.state.report.alerts[0].facility_name = "<script>alert(1)</script>"
        self.state.report.alerts[0].explanation = '"><img src=x onerror=alert(1)>'
        page = render_page(self.state)
        self.assertNotIn("<script>alert(1)</script>", page)
        self.assertNotIn("<img src=x", page)
        self.assertIn("&lt;script&gt;", page)

    def test_approval_flow(self):
        transfer = self.state.report.transfers[0]
        ok = self.state.approve(self._form(token=self.state.token, transfer_id=transfer.id, approver="Dr+Rao"))
        self.assertTrue(ok)
        self.assertEqual(transfer.status, "APPROVED")
        self.assertEqual(transfer.approved_by, "Dr Rao")
        self.assertIn("approved by Dr Rao", render_page(self.state))

    def test_bad_token_rejected(self):
        transfer = self.state.report.transfers[0]
        ok = self.state.approve(self._form(token="wrong", transfer_id=transfer.id, approver="Dr+Rao"))
        self.assertFalse(ok)
        self.assertEqual(transfer.status, "PENDING_APPROVAL")

    def test_blank_approver_rejected(self):
        transfer = self.state.report.transfers[0]
        ok = self.state.approve(self._form(token=self.state.token, transfer_id=transfer.id, approver="+++"))
        self.assertFalse(ok)
        self.assertEqual(transfer.status, "PENDING_APPROVAL")

    def test_unknown_transfer_rejected(self):
        ok = self.state.approve(self._form(token=self.state.token, transfer_id="T999", approver="Dr+Rao"))
        self.assertFalse(ok)

    def test_error_message_uses_alert_role_and_clears(self):
        self.state.approve(self._form(token="wrong", transfer_id="T001", approver="x"))
        page = render_page(self.state)
        self.assertIn('role="alert"', page)
        self.assertNotIn('role="alert"', render_page(self.state))

    def test_transfer_reason_rendered_and_escaped(self):
        transfer = self.state.report.transfers[0]
        transfer.reason = 'Surplus <script>alert(1)</script> available'
        page = render_page(self.state)
        self.assertIn("<summary>Why?</summary>", page)
        self.assertIn("Surplus &lt;script&gt;alert(1)&lt;/script&gt; available", page)
        self.assertNotIn("<script>alert(1)</script>", page)

    def test_scenario_whitelist_and_separate_state(self):
        self.assertEqual(resolve_scenario("challenge"), "challenge")
        self.assertEqual(resolve_scenario("network"), "network")
        self.assertEqual(resolve_scenario("<script>evil</script>"), "network")
        self.assertEqual(resolve_scenario(None), "network")

        states = {
            "network": AppState(seed=42, scenario="network"),
            "challenge": AppState(seed=42, scenario="challenge"),
        }
        self.assertNotEqual(states["network"].token, states["challenge"].token)

        status, body, _, _ = dispatch_get(states, "/?scenario=challenge")
        self.assertEqual(status, 200)
        html = body.decode("utf-8")
        self.assertIn("Facility A", html)
        self.assertIn("Medicine X", html)

        status, fallback_body, _, _ = dispatch_get(states, "/?scenario=%3Cscript%3Ealert(1)%3C/script%3E")
        self.assertEqual(status, 200)
        fallback_html = fallback_body.decode("utf-8")
        self.assertIn("City General Hospital", fallback_html)
        self.assertNotIn("<script>alert(1)</script>", fallback_html)
        self.assertNotIn("&lt;script&gt;alert(1)&lt;/script&gt;", fallback_html)

        # Cross-scenario CSRF token must fail
        t_chal = states["challenge"].report.transfers[0]
        bad_body = urlencode({"token": states["network"].token, "transfer_id": t_chal.id, "approver": "Dr Rao"})
        status, _, _, headers = dispatch_post(states, "/approve?scenario=challenge", bad_body)
        self.assertEqual(status, 303)
        self.assertEqual(headers["Location"], "/?scenario=challenge#transfers")
        self.assertEqual(t_chal.status, "PENDING_APPROVAL")

        # Valid challenge CSRF token approves challenge without changing network
        good_body = urlencode({"token": states["challenge"].token, "transfer_id": t_chal.id, "approver": "Dr Rao"})
        status, _, _, headers = dispatch_post(states, "/approve?scenario=challenge", good_body)
        self.assertEqual(status, 303)
        self.assertEqual(headers["Location"], "/?scenario=challenge#transfers")
        self.assertEqual(t_chal.status, "APPROVED")
        self.assertTrue(all(t.status == "PENDING_APPROVAL" for t in states["network"].report.transfers))

    def test_stock_matrix_shows_quantities_and_status_words(self):
        chal = AppState(seed=42, scenario="challenge")
        page = render_page(chal)
        self.assertLess(page.index('id="matrix"'), page.index('id="alerts"'))
        self.assertIn('<span class="qty">5</span> <span class="badge critical">Critical</span>', page)
        self.assertIn('<span class="qty">100</span> <span class="badge surplus">Surplus</span>', page)
        self.assertIn('<span class="qty">20</span> <span class="badge healthy">Healthy</span>', page)
        self.assertIn('<span class="qty">15</span> <span class="badge warning">Warning</span>', page)

    def test_days_of_cover_meter_has_aria_label_and_text(self):
        chal = AppState(seed=42, scenario="challenge")
        page = render_page(chal)
        self.assertIn("<meter ", page)
        self.assertIn('aria-label="4 days of cover versus 5 day lead time"', page)
        self.assertIn("4 d", page)
        self.assertIn("(lead 5 d)", page)

    def test_approved_transfer_shows_coverage_tag_on_alert(self):
        chal = AppState(seed=42, scenario="challenge")
        self.assertNotIn("Covered by approved transfer", render_page(chal))
        t = next(x for x in chal.report.transfers if x.to_facility == "A" and x.medicine == "Medicine X")
        ok = chal.approve(self._form(token=chal.token, transfer_id=t.id, approver="Dr+Rao"))
        self.assertTrue(ok)
        page = render_page(chal)
        self.assertIn(f"Covered by approved transfer (+{t.qty} units inbound)", page)

    def test_kpi_links_badges_and_css_polish(self):
        page = render_page(self.state)
        for anchor in ('href="#alerts"', 'href="#transfers"', 'href="#expiry"', 'href="#orders"'):
            self.assertIn(anchor, page)
        self.assertIn('<span class="badge ok">Yes</span>', page)
        self.assertIn('<span class="badge critical">Critical</span>', page)
        _, css_bytes, _, _ = dispatch_get(self.state, "/style.css")
        css = css_bytes.decode("utf-8")
        self.assertIn("prefers-color-scheme: dark", css)
        self.assertIn("font-variant-numeric: tabular-nums", css)
        self.assertIn("tbody tr:hover", css)

    def test_approval_updates_matrix_and_kpi_counts(self):
        chal = AppState(seed=42, scenario="challenge")
        before = render_page(chal)
        self.assertIn('<li class="kpi-critical"><a href="#alerts"><strong>3</strong>', before)
        self.assertIn('<span class="qty">5</span> <span class="badge critical">Critical</span>', before)

        t = next(x for x in chal.report.transfers if x.to_facility == "A" and x.medicine == "Medicine X")
        dispatch_post(
            chal,
            "/approve?scenario=challenge",
            urlencode({"token": chal.token, "transfer_id": t.id, "approver": "Dr Rao"}),
        )
        after = render_page(chal)
        self.assertIn('<li class="kpi-critical"><a href="#alerts"><strong>2</strong>', after)
        self.assertIn(f'<span class="qty">{5 + t.qty}</span> <span class="badge surplus">Surplus</span>', after)
        self.assertIn(f'<span class="qty">{100 - t.qty}</span>', after)

    def test_healthz_and_host_port_env_defaults(self):
        status, body, _, _ = dispatch_get(self.state, "/healthz")
        self.assertEqual(status, 200)
        self.assertEqual(body, b"ok")
        with patch.dict(os.environ, {"HOST": "0.0.0.0", "PORT": "8080"}, clear=False):
            args = parse_server_args([])
        self.assertEqual(args.host, "0.0.0.0")
        self.assertEqual(args.port, 8080)

    def test_counts_consistency_12_medicines_and_all_clear_empty_state(self):
        net_html = render_page(self.state)
        self.assertIn("5 facilities, 12 medicines", net_html)
        self.assertEqual(len(self.state.dataset.medicines), 12)
        self.assertGreaterEqual(len(self.state.report.orders), 1)
        chal_html = render_page(AppState(seed=42, scenario="challenge"))
        self.assertIn("All clear &mdash; no new supplier orders needed", chal_html)

        # Summary critical/warning counts must match table badges both before and after approval
        for st in (AppState(seed=42, scenario="network"), AppState(seed=42, scenario="challenge")):
            for step in range(2):
                page = render_page(st)
                alerts_section = page.split('id="alerts"')[1].split("</section>")[0]
                crit_rows = alerts_section.count('<span class="badge critical">Critical</span>')
                warn_rows = alerts_section.count('<span class="badge warning">Warning</span>')
                self.assertIn(f'<li class="kpi-critical"><a href="#alerts"><strong>{crit_rows}</strong>', page)
                self.assertIn(f'<li class="kpi-warning"><a href="#alerts"><strong>{warn_rows}</strong>', page)
                if step == 0 and st.report.transfers:
                    t = st.report.transfers[0]
                    st.approve(self._form(token=st.token, transfer_id=t.id, approver="Dr+Rao"))


if __name__ == "__main__":
    unittest.main()
