"""Intelligent procurement planning: reorder point and order quantity."""
from __future__ import annotations

import math
from dataclasses import dataclass

from .data import Dataset
from .forecast import days_of_cover

SAFETY_DAYS = 5
ORDER_COVER_DAYS = 30


@dataclass
class OrderRecommendation:
    facility: str
    medicine: str
    qty: int
    urgency: str
    reorder_point: int
    stock_position: int
    lead_time_days: int


def plan_procurement(dataset: Dataset, demand: dict, incoming: dict = None) -> list:
    """Recommend orders where stock position <= reorder point.

    reorder point = demand * (lead time + safety days)
    order qty     = demand * (lead time + cover days) - stock position
    incoming: (facility_id, medicine) -> units already proposed as transfers in.
    """
    incoming = incoming or {}
    orders = []
    for fac in dataset.facilities:
        for med in dataset.medicines:
            d = demand.get((fac.id, med.name), 0.0)
            if d <= 0:
                continue
            stock = dataset.stock(fac.id, med.name)
            position = stock + incoming.get((fac.id, med.name), 0)
            reorder_point = d * (med.lead_time_days + SAFETY_DAYS)
            if position > reorder_point:
                continue
            qty = math.ceil(d * (med.lead_time_days + ORDER_COVER_DAYS) - position)
            if qty <= 0:
                continue
            cover = days_of_cover(stock, d)
            if cover < med.lead_time_days:
                urgency = "CRITICAL"
            elif cover < med.lead_time_days + SAFETY_DAYS:
                urgency = "HIGH"
            else:
                urgency = "ROUTINE"
            orders.append(
                OrderRecommendation(
                    fac.id, med.name, qty, urgency,
                    math.ceil(reorder_point), int(position), med.lead_time_days,
                )
            )
    rank = {"CRITICAL": 0, "HIGH": 1, "ROUTINE": 2}
    orders.sort(key=lambda o: (rank[o.urgency], o.facility, o.medicine))
    return orders
