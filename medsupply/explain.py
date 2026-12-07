"""Decision intelligence: plain-language explanations (rule-based, works offline)."""
from __future__ import annotations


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
    else:
        parts.append("No facility has safe surplus to transfer.")
    order = next((o for o in orders if o.facility == alert.facility and o.medicine == alert.medicine), None)
    if order:
        parts.append(f"Also place an order for {order.qty} units ({order.urgency.lower()} priority).")
    return " ".join(parts)


def explain_expiry(facility_name: str, risk) -> str:
    b = risk.batch
    if risk.action == "DISCARD_EXPIRED":
        return f"{b.qty} units of {b.medicine} at {facility_name} have expired and must be removed from stock."
    return (
        f"About {risk.projected_waste} of {b.qty} units of {b.medicine} at {facility_name} "
        f"will not be used before {b.expiry.isoformat()} ({risk.days_to_expiry} days). "
        "Prioritise use of this batch or transfer it to a facility with higher demand."
    )
