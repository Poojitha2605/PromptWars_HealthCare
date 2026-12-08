"""Data model and reproducible simulated data generator."""
from __future__ import annotations

import random
from collections import defaultdict
from dataclasses import dataclass, field
from datetime import date, timedelta
from statistics import mean

DEFAULT_TODAY = date(2026, 12, 6)

FACILITY_SPECS = [
    ("F1", "City General Hospital", 0, 0),
    ("F2", "Riverside Clinic", 18, 7),
    ("F3", "Northgate Health Centre", 35, 22),
    ("F4", "Lakeside Community Hospital", 12, 41),
    ("F5", "Eastview District Hospital", 60, 15),
]

MEDICINE_SPECS = [
    ("Paracetamol 500mg", 3),
    ("Amoxicillin 500mg", 5),
    ("Insulin Glargine", 7),
    ("Metformin 500mg", 4),
    ("Salbutamol Inhaler", 6),
    ("ORS Sachets", 2),
    ("Atorvastatin 20mg", 4),
    ("Ceftriaxone 1g", 6),
    ("Omeprazole 20mg", 3),
    ("Amlodipine 5mg", 4),
    ("Heparin 5000IU", 8),
    ("Ondansetron 4mg", 5),
]


@dataclass(frozen=True)
class Facility:
    id: str
    name: str
    x_km: float
    y_km: float


@dataclass(frozen=True)
class Medicine:
    name: str
    lead_time_days: int


@dataclass
class Batch:
    medicine: str
    facility: str
    qty: int
    expiry: date


@dataclass
class Dataset:
    """Inventory snapshot plus daily consumption history (oldest first)."""

    today: date
    facilities: list
    medicines: list
    batches: list
    history: dict  # (facility_id, medicine_name) -> list[float]
    _fac_map: dict = field(init=False, repr=False, default_factory=dict)
    _med_map: dict = field(init=False, repr=False, default_factory=dict)
    _usable_cache: dict = field(init=False, repr=False, default_factory=dict)
    _stock_cache: dict = field(init=False, repr=False, default_factory=dict)
    _cache_sig: tuple = field(init=False, repr=False, default=())

    def _ensure_indexes(self) -> None:
        sig = (len(self.facilities), len(self.medicines), len(self.batches), self.today)
        if sig == self._cache_sig:
            return
        self._fac_map = {f.id: f for f in self.facilities}
        self._med_map = {m.name: m for m in self.medicines}
        usable: dict = defaultdict(list)
        for b in self.batches:
            if b.qty > 0 and b.expiry > self.today:
                usable[(b.facility, b.medicine)].append(b)
        for key, items in usable.items():
            items.sort(key=lambda b: b.expiry)
        self._usable_cache = dict(usable)
        self._stock_cache = {k: sum(b.qty for b in items) for k, items in self._usable_cache.items()}
        self._cache_sig = sig

    def facility(self, facility_id: str) -> Facility:
        self._ensure_indexes()
        return self._fac_map[facility_id]

    def medicine(self, name: str) -> Medicine:
        self._ensure_indexes()
        return self._med_map[name]

    def group_batches(self) -> dict:
        """Group all positive-quantity batches by (facility_id, medicine) in O(B)."""
        grouped: dict = defaultdict(list)
        for b in self.batches:
            if b.qty > 0:
                grouped[(b.facility, b.medicine)].append(b)
        return dict(grouped)

    def usable_batches(self, facility_id: str, medicine: str) -> list:
        """Unexpired batches with stock, soonest expiry first (FEFO)."""
        self._ensure_indexes()
        return self._usable_cache.get((facility_id, medicine), [])

    def stock(self, facility_id: str, medicine: str) -> int:
        self._ensure_indexes()
        return self._stock_cache.get((facility_id, medicine), 0)

    def distance_km(self, a: str, b: str) -> float:
        fa, fb = self.facility(a), self.facility(b)
        return ((fa.x_km - fb.x_km) ** 2 + (fa.y_km - fb.y_km) ** 2) ** 0.5

    def validate(self) -> None:
        """Raise ValueError on malformed input."""
        fac_ids = [f.id for f in self.facilities]
        med_names = [m.name for m in self.medicines]
        fac_set = set(fac_ids)
        med_set = set(med_names)
        if len(fac_set) != len(fac_ids):
            raise ValueError("Duplicate facility ids")
        if len(med_set) != len(med_names):
            raise ValueError("Duplicate medicine names")
        for m in self.medicines:
            if m.lead_time_days < 0:
                raise ValueError(f"Negative lead time for {m.name}")
        for b in self.batches:
            if b.facility not in fac_set or b.medicine not in med_set:
                raise ValueError(f"Batch references unknown facility/medicine: {b}")
            if b.qty < 0:
                raise ValueError(f"Negative quantity in batch: {b}")
        for key, series in self.history.items():
            if key[0] not in fac_set or key[1] not in med_set:
                raise ValueError(f"History references unknown key: {key}")
            if any(v < 0 for v in series):
                raise ValueError(f"Negative consumption for {key}")
        self._cache_sig = ()
        self._ensure_indexes()


