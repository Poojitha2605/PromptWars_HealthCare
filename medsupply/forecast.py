"""Demand forecasting: seasonal exponential smoothing with WMA fallback."""
from __future__ import annotations

import math
from dataclasses import dataclass
from statistics import mean

WINDOW = 14
SEASON = 7
ALPHA = 0.25  # level smoothing
BETA = 0.1  # trend smoothing
GAMMA = 0.2  # weekday seasonal smoothing
PHI = 0.8  # damped trend factor
Z_90 = 1.645  # 90% two-sided normal interval multiplier


@dataclass(frozen=True)
class Forecast:
    daily_demand: float  # expected units per day
    trend_ratio: float  # last 14 days vs the 14 days before (1.0 = flat)
    low: float = 0.0  # lower bound of 90% confidence range
    high: float = 0.0  # upper bound of 90% confidence range


def _trend_ratio(history: list) -> float:
    if len(history) < 2 * WINDOW:
        return 1.0
    prior = mean(history[-2 * WINDOW : -WINDOW])
    if prior <= 0:
        return 1.0
    return max(0.5, min(2.0, mean(history[-WINDOW:]) / prior))


def _confidence_range(pred: float, residuals: list) -> tuple[float, float]:
    if not residuals:
        return round(pred, 3), round(pred, 3)
    sigma = (sum(r * r for r in residuals) / len(residuals)) ** 0.5
    low = max(0.0, pred - Z_90 * sigma)
    high = max(low, pred + Z_90 * sigma)
    return round(low, 3), round(high, 3)


def forecast_wma(history: list) -> Forecast:
    """Fallback forecaster: linearly weighted moving average with damped trend."""
    if not history:
        return Forecast(0.0, 1.0, 0.0, 0.0)
    recent = history[-WINDOW:]
    weights = range(1, len(recent) + 1)
    wma = sum(w * v for w, v in zip(weights, recent)) / sum(weights)
    ratio = _trend_ratio(history)
    damped = 1 + 0.5 * (ratio - 1)
    pred = max(0.0, wma * damped)
    low, high = _confidence_range(pred, [v - wma for v in recent])
    return Forecast(round(pred, 3), round(ratio, 3), low, high)


def forecast_seasonal(history: list, horizon: int = 1) -> Forecast:
    """Holt-Winters seasonal exponential smoothing (level, damped trend, 7-day pattern).

    Falls back to forecast_wma when history has fewer than two full weeks or
    non-positive seasonal baselines.
    """
    if len(history) < 2 * SEASON:
        return forecast_wma(history)

    first_avg = mean(history[:SEASON])
    second_avg = mean(history[SEASON : 2 * SEASON])
    if first_avg <= 0 or second_avg <= 0:
        return forecast_wma(history)

    level = first_avg
    trend = (second_avg - first_avg) / SEASON
    seasonal = [
        0.5 * (history[i] / first_avg + history[i + SEASON] / second_avg)
        for i in range(SEASON)
    ]
    if any(s <= 0 for s in seasonal):
        return forecast_wma(history)

    residuals = []
    for t in range(SEASON, len(history)):
        y = history[t]
        s_idx = t % SEASON
        s_prev = seasonal[s_idx]
        one_step = (level + PHI * trend) * s_prev
        if s_prev <= 0 or level + PHI * trend <= 0:
            return forecast_wma(history)
        residuals.append(y - one_step)
        new_level = ALPHA * (y / s_prev) + (1 - ALPHA) * (level + PHI * trend)
        if new_level <= 0:
            return forecast_wma(history)
        new_trend = BETA * (new_level - level) + (1 - BETA) * PHI * trend
        new_season = GAMMA * (y / new_level) + (1 - GAMMA) * s_prev
        level, trend, seasonal[s_idx] = new_level, new_trend, max(0.05, new_season)

    damped_steps = sum(PHI**k for k in range(1, max(1, horizon) + 1))
    s_target = seasonal[(len(history) + max(1, horizon) - 1) % SEASON]
    pred = max(0.0, (level + damped_steps * trend) * s_target)
    low, high = _confidence_range(pred, residuals[-WINDOW:])
    ratio = _trend_ratio(history)
    return Forecast(round(pred, 3), round(ratio, 3), low, high)


def forecast_demand(history: list, horizon: int = 1, use_seasonal: bool = True) -> Forecast:
    """Forecast daily demand using seasonal exponential smoothing by default."""
    if use_seasonal:
        return forecast_seasonal(history, horizon=horizon)
    return forecast_wma(history)


def days_of_cover(stock: float, daily_demand: float) -> float:
    """Days until stock runs out at the forecast rate (inf if no demand)."""
    if daily_demand <= 0:
        return math.inf
    return stock / daily_demand
