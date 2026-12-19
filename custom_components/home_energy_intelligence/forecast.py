"""Conservative, provisional forecasts based on bounded hourly weather evidence."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
import math

from .timeutils import local_day_bounds

MODEL_VERSION = "0.3-provisional-1"


def heating_demand(indoor: float, outdoor: float, hours: float, coefficient: float = 0.26, gains: float = 0.0) -> float:
    """Return provisional thermal kWh; inputs are Celsius, kW/K, kW and hours."""
    if not all(math.isfinite(x) for x in (indoor, outdoor, hours, coefficient, gains)) or hours < 0 or coefficient < 0 or gains < 0:
        raise ValueError("Invalid heating model input")
    return max(0.0, coefficient * (indoor - outdoor) - gains) * hours


def heating_cop(outdoor: float, flow: float | None) -> float:
    """Bounded provisional COP; no flow temperature is invented when missing."""
    if flow is None:
        return 3.0
    return max(1.0, min(5.0, 3.0 + 0.035 * outdoor - 0.04 * (flow - 35.0)))


def electricity(thermal: float | None, cop: float | None) -> float | None:
    if thermal is None or cop is None or not math.isfinite(thermal) or not math.isfinite(cop) or thermal < 0 or cop <= 0:
        return None
    return thermal / cop


def daily_weather_forecast(items: list[dict], today: date, timezone: str, *, indoor: float = 23.0) -> list[dict]:
    """Produce exactly seven dates; never extend weather observations across gaps."""
    observations: dict[datetime, float | None] = {}
    for item in items[:400]:
        try:
            stamp = datetime.fromisoformat(str(item["datetime"]).replace("Z", "+00:00"))
            temp = float(item["temperature"])
            if stamp.tzinfo is None or not math.isfinite(temp) or not -60 <= temp <= 60:
                continue
            stamp = stamp.astimezone(UTC)
            if stamp in observations and (observations[stamp] is None or observations[stamp] != temp):
                observations[stamp] = None
            else:
                observations[stamp] = temp
        except (KeyError, TypeError, ValueError, OverflowError):
            continue
    stamps = sorted(observations)
    result = []
    for offset in range(7):
        day = today + timedelta(days=offset)
        start, end = local_day_bounds(day, timezone)
        pieces = []
        for i, stamp in enumerate(stamps):
            value = observations[stamp]
            if value is None:
                continue
            following = stamps[i + 1] if i + 1 < len(stamps) else stamp + timedelta(hours=1)
            left, right = max(stamp, start), min(following, stamp + timedelta(hours=1), end)
            if right > left:
                pieces.append((value, (right-left).total_seconds()))
        seconds = sum(duration for _, duration in pieces)
        expected = (end-start).total_seconds()
        complete = abs(seconds-expected) < 0.001
        mean = sum(value*duration for value, duration in pieces)/seconds if seconds else None
        thermal = sum(heating_demand(indoor, value, duration/3600) for value, duration in pieces) if complete else None
        # A constant fallback COP is intentionally not an independently validated performance model.
        cop = heating_cop(mean, None) if complete else None
        result.append({"date": day.isoformat(), "weather_mean_c": mean if complete else None,
                       "weather_min_c": min((v for v, _ in pieces), default=None) if complete else None,
                       "weather_max_c": max((v for v, _ in pieces), default=None) if complete else None,
                       "weather_coverage_seconds": seconds, "expected_seconds": expected,
                       "flow_temperature_c": None, "heating_thermal_kwh": thermal,
                       "heating_cop": cop, "heating_electricity_kwh": electricity(thermal, cop),
                       "dhw_thermal_kwh": None, "dhw_cop": None, "dhw_electricity_kwh": None,
                       "total_electricity_kwh": None, "quality": "provisional" if complete else "unavailable"})
    return result
