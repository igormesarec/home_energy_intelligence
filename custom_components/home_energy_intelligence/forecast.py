"""Conservative, provisional forecasts based on bounded hourly weather evidence."""

from __future__ import annotations

from datetime import UTC, date, datetime, timedelta
import calendar
import math

from .timeutils import local_day_bounds

MODEL_VERSION = "0.3-provisional-1"
DHW_THERMAL_KWH_PER_DAY = 12.0
# Illustrative climate scenario, not a weather forecast or measured climate normal.
CLIMATE_SCENARIO_C = (0, 2, 6, 11, 16, 20, 22, 21, 17, 11, 6, 1)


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


def period_ranges(today: date) -> dict[str, list[tuple[str, date, date]]]:
    """Return inclusive local-date windows for all supported period tables."""
    def month(delta):
        index = today.year * 12 + today.month - 1 + delta
        year, month0 = divmod(index, 12)
        return date(year, month0+1, 1), date(year, month0+1, calendar.monthrange(year, month0+1)[1])
    months = [(month(i)[0].strftime('%Y-%m'), *month(i)) for i in range(-1, 6)]
    season_year = today.year if today.month >= 9 else today.year-1
    seasons = [(f'{y}/{y+1}', date(y,9,1), date(y+1,8,31)) for y in (season_year-1, season_year)]
    years = [(str(y), date(y,1,1), date(y,12,31)) for y in (today.year, today.year+1)]
    return {'monthly': months, 'seasonal': seasons, 'yearly': years}


def valid_daily_meter(row: dict, day: date, timezone: str, equipment_id: str, entity_id: str) -> float | None:
    """Require a finalized, source-identified full local day; never use estimates."""
    try:
        start, end = local_day_bounds(day, timezone)
        left = datetime.fromisoformat(row['period_start_utc'].replace('Z','+00:00'))
        right = datetime.fromisoformat(row['period_end_utc'].replace('Z','+00:00'))
        allocation = row['allocations'][equipment_id]
        value = float(allocation['meter_kwh'])
        if (left.tzinfo is None or right.tzinfo is None or left.astimezone(UTC) != start or right.astimezone(UTC) != end
                or row.get('quality') != 'good' or row.get('partial') is True or row.get('finalized') is False
                or allocation.get('quality') != 'good' or allocation.get('measured') is not True
                or allocation.get('source_provenance', {}).get('energy_entity') != entity_id
                or allocation.get('authoritative_counter_source') in (None, 'unavailable', 'recorder_states_unreliable')
                or not math.isfinite(value) or value < 0):
            return None
        return value
    except (KeyError, TypeError, ValueError, OverflowError):
        return None


