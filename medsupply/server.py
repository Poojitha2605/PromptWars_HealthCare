"""Accessible web dashboard. Run: python -m medsupply.server [--port 8000]

Security notes:
- binds to 127.0.0.1 only
- every dynamic value is HTML-escaped
- the approval form carries a CSRF token and requires a named approver
- request bodies are size-limited and a strict Content-Security-Policy is sent
"""
from __future__ import annotations

import argparse
import hmac
import html
import secrets
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from urllib.parse import parse_qs, urlsplit

from .data import simulate, simulate_challenge
from .engine import Report, analyze
from .explain import answer_report_question
from .forecast import days_of_cover, forecast_demand
from .redistribution import DONOR_BUFFER_DAYS, RECEIVER_TRIGGER_DAYS, approve_transfer

MAX_QUESTION_CHARS = 300
SUGGESTED_QUESTIONS = (
    "What runs out first?",
    "Why was this transfer proposed?",
    "Which stock is expiring soon?",
    "What should we order?",
)

SCENARIOS = {
    "network": "Simulated Network (5 facilities)",
    "challenge": "Challenge Example (A / B / C)",
}
DEFAULT_SCENARIO = "network"


def resolve_scenario(raw: str | None) -> str:
    """Whitelist scenario query values; unknown values fall back to default."""
    return raw if raw in SCENARIOS else DEFAULT_SCENARIO

MAX_BODY_BYTES = 2048
STATIC_DIR = Path(__file__).parent / "static"

SECURITY_HEADERS = {
    "Content-Security-Policy": (
        "default-src 'none'; style-src 'self'; form-action 'self'; "
        "base-uri 'none'; frame-ancestors 'none'"
    ),
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
    "Cache-Control": "no-store",
}

ACTION_LABELS = {
    "DISCARD_EXPIRED": "Remove expired stock",
    "TRANSFER_OR_RETURN_URGENT": "Transfer or return urgently",
    "TRANSFER_OR_PRIORITISE_USE": "Prioritise use or transfer",
}

EXPIRY_BADGE_CLASSES = {
    "DISCARD_EXPIRED": "critical",
    "TRANSFER_OR_RETURN_URGENT": "warning",
    "TRANSFER_OR_PRIORITISE_USE": "surplus",
}

URGENCY_BADGE_CLASSES = {
    "CRITICAL": "critical",
    "HIGH": "warning",
    "ROUTINE": "healthy",
}


def e(value) -> str:
    return html.escape(str(value), quote=True)


class AppState:
    """Holds the dataset, the analysis report and the one-time flash message."""

    def __init__(self, seed: int = 42, scenario: str = DEFAULT_SCENARIO):
        self.scenario = resolve_scenario(scenario)
        self.dataset = simulate_challenge() if self.scenario == "challenge" else simulate(seed=seed)
        self.demand = {k: forecast_demand(h).daily_demand for k, h in self.dataset.history.items()}
        self.report: Report = analyze(self.dataset)
        self.token = secrets.token_urlsafe(16)
        self.flash = ""
        self.flash_is_error = False
        self.assistant_question = ""
        self.assistant_answer = ""

    def facility_name(self, facility_id: str) -> str:
        return self.dataset.facility(facility_id).name

    def _set_flash(self, message: str, is_error: bool) -> None:
        self.flash = message
        self.flash_is_error = is_error

    def _valid_token(self, form: dict) -> bool:
        token = form.get("token", [""])[0]
        return hmac.compare_digest(token.encode(), self.token.encode())

    def ask(self, form: dict) -> bool:
        """Answer a coordinator question from parsed POST form data."""
        if not self._valid_token(form):
            self._set_flash("The form expired or was invalid. Reload the page and try again.", True)
            return False
        question = form.get("question", [""])[0].strip()
        if not question:
            self._set_flash("Please enter a question for the assistant.", True)
            return False
        if len(question) > MAX_QUESTION_CHARS:
            self._set_flash(f"Question must be {MAX_QUESTION_CHARS} characters or fewer.", True)
            return False
        self.assistant_question = question
        self.assistant_answer = answer_report_question(question, self.report)
        self._set_flash("Assistant response ready.", False)
        return True

    def approve(self, form: dict) -> bool:
        """Approve a transfer from parsed form data. Returns True on success."""
        if not self._valid_token(form):
            self._set_flash("The form expired or was invalid. Reload the page and try again.", True)
            return False
        transfer_id = form.get("transfer_id", [""])[0]
        approver = form.get("approver", [""])[0]
        transfer = next((t for t in self.report.transfers if t.id == transfer_id), None)
        if transfer is None:
            self._set_flash("That transfer does not exist.", True)
            return False
        try:
            approve_transfer(transfer, approver)
        except ValueError as exc:
            self._set_flash(f"Could not approve {transfer_id}: {exc}.", True)
            return False
        self._set_flash(f"Transfer {transfer_id} approved by {transfer.approved_by}.", False)
        return True


