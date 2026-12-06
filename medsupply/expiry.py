"""Expiry intelligence: project how much of each batch will go to waste."""
from __future__ import annotations

from dataclasses import dataclass
from datetime import date

from .data import Batch


@dataclass
class ExpiryRisk:
    batch: Batch
    days_to_expiry: int
    projected_waste: int
    action: str


def expiry_risks(batches: list, daily_demand: float, today: date) -> list:
    """Consume batches first-expiry-first-out at the forecast rate.

    Whatever cannot be consumed before a batch expires is projected waste.
    """
    risks = []
    consumed = 0.0
    for batch in sorted(batches, key=lambda b: b.expiry):
        days_left = (batch.expiry - today).days
        if days_left <= 0:
            risks.append(ExpiryRisk(batch, days_left, batch.qty, "DISCARD_EXPIRED"))
            continue
        capacity = max(0.0, daily_demand * days_left - consumed)
        used = min(float(batch.qty), capacity)
        consumed += used
        waste = int(round(batch.qty - used))
        if waste <= 0:
            action = "NONE"
        elif days_left <= 14:
            action = "TRANSFER_OR_RETURN_URGENT"
        else:
            action = "TRANSFER_OR_PRIORITISE_USE"
        risks.append(ExpiryRisk(batch, days_left, waste, action))
    return risks
