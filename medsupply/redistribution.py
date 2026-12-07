"""Smart redistribution: match surplus facilities to predicted shortages."""
from __future__ import annotations

import math
from dataclasses import dataclass
from typing import Optional

from .data import Dataset, is_cold_chain_name
from .forecast import days_of_cover

MIN_SHELF_LIFE_DAYS = 30  # remaining shelf life required on arrival
DONOR_BUFFER_DAYS = 7  # donor keeps this many days of cover beyond its lead time
RECEIVER_TRIGGER_DAYS = 7  # receiver needs help if cover < lead time + this
TARGET_COVER_DAYS = 14  # receiver is topped up to lead time + this
KM_PER_DAY = 320.0  # transport constraint: roughly 40 km/h for 8 hours


@dataclass
class Transfer:
    id: str
    medicine: str
    from_facility: str
    to_facility: str
    qty: int
    batch_expiry: str
    distance_km: float
    transit_days: int
    arrives_before_stockout: bool
    reason: str
    cold_chain: bool = False
    status: str = "PENDING_APPROVAL"
    approved_by: Optional[str] = None


def _decide_transfer(transfer: Transfer, actor: str, new_status: str) -> Transfer:
    """Human-in-the-loop: transition a pending transfer with a named reviewer."""
    name = (actor or "").strip()
    if not name:
        raise ValueError("An authorised approver name is required")
    if len(name) > 80:
        raise ValueError("Approver name too long")
    if transfer.status != "PENDING_APPROVAL":
        raise ValueError(f"Transfer is already {transfer.status}")
    transfer.status = new_status
    transfer.approved_by = name
    return transfer


def approve_transfer(transfer: Transfer, approver: str) -> Transfer:
    """Human-in-the-loop: a transfer only becomes APPROVED with a named approver."""
    return _decide_transfer(transfer, approver, "APPROVED")


def reject_transfer(transfer: Transfer, reviewer: str) -> Transfer:
    """Human-in-the-loop: reject a pending transfer with a named reviewer."""
    return _decide_transfer(transfer, reviewer, "REJECTED")


def propose_transfers(dataset: Dataset, demand: dict, waste_by_key: dict = None) -> list:
    """Return transfer proposals. Nothing moves until a person approves them.

    demand: (facility_id, medicine) -> forecast units per day
    waste_by_key: (facility_id, medicine) -> projected wasted units (donors with
    waste are preferred, so expiring stock is used first).
    """
    waste_by_key = waste_by_key or {}
    proposals: list = []
    counter = 0

    for med in dataset.medicines:
        lead = med.lead_time_days
        spare: dict = {}
        batch_left: dict = {}
        for fac in dataset.facilities:
            d = demand.get((fac.id, med.name), 0.0)
            stock = dataset.stock(fac.id, med.name)
            spare[fac.id] = max(0, int(stock - d * (lead + DONOR_BUFFER_DAYS)))
            for b in dataset.usable_batches(fac.id, med.name):
                batch_left[id(b)] = b.qty

        receivers = []
        for fac in dataset.facilities:
            d = demand.get((fac.id, med.name), 0.0)
            stock = dataset.stock(fac.id, med.name)
            cover = days_of_cover(stock, d)
            if d > 0 and cover < lead + RECEIVER_TRIGGER_DAYS:
                need = math.ceil(d * (lead + TARGET_COVER_DAYS) - stock)
                if need > 0:
                    receivers.append((cover, fac.id, need))
        receivers.sort()

        for cover, rid, need in receivers:
            rate = demand[(rid, med.name)]
            donors = sorted(
                (f.id for f in dataset.facilities if f.id != rid and spare[f.id] > 0),
                key=lambda fid: (
                    -waste_by_key.get((fid, med.name), 0),
                    dataset.distance_km(fid, rid),
                ),
            )
            for did in donors:
                if need <= 0:
                    break
                dist = dataset.distance_km(did, rid)
                transit = max(1, math.ceil(dist / KM_PER_DAY))
                for batch in dataset.usable_batches(did, med.name):
                    if need <= 0 or spare[did] <= 0:
                        break
                    shelf_on_arrival = (batch.expiry - dataset.today).days - transit
                    if shelf_on_arrival < MIN_SHELF_LIFE_DAYS:
                        continue
                    consumable = int(rate * shelf_on_arrival)
                    qty = min(batch_left[id(batch)], spare[did], need, consumable)
                    if qty <= 0:
                        continue
                    batch_left[id(batch)] -= qty
                    spare[did] -= qty
                    need -= qty
                    counter += 1
                    wasted = waste_by_key.get((did, med.name), 0)
                    cold_chain = med.cold_chain or is_cold_chain_name(med.name)
                    reason = f"{rid} projected to run short of {med.name}; {did} holds surplus"
                    if wasted > 0:
                        reason += f" that would otherwise expire (about {wasted} units at risk)"
                    if cold_chain:
                        reason += "; requires cold-chain transport (2-8 C)"
                    proposals.append(
                        Transfer(
                            id=f"T{counter:03d}",
                            medicine=med.name,
                            from_facility=did,
                            to_facility=rid,
                            qty=qty,
                            batch_expiry=batch.expiry.isoformat(),
                            distance_km=round(dist, 1),
                            transit_days=transit,
                            arrives_before_stockout=transit <= cover,
                            reason=reason,
                            cold_chain=cold_chain,
                        )
                    )
    return proposals