def _table(caption: str, headers: list, rows: list) -> str:
    head = "".join(f'<th scope="col">{e(h)}</th>' for h in headers)
    body = "".join(f"<tr>{row}</tr>" for row in rows)
    return (
        f'<div class="table-wrap" role="region" aria-label="{e(caption)}" tabindex="0">'
        f"<table><caption>{e(caption)}</caption><thead><tr>{head}</tr></thead>"
        f"<tbody>{body}</tbody></table></div>"
    )


def _td(value) -> str:
    return f"<td>{e(value)}</td>"


def _matrix_status(stock: int, demand: float, lead_time_days: int) -> tuple[str, str]:
    """Return (label, css_class) for a facility x medicine cell."""
    if demand > 0:
        cover = days_of_cover(stock, demand)
        if cover < lead_time_days:
            return "Critical", "critical"
        if cover < lead_time_days + RECEIVER_TRIGGER_DAYS:
            return "Warning", "warning"
        if int(stock - demand * (lead_time_days + DONOR_BUFFER_DAYS)) > 0:
            return "Surplus", "surplus"
        return "Healthy", "healthy"
    return ("Surplus", "surplus") if stock > 0 else ("Healthy", "healthy")


def render_page(state: AppState) -> str:
    report = state.report
    critical = sum(1 for a in report.alerts if a.severity == "CRITICAL")
    warning = len(report.alerts) - critical
    pending = sum(1 for t in report.transfers if t.status == "PENDING_APPROVAL")
    waste = sum(x["projected_waste"] for x in report.expiry)

    flash_html = ""
    if state.flash:
        role = "alert" if state.flash_is_error else "status"
        kind = "error" if state.flash_is_error else "ok"
        prefix = "Error: " if state.flash_is_error else "Done: "
        flash_html = f'<p class="flash {kind}" role="{role}"><strong>{prefix}</strong>{e(state.flash)}</p>'
        state.flash = ""

    matrix_headers = ["Medicine"] + [f.name for f in state.dataset.facilities]
    matrix_rows = []
    for med in state.dataset.medicines:
        cells = [f'<th scope="row">{e(med.name)}</th>']
        for fac in state.dataset.facilities:
            stock = state.dataset.stock(fac.id, med.name)
            d = state.demand.get((fac.id, med.name), 0.0)
            label, cls = _matrix_status(stock, d, med.lead_time_days)
            cells.append(
                f'<td class="matrix-cell {cls}"><span class="qty">{stock}</span> '
                f'<span class="badge {cls}">{label}</span></td>'
            )
        matrix_rows.append("".join(cells))

    approved_inbound: dict[tuple[str, str], int] = {}
    for t in report.transfers:
        if t.status == "APPROVED":
            key = (t.to_facility, t.medicine)
            approved_inbound[key] = approved_inbound.get(key, 0) + t.qty

    alert_rows = []
    for a in report.alerts:
        badge = "Critical" if a.severity == "CRITICAL" else "Warning"
        inbound = approved_inbound.get((a.facility, a.medicine), 0)
        coverage_tag = (
            f' <span class="badge ok">Covered by approved transfer (+{inbound} units inbound)</span>'
            if inbound > 0
            else ""
        )
        lead = state.dataset.medicine(a.medicine).lead_time_days
        max_cover = max(1, lead + RECEIVER_TRIGGER_DAYS)
        val = min(float(max_cover), max(0.0, float(a.days_cover or 0.0)))
        cover_label = f"{a.days_cover:g} days of cover versus {lead} day lead time"
        cover_cell = (
            f'<td class="cover-cell"><span class="cover-text">{e(f"{a.days_cover:g} d")} '
            f'<span class="muted">(lead {lead} d)</span></span> '
            f'<meter min="0" max="{max_cover}" low="{lead}" high="{max_cover}" '
            f'optimum="{max_cover}" value="{val:g}" aria-label="{e(cover_label)}">'
            f"{e(cover_label)}</meter></td>"
        )
        alert_rows.append(
            f'<td><span class="badge {a.severity.lower()}">{badge}</span>{coverage_tag}</td>'
            + _td(a.facility_name) + _td(a.medicine) + _td(a.stock)
            + cover_cell + _td(a.stockout_date)
            + f"<td><details><summary>Why?</summary><p>{e(a.explanation)}</p></details></td>"
        )

    transfer_rows = []
    for t in report.transfers:
        if t.status == "PENDING_APPROVAL":
            status_cell = (
                f'<td><form method="post" action="/approve?scenario={state.scenario}" class="inline-form">'
                f'<input type="hidden" name="token" value="{e(state.token)}">'
                f'<input type="hidden" name="transfer_id" value="{e(t.id)}">'
                f'<label for="approver-{e(t.id)}" class="visually-hidden">Approver name for transfer {e(t.id)}</label>'
                f'<input id="approver-{e(t.id)}" name="approver" type="text" maxlength="80" '
                f'required autocomplete="name" placeholder="Your name">'
                f'<button type="submit">Approve {e(t.id)}</button></form>'
                f'<span class="muted">Pending approval</span></td>'
            )
        else:
            status_cell = f'<td><span class="badge ok">Approved by {e(t.approved_by)}</span></td>'
        timing = "Yes" if t.arrives_before_stockout else "No, order urgently as well"
        timing_cls = "ok" if t.arrives_before_stockout else "critical"
        transfer_rows.append(
            _td(t.id) + _td(t.medicine) + _td(state.facility_name(t.from_facility))
            + _td(state.facility_name(t.to_facility)) + _td(t.qty)
            + _td(f"{t.distance_km:g} km, {t.transit_days} day(s)")
            + _td(t.batch_expiry) + f'<td><span class="badge {timing_cls}">{e(timing)}</span></td>'
            + status_cell
            + f"<td><details><summary>Why?</summary><p>{e(t.reason)}</p></details></td>"
        )

    expiry_rows = []
    for x in report.expiry:
        action_label = ACTION_LABELS.get(x["action"], x["action"])
        action_cls = EXPIRY_BADGE_CLASSES.get(x["action"], "healthy")
        expiry_rows.append(
            _td(x["facility_name"]) + _td(x["medicine"]) + _td(x["qty"]) + _td(x["expiry"])
            + _td(x["days_to_expiry"]) + _td(x["projected_waste"])
            + f'<td><span class="badge {action_cls}">{e(action_label)}</span></td>'
            + f"<td><details><summary>Details</summary><p>{e(x['explanation'])}</p></details></td>"
        )

    order_rows = []
    for o in report.orders:
        urg_cls = URGENCY_BADGE_CLASSES.get(o.urgency, "healthy")
        order_rows.append(
            f'<td><span class="badge {urg_cls}">{e(o.urgency.title())}</span></td>'
            + _td(state.facility_name(o.facility)) + _td(o.medicine)
            + _td(o.qty) + _td(o.reorder_point) + _td(o.stock_position)
            + _td(f"{o.lead_time_days} days")
        )

    scenario_links = "".join(
        f'<li><a href="/?scenario={key}"'
        + (' aria-current="page" class="active"' if key == state.scenario else "")
        + f">{e(label)}</a></li>"
        for key, label in SCENARIOS.items()
    )

    suggested_forms = "".join(
        f'<form method="post" action="/ask?scenario={state.scenario}" class="chip-form">'
        f'<input type="hidden" name="token" value="{e(state.token)}">'
        f'<input type="hidden" name="question" value="{e(q)}">'
        f'<button type="submit" class="chip-btn">{e(q)}</button></form>'
        for q in SUGGESTED_QUESTIONS
    )
    assistant_reply_html = ""
    if state.assistant_answer:
        assistant_reply_html = (
            '<div class="assistant-reply" role="region" aria-label="Assistant answer">'
            f'<p class="muted"><strong>Question:</strong> {e(state.assistant_question)}</p>'
            f'<p>{e(state.assistant_answer)}</p></div>'
        )

    return f"""<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Medicine Supply Intelligence</title>
<link rel="stylesheet" href="/style.css">
</head>
<body>
<a class="skip-link" href="#main">Skip to main content</a>
<header class="site-header">
<div class="header-inner">
<h1>Medicine Supply Intelligence</h1>
<p class="subtitle">Simulated data as of {e(report.today)} ({e(SCENARIOS[state.scenario])}). Transfers are proposals only and need approval by authorised personnel.</p>
<nav aria-label="Scenario switcher"><ul class="scenario-tabs">{scenario_links}</ul></nav>
<nav aria-label="Page sections" class="section-nav"><ul>
<li><a href="#summary">Summary</a></li><li><a href="#matrix">Stock matrix</a></li>
<li><a href="#alerts">Stock alerts</a></li><li><a href="#transfers">Transfers</a></li>
<li><a href="#expiry">Expiry</a></li><li><a href="#orders">Procurement</a></li>
<li><a href="#assistant">Assistant</a></li></ul></nav>
</div>
</header>
<main id="main">
{flash_html}
<section id="summary" aria-labelledby="summary-h"><h2 id="summary-h">Summary</h2>
<ul class="stats">
<li class="kpi-critical"><a href="#alerts"><strong>{critical}</strong> critical stock alerts</a></li>
<li class="kpi-warning"><a href="#alerts"><strong>{warning}</strong> warning stock alerts</a></li>
<li class="kpi-transfers"><a href="#transfers"><strong>{pending}</strong> transfers awaiting approval</a></li>
<li class="kpi-expiry"><a href="#expiry"><strong>{waste}</strong> units at risk of expiring unused</a></li>
<li class="kpi-orders"><a href="#orders"><strong>{len(report.orders)}</strong> purchase recommendations</a></li>
</ul></section>
<section id="matrix" aria-labelledby="matrix-h"><h2 id="matrix-h">Facility &times; Medicine stock matrix</h2>
<p>Usable stock across every facility with status labels (Critical, Warning, Healthy, Surplus).</p>
{_table("Facility stock matrix", matrix_headers, matrix_rows)}
</section>
<section id="alerts" aria-labelledby="alerts-h"><h2 id="alerts-h">Predicted stockouts</h2>
<p>Medicines expected to run out before a new order could arrive, soonest first.</p>
{_table("Predicted stockouts", ["Severity", "Facility", "Medicine", "Stock", "Days of cover", "Stockout date", "Explanation"], alert_rows)}
</section>
<section id="transfers" aria-labelledby="transfers-h"><h2 id="transfers-h">Proposed redistribution</h2>
<p>Surplus stock matched to facilities facing shortages. Enter your name and approve to authorise a transfer.</p>
{_table("Proposed transfers", ["ID", "Medicine", "From", "To", "Units", "Distance and transit", "Batch expiry", "Arrives before stockout", "Status", "Explanation"], transfer_rows)}
</section>
<section id="expiry" aria-labelledby="expiry-h"><h2 id="expiry-h">Expiry risks</h2>
<p>Batches projected not to be fully used before they expire.</p>
{_table("Expiry risks", ["Facility", "Medicine", "Units in batch", "Expiry date", "Days left", "Units at risk", "Recommended action", "Details"], expiry_rows)}
</section>
<section id="orders" aria-labelledby="orders-h"><h2 id="orders-h">Procurement plan</h2>
<p>Recommended purchases after counting stock and proposed incoming transfers.</p>
{_table("Purchase recommendations", ["Urgency", "Facility", "Medicine", "Order units", "Reorder point", "Stock position", "Lead time"], order_rows)}
</section>
<section id="assistant" aria-labelledby="assistant-h"><h2 id="assistant-h">Ask the assistant</h2>
<div class="assistant-card">
<form method="post" action="/ask?scenario={state.scenario}" class="assistant-form">
<input type="hidden" name="token" value="{e(state.token)}">
<label for="assistant-q">Ask about stockouts, transfers, expiry, or orders (max {MAX_QUESTION_CHARS} characters)</label>
<div class="assistant-input-row">
<input id="assistant-q" name="question" type="text" maxlength="{MAX_QUESTION_CHARS}" required placeholder="e.g. What runs out first?">
<button type="submit">Ask assistant</button>
</div>
</form>
<div class="suggested-questions" aria-label="Suggested questions">{suggested_forms}</div>
{assistant_reply_html}
</div>
</section>
</main>
<footer><p>Simulated data for demonstration. Not for clinical use.</p></footer>
</body>
</html>"""