def daily_meter_diagnostic(row: dict | None, day: date, timezone: str, equipment_id: str | None, entity_id: str | None) -> dict:
    """Explain strict exclusions and identify a non-additive known meter subtotal."""
    if not row:
        return {'eligible_kwh':None, 'known_kwh':None, 'reasons':['missing_daily_record']}
    reasons = []
    allocation = (row.get('allocations') or {}).get(equipment_id) or {}
    if not allocation: reasons.append('missing_equipment_allocation')
    if row.get('quality') != 'good': reasons.append('overall_record_quality_not_good')
    if allocation.get('quality') != 'good': reasons.append('equipment_allocation_quality_not_good')
    if row.get('partial') is True or row.get('finalized') is False: reasons.append('period_not_finalized')
    if row.get('provisional') is True or row.get('temperature_only') is True: reasons.append('non_authoritative_record')
    if allocation.get('measured') is not True: reasons.append('meter_not_measured')
    if not entity_id or allocation.get('source_provenance', {}).get('energy_entity') != entity_id: reasons.append('source_identity_mismatch')
    source = allocation.get('authoritative_counter_source')
    if source in (None, 'unavailable', 'recorder_states_unreliable'): reasons.append('counter_source_unavailable_or_unreliable')
    try:
        day_start, day_end = local_day_bounds(day, timezone)
        left = datetime.fromisoformat(row['period_start_utc'].replace('Z','+00:00'))
        right = datetime.fromisoformat(row['period_end_utc'].replace('Z','+00:00'))
        if left.tzinfo is None or right.tzinfo is None: raise ValueError('naive interval')
        left, right = left.astimezone(UTC), right.astimezone(UTC)
        within_day = day_start <= left < right <= day_end
        if left != day_start or right != day_end: reasons.append('local_day_interval_incomplete')
    except (KeyError, TypeError, ValueError, OverflowError):
        within_day = False
        reasons.append('invalid_local_day_interval')
    try:
        meter = float(allocation['meter_kwh'])
        if isinstance(allocation['meter_kwh'], bool) or not math.isfinite(meter) or meter < 0: raise ValueError('invalid meter')
    except (KeyError, TypeError, ValueError, OverflowError):
        meter = None
        reasons.append('invalid_or_missing_meter')
    eligible = valid_daily_meter(row, day, timezone, equipment_id, entity_id) if equipment_id and entity_id and not row.get('provisional') and not row.get('temperature_only') else None
    collection = (row.get('provenance') or {}).get('counter_collection') or {}
    source_matches = source in {'recorder_states', 'recorder_statistics'} and collection.get(f'equipment.{equipment_id}.energy') == source
    known = (meter if within_day and meter is not None and row.get('quality') in {'good','partial'}
             and allocation.get('quality') in {'good','partial'} and allocation.get('measured') is True
             and not row.get('provisional') and not row.get('temperature_only') and entity_id
             and allocation.get('source_provenance', {}).get('energy_entity') == entity_id and source_matches
             and allocation.get('reset_count') == 0 and allocation.get('rejected_count') == 0 else None)
    if eligible is None and known is not None:
        reasons.append('meter_boundary_coverage_not_independently_recorded')
    if eligible is None and not reasons: reasons.append('strict_meter_eligibility_failed')
    return {'eligible_kwh':eligible, 'known_kwh':known if known is not None else eligible, 'reasons':reasons}


