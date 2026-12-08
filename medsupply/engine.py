"""Orchestrates forecasting, expiry, redistribution, procurement and explanations."""
from __future__ import annotations

import json
from collections import defaultdict
from dataclasses import asdict, dataclass, field
from datetime import timedelta
from typing import Optional

from .data import Dataset
from .expiry import ExpiryRisk, expiry_risks
from .forecast import days_of_cover, forecast_demand
from .procurement import plan_procurement
from .redistribution import RECEIVER_TRIGGER_DAYS, propose_transfers


@dataclass
class StockAlert:
    facility: str
    facility_name: str
    medicine: str
    stock: int
    daily_demand: float
    trend_ratio: float
    days_cover: Optional[float]
    stockout_date: Optional[str]
    severity: str
    explanation: str = ""


@dataclass
class Report:
    today: str
    alerts: list = field(default_factory=list)
    expiry: list = field(default_factory=list)
    transfers: list = field(default_factory=list)
    orders: list = field(default_factory=list)

    def to_dict(self) -> dict:
        return asdict(self)

    def to_json(self) -> str:
        return json.dumps(self.to_dict(), indent=2, default=str)


def analyze(dataset: Dataset) -> Report:
    # Imported here to keep explain.py free of import cycles.
    from .explain import explain_alert, explain_expiry

    dataset.validate()
    forecasts = {k: forecast_demand(h) for k, h in dataset.history.items()}
    demand = {k: f.daily_demand for k, f in forecasts.items()}

    batches_by_key = dataset.group_batches()
    waste_by_key: dict = {}
    expiry_rows: list = []
    for fac in dataset.facilities:
        for med in dataset.medicines:
            key = (fac.id, med.name)
            for risk in expiry_risks(batches_by_key.get(key, []), demand.get(key, 0.0), dataset.today):
                if risk.projected_waste > 0:
                    waste_by_key[key] = waste_by_key.get(key, 0) + risk.projected_waste
                    expiry_rows.append((fac, risk))

    transfers = propose_transfers(dataset, demand, waste_by_key)
    transfers_by_dest: dict = defaultdict(list)
    incoming: dict = {}
    for t in transfers:
        key = (t.to_facility, t.medicine)
        transfers_by_dest[key].append(t)
        incoming[key] = incoming.get(key, 0) + t.qty
    orders = plan_procurement(dataset, demand, incoming)
    orders_by_key = {(o.facility, o.medicine): o for o in orders}

    report = Report(today=dataset.today.isoformat(), transfers=transfers, orders=orders)

    for fac in dataset.facilities:
        for med in dataset.medicines:
            key = (fac.id, med.name)
            d = demand.get(key, 0.0)
            stock = dataset.stock(fac.id, med.name)
            cover = days_of_cover(stock, d)
            if d > 0 and cover < med.lead_time_days + RECEIVER_TRIGGER_DAYS:
                severity = "CRITICAL" if cover < med.lead_time_days else "WARNING"
                alert = StockAlert(
                    fac.id, fac.name, med.name, stock, d, forecasts[key].trend_ratio,
                    round(cover, 1),
                    (dataset.today + timedelta(days=int(cover))).isoformat(),
                    severity,
                )
                key_order = orders_by_key.get(key)
                alert.explanation = explain_alert(
                    alert,
                    med.lead_time_days,
                    transfers_by_dest.get(key, []),
                    [key_order] if key_order else [],
                )
                report.alerts.append(alert)
    rank = {"CRITICAL": 0, "WARNING": 1}
    report.alerts.sort(key=lambda a: (rank[a.severity], a.days_cover))

    for fac, risk in sorted(expiry_rows, key=lambda r: r[1].days_to_expiry):
        report.expiry.append(
            {
                "facility": fac.id,
                "facility_name": fac.name,
                "medicine": risk.batch.medicine,
                "qty": risk.batch.qty,
                "expiry": risk.batch.expiry.isoformat(),
                "days_to_expiry": risk.days_to_expiry,
                "projected_waste": risk.projected_waste,
                "action": risk.action,
                "explanation": explain_expiry(fac.name, risk),
            }
        )
    return report