def _normalize_states(state_or_states):
    if isinstance(state_or_states, AppState):
        return {state_or_states.scenario: state_or_states}, state_or_states.scenario
    states = dict(state_or_states)
    default_key = DEFAULT_SCENARIO if DEFAULT_SCENARIO in states else next(iter(states))
    return states, default_key


def _state_for_query(states: dict, default_key: str, query_str: str) -> AppState:
    params = parse_qs(query_str, max_num_fields=10)
    key = resolve_scenario(params.get("scenario", [None])[0])
    return states.get(key, states[default_key])


def dispatch_get(state_or_states, raw_path: str) -> tuple[int, bytes, str, dict]:
    """Route a GET request and return (status, body, content_type, extra_headers)."""
    states, default_key = _normalize_states(state_or_states)
    parsed = urlsplit(raw_path)
    if parsed.path == "/":
        active = _state_for_query(states, default_key, parsed.query)
        return 200, render_page(active).encode("utf-8"), "text/html; charset=utf-8", {}
    if parsed.path == "/style.css":
        return 200, (STATIC_DIR / "style.css").read_bytes(), "text/css; charset=utf-8", {}
    if parsed.path == "/api/report":
        active = _state_for_query(states, default_key, parsed.query)
        return 200, active.report.to_json().encode("utf-8"), "application/json", {}
    return 404, b"Not found", "text/plain; charset=utf-8", {}