def period_forecasts(today: date, timezone: str, days: list[dict], records: list[dict], equipment_id: str | None, entity_id: str | None) -> dict:
    """Sum disjoint measured, supported weather and explicit future climate days."""
    weather = {row['date']: row for row in days}
    actual = {row.get('local_date'): row for row in records}
    result = {}
    for kind, periods in period_ranges(today).items():
        output = []
        for label, start, end in periods:
            measured = weather_kwh = climate_kwh = heat_e = heat_q = dhw_e = dhw_q = 0.0
            measured_count = weather_count = climate_count = missing = 0
            known_measured, known_count, exclusions = 0.0, 0, {}
            current = start
            while current <= end:
                value = None
                if current < today:
                    record = actual.get(current.isoformat())
                    evidence = daily_meter_diagnostic(record, current, timezone, equipment_id, entity_id)
                    value = evidence['eligible_kwh']
                    if evidence['known_kwh'] is not None:
                        known_measured += evidence['known_kwh']; known_count += 1
                    if value is None:
                        for reason in evidence['reasons']: exclusions[reason] = exclusions.get(reason, 0) + 1
                    if value is not None:
                        measured += value; measured_count += 1
                elif current == today:
                    row = weather.get(current.isoformat(), {})
                    if row.get('actual_ecodan_kwh') is not None:
                        measured += row['actual_ecodan_kwh']; measured_count += 1
                        known_measured += row['actual_ecodan_kwh']; known_count += 1
                    if row.get('actual_ecodan_kwh') is not None and row.get('remaining_electricity_kwh') is not None and row.get('total_electricity_kwh') is not None:
                        weather_kwh += row['remaining_electricity_kwh']; weather_count += 1
                        heat_e += row['heating_electricity_kwh']; heat_q += row['heating_thermal_kwh']
                        dhw_e += row['dhw_electricity_kwh']; dhw_q += row['dhw_thermal_kwh']
                        value = row['total_electricity_kwh']
                elif current <= today + timedelta(days=6):
                    row = weather.get(current.isoformat(), {})
                    value = row.get('total_electricity_kwh') if row.get('quality') == 'provisional' else None
                    if value is not None:
                        weather_kwh += value; weather_count += 1
                        heat_e += row['heating_electricity_kwh']; heat_q += row['heating_thermal_kwh']
                        dhw_e += row['dhw_electricity_kwh']; dhw_q += row['dhw_thermal_kwh']
                else:
                    lo, hi = local_day_bounds(current, timezone)
                    temp = CLIMATE_SCENARIO_C[current.month-1]
                    heat = heating_demand(23, temp, (hi-lo).total_seconds()/3600)
                    heat_power = electricity(heat, heating_cop(temp, None))
                    dhw, _, dhw_power = dhw_forecast(current)
                    value = heat_power + dhw_power
                    climate_kwh += value; climate_count += 1
                    heat_e += heat_power; heat_q += heat; dhw_e += dhw_power; dhw_q += dhw
                if value is None:
                    missing += 1
                current += timedelta(days=1)
            output.append({'label':label, 'start_date':start.isoformat(), 'end_date':end.isoformat(),
                           'actual_kwh':measured if measured_count else None, 'weather_kwh':weather_kwh if weather_count else None,
                           'actual_known_kwh':known_measured if known_count else None, 'actual_known_days':known_count, 'actual_exclusion_reasons':exclusions,
                           'climate_kwh':climate_kwh if climate_count else None, 'projected_kwh':measured+weather_kwh+climate_kwh if not missing else None,
                           'forecast_heating_kwh':heat_e if weather_count or climate_count else None, 'forecast_dhw_kwh':dhw_e if weather_count or climate_count else None,
                           'forecast_heating_cop':heat_q/heat_e if heat_e else None, 'forecast_dhw_cop':dhw_q/dhw_e if dhw_e else None,
                           'measured_days':measured_count, 'weather_days':weather_count, 'climate_days':climate_count, 'missing_days':missing,
                           'quality':'partial' if missing else ('provisional' if weather_count or climate_count else 'measured'),
                           'pv_kwh':None, 'household_kwh':None})
        result[kind] = output
    return result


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
        weather_source = 'hourly_forecast' if complete else 'hourly_incomplete' if seconds else 'missing_weather'
        weather_uncertainty = None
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
            weather_source = 'daily_provider_mean' if mean is not None else 'daily_incomplete'
            if low is not None and high is not None and low > high:
                low, high, mean = None, None, None
                weather_source = 'daily_invalid_min_max'
            elif mean is None and low is not None and high is not None:
                mean = (low + high) / 2
                weather_source = 'daily_estimated_mean'
                weather_uncertainty = 'Daily mean estimated from forecast minimum and maximum; additional uncertainty.'
            complete = mean is not None
            if complete:
                pieces = [(mean, expected)]
        thermal = sum(heating_demand(indoor, value, duration/3600) for value, duration in pieces) if complete else None
        # A constant fallback COP is intentionally not an independently validated performance model.
        cop = heating_cop(mean, None) if complete else None
        dhw, dhw_cop, dhw_electricity = dhw_forecast(day, expected/full_seconds)
        heat_electricity = electricity(thermal, cop)
        result.append({"date": day.isoformat(), "weather_mean_c": mean if complete else None,
                       "weather_min_c": low, "weather_max_c": high, "weather_source": weather_source, "weather_uncertainty":weather_uncertainty,
                       "weather_coverage_seconds": seconds, "expected_seconds": expected,
                       "flow_temperature_c": None, "heating_thermal_kwh": thermal,
                       "heating_cop": cop, "heating_electricity_kwh": heat_electricity,
                       "dhw_thermal_kwh": dhw, "dhw_cop": dhw_cop, "dhw_electricity_kwh": dhw_electricity,
                       "total_electricity_kwh": heat_electricity + dhw_electricity if heat_electricity is not None else None, "quality": "provisional" if complete else "unavailable"})
    return result
