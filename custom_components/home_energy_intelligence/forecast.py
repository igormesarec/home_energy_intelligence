"""Conservative, provisional forecasts based on bounded hourly weather evidence."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
import math

from .timeutils import local_day_bounds

MODEL_VERSION = "0.3-provisional-1"
DHW_THERMAL_KWH_PER_DAY = 12.0


def dhw_forecast(day: date, fraction: float = 1.0) -> tuple[float, float, float]:
    """Explicit provisional DHW assumption, independent of space heating."""
    if not 0 <= fraction <= 1:
        raise ValueError("Invalid daily fraction")
    thermal = DHW_THERMAL_KWH_PER_DAY * fraction
    cop = 3.8 if 5 <= day.month <= 9 else 3.0
    return thermal, cop, thermal / cop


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


def measured_through_cutoff(rows: list[dict], start: datetime, end: datetime, equipment_id: str, entity_id: str) -> tuple[float, datetime] | None:
    """Accept only a contiguous, source-identified sequence from local midnight."""
    cursor, total = start, 0.0
    for row in rows:
        try:
            left = datetime.fromisoformat(row['period_start_utc'].replace('Z', '+00:00'))
            right = datetime.fromisoformat(row['period_end_utc'].replace('Z', '+00:00'))
            if left.tzinfo is None or right.tzinfo is None:
                return None
            left, right = left.astimezone(UTC), right.astimezone(UTC)
            allocation = row['allocations'][equipment_id]
            value = float(allocation['meter_kwh'])
            if left != cursor or right <= left or right > end or row.get('quality') != 'good' or allocation.get('quality') != 'good' or allocation.get('measured') is not True or allocation.get('source_provenance', {}).get('energy_entity') != entity_id or allocation.get('authoritative_counter_source') in (None, 'unavailable', 'recorder_states_unreliable') or not math.isfinite(value) or value < 0:
                return None
            total += value
            cursor = right
        except (KeyError, TypeError, ValueError, OverflowError):
            return None
    return (total, cursor) if cursor > start else None


def daily_weather_forecast(items: list[dict], today: date, timezone: str, *, indoor: float = 23.0, daily_items: list[dict] | None = None, today_cutoff: datetime | None = None) -> list[dict]:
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
    daily = {}
    for item in (daily_items or [])[:14]:
        try:
            stamp = datetime.fromisoformat(str(item['datetime']).replace('Z', '+00:00'))
            if stamp.tzinfo is not None:
                from zoneinfo import ZoneInfo
                daily[stamp.astimezone(ZoneInfo(timezone)).date()] = item
        except (KeyError, TypeError, ValueError):
            continue
    result = []
    for offset in range(7):
        day = today + timedelta(days=offset)
        start, end = local_day_bounds(day, timezone)
        full_seconds = (end-start).total_seconds()
        if offset == 0 and today_cutoff is not None:
            if today_cutoff.tzinfo is None or not start <= today_cutoff.astimezone(UTC) <= end:
                raise ValueError('Invalid actual cutoff')
            start = today_cutoff.astimezone(UTC)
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
        weather_source = 'hourly'
        low = min((v for v, _ in pieces), default=None) if complete else None
        high = max((v for v, _ in pieces), default=None) if complete else None
        if not complete and day in daily and (offset != 0 or today_cutoff is None):
            item = daily[day]
            def valid_number(key):
                try:
                    value = float(item[key])
                    return value if math.isfinite(value) and -60 <= value <= 60 else None
                except (KeyError, TypeError, ValueError):
                    return None
            low, high = valid_number('templow'), valid_number('temperature')
            mean = valid_number('temperature_mean')
            if mean is None:
                mean = valid_number('temperature_avg')
            weather_source = 'daily'
            complete = mean is not None
            if complete:
                pieces = [(mean, expected)]
        thermal = sum(heating_demand(indoor, value, duration/3600) for value, duration in pieces) if complete else None
        # A constant fallback COP is intentionally not an independently validated performance model.
        cop = heating_cop(mean, None) if complete else None
        dhw, dhw_cop, dhw_electricity = dhw_forecast(day, expected/full_seconds)
        heat_electricity = electricity(thermal, cop)
        result.append({"date": day.isoformat(), "weather_mean_c": mean if complete else None,
                       "weather_min_c": low, "weather_max_c": high, "weather_source": weather_source,
                       "weather_coverage_seconds": seconds, "expected_seconds": expected,
                       "flow_temperature_c": None, "heating_thermal_kwh": thermal,
                       "heating_cop": cop, "heating_electricity_kwh": heat_electricity,
                       "dhw_thermal_kwh": dhw, "dhw_cop": dhw_cop, "dhw_electricity_kwh": dhw_electricity,
                       "total_electricity_kwh": heat_electricity + dhw_electricity if heat_electricity is not None else None, "quality": "provisional" if complete else "unavailable"})
    return result