def dispatch_post(state_or_states, raw_path: str, body: str) -> tuple[int, bytes, str, dict]:
    """Route a POST request and return (status, body, content_type, extra_headers)."""
    states, default_key = _normalize_states(state_or_states)
    parsed = urlsplit(raw_path)
    if parsed.path not in ("/approve", "/ask"):
        return 404, b"Not found", "text/plain; charset=utf-8", {}
    form = parse_qs(body, max_num_fields=10)
    active = _state_for_query(states, default_key, parsed.query)
    if parsed.path == "/ask":
        active.ask(form)
        anchor = "assistant"
    else:
        active.approve(form)
        anchor = "transfers"
    location = f"/#{anchor}" if active.scenario == DEFAULT_SCENARIO else f"/?scenario={active.scenario}#{anchor}"
    return 303, b"", "text/plain; charset=utf-8", {"Location": location}


def make_handler(state_or_states):
    class Handler(BaseHTTPRequestHandler):
        server_version = "MedSupply"

        def _send(self, status: int, body: bytes, content_type: str, extra: dict = None) -> None:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            for k, v in {**SECURITY_HEADERS, **(extra or {})}.items():
                self.send_header(k, v)
            self.end_headers()
            self.wfile.write(body)

        def do_GET(self) -> None:
            self._send(*dispatch_get(state_or_states, self.path))

        def do_POST(self) -> None:
            parsed = urlsplit(self.path)
            if parsed.path not in ("/approve", "/ask"):
                self._send(404, b"Not found", "text/plain; charset=utf-8")
                return
            try:
                length = int(self.headers.get("Content-Length", "0"))
            except ValueError:
                length = -1
            if length < 0 or length > MAX_BODY_BYTES:
                self._send(413, b"Request too large", "text/plain; charset=utf-8")
                return
            body = self.rfile.read(length).decode("utf-8", errors="replace")
            self._send(*dispatch_post(state_or_states, self.path, body))

    return Handler


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Medicine supply dashboard")
    parser.add_argument("--port", type=int, default=8000)
    parser.add_argument("--seed", type=int, default=42)
    args = parser.parse_args(argv)
    states = {
        key: AppState(seed=args.seed, scenario=key)
        for key in SCENARIOS
    }
    server = HTTPServer(("127.0.0.1", args.port), make_handler(states))
    print(f"Dashboard running at http://127.0.0.1:{args.port}  (Ctrl+C to stop)")
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopped.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
