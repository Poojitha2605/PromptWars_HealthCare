"""Demand forecasting: linearly weighted moving average with a damped trend."""
from __future__ import annotations

import math
from dataclasses import dataclass
from statistics import mean

WINDOW = 14


@dataclass(frozen=True)
class Forecast:
    daily_demand: float  # expected units per day
    trend_ratio: float  # last 14 days vs the 14 days before (1.0 = flat)


def forecast_demand(history: list) -> Forecast:
    """Recent days weigh more. Trend is damped by half to avoid overreacting to noise."""
    if not history:
        return Forecast(0.0, 1.0)
    recent = history[-WINDOW:]
    weights = range(1, len(recent) + 1)
    wma = sum(w * v for w, v in zip(weights, recent)) / sum(weights)

    ratio = 1.0
    if len(history) >= 2 * WINDOW:
        prior = mean(history[-2 * WINDOW : -WINDOW])
        if prior > 0:
            ratio = max(0.5, min(2.0, mean(recent) / prior))
    damped = 1 + 0.5 * (ratio - 1)
    return Forecast(round(max(0.0, wma * damped), 3), round(ratio, 3))


def days_of_cover(stock: float, daily_demand: float) -> float:
    """Days until stock runs out at the forecast rate (inf if no demand)."""
    if daily_demand <= 0:
        return math.inf
    return stock / daily_demand