def _generate_batches(rng: random.Random, med: Medicine, fac_id: str, recent: float, today: date) -> list:
    if med.name == "Heparin 5000IU":
        cover_days = rng.choice([5, 11, 12, 14])
    else:
        cover_days = rng.choices(
            [2, 4, 8, 18, 25, 35, 50, 75, 110],
            weights=[2, 2, 3, 12, 12, 10, 8, 6, 5],
        )[0]
    total = max(1, int(recent * cover_days) + rng.randint(0, 5))
    parts = rng.randint(1, 3)
    weights = [rng.uniform(0.2, 1.0) for _ in range(parts)]
    weight_sum = sum(weights)
    remaining = total
    created = []
    for i, w in enumerate(weights):
        qty = remaining if i == parts - 1 else max(1, int(total * w / weight_sum))
        qty = min(qty, remaining)
        remaining -= qty
        if qty > 0:
            created.append(Batch(med.name, fac_id, qty, today + timedelta(days=rng.randint(15, 240))))
    return created


def simulate(seed: int = 42, days: int = 90, today: date = DEFAULT_TODAY) -> Dataset:
    """Build a reproducible dataset. Same seed always gives the same data."""
    if days < 28:
        raise ValueError("days must be at least 28")
    rng = random.Random(seed)
    facilities = [Facility(*spec) for spec in FACILITY_SPECS]
    medicines = [Medicine(*spec) for spec in MEDICINE_SPECS]
    history: dict = {}
    batches: list = []

    for fac in facilities:
        size = rng.uniform(0.6, 1.6)
        for med in medicines:
            base = max(1.0, rng.uniform(3, 25) * size)
            trend = rng.choice([-0.003, 0.0, 0.0, 0.004, 0.008])
            series = []
            for d in range(days):
                day = today - timedelta(days=days - d)
                weekday = 0.8 if day.weekday() >= 5 else 1.05
                level = base * (1 + trend * d)
                value = rng.gauss(level * weekday, level * 0.15)
                series.append(max(0.0, round(value, 1)))
            history[(fac.id, med.name)] = series
            batches.extend(_generate_batches(rng, med, fac.id, mean(series[-14:]), today))

    dataset = Dataset(today, facilities, medicines, batches, history)
    dataset.validate()
    return dataset


def simulate_challenge(today: date = DEFAULT_TODAY) -> Dataset:
    """Build the 3-facility A/B/C challenge scenario with Medicine X/Y/Z."""
    facilities = [
        Facility("A", "Facility A", 0, 0),
        Facility("B", "Facility B", 30, 0),
        Facility("C", "Facility C", 60, 0),
    ]
    medicines = [
        Medicine("Medicine X", 5),
        Medicine("Medicine Y", 4),
        Medicine("Medicine Z", 6),
    ]
    batches = [
        Batch("Medicine X", "A", 5, today + timedelta(days=120)),
        Batch("Medicine X", "B", 100, today + timedelta(days=40)),
        Batch("Medicine X", "C", 20, today + timedelta(days=120)),
        Batch("Medicine Y", "A", 80, today + timedelta(days=50)),
        Batch("Medicine Y", "B", 10, today + timedelta(days=120)),
        Batch("Medicine Y", "C", 15, today + timedelta(days=120)),
        Batch("Medicine Z", "A", 20, today + timedelta(days=120)),
        Batch("Medicine Z", "B", 15, today + timedelta(days=120)),
        Batch("Medicine Z", "C", 120, today + timedelta(days=60)),
    ]
    history = {
        ("A", "Medicine X"): [1.25] * 90,
        ("B", "Medicine X"): [2.0] * 90,
        ("C", "Medicine X"): [1.6] * 90,
        ("A", "Medicine Y"): [1.5] * 90,
        ("B", "Medicine Y"): [3.0] * 90,
        ("C", "Medicine Y"): [1.5] * 90,
        ("A", "Medicine Z"): [2.0] * 90,
        ("B", "Medicine Z"): [3.0] * 90,
        ("C", "Medicine Z"): [1.5] * 90,
    }
    dataset = Dataset(today, facilities, medicines, batches, history)
    dataset.validate()
    return dataset
