"""Decision intelligence: explanations and grounded Q&A (templates + optional LLM)."""
from __future__ import annotations

from .llm import answer_question, rewrite_explanation


def _trend_text(ratio: float) -> str:
    if ratio >= 1.15:
        return f"demand is rising (up {round((ratio - 1) * 100)}% versus the prior two weeks)"
    if ratio <= 0.85:
        return f"demand is easing (down {round((1 - ratio) * 100)}% versus the prior two weeks)"
    return "demand is steady"


def explain_alert(alert, lead_time_days: int, transfers: list, orders: list) -> str:
    cover = alert.days_cover
    parts = [
        f"{alert.facility_name} may run out of {alert.medicine} in about {cover:g} days "
        f"(around {alert.stockout_date}). It holds {alert.stock} units and uses roughly "
        f"{alert.daily_demand:g} per day; {_trend_text(alert.trend_ratio)}."
    ]
    if cover < lead_time_days:
        parts.append(
            f"A new order takes {lead_time_days} days to arrive, so ordering alone cannot prevent a stockout."
        )
    incoming = [t for t in transfers if t.to_facility == alert.facility and t.medicine == alert.medicine]
    if incoming:
        total = sum(t.qty for t in incoming)
        sources = ", ".join(sorted({t.from_facility for t in incoming}))
        parts.append(f"Suggested action: approve the proposed transfer of {total} units from {sources}.")
        if any(getattr(t, "cold_chain", False) for t in incoming):
            parts.append("Note: requires cold-chain transport (2-8 C).")
    else:
        parts.append("No facility has safe surplus to transfer.")
    order = next((o for o in orders if o.facility == alert.facility and o.medicine == alert.medicine), None)
    if order:
        parts.append(f"Also place an order for {order.qty} units ({order.urgency.lower()} priority).")
    return rewrite_explanation(" ".join(parts))


def explain_expiry(facility_name: str, risk) -> str:
    b = risk.batch
    if risk.action == "DISCARD_EXPIRED":
        template = f"{b.qty} units of {b.medicine} at {facility_name} have expired and must be removed from stock."
    else:
        template = (
            f"About {risk.projected_waste} of {b.qty} units of {b.medicine} at {facility_name} "
            f"will not be used before {b.expiry.isoformat()} ({risk.days_to_expiry} days). "
            "Prioritise use of this batch or transfer it to a facility with higher demand."
        )
    return rewrite_explanation(template)


def answer_offline(question: str, report) -> str:
    """Deterministic rule-based Q&A grounded in report facts."""
    q = (question or "").strip().lower()
    if not q:
        return "Please enter a question about stockouts, transfers, expiry risks, or purchase orders."

    matched_alerts = [
        a for a in report.alerts
        if a.facility.lower() in q or a.facility_name.lower() in q or a.medicine.lower() in q
    ]

    if "transfer" in q or "redistribut" in q or "move" in q:
        if not report.transfers:
            return "No inter-facility transfers are currently proposed because no facility has safe spare surplus."
        top = report.transfers[:3]
        lines = [
            f"{t.id}: move {t.qty} units of {t.medicine} from {t.from_facility} to {t.to_facility} ({t.reason})."
            for t in top
        ]
        return f"{len(report.transfers)} transfer(s) proposed. " + " ".join(lines)

    if "expir" in q or "waste" in q:
        if not report.expiry:
            return "No batches are currently projected to expire unused."
        top = report.expiry[:3]
        total_waste = sum(x["projected_waste"] for x in report.expiry)
        lines = [
            f"{x['facility_name']} ({x['medicine']}): {x['projected_waste']} units at risk before {x['expiry']}."
            for x in top
        ]
        return f"{total_waste} total units at risk across {len(report.expiry)} batch(es). " + " ".join(lines)

    if "order" in q or "procure" in q or "buy" in q or "purchas" in q:
        if not report.orders:
            return "No new purchase orders are currently needed."
        top = report.orders[:3]
        lines = [
            f"{o.facility} {o.medicine}: order {o.qty} units ({o.urgency.lower()})."
            for o in top
        ]
        return f"{len(report.orders)} purchase recommendation(s). " + " ".join(lines)

    if "run out" in q or "stockout" in q or "short" in q or "alert" in q or "first" in q or matched_alerts:
        targets = matched_alerts or report.alerts
        if not targets:
            return "All clear: no predicted stockouts across facilities."
        soonest = sorted(targets, key=lambda a: a.days_cover if a.days_cover is not None else 1e9)[:3]
        lines = [
            f"{a.facility_name} ({a.medicine}): {a.days_cover:g} days of cover (stock {a.stock}, stockout {a.stockout_date}, {a.severity.lower()})."
            for a in soonest
        ]
        return f"{len(targets)} matching stock alert(s). Soonest: " + " ".join(lines)

    crit = sum(1 for a in report.alerts if a.severity == "CRITICAL")
    warn = len(report.alerts) - crit
    waste = sum(x["projected_waste"] for x in report.expiry)
    return (
        f"Summary: {crit} critical and {warn} warning stock alerts, "
        f"{len(report.transfers)} proposed transfers, {waste} units at expiry risk, "
        f"and {len(report.orders)} purchase orders."
    )


def answer_report_question(question: str, report) -> str:
    """Answer a question using Gemini when available, or deterministic report logic."""
    fallback = answer_offline(question, report)
    return answer_question(question, report.to_json(), fallback=fallback)
