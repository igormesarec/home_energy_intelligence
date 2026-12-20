"""Small read-only WebSocket API for the dashboard."""

from __future__ import annotations

import csv
import base64
import binascii
import hashlib
import io
import json
from datetime import UTC, date, datetime, timedelta
from zoneinfo import ZoneInfo

import voluptuous as vol
from homeassistant.components import websocket_api

from .analytics import (
    attach_canonical,
    canonical_energy,
    combine_daily_records,
    combine_interval_records,
    daily_coverage,
    derive_record_quality,
    heating_response_profile,
    interval_coverage,
    prefer_authoritative_daily,
    provisional_completed_day_from_hourly,
    replace_with_partial_day,
)
from .configuration import (
    equipment_from_config,
    equipment_temperature_mappings,
    temperatures_from_config,
)
from .const import CONF_CYCLE_HOURS, DOMAIN
from .checkpoint_replay import build_checkpoint_recorder_replay
from .daily_allocation_diagnostic import checkpoint_diagnostic, daily_allocation_diagnostic
from .electricity_recovery import prepare_recovery_day, summarize_provisional_evidence, add_recovered_presentation_metrics, recovered_heating_points, recovery_interval_diagnostics, daily_site_recovery_evidence, parse_site_reconstruction
from .evidence_export import build_evidence_export, build_increment_trace_export
from .live_mode_evidence import build_live_mode_evidence
from .forecast import MODEL_VERSION, CLIMATE_SCENARIO_C, daily_weather_forecast, measured_through_cutoff, period_forecasts, period_ranges
from .forecast_evolution import build_evolution
from .monthly import (
    build_rolling_month_report,
    monthly_metric_catalog,
    normalize_monthly_snapshot,
    normalize_ftc_monthly_totals,
    rolling_months,
)
from .periods import period_bounds, previous_day_same_local_cutoff
from .temperature_timeline import (
    build_timeline_intervals,
    hourly_axis_ticks,
    validate_timeline_dates,
)
from .thermal import (
    cumulative_intervals,
    normalize_manual_reading,
    ratio_of_sums,
    thermal_performance_points,
)
from .timeutils import local_day_bounds


def async_register_websocket(hass) -> None:
    websocket_api.async_register_command(hass, ws_overview)
    websocket_api.async_register_command(hass, ws_history)
    websocket_api.async_register_command(hass, ws_settings)
    websocket_api.async_register_command(hass, ws_refresh)
    websocket_api.async_register_command(hass, ws_csv)
    websocket_api.async_register_command(hass, ws_site_reconstruction_preview)
    websocket_api.async_register_command(hass, ws_site_reconstruction_save)
    websocket_api.async_register_command(hass, ws_site_reconstruction_load)
    websocket_api.async_register_command(hass, ws_site_reconstruction_remove)
    websocket_api.async_register_command(hass, ws_temperature_diagnostics)
    websocket_api.async_register_command(hass, ws_reprocess_temperature_history)
    websocket_api.async_register_command(hass, ws_temperature_backfill_preview)
    websocket_api.async_register_command(hass, ws_temperature_backfill_start)
    websocket_api.async_register_command(hass, ws_temperature_backfill_status)
    websocket_api.async_register_command(hass, ws_temperature_backfill_cancel)
    websocket_api.async_register_command(hass, ws_historical_energy_preview)
    websocket_api.async_register_command(hass, ws_ecodan_evidence_export)
    websocket_api.async_register_command(hass, ws_persisted_daily_allocation_export)
    websocket_api.async_register_command(hass, ws_checkpoint_recorder_replay)
    websocket_api.async_register_command(hass, ws_live_mode_evidence)
    websocket_api.async_register_command(hass, ws_ecodan_increment_trace_export)
    websocket_api.async_register_command(hass, ws_electricity_recovery_start)
    websocket_api.async_register_command(hass, ws_electricity_recovery_status)
    websocket_api.async_register_command(hass, ws_electricity_recovery_cancel)
    websocket_api.async_register_command(hass, ws_temperature_timeline)
    websocket_api.async_register_command(hass, ws_v02_report)
    websocket_api.async_register_command(hass, ws_thermal_readings)
    websocket_api.async_register_command(hass, ws_save_thermal_reading)
    websocket_api.async_register_command(hass, ws_delete_thermal_reading)
    websocket_api.async_register_command(hass, ws_backfill_thermal_readings)
    websocket_api.async_register_command(hass, ws_monthly_report)
    websocket_api.async_register_command(hass, ws_monthly_report_csv)
    websocket_api.async_register_command(hass, ws_energy_forecast)
    websocket_api.async_register_command(hass, ws_forecast_evolution)
    websocket_api.async_register_command(hass, ws_monthly_ecodan_snapshots)
    websocket_api.async_register_command(hass, ws_save_monthly_ecodan_snapshot)
    websocket_api.async_register_command(hass, ws_delete_monthly_ecodan_snapshot)


def _coordinator(hass):
    entries = hass.config_entries.async_entries(DOMAIN)
    if not entries:
        return None
    return hass.data.get(DOMAIN, {}).get(entries[0].entry_id)


async def async_generate_energy_forecast(hass, coordinator, now, kind="intraday_nowcast"):
    """Generate and persist a distinct baseline or nowcast using bounded inputs."""
    local_today = now.astimezone(ZoneInfo(coordinator.timezone)).date()
    entity = coordinator.config.get("weather_entity")
    pumps = [item for item in equipment_from_config(coordinator.config) if item.enabled and item.kind == 'heat_pump' and item.energy_entity]
    pump = pumps[0] if len(pumps) == 1 else None
    snapshots = await hass.async_add_executor_job(coordinator.database.recent_energy_forecasts)
    error = None
    try:
        if not entity:
            raise ValueError("No weather entity configured")
        state = hass.states.get(entity)
        if state is None or state.state in ("unavailable", "unknown"):
            raise ValueError("Weather entity is unavailable")
        unit = state.attributes.get("temperature_unit") or hass.config.units.temperature_unit
        if unit not in ("°C", "C", "celsius"):
            raise ValueError("Weather temperature unit is not Celsius")
        async def weather(resolution):
            try:
                response = await hass.services.async_call("weather", "get_forecasts", {"entity_id": entity, "type": resolution}, blocking=True, return_response=True)
                return (response or {}).get(entity, {}).get("forecast", [])
            except Exception:
                return []
        items = await weather("hourly")
        daily = await weather("daily")
        actual = None
        if kind == "intraday_nowcast":
            start, _ = local_day_bounds(local_today, coordinator.timezone)
            cutoff = now.astimezone(UTC).replace(minute=0, second=0, microsecond=0)
            if len(pumps) == 1 and cutoff > start:
                try:
                    hourly = await hass.async_add_executor_job(coordinator.database.hourly_range, start, cutoff)
                    actual = measured_through_cutoff(hourly, start, cutoff, pumps[0].equipment_id, pumps[0].energy_entity)
                    if actual and actual[1] != cutoff:
                        actual = None
                except Exception:
                    actual = None
        rows = daily_weather_forecast(items, local_today, coordinator.timezone, daily_items=daily, today_cutoff=actual[1] if actual else None)
        if kind == "intraday_nowcast":
            if actual:
                rows[0]['actual_ecodan_kwh'] = actual[0]
                rows[0]['actual_cutoff_utc'] = actual[1].isoformat()
                rows[0]['remaining_electricity_kwh'] = rows[0]['total_electricity_kwh']
                if rows[0]['total_electricity_kwh'] is not None:
                    rows[0]['total_electricity_kwh'] += actual[0]
            else:
                rows[0]['actual_ecodan_kwh'] = None
                rows[0]['total_electricity_kwh'] = None
                rows[0]['quality'] = 'unavailable_actual'
        if not any(row["quality"] == "provisional" for row in rows):
            raise ValueError("No complete hourly forecast day is available")
        if kind == 'daily_baseline' and rows[0]['total_electricity_kwh'] is None:
            raise ValueError("Today's full-day weather forecast is unavailable")
        parameters = {"heat_loss_kw_per_k": 0.26, "indoor_setpoint_c": 23.0, "gains_kw": 0.0, "flow_c": None, "fallback_heating_cop": 3.0, "dhw_thermal_kwh_per_day":12.0, "dhw_cop_may_september":3.8, "dhw_cop_other_months":3.0}
        fingerprint = hashlib.sha256(json.dumps({"date":local_today.isoformat(), "kind":kind, "weather_entity":entity, "equipment_id":pump.equipment_id if pump else None, "energy_entity":pump.energy_entity if pump else None, "rows":rows, "parameters":parameters}, sort_keys=True, allow_nan=False).encode()).hexdigest()
        result = {"issued_at":now.isoformat(), "issuance_date":local_today.isoformat(), "issuance_kind":kind, "model_version":MODEL_VERSION, "model_status":"provisional_uncalibrated", "weather_entity":entity, "equipment_id":pump.equipment_id if pump else None, "energy_entity":pump.energy_entity if pump else None, "timezone":coordinator.timezone, "parameters":parameters, "days":rows, "input_checksum":fingerprint, "stale":False,
                  "limitations":["Indoor setpoint and DHW demand and COP are provisional assumptions; measured flow unavailable", "No separate auxiliary allowance is added; fallback COP may not capture defrost or backup heater use", "Today's total requires contiguous validated meter data and weather after its cutoff", "Calibration and measured climate profiles are unavailable; period climate is an illustrative scenario"]}
        await hass.async_add_executor_job(coordinator.database.save_energy_forecast, result)
        snapshots = await hass.async_add_executor_job(coordinator.database.recent_energy_forecasts)
    except Exception as exc:
        error = str(exc) if isinstance(exc, ValueError) else "Weather forecast request failed"
        result = dict(snapshots[0]) if snapshots else {"days":daily_weather_forecast([], local_today, coordinator.timezone), "limitations":[]}
        result["stale"] = bool(snapshots)
        if snapshots:
            cached = {day["date"]: day for day in result.get("days", [])}
            result["days"] = [cached.get(day["date"], day) for day in daily_weather_forecast([], local_today, coordinator.timezone)]
    result["weather_error"] = error
    # Bounded cached read of stored daily evidence; no Recorder scan and no historical writes.
    try:
        earliest = period_ranges(local_today)['seasonal'][0][1].isoformat()
        cached = getattr(coordinator, '_forecast_period_history', None)
        if cached is None or cached[0] != local_today or (now-cached[1]).total_seconds() >= 3600:
            records = await hass.async_add_executor_job(coordinator.database.history_period, earliest, (local_today-timedelta(days=1)).isoformat())
            coordinator._forecast_period_history = (local_today, now, records)
        else:
            records = cached[2]
        period_days = result['days'] if not error else daily_weather_forecast([], local_today, coordinator.timezone)
        periods = period_forecasts(local_today, coordinator.timezone, period_days, records, pump.equipment_id if pump else None, pump.energy_entity if pump else None)
        result['periods'] = periods
        result['climate_scenario_c'] = CLIMATE_SCENARIO_C
        if not error:
            await hass.async_add_executor_job(coordinator.database.save_period_forecasts, now.isoformat(), MODEL_VERSION, periods, local_today.isoformat(), entity, pump.equipment_id if pump else None, pump.energy_entity if pump else None, coordinator.timezone)
        result['period_versions'] = await hass.async_add_executor_job(coordinator.database.period_forecast_versions, periods)
    except Exception:
        result['periods'] = None
        result['period_error'] = 'Period forecast or measured-history evidence unavailable'
    baselines = await hass.async_add_executor_job(coordinator.database.recent_energy_forecast_baselines) if hasattr(coordinator.database, 'recent_energy_forecast_baselines') else []
    result["baselines"] = [{"issued_at":item.get("issued_at"), "issuance_date":item.get("issuance_date"), "days":item.get("days", [])} for item in baselines]
    result["snapshots"] = [{"issued_at":item.get("issued_at"), "issuance_kind":item.get("issuance_kind"), "model_version":item.get("model_version"), "days":item.get("days", [])} for item in snapshots]
    return result


@websocket_api.websocket_command({vol.Required("type"): f"{DOMAIN}/energy_forecast"})
@websocket_api.async_response
async def ws_energy_forecast(hass, connection, msg):
    coordinator = _coordinator(hass)
    if coordinator is None:
        connection.send_error(msg["id"], "not_configured", "Integration is not configured")
        return
    result = await async_generate_energy_forecast(hass, coordinator, datetime.now(UTC))
    connection.send_result(msg["id"], result)


@websocket_api.websocket_command({vol.Required('type'): f'{DOMAIN}/forecast_evolution', vol.Required('target_date'): str,
                                  vol.Required('horizon'): vol.In(('monthly','seasonal','yearly')), vol.Required('period_start'): str})
@websocket_api.async_response
async def ws_forecast_evolution(hass, connection, msg):
    """Bounded, read-only snapshot and finalized meter comparison."""
    coordinator = _coordinator(hass)
    if coordinator is None:
        connection.send_error(msg['id'], 'not_configured', 'Integration is not configured')
        return
    now = datetime.now(UTC)
    today = now.astimezone(ZoneInfo(coordinator.timezone)).date()
    try:
        target_day = date.fromisoformat(msg['target_date'])
        if not today-timedelta(days=366) <= target_day <= today+timedelta(days=6):
            raise ValueError('Select a target date within the previous year or next six days')
        horizon = msg['horizon']
        period = next((p for p in period_ranges(today)[horizon] if p[1].isoformat() == msg['period_start']), None)
        if period is None:
            raise ValueError('Select an available period')
        _, start, end = period
        target = f'{horizon}:{start.isoformat()}:{end.isoformat()}'
        snapshot_start = min(today-timedelta(days=96), target_day-timedelta(days=6))
        snapshots = await hass.async_add_executor_job(coordinator.database.forecast_evolution_snapshots, snapshot_start.isoformat(), today.isoformat(), target)
        history_start = min(today-timedelta(days=96), target_day, start)
        records = await hass.async_add_executor_job(coordinator.database.history_period, history_start.isoformat(), (today-timedelta(days=1)).isoformat()) if history_start < today else []
        pumps = [item for item in equipment_from_config(coordinator.config) if item.enabled and item.kind == 'heat_pump' and item.energy_entity]
        pump = pumps[0] if len(pumps) == 1 else None
        current_actual = None
        if pump and start <= today <= end:
            day_start, _ = local_day_bounds(today, coordinator.timezone)
            cutoff = now.replace(minute=0, second=0, microsecond=0)
            if cutoff > day_start:
                hourly = await hass.async_add_executor_job(coordinator.database.hourly_range, day_start, cutoff)
                current_actual = measured_through_cutoff(hourly, day_start, cutoff, pump.equipment_id, pump.energy_entity)
                if current_actual and current_actual[1] != cutoff:
                    current_actual = None
        result = build_evolution(target_day, today, coordinator.timezone, pump.equipment_id if pump else None, pump.energy_entity if pump else None,
                                 records, snapshots, horizon, start, end, current_actual)
    except (ValueError, KeyError) as error:
        connection.send_error(msg['id'], 'invalid_evolution', str(error))
        return
    except Exception:
        connection.send_error(msg['id'], 'evolution_unavailable', 'Forecast history or measured evidence is unavailable')
        return
    connection.send_result(msg['id'], result)


@websocket_api.websocket_command({vol.Required("type"): f"{DOMAIN}/site_reconstruction_preview", vol.Required("csv"): str})
@websocket_api.require_admin
@websocket_api.async_response
async def ws_site_reconstruction_preview(hass, connection, msg):
    """Validate estimates in memory only; never write historical evidence."""
    coordinator = _coordinator(hass)
    if coordinator is None:
        connection.send_error(msg["id"], "not_configured", "Integration is not configured")
        return
    try:
        result = parse_site_reconstruction(msg["csv"], coordinator.timezone)
    except (ValueError, csv.Error) as error:
        connection.send_error(msg["id"], "invalid_reconstruction", str(error))
        return
    connection.send_result(msg["id"], result)


@websocket_api.websocket_command({vol.Required("type"): f"{DOMAIN}/site_reconstruction_save", vol.Required("csv_base64"): str})
@websocket_api.require_admin
@websocket_api.async_response
async def ws_site_reconstruction_save(hass, connection, msg):
    coordinator = _coordinator(hass)
    if coordinator is None:
        connection.send_error(msg["id"], "not_configured", "Integration is not configured")
        return
    try:
        encoded = msg["csv_base64"]
        if len(encoded) > 174764:
            raise ValueError("CSV exceeds the 128 KiB limit")
        raw = base64.b64decode(encoded, validate=True)
        if len(raw) > 131072:
            raise ValueError("CSV exceeds the 128 KiB limit")
        result = parse_site_reconstruction(raw.decode("utf-8-sig"), coordinator.timezone)
        if result["month"] != "2026-10":
            raise ValueError("Only the October 2026 reconstruction can be saved")
        result.update({"stored": True, "contract_version": 1, "csv_sha256": hashlib.sha256(raw).hexdigest(), "imported_at": datetime.now(UTC).isoformat(), "source_quality_limitations": ["source entity identities and mappings unverified", "counter endpoint timestamps unverified", "household intervals may not align", "historical estimates are provisional and non-additive"]})
        await hass.async_add_executor_job(coordinator.database.save_site_reconstruction, result)
    except (ValueError, UnicodeDecodeError, binascii.Error, csv.Error) as error:
        connection.send_error(msg["id"], "invalid_reconstruction", str(error))
        return
    connection.send_result(msg["id"], result)


@websocket_api.websocket_command({vol.Required("type"): f"{DOMAIN}/site_reconstruction_load"})
@websocket_api.async_response
async def ws_site_reconstruction_load(hass, connection, msg):
    coordinator = _coordinator(hass)
    if coordinator is None:
        connection.send_error(msg["id"], "not_configured", "Integration is not configured")
        return
    connection.send_result(msg["id"], await hass.async_add_executor_job(coordinator.database.load_site_reconstruction))


@websocket_api.websocket_command({vol.Required("type"): f"{DOMAIN}/site_reconstruction_remove"})
@websocket_api.require_admin
@websocket_api.async_response
async def ws_site_reconstruction_remove(hass, connection, msg):
    coordinator = _coordinator(hass)
    if coordinator is None:
        connection.send_error(msg["id"], "not_configured", "Integration is not configured")
        return
    connection.send_result(msg["id"], {"removed": await hass.async_add_executor_job(coordinator.database.remove_site_reconstruction)})


def _equipment(coordinator):
    return [
        {"equipment_id": item.equipment_id, "display_name": item.display_name,
         "kind": item.kind, "enabled": item.enabled}
        for item in equipment_from_config(coordinator.config)
    ]


def _temperatures(coordinator):
    explicit = temperatures_from_config(coordinator.config)
    seen = {(item.entity_id, item.role) for item in explicit}
    generated = [
        item for item in equipment_temperature_mappings(equipment_from_config(coordinator.config))
        if (item.entity_id, item.role) not in seen
    ]
    return explicit + generated


def _representative_temperature_source_ids(coordinator) -> list[str]:
    """Return only enabled, role-compatible sources that affect overall quality."""
    configured = {
        "indoor": coordinator.config.get("representative_indoor_source_id"),
        "outdoor": coordinator.config.get("representative_outdoor_source_id"),
    }
    sources = {item.source_id: item for item in _temperatures(coordinator)}
    return [
        source_id for role, source_id in configured.items()
        if source_id and source_id in sources and sources[source_id].enabled
        and sources[source_id].role == role
    ]


def _response_temperature_coverage_minimum(coordinator) -> float:
    return float(coordinator.config.get("response_temperature_coverage_minimum", 95))


def _local_calendar_dates(timezone: str, now: datetime | None = None):
    """Return HA-local Today and the immediately completed Yesterday."""
    today = (now or datetime.now(UTC)).astimezone(ZoneInfo(timezone)).date()
    return today, today - timedelta(days=1)


async def _site_recovery_overlay(hass, coordinator, start_date: str, end_date: str):
    """Read bounded recovery evidence separately from authoritative records."""
    reader = getattr(coordinator.database, "electricity_recovery_evidence_range", None)
    occupied_reader = getattr(coordinator.database, "electricity_occupied_sources", None)
    if not reader or not occupied_reader or not hasattr(coordinator, "_site_sources"):
        return {}, "unavailable"
    try:
        first, last = date.fromisoformat(start_date), date.fromisoformat(end_date)
        if last < first or (last-first).days >= 3660:
            return {}, "date_range_exceeds_3660_days"
        evidence = await hass.async_add_executor_job(lambda: reader(start_date, end_date, read_only=True))
        occupied = set(await hass.async_add_executor_job(occupied_reader, start_date, end_date))
        sources = {f"site.{key}": value for key, value in coordinator._site_sources().items() if value}
        return daily_site_recovery_evidence(evidence, occupied, sources, coordinator.timezone), "available"
    except Exception:
        return {}, "recovery_evidence_read_failed"


@websocket_api.websocket_command({
    vol.Required("type"): f"{DOMAIN}/temperature_timeline",
    vol.Required("start_date"): str,
    vol.Required("end_date"): str,
    vol.Required("resolution"): vol.In({"hourly", "daily"}),
    vol.Optional("analysis", default=False): bool,
    vol.Required("source_ids"): vol.All([str], vol.Length(min=1, max=8)),
})
@websocket_api.async_response
async def ws_temperature_timeline(hass, connection, msg):
    """Return bounded, persisted and explicitly gapped temperature history."""
    coordinator = _coordinator(hass)
    if coordinator is None:
        connection.send_error(msg["id"], "not_configured", "Integration is not configured")
        return
    resolution = msg["resolution"]
    try:
        if resolution == "hourly" and msg.get("analysis"):
            start_date, end_date = validate_timeline_dates(msg["start_date"], msg["end_date"], maximum_days=366)
        else:
            start_date, end_date = validate_timeline_dates(
                msg["start_date"], msg["end_date"],
                maximum_days=7 if resolution == "hourly" else 3660,
            )
    except ValueError as error:
        connection.send_error(msg["id"], "invalid_range", str(error))
        return
    configured = {
        item.source_id: item for item in _temperatures(coordinator) if item.enabled
    }
    requested_ids = list(dict.fromkeys(msg["source_ids"]))
    invalid_ids = [source_id for source_id in requested_ids if source_id not in configured]
    if invalid_ids:
        connection.send_error(
            msg["id"], "invalid_source",
            f"Sources are not configured and enabled: {', '.join(invalid_ids)}",
        )
        return

    timezone = coordinator.timezone
    start_utc, _ = local_day_bounds(start_date, timezone)
    _, requested_end_utc = local_day_bounds(end_date, timezone)
    now = datetime.now(UTC)
    completed_hour = now.replace(minute=0, second=0, microsecond=0)
    end_utc = min(requested_end_utc, completed_hour) if end_date >= now.astimezone(
        ZoneInfo(timezone)
    ).date() else requested_end_utc
    if end_utc < start_utc:
        end_utc = start_utc

    if resolution == "hourly":
        stored = await hass.async_add_executor_job(
            coordinator.database.hourly_range, start_utc, end_utc
        )
    else:
        stored = await hass.async_add_executor_job(
            coordinator.database.history_period,
            start_date.isoformat(), end_date.isoformat(),
        )
    intervals, available = build_timeline_intervals(
        resolution=resolution, start_date=start_date, end_date=end_date,
        timezone=timezone, range_end_utc=end_utc, stored=stored,
        source_ids=requested_ids,
    )
    connection.send_result(msg["id"], {
        "resolution": resolution, "timezone": timezone,
        "start_date": start_date.isoformat(), "end_date": end_date.isoformat(),
        "range_start_utc": start_utc.isoformat(), "range_end_utc": end_utc.isoformat(),
        "requested_range_end_utc": requested_end_utc.isoformat(),
        "partial": end_utc < requested_end_utc,
        "source_ids": requested_ids,
        "sources": [{"source_id": source_id,
                     "display_name": configured[source_id].display_name,
                     "entity_id": configured[source_id].entity_id,
                     "role": configured[source_id].role}
                    for source_id in requested_ids],
        "intervals": intervals, "expected_interval_count": len(intervals),
        "available_interval_count": available,
        "axis_ticks": (hourly_axis_ticks(start_utc, end_utc, timezone)
                       if resolution == "hourly" else []),
    })


def _v02_daily_curves(records, equipment, outdoor_source_id, floor_area_m2):
    points = []
    for record in records:
        energy = canonical_energy(record, equipment)
        temperature = (record.get("temperatures") or {}).get(outdoor_source_id, {})
        devices = energy.get("equipment") or []
        heat_pumps = []
        air_conditioners = []
        cooling_units = []
        for item in devices:
            allocation = (record.get("allocations") or {}).get(str(item.get("equipment_id"))) or {}
            categories = allocation.get("known_categories", allocation.get("categories")) or {}
            available = bool(item.get("known_available", item.get("available")))
            resolved = (bool(item.get("classification_complete"))
                        and item.get("quality") not in {"partial", "missing", "poor", "missing_counter", "unreconciled"}
                        and not float(categories.get("unknown") or 0)
                        and abs(float(allocation.get("residual_kwh") or 0)) < 0.000001)
            if item.get("kind") == "heat_pump":
                resolved = resolved and not float(item.get("known_assumed_heating_kwh") or 0) and not float(item.get("mode_estimated_kwh") or 0)
                value = sum(float(item.get(key) or 0) for key in (
                    "known_confirmed_heating_kwh", "known_assumed_heating_kwh", "known_estimated_hp_heating_kwh",
                ))
                heat_pumps.append({"equipment_id": item.get("equipment_id"),
                                   "display_name": item.get("display_name"),
                                   "electricity_kwh": value if available and (resolved or value > 0 or any(key in categories for key in ("heating", "confirmed_heating", "heating_assumed", "heating_estimated"))) else None,
                                   "quality": item.get("quality"), "coverage_percent": item.get("coverage_percent"),
                                   "classification_complete": item.get("classification_complete"),
                                   "heating_evidence_complete": resolved,
                                   "confirmed_kwh": item.get("known_confirmed_heating_kwh"),
                                   "assumed_kwh": item.get("known_assumed_heating_kwh"),
                                   "estimated_kwh": item.get("known_estimated_hp_heating_kwh")})
            elif item.get("kind") == "air_conditioner":
                heating = sum(float(item.get(key) or 0) for key in (
                    "known_confirmed_heating_kwh", "known_selected_heating_kwh",
                    "known_estimated_heating_kwh",
                ))
                cooling = sum(float(item.get(key) or 0) for key in (
                    "known_confirmed_cooling_kwh", "known_selected_cooling_kwh",
                    "known_estimated_cooling_kwh",
                ))
                air_conditioners.append({"equipment_id": item.get("equipment_id"),
                                         "display_name": item.get("display_name"),
                                         "electricity_kwh": heating if available and (resolved or heating > 0 or any(key in categories for key in ("heating", "heating_selected", "heating_estimated"))) else None,
                                         "quality": item.get("quality"), "coverage_percent": item.get("coverage_percent"),
                                         "classification_complete": item.get("classification_complete"),
                                         "heating_evidence_complete": resolved,
                                         "selected_kwh": item.get("known_selected_heating_kwh"),
                                         "estimated_kwh": item.get("known_estimated_heating_kwh")})
                cooling_units.append({"equipment_id": item.get("equipment_id"),
                                      "display_name": item.get("display_name"),
                                      "electricity_kwh": cooling if available and (resolved or cooling > 0 or any(key in categories for key in ("cooling", "cooling_selected", "cooling_estimated"))) else None,
                                      "quality": item.get("quality"), "coverage_percent": item.get("coverage_percent"),
                                      "classification_complete": resolved})
        heating_values = [item["electricity_kwh"] for item in heat_pumps + air_conditioners if item["electricity_kwh"] is not None]
        cooling_values = [item["electricity_kwh"] for item in cooling_units if item["electricity_kwh"] is not None]
        whole = sum(heating_values) if heating_values else None
        cooling = sum(cooling_values) if cooling_values else None
        finalized = energy.get("calendar_period_finalized") is True and record.get("provisional") is not True
        coverage = record.get("period_coverage") or record.get("interval_coverage") or {}
        dates = coverage.get("date_coverage") or {}
        cutoff_complete = finalized or bool(dates.get("complete_through_available_cutoff", coverage.get("complete", False)))
        complete = finalized and bool(energy.get("completeness", {}).get("space_heating")) and bool(devices) and all(bool(item.get("classification_complete")) for item in devices) and len(heating_values) == len(devices) and not float(energy.get("unknown_kwh") or 0)
        cooling_complete = finalized and bool(cooling_units) and all(bool(item.get("classification_complete")) for item in cooling_units) and len(cooling_values) == len(cooling_units)
        points.append({
            "local_date": record.get("local_date"),
            "calendar_period_finalized": finalized,
            "complete_through_cutoff": cutoff_complete,
            "cutoff_utc": record.get("period_end_utc"),
            "outdoor_mean_c": temperature.get("mean"),
            "outdoor_coverage_percent": temperature.get("coverage_percent"),
            "heat_pumps": heat_pumps, "air_conditioners": air_conditioners,
            "cooling_units": cooling_units,
            "whole_house_heating_kwh": whole if complete else None,
            "whole_house_heating_known_subtotal_kwh": whole,
            "normalized_heating_kwh_m2_day": (
                whole / float(floor_area_m2) if complete and whole is not None and floor_area_m2 else None
            ),
            "ac_cooling_kwh": cooling if cooling_complete else None,
            "ac_cooling_known_subtotal_kwh": cooling,
            "normalized_cooling_kwh_m2_day": (
                cooling / float(floor_area_m2) if cooling_complete and cooling is not None and floor_area_m2 else None
            ),
            "classification_complete": complete,
            "cooling_classification_complete": cooling_complete,
            "unknown_kwh": energy.get("unknown_kwh"),
            "heating_exclusion_reasons": [] if complete else ["incomplete_heating_classification"],
            "cooling_exclusion_reasons": [] if cooling_complete else ["incomplete_ac_cooling_classification"],
        })
    return points


def _outdoor_interval_evidence(intervals, hourly, source_id):
    result = {}
    for interval in intervals:
        start = datetime.fromisoformat(interval["start_utc"]).astimezone(UTC)
        end = datetime.fromisoformat(interval["end_utc"]).astimezone(UTC)
        weighted = valid = 0.0
        for record in hourly:
            row_start = datetime.fromisoformat(record["period_start_utc"]).astimezone(UTC)
            row_end = datetime.fromisoformat(record["period_end_utc"]).astimezone(UTC)
            if row_start < start or row_end > end:
                continue
            value = (record.get("temperatures") or {}).get(source_id, {})
            mean = value.get("mean")
            seconds = float(value.get("coverage_seconds") or 0)
            if mean is not None and seconds > 0:
                weighted += float(mean) * seconds
                valid += seconds
        expected = (end - start).total_seconds()
        coverage = valid / expected * 100 if expected else 0.0
        key = (interval["start_utc"], interval["end_utc"])
        result[key] = {
            "mean_c": weighted / valid if valid and coverage >= 95.0 else None,
            "coverage_percent": coverage,
            "response_eligible": coverage >= 95.0,
            "complete": coverage >= 100.0,
        }
    return result


@websocket_api.websocket_command({
    vol.Required("type"): f"{DOMAIN}/v02_report",
    vol.Required("start_date"): str, vol.Required("end_date"): str,
})
@websocket_api.async_response
async def ws_v02_report(hass, connection, msg):
    """Return four separated response datasets without fabricating COP."""
    coordinator = _coordinator(hass)
    if coordinator is None:
        connection.send_error(msg["id"], "not_configured", "Integration is not configured")
        return
    try:
        start, end = validate_timeline_dates(
            msg["start_date"], msg["end_date"], maximum_days=3660
        )
    except ValueError as error:
        connection.send_error(msg["id"], "invalid_range", str(error))
        return
    records = await hass.async_add_executor_job(
        coordinator.database.history_period, start.isoformat(), end.isoformat()
    )
    local_today = datetime.now(UTC).astimezone(ZoneInfo(coordinator.timezone)).date()
    local_yesterday = local_today - timedelta(days=1)
    if (start <= local_yesterday <= end and not any(
        str(item.get("local_date")) == local_yesterday.isoformat() and not item.get("temperature_only")
        for item in records
    )):
        provisional_yesterday = await _provisional_completed_day_snapshot(hass, coordinator, local_yesterday)
        records = prefer_authoritative_daily(records, provisional_yesterday)
    if start <= local_today <= end:
        partial_today, _hours, _coverage, _cutoff, _today = (
            await _current_day_snapshot(hass, coordinator)
        )
        records = replace_with_partial_day(records, partial_today)
    equipment = _equipment(coordinator)
    outdoor_source_id = coordinator.config.get("representative_outdoor_source_id")
    daily = _v02_daily_curves(
        records, equipment, outdoor_source_id, coordinator.config.get("floor_area_m2")
    )
    recovered = {"points": [], "excluded": []}
    evidence_reader = getattr(coordinator.database, "electricity_recovery_evidence_range", None)
    occupied_reader = getattr(coordinator.database, "electricity_occupied_sources", None)
    if evidence_reader and occupied_reader:
        evidence = await hass.async_add_executor_job(evidence_reader, start.isoformat(), end.isoformat())
        occupied = await hass.async_add_executor_job(occupied_reader, start.isoformat(), end.isoformat())
        outdoor_source = next((item for item in _temperatures(coordinator) if item.source_id == outdoor_source_id and item.enabled and item.role == "outdoor"), None)
        recovered = recovered_heating_points(evidence, occupied, records, equipment_from_config(coordinator.config), outdoor_source,
                                             coordinator.timezone, _response_temperature_coverage_minimum(coordinator))
        interval_reader = getattr(coordinator.database, "electricity_authoritative_interval_rows", None)
        if interval_reader:
            occupied_set = set(occupied)
            blocked_dates = sorted({item["local_date"] for item in [*evidence.get("records", []), *evidence.get("ambiguous", [])]
                                    if item.get("source_key", "").startswith("equipment.")
                                    and ((item.get("local_date"), item.get("source_key")) in occupied_set
                                         or (item.get("local_date"), "*") in occupied_set)})
            interval_rows = await hass.async_add_executor_job(interval_reader, start.isoformat(), end.isoformat(), blocked_dates) if blocked_dates else []
            recovered["interval_diagnostics"] = recovery_interval_diagnostics(evidence, occupied, interval_rows, coordinator.timezone)
    period_start, _ = local_day_bounds(start, coordinator.timezone)
    _, period_end = local_day_bounds(end, coordinator.timezone)
    readings = await hass.async_add_executor_job(
        coordinator.database.thermal_readings_period, period_start, period_end
    )
    candidate_intervals = [item for item in cumulative_intervals(readings)
                           if item["end_utc"] >= period_start.isoformat()
                           and item["start_utc"] <= period_end.isoformat()]
    intervals = [item for item in candidate_intervals
                 if item["start_utc"] >= period_start.isoformat()
                 and item["end_utc"] <= period_end.isoformat()]
    overlapping_evidence = [item for item in candidate_intervals if item not in intervals]
    hourly = []
    if intervals:
        interval_start = min(datetime.fromisoformat(item["start_utc"]) for item in intervals)
        interval_end = max(datetime.fromisoformat(item["end_utc"]) for item in intervals)
        hourly = await hass.async_add_executor_job(
            coordinator.database.hourly_range, interval_start, interval_end
        )
    outdoor = _outdoor_interval_evidence(intervals, hourly, outdoor_source_id)
    thermal_points = thermal_performance_points(
        intervals, hourly, equipment,
        {key: value["mean_c"] for key, value in outdoor.items()},
    )
    for point in thermal_points:
        point["outdoor_evidence"] = outdoor[(point["start_utc"], point["end_utc"])]
    def category_report(category):
        eligible = [point for point in thermal_points
                    if point.get(f"{category}_thermal_delta_kwh") is not None
                    and point.get(f"{category}_electricity_kwh") is not None
                    and point.get(f"{category}_quality") == "measured_exact_interval"]
        thermal_values = [point[f"{category}_thermal_delta_kwh"] for point in eligible]
        electricity_values = [point[f"{category}_electricity_kwh"] for point in eligible]
        return {"thermal_kwh": sum(thermal_values),
                "electricity_kwh": sum(electricity_values),
                "cop": ratio_of_sums(thermal_values, electricity_values),
                "matched_interval_count": len(eligible)}
    heating_report = category_report("heating")
    dhw_report = category_report("dhw")
    combined_report = {
        "thermal_kwh": heating_report["thermal_kwh"] + dhw_report["thermal_kwh"],
        "electricity_kwh": (
            heating_report["electricity_kwh"] + dhw_report["electricity_kwh"]
        ),
        "matched_interval_count": (
            heating_report["matched_interval_count"] + dhw_report["matched_interval_count"]
        ),
    }
    combined_report["cop"] = ratio_of_sums(
        [combined_report["thermal_kwh"]], [combined_report["electricity_kwh"]]
    )
    connection.send_result(msg["id"], {
        "timezone": coordinator.timezone, "floor_area_m2": coordinator.config.get("floor_area_m2"),
        "outdoor_source_id": outdoor_source_id,
        "whole_house_heating": daily, "ac_cooling": daily,
        "recovered_heating": recovered,
        "ecodan_space_heating": thermal_points, "ecodan_dhw": thermal_points,
        "ecodan_reports": {"heating": heating_report, "dhw": dhw_report,
                           "combined": combined_report},
        "overlapping_thermal_evidence": overlapping_evidence,
        "thermal_exact_interval_policy": "fully_contained_only",
        "cop_scope": "ecodan_only", "ac_cop_supported": False,
    })


@websocket_api.websocket_command({vol.Required("type"): f"{DOMAIN}/thermal_readings"})
@websocket_api.require_admin
@websocket_api.async_response
async def ws_thermal_readings(hass, connection, msg):
    coordinator = _coordinator(hass)
    if coordinator is None:
        connection.send_error(msg["id"], "not_configured", "Integration is not configured")
        return
    readings = await hass.async_add_executor_job(
        lambda: coordinator.database.thermal_readings(limit=500)
    )
    total = await hass.async_add_executor_job(coordinator.database.thermal_reading_count)
    connection.send_result(msg["id"], {"readings": readings,
                                        "intervals": cumulative_intervals(readings),
                                        "total": total, "limit": 500})


_OPTIONAL_COUNTER = vol.Any(None, str, int, float)


@websocket_api.websocket_command({
    vol.Required("type"): f"{DOMAIN}/save_thermal_reading",
    vol.Optional("reading_id"): int,
    vol.Required("ecodan_equipment_id"): str, vol.Required("meter_identity"): str,
    vol.Required("local_date"): str, vol.Required("local_time"): str,
    vol.Optional("fold"): vol.In([0, 1]),
    vol.Optional("heating_thermal_kwh"): _OPTIONAL_COUNTER,
    vol.Optional("dhw_thermal_kwh"): _OPTIONAL_COUNTER,
    vol.Optional("vendor_heating_electricity_kwh"): _OPTIONAL_COUNTER,
    vol.Optional("vendor_dhw_electricity_kwh"): _OPTIONAL_COUNTER,
    vol.Required("source_label"): str, vol.Optional("note"): str,
    vol.Optional("unit", default="kWh"): vol.In(["Wh", "kWh", "MWh"]),
})
@websocket_api.require_admin
@websocket_api.async_response
async def ws_save_thermal_reading(hass, connection, msg):
    coordinator = _coordinator(hass)
    if coordinator is None:
        connection.send_error(msg["id"], "not_configured", "Integration is not configured")
        return
    equipment = {item.equipment_id: item for item in equipment_from_config(coordinator.config)}
    selected = equipment.get(msg["ecodan_equipment_id"])
    if selected is None or selected.kind != "heat_pump":
        connection.send_error(msg["id"], "invalid_equipment", "Select a configured heat pump")
        return
    try:
        payload = normalize_manual_reading(msg, coordinator.timezone)
        result = await hass.async_add_executor_job(
            coordinator.database.save_thermal_reading, payload, msg.get("reading_id")
        )
    except (ValueError, KeyError) as error:
        connection.send_error(msg["id"], "invalid_reading", str(error))
        return
    connection.send_result(msg["id"], result)


@websocket_api.websocket_command({
    vol.Required("type"): f"{DOMAIN}/delete_thermal_reading",
    vol.Required("reading_id"): int,
})
@websocket_api.require_admin
@websocket_api.async_response
async def ws_delete_thermal_reading(hass, connection, msg):
    coordinator = _coordinator(hass)
    if coordinator is None:
        connection.send_error(msg["id"], "not_configured", "Integration is not configured")
        return
    deleted = await hass.async_add_executor_job(
        coordinator.database.delete_thermal_reading, msg["reading_id"]
    )
    if not deleted:
        connection.send_error(msg["id"], "not_found", "Thermal reading was not found")
        return
    connection.send_result(msg["id"], {"deleted": True})


@websocket_api.websocket_command({
    vol.Required("type"): f"{DOMAIN}/backfill_thermal_readings",
    vol.Required("start_date"): str, vol.Required("end_date"): str,
})
@websocket_api.require_admin
@websocket_api.async_response
async def ws_backfill_thermal_readings(hass, connection, msg):
    coordinator = _coordinator(hass)
    if coordinator is None:
        connection.send_error(msg["id"], "not_configured", "Integration is not configured")
        return
    try:
        start, end = validate_timeline_dates(
            msg["start_date"], msg["end_date"], maximum_days=366
        )
        result = await coordinator.async_backfill_thermal_counters(start, end)
    except ValueError as error:
        connection.send_error(msg["id"], "invalid_range", str(error))
        return
    connection.send_result(msg["id"], result)


async def _monthly_report_payload(hass, coordinator, end_month: str, count: int = 13):
    """Load one bounded SQLite window for the rolling monthly report."""
    months = rolling_months(end_month, count)
    start_date = f"{months[0]}-01"
    end_year, end_number = (int(part) for part in months[-1].split("-"))
    if end_number == 12:
        next_month = datetime(end_year + 1, 1, 1).date()
    else:
        next_month = datetime(end_year, end_number + 1, 1).date()
    end_date = (next_month - timedelta(days=1)).isoformat()
    records = await hass.async_add_executor_job(
        coordinator.database.history_period, start_date, end_date
    )
    local_today, local_yesterday = _local_calendar_dates(coordinator.timezone)
    if start_date <= local_yesterday.isoformat() <= end_date and not any(
        str(item.get("local_date")) == local_yesterday.isoformat() and not item.get("temperature_only") for item in records
    ):
        provisional = await _provisional_completed_day_snapshot(
            hass, coordinator, local_yesterday
        )
        if provisional is not None:
            records = prefer_authoritative_daily(records, provisional)
    if start_date <= local_today.isoformat() <= end_date:
        partial_today, _hours, _coverage, _cutoff, _today = await _current_day_snapshot(
            hass, coordinator
        )
        records = replace_with_partial_day(
            records, partial_today, local_date=local_today.isoformat()
        )
    snapshots = await hass.async_add_executor_job(
        lambda: coordinator.database.monthly_ecodan_snapshots(
            start_month=months[0], end_month=months[-1]
        )
    )
    hourly_records = []
    for month in months:
        candidates = [item for item in snapshots if item.get("report_month") == month and item.get("cutoff_certainty") == "exact" and item.get("cutoff_utc")]
        if not candidates:
            continue
        start, _ = local_day_bounds(date.fromisoformat(f"{month}-01"), coordinator.timezone)
        end = max(datetime.fromisoformat(item["cutoff_utc"]) for item in candidates)
        if end > start and (end - start).total_seconds() % 3600 == 0:
            hourly_records.extend(await hass.async_add_executor_job(coordinator.database.hourly_range, start, end))
    report = build_rolling_month_report(
        daily_records=records, snapshots=snapshots, equipment=_equipment(coordinator),
        timezone=coordinator.timezone, end_month=end_month, count=count,
        floor_area_m2=coordinator.config.get("floor_area_m2"),
        hourly_records=hourly_records,
    )
    evidence_reader = getattr(coordinator.database, "electricity_recovery_evidence_range", None)
    dates_reader = getattr(coordinator.database, "electricity_occupied_sources", None)
    if evidence_reader and dates_reader:
        recovered = await hass.async_add_executor_job(evidence_reader, start_date, end_date)
        occupied = set(await hass.async_add_executor_job(dates_reader, start_date, end_date))
        sources = {f"equipment.{item.equipment_id}": item.energy_entity for item in equipment_from_config(coordinator.config) if item.enabled and item.energy_entity}
        if hasattr(coordinator, "_site_sources"):
            sources.update({f"site.{key}": value for key, value in coordinator._site_sources().items() if value})
        site_checked = daily_site_recovery_evidence(recovered, occupied, sources, coordinator.timezone)
        safe_records = [item for item in recovered.get("records", [])
                        if not str(item.get("source_key", "")).startswith("site.")
                        or site_checked.get(item.get("local_date"), {}).get(str(item.get("source_key", "")).removeprefix("site."), {}).get("status") in {"provisional_partial", "overlapping_reference"}]
        non_site_ambiguous = [item for item in recovered.get("ambiguous", []) if not str(item.get("source_key", "")).startswith("site.")]
        report["provisional_recovered"] = summarize_provisional_evidence({**recovered, "records": safe_records, "ambiguous": non_site_ambiguous}, occupied, sources)
        report["provisional_recovered"]["skipped"].extend(
            {"local_date": day, "source_key": f"site.{key}", "reason": item.get("reason", "invalid_evidence")}
            for day, entries in site_checked.items() for key, item in entries.items() if item.get("status") == "excluded"
        )
        add_recovered_presentation_metrics(report, report["provisional_recovered"], _equipment(coordinator))
    return report


@websocket_api.websocket_command({
    vol.Required("type"): f"{DOMAIN}/monthly_report",
    vol.Required("end_month"): str,
    vol.Optional("count", default=13): vol.All(vol.Coerce(int), vol.Range(min=1, max=24)),
})
@websocket_api.async_response
async def ws_monthly_report(hass, connection, msg):
    coordinator = _coordinator(hass)
    if coordinator is None:
        connection.send_error(msg["id"], "not_configured", "Integration is not configured")
        return
    try:
        result = await _monthly_report_payload(
            hass, coordinator, msg["end_month"], msg["count"]
        )
    except ValueError as error:
        connection.send_error(msg["id"], "invalid_month", str(error))
        return
    connection.send_result(msg["id"], result)


@websocket_api.websocket_command({
    vol.Required("type"): f"{DOMAIN}/monthly_report_csv",
    vol.Required("end_month"): str,
    vol.Optional("count", default=13): vol.All(vol.Coerce(int), vol.Range(min=1, max=24)),
    vol.Required("metric_ids"): vol.All([str], vol.Length(min=1)),
})
@websocket_api.async_response
async def ws_monthly_report_csv(hass, connection, msg):
    coordinator = _coordinator(hass)
    if coordinator is None:
        connection.send_error(msg["id"], "not_configured", "Integration is not configured")
        return
    allowed = {item["id"] for item in monthly_metric_catalog(_equipment(coordinator))}
    if len(msg["metric_ids"]) > len(allowed):
        connection.send_error(msg["id"], "invalid_metric", "Too many metric IDs for the current catalog")
        return
    metrics = list(dict.fromkeys(msg["metric_ids"]))
    invalid = [item for item in metrics if item not in allowed]
    if invalid:
        connection.send_error(msg["id"], "invalid_metric", ", ".join(invalid))
        return
    try:
        report = await _monthly_report_payload(
            hass, coordinator, msg["end_month"], msg["count"]
        )
    except ValueError as error:
        connection.send_error(msg["id"], "invalid_month", str(error))
        return
    output = io.StringIO()
    fields = [
        "month", *metrics, "quality", "primary_cop_quality", "snapshot_status",
        "snapshot_cutoff_utc", "energy_period_end_utc", "cutoff_match", "vendor_snapshot_provenance",
    ]
    recovered_metrics = [metric for metric in metrics if metric.startswith("recovered_")]
    fields.extend(f"{metric}_evidence" for metric in recovered_metrics)
    if recovered_metrics:
        fields.append("recovered_excluded")
    writer = csv.DictWriter(output, fieldnames=fields)
    units = {item["id"]: item["unit"] for item in report["metric_catalog"]}
    writer.writerow({field: f"{field} ({units[field]})" if field in units else field for field in fields})
    for row in report["rows"]:
        csv_row = {field: row.get(field) for field in fields}
        csv_row["vendor_snapshot_provenance"] = json.dumps(row.get("vendor_snapshot_provenance", []), ensure_ascii=False)
        for metric in recovered_metrics:
            csv_row[f"{metric}_evidence"] = json.dumps(row.get("recovered_metric_evidence", {}).get(metric, []), ensure_ascii=False)
        if recovered_metrics:
            csv_row["recovered_excluded"] = json.dumps(row.get("recovered_excluded", []), ensure_ascii=False)
        writer.writerow(csv_row)
    connection.send_result(msg["id"], {
        "filename": f"home-energy-intelligence-monthly-{msg['end_month']}.csv",
        "csv": output.getvalue(), "row_count": len(report["rows"]),
        "metric_ids": metrics,
    })


@websocket_api.websocket_command({
    vol.Required("type"): f"{DOMAIN}/monthly_ecodan_snapshots",
    vol.Optional("start_month"): str, vol.Optional("end_month"): str,
})
@websocket_api.require_admin
@websocket_api.async_response
async def ws_monthly_ecodan_snapshots(hass, connection, msg):
    coordinator = _coordinator(hass)
    if coordinator is None:
        connection.send_error(msg["id"], "not_configured", "Integration is not configured")
        return
    rows = await hass.async_add_executor_job(
        lambda: coordinator.database.monthly_ecodan_snapshots(
            start_month=msg.get("start_month"), end_month=msg.get("end_month")
        )
    )
    if any(row.get("source_reference") == "vendor_monthly_manual" for row in rows):
        readings = await hass.async_add_executor_job(lambda: coordinator.database.thermal_readings(limit=5000))
        for row in rows:
            if row.get("source_reference") != "vendor_monthly_manual":
                continue
            month_start = date.fromisoformat(row["report_month"] + "-01")
            row["period_start_utc"] = local_day_bounds(month_start, row["timezone"])[0].isoformat()
            row["period_end_utc"] = row["cutoff_utc"]
            row["evidence_provenance"] = "vendor_monthly_manual"
            row["possible_cumulative_duplicates"] = [item["id"] for item in readings
                if item.get("ecodan_equipment_id") == row.get("ecodan_equipment_id")
                and str(item.get("local_date", "")).startswith(row["report_month"])
                and row.get("heating_thermal_kwh") is not None and row.get("dhw_thermal_kwh") is not None
                and item.get("heating_thermal_kwh") == row["heating_thermal_kwh"]
                and item.get("dhw_thermal_kwh") == row["dhw_thermal_kwh"]]
    connection.send_result(msg["id"], {"snapshots": rows, "total": len(rows)})


@websocket_api.websocket_command({
    vol.Required("type"): f"{DOMAIN}/save_monthly_ecodan_snapshot",
    vol.Optional("snapshot_id"): int,
    vol.Optional("entry_kind"): vol.In(["vendor_monthly_manual"]),
    vol.Required("ecodan_equipment_id"): str,
    vol.Optional("meter_identity", default="monthly_report"): str,
    vol.Required("report_month"): str,
    vol.Required("cutoff_local_date"): str,
    vol.Optional("cutoff_local_time"): str,
    vol.Optional("cutoff_certainty"): vol.In(["exact", "day_only", "unknown"]),
    vol.Optional("fold"): vol.In([0, 1]),
    vol.Optional("entry_local_date"): str,
    vol.Optional("entry_local_time"): str,
    vol.Optional("status", default="partial"): vol.In(["partial", "final"]),
    vol.Optional("heating_thermal_kwh"): _OPTIONAL_COUNTER,
    vol.Optional("dhw_thermal_kwh"): _OPTIONAL_COUNTER,
    vol.Optional("vendor_heating_electricity_kwh"): _OPTIONAL_COUNTER,
    vol.Optional("vendor_dhw_electricity_kwh"): _OPTIONAL_COUNTER,
    vol.Optional("vendor_combined_electricity_kwh"): _OPTIONAL_COUNTER,
    vol.Optional("vendor_combined_thermal_kwh"): _OPTIONAL_COUNTER,
    vol.Required("source_label"): str,
    vol.Optional("source_reference"): str,
    vol.Optional("note"): str,
    vol.Optional("unit", default="kWh"): vol.In(["Wh", "kWh", "MWh"]),
})
@websocket_api.require_admin
@websocket_api.async_response
async def ws_save_monthly_ecodan_snapshot(hass, connection, msg):
    coordinator = _coordinator(hass)
    if coordinator is None:
        connection.send_error(msg["id"], "not_configured", "Integration is not configured")
        return
    equipment = {item.equipment_id: item for item in equipment_from_config(coordinator.config)}
    selected = equipment.get(msg["ecodan_equipment_id"])
    if selected is None or selected.kind != "heat_pump":
        connection.send_error(msg["id"], "invalid_equipment", "Select a configured heat pump")
        return
    try:
        payload = (normalize_ftc_monthly_totals(msg, coordinator.timezone, selected.commissioning_date)
                   if msg.get("entry_kind") == "vendor_monthly_manual"
                   else normalize_monthly_snapshot(msg, coordinator.timezone))
        result = await hass.async_add_executor_job(
            coordinator.database.save_monthly_ecodan_snapshot,
            payload, msg.get("snapshot_id"),
        )
    except (ValueError, KeyError) as error:
        connection.send_error(msg["id"], "invalid_snapshot", str(error))
        return
    if msg.get("entry_kind") == "vendor_monthly_manual":
        readings = await hass.async_add_executor_job(
            lambda: coordinator.database.thermal_readings(ecodan_equipment_id=selected.equipment_id, limit=5000))
        matches = [row for row in readings if str(row.get("local_date", "")).startswith(payload["report_month"])
                   and payload.get("heating_thermal_kwh") is not None and payload.get("dhw_thermal_kwh") is not None
                   and row.get("heating_thermal_kwh") == payload["heating_thermal_kwh"]
                   and row.get("dhw_thermal_kwh") == payload["dhw_thermal_kwh"]]
        result["possible_cumulative_duplicates"] = [{"id": row["id"], "local_date": row["local_date"],
                                                     "local_time": row["local_time"]} for row in matches]
    connection.send_result(msg["id"], result)


@websocket_api.websocket_command({
    vol.Required("type"): f"{DOMAIN}/delete_monthly_ecodan_snapshot",
    vol.Required("snapshot_id"): int,
})
@websocket_api.require_admin
@websocket_api.async_response
async def ws_delete_monthly_ecodan_snapshot(hass, connection, msg):
    coordinator = _coordinator(hass)
    if coordinator is None:
        connection.send_error(msg["id"], "not_configured", "Integration is not configured")
        return
    deleted = await hass.async_add_executor_job(
        coordinator.database.delete_monthly_ecodan_snapshot, msg["snapshot_id"]
    )
    if not deleted:
        connection.send_error(msg["id"], "not_found", "Monthly snapshot was not found")
        return
    connection.send_result(msg["id"], {"deleted": True})


async def _current_day_snapshot(
    hass, coordinator, cutoff: datetime | None = None, *, now: datetime | None = None,
):
    """Build today's non-persisted partial exclusively from completed hourly rows."""
    now = (now or datetime.now(UTC)).astimezone(UTC)
    completed_cutoff = now.replace(minute=0, second=0, microsecond=0)
    cutoff = min(cutoff or completed_cutoff, completed_cutoff)
    zone = ZoneInfo(coordinator.timezone)
    today = now.astimezone(zone).date()
    today_start, _ = local_day_bounds(today, coordinator.timezone)
    if cutoff < today_start:
        raise ValueError("cutoff is outside the current Home Assistant local day")
    stored_hours = await hass.async_add_executor_job(
        coordinator.database.hourly_range, today_start, cutoff
    )
    energy_hours = [item for item in stored_hours if not item.get("temperature_only")]
    temperature_hours = await hass.async_add_executor_job(
        coordinator.database.temperature_history_range,
        "hourly", today_start, cutoff,
    )
    coverage = interval_coverage(energy_hours, today_start, cutoff)
    current = combine_interval_records(
        energy_hours, expected_start=today_start, expected_end=cutoff
    )
    temperature_current = combine_interval_records(
        temperature_hours, expected_start=today_start, expected_end=cutoff
    ) if temperature_hours else None
    if current is None and temperature_current is not None:
        current = {
            **temperature_current,
            "household_kwh": None, "pv_kwh": None, "import_kwh": None,
            "export_kwh": None, "non_hvac_kwh": None, "allocations": {},
            "interval_coverage": coverage, "temperature_only": True,
        }
    elif current is not None and temperature_current is not None:
        for source_id, summary in temperature_current.get("temperatures", {}).items():
            existing = current.setdefault("temperatures", {}).get(source_id)
            if not isinstance(existing, dict) or float(
                summary.get("coverage_seconds", 0) or 0
            ) > float(existing.get("coverage_seconds", 0) or 0):
                current["temperatures"][source_id] = summary
    hours_by_start = {item["period_start_utc"]: item for item in stored_hours}
    for item in temperature_hours:
        existing = hours_by_start.get(item["period_start_utc"])
        if existing is None:
            hours_by_start[item["period_start_utc"]] = item
        else:
            existing.setdefault("temperatures", {}).update(item.get("temperatures", {}))
    display_hours = sorted(hours_by_start.values(), key=lambda item: item["period_start_utc"])
    if current is not None:
        current.update({"partial": True, "finalized": False})
    return current, display_hours, coverage, cutoff, today


async def _provisional_completed_day_snapshot(hass, coordinator, day):
    """Return a completed local day from persisted hours without writing daily history."""
    start, end = local_day_bounds(day, coordinator.timezone)
    rows = await hass.async_add_executor_job(
        coordinator.database.hourly_range, start, end
    )
    return provisional_completed_day_from_hourly(
        rows, start, end, local_date=day.isoformat(), timezone=coordinator.timezone,
    )


@websocket_api.websocket_command({vol.Required("type"): f"{DOMAIN}/overview"})
@websocket_api.async_response
async def ws_overview(hass, connection, msg):
    coordinator = _coordinator(hass)
    if coordinator is None:
        connection.send_result(msg["id"], {"configured": False, "latest": None, "equipment": []})
        return
    equipment = _equipment(coordinator)
    current, today_hours, today_coverage, cutoff, today = await _current_day_snapshot(
        hass, coordinator
    )
    yesterday = today - timedelta(days=1)
    yesterday_start, comparison_end = previous_day_same_local_cutoff(
        cutoff, coordinator.timezone
    )
    comparison_hours = await hass.async_add_executor_job(
        coordinator.database.hourly_range, yesterday_start, comparison_end
    )
    comparison_coverage = interval_coverage(comparison_hours, yesterday_start, comparison_end)
    comparison = combine_interval_records(
        comparison_hours, expected_start=yesterday_start, expected_end=comparison_end
    )
    if comparison is not None:
        comparison.update({"partial": True, "finalized": False})
    yesterday_full = await hass.async_add_executor_job(
        coordinator.database.daily, yesterday.isoformat()
    )
    if yesterday_full is None or yesterday_full.get("temperature_only"):
        provisional = await _provisional_completed_day_snapshot(
            hass, coordinator, yesterday
        )
        if provisional is not None:
            yesterday_full = prefer_authoritative_daily(
                [yesterday_full] if yesterday_full else [], provisional
            )[0]
    required_temperature_ids = _representative_temperature_source_ids(coordinator)
    if yesterday_full:
        yesterday_full = derive_record_quality(
            yesterday_full,
            equipment_ids=[item["equipment_id"] for item in equipment if item["enabled"]],
            temperature_source_ids=required_temperature_ids,
            timezone=coordinator.timezone,
            response_temperature_coverage_minimum=(
                _response_temperature_coverage_minimum(coordinator)
            ),
        )
    latest_hour_end = today_hours[-1]["period_end_utc"] if today_hours else None
    temperatures = [
        {
            "source_id": item.source_id,
            "display_name": item.display_name,
            "role": item.role,
            "enabled": item.enabled,
            "entity_id": item.entity_id,
            "attribute": item.attribute,
        }
        for item in _temperatures(coordinator)
    ]
    current_temperatures = (current or {}).get("temperatures", {})
    temperature_pipeline = []
    for item in _temperatures(coordinator):
        state = hass.states.get(item.entity_id)
        summary = current_temperatures.get(item.source_id)
        if not item.enabled:
            stage = "disabled"
        elif state is None:
            stage = "live_entity_unavailable"
        elif not today_hours:
            stage = "hourly_processing_missing"
        elif not isinstance(summary, dict):
            stage = "temperature_summary_not_persisted"
        elif summary.get("mean") is None:
            stage = "temperature_rejected_or_uncovered"
        else:
            stage = "available"
        temperature_pipeline.append({
            "source_id": item.source_id, "entity_id": item.entity_id,
            "configured": True, "enabled": item.enabled, "attribute": item.attribute,
            "pipeline_stage": stage,
            "live_state": ((state.attributes.get(item.attribute) if item.attribute else state.state)
                           if state is not None else None),
            "live_last_updated": state.last_updated.isoformat() if state is not None else None,
            "live_unit": ((state.attributes.get("unit_of_measurement")
                           or state.attributes.get("temperature_unit"))
                          if state is not None else None),
            "persisted_hourly_summaries": sum(
                1 for row in today_hours
                if isinstance(row.get("temperatures", {}).get(item.source_id), dict)
            ),
            "latest_quality": summary.get("quality") if isinstance(summary, dict) else None,
            "latest_coverage_percent": (
                summary.get("coverage_percent") if isinstance(summary, dict) else None
            ),
            "rejected_samples": (
                summary.get("rejections", []) if isinstance(summary, dict) else []
            ),
        })
    connection.send_result(msg["id"], {
        "configured": True,
        "latest": attach_canonical(current, equipment) if current else None,
        "today": attach_canonical(current, equipment) if current else None,
        "yesterday_same_cutoff": (attach_canonical(comparison, equipment)
                                   if comparison else None),
        "yesterday_full": (attach_canonical(yesterday_full, equipment)
                           if yesterday_full else None),
        "cutoff_utc": cutoff.isoformat(),
        "cutoff_local": cutoff.astimezone(ZoneInfo(coordinator.timezone)).isoformat(),
        "timezone": coordinator.timezone, "latest_hour_end_utc": latest_hour_end,
        "partial": True, "stale": not today_coverage["complete"],
        "today_interval_coverage": today_coverage,
        "yesterday_interval_coverage": comparison_coverage,
        "energy_season_start_month": int(coordinator.config.get("energy_season_start_month", 7)),
        "energy_season_start_day": int(coordinator.config.get("energy_season_start_day", 1)),
        "floor_area_m2": coordinator.config.get("floor_area_m2"),
        "equipment": equipment,
        "temperature_sources": temperatures,
        "representative_indoor_source_id": coordinator.config.get(
            "representative_indoor_source_id"
        ),
        "representative_outdoor_source_id": coordinator.config.get(
            "representative_outdoor_source_id"
        ),
        "temperature_timeline": [
            {"start": row["period_start_utc"], "end": row["period_end_utc"],
             "temperatures": row.get("temperatures", {})}
            for row in today_hours
        ],
        "temperature_pipeline": temperature_pipeline,
    })


@websocket_api.websocket_command({
    vol.Required("type"): f"{DOMAIN}/history",
    vol.Optional("limit", default=90): vol.All(vol.Coerce(int), vol.Range(min=1, max=3660)),
    vol.Optional("before"): str,
    vol.Optional("start_date"): str,
    vol.Optional("end_date"): str,
    vol.Optional("preset"): str,
    vol.Optional("older_month"): str,
    vol.Optional("cutoff_utc"): str,
    vol.Optional("offset", default=0): vol.All(vol.Coerce(int), vol.Range(min=0)),
})
@websocket_api.async_response
async def ws_history(hass, connection, msg):
    coordinator = _coordinator(hass)
    if coordinator is None:
        connection.send_result(msg["id"], {"records": []})
        return
    equipment = _equipment(coordinator)
    equipment_ids = [item["equipment_id"] for item in equipment if item["enabled"]]
    start_date, end_date = msg.get("start_date"), msg.get("end_date")
    selected_label = None
    if preset := msg.get("preset"):
        try:
            local_today = datetime.now(UTC).astimezone(ZoneInfo(coordinator.timezone)).date()
            start, end, selected_label = period_bounds(
                preset, local_today,
                season_month=int(coordinator.config.get("energy_season_start_month", 7)),
                season_day=int(coordinator.config.get("energy_season_start_day", 1)),
                older_month=msg.get("older_month"), custom_start=start_date, custom_end=end_date,
            )
            start_date, end_date = start.isoformat(), end.isoformat()
        except ValueError as error:
            connection.send_error(msg["id"], "invalid_period", str(error))
            return
    partial_today = None
    local_today, _local_yesterday = _local_calendar_dates(coordinator.timezone)
    if start_date and end_date and start_date <= local_today.isoformat() <= end_date:
        requested_cutoff = None
        if msg.get("cutoff_utc"):
            try:
                requested_cutoff = datetime.fromisoformat(msg["cutoff_utc"])
                if requested_cutoff.tzinfo is None:
                    raise ValueError("cutoff must include a timezone")
                requested_cutoff = requested_cutoff.astimezone(UTC)
            except ValueError as error:
                connection.send_error(msg["id"], "invalid_cutoff", str(error))
                return
        try:
            partial_today, _hours, _coverage, history_cutoff, _today = (
                await _current_day_snapshot(hass, coordinator, requested_cutoff)
            )
        except ValueError as error:
            connection.send_error(msg["id"], "invalid_cutoff", str(error))
            return
    else:
        history_cutoff = None

    site_recovery, site_recovery_status = {}, "unavailable"
    if start_date and end_date:
        stored_records = await hass.async_add_executor_job(
            coordinator.database.history_period, start_date, end_date
        )
        local_yesterday = _local_yesterday
        yesterday_key = local_yesterday.isoformat()
        if (
            start_date <= yesterday_key <= end_date
            and not any(str(item.get("local_date")) == yesterday_key and not item.get("temperature_only") for item in stored_records)
        ):
            provisional_yesterday = await _provisional_completed_day_snapshot(
                hass, coordinator, local_yesterday
            )
            stored_records = prefer_authoritative_daily(
                stored_records, provisional_yesterday
            )
        period_records = replace_with_partial_day(
            stored_records, partial_today,
            local_date=local_today.isoformat()
            if start_date <= local_today.isoformat() <= end_date else None,
        )
        site_recovery, site_recovery_status = await _site_recovery_overlay(hass, coordinator, start_date, end_date)
        display_records = list(period_records)
        present_dates = {item.get("local_date") for item in display_records}
        display_records.extend({"local_date": day, "quality": "missing", "partial": True,
                                "finalized": False, "temperature_only": True, "recovery_only": True}
                               for day in site_recovery if day not in present_dates)
        display_records.sort(key=lambda item: item["local_date"])
        total = len(display_records)
        records = list(reversed(display_records))[msg["offset"]:msg["offset"] + msg["limit"]]
    elif start_date or end_date or msg.get("offset"):
        records, total = await hass.async_add_executor_job(
            lambda: coordinator.database.history_range(
                start_date=start_date, end_date=end_date,
                limit=msg["limit"], offset=msg["offset"],
            )
        )
    else:
        records = await hass.async_add_executor_job(
            lambda: coordinator.database.history(limit=msg["limit"], before=msg.get("before"))
        )
        total = len(records)
    if records and not (start_date and end_date):
        days = [item["local_date"] for item in records]
        site_recovery, site_recovery_status = await _site_recovery_overlay(hass, coordinator, min(days), max(days))
    temperature_source_ids = [item.source_id for item in _temperatures(coordinator) if item.enabled]
    required_temperature_ids = _representative_temperature_source_ids(coordinator)
    if start_date and end_date:
        combined = combine_daily_records(
            period_records, start_date, end_date,
            temperature_source_ids=temperature_source_ids,
            required_temperature_source_ids=required_temperature_ids,
            equipment_ids=equipment_ids, timezone=coordinator.timezone,
            response_temperature_coverage_minimum=(
                _response_temperature_coverage_minimum(coordinator)
            ),
        )
        selected_coverage = daily_coverage(
            period_records, start_date, end_date,
            equipment_ids=equipment_ids,
            temperature_source_ids=required_temperature_ids,
            timezone=coordinator.timezone,
            response_temperature_coverage_minimum=(
                _response_temperature_coverage_minimum(coordinator)
            ),
        )
        if combined:
            selected_coverage = combined["period_coverage"]
    elif records:
        period_records = records
        page_dates = [item["local_date"] for item in records]
        combined = combine_daily_records(
            records, min(page_dates), max(page_dates),
            temperature_source_ids=temperature_source_ids,
            required_temperature_source_ids=required_temperature_ids,
            equipment_ids=equipment_ids, timezone=coordinator.timezone,
            response_temperature_coverage_minimum=(
                _response_temperature_coverage_minimum(coordinator)
            ),
        )
        selected_coverage = combined["period_coverage"] if combined else None
    else:
        period_records = []
        combined = None
        selected_coverage = None
    representative_outdoor_id = coordinator.config.get(
        "representative_outdoor_source_id"
    )
    representative_outdoor = next((
        item for item in _temperatures(coordinator)
        if item.source_id == representative_outdoor_id
    ), None)
    response_profile = heating_response_profile(
        period_records, equipment,
        outdoor_source_id=representative_outdoor_id,
        outdoor_source_is_measured_air=bool(
            representative_outdoor and representative_outdoor.enabled
            and representative_outdoor.role == "outdoor"
        ),
        floor_area_m2=coordinator.config.get("floor_area_m2"),
        minimum_temperature_coverage=_response_temperature_coverage_minimum(coordinator),
    )
    connection.send_result(msg["id"], {
        "records": [{**attach_canonical(derive_record_quality(
            record, equipment_ids=equipment_ids,
            temperature_source_ids=required_temperature_ids,
            timezone=coordinator.timezone,
            response_temperature_coverage_minimum=(
                _response_temperature_coverage_minimum(coordinator)
            ),
        ), equipment), "provisional_site": site_recovery.get(record.get("local_date"), {})} for record in records],
        "site_recovery_status": site_recovery_status,
        "summary": attach_canonical(combined, equipment) if combined else None,
        "total": total, "offset": msg["offset"], "limit": msg["limit"],
        "summary_record_count": len(period_records),
        "period_coverage": selected_coverage,
        "selected_period": {"preset": msg.get("preset"), "label": selected_label,
                            "start_date": start_date, "end_date": end_date},
        "partial": partial_today is not None,
        "provisional_dates": [
            record["local_date"] for record in period_records
            if record.get("provisional") is True and record.get("finalized") is False
        ],
        "cutoff_utc": history_cutoff.isoformat() if history_cutoff else None,
        "cutoff_local": (history_cutoff.astimezone(ZoneInfo(coordinator.timezone)).isoformat()
                         if history_cutoff else None),
        "timezone": coordinator.timezone,
        "response_profile": response_profile,
    })


@websocket_api.websocket_command({vol.Required("type"): f"{DOMAIN}/refresh"})
@websocket_api.async_response
async def ws_refresh(hass, connection, msg):
    coordinator = _coordinator(hass)
    if coordinator is None:
        connection.send_error(msg["id"], "not_configured", "Integration is not configured")
        return
    changed = await coordinator.async_refresh_hourly(reprocess_poor=True)
    connection.send_result(msg["id"], {"changed_intervals": changed})


def _diagnostic_dates(coordinator, msg):
    today = datetime.now(UTC).astimezone(ZoneInfo(coordinator.timezone)).date()
    try:
        start = datetime.fromisoformat(msg.get("start_date") or (
            today - timedelta(days=30)
        ).isoformat()).date()
        end = datetime.fromisoformat(msg.get("end_date") or today.isoformat()).date()
    except ValueError as error:
        raise ValueError("Dates must use YYYY-MM-DD") from error
    if end < start or (end - start).days > 30:
        raise ValueError("Range must be ordered and at most 31 days")
    return start, end


@websocket_api.websocket_command({
    vol.Required("type"): f"{DOMAIN}/temperature_diagnostics",
    vol.Optional("start_date"): str, vol.Optional("end_date"): str,
})
@websocket_api.require_admin
@websocket_api.async_response
async def ws_temperature_diagnostics(hass, connection, msg):
    coordinator = _coordinator(hass)
    if coordinator is None:
        connection.send_error(msg["id"], "not_configured", "Integration is not configured")
        return
    try:
        start, end = _diagnostic_dates(coordinator, msg)
        result = await coordinator.async_temperature_diagnostics(start, end)
    except ValueError as error:
        connection.send_error(msg["id"], "invalid_range", str(error))
        return
    connection.send_result(msg["id"], result)


@websocket_api.websocket_command({
    vol.Required("type"): f"{DOMAIN}/reprocess_temperature_history",
    vol.Optional("start_date"): str, vol.Optional("end_date"): str,
})
@websocket_api.require_admin
@websocket_api.async_response
async def ws_reprocess_temperature_history(hass, connection, msg):
    coordinator = _coordinator(hass)
    if coordinator is None:
        connection.send_error(msg["id"], "not_configured", "Integration is not configured")
        return
    try:
        start, end = _diagnostic_dates(coordinator, msg)
        result = await coordinator.async_reprocess_temperature_history(start, end)
    except ValueError as error:
        connection.send_error(msg["id"], "invalid_range", str(error))
        return
    connection.send_result(msg["id"], result)


async def _start_temperature_backfill(hass, connection, msg, *, dry_run: bool):
    coordinator = _coordinator(hass)
    if coordinator is None:
        connection.send_error(msg["id"], "not_configured", "Integration is not configured")
        return
    try:
        start, end = _diagnostic_dates(coordinator, msg)
        result = await coordinator.async_start_temperature_backfill(
            start, end, dry_run=dry_run,
            attest_current_mapping=bool(msg.get("attest_current_mapping", False)),
        )
    except ValueError as error:
        connection.send_error(msg["id"], "invalid_range", str(error))
        return
    connection.send_result(msg["id"], result)


@websocket_api.websocket_command({
    vol.Required("type"): f"{DOMAIN}/live_mode_evidence",
    vol.Required("equipment_id"): str,
})
@websocket_api.require_admin
@websocket_api.async_response
async def ws_live_mode_evidence(hass, connection, msg):
    """Export one live HA mode snapshot, without storing or reclassifying energy."""
    from homeassistant.helpers import entity_registry

    coordinator = _coordinator(hass)
    if coordinator is None:
        connection.send_error(msg["id"], "not_configured", "Integration is not configured")
        return
    matches = [item for item in equipment_from_config(coordinator.config)
               if item.enabled and item.kind == "heat_pump"
               and item.equipment_id == msg["equipment_id"] and item.state_entity]
    if len(matches) != 1:
        connection.send_error(msg["id"], "invalid_equipment", "Select a configured enabled heat pump with an operating state")
        return
    item = matches[0]
    registry_entry = entity_registry.async_get(hass).async_get(item.state_entity)
    config_entry = (hass.config_entries.async_get_entry(registry_entry.config_entry_id)
                    if registry_entry and registry_entry.config_entry_id else None)
    captured_at = datetime.now(UTC)
    result = build_live_mode_evidence(
        equipment_id=item.equipment_id, entity_id=item.state_entity,
        state=hass.states.get(item.state_entity), mapping=item.state_map,
        state_attribute=item.state_attribute,
        owner_domain=config_entry.domain if config_entry else None,
        registry_linked=config_entry is not None, now=captured_at)
    content = json.dumps(result, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
    if len(content.encode("utf-8")) > 100_000:
        connection.send_error(msg["id"], "size_limit", "Live diagnostic exceeds size limit")
        return
    filename = f"hei-live-mode-evidence-{captured_at.strftime('%Y%m%dT%H%M%SZ')}.json"
    connection.send_result(msg["id"], {"filename": filename, "json": content})


@websocket_api.websocket_command({
    vol.Required("type"): f"{DOMAIN}/checkpoint_recorder_replay",
    vol.Required("local_date"): str,
    vol.Required("equipment_id"): str,
    vol.Required("checkpoint_start_utc"): str,
})
@websocket_api.require_admin
@websocket_api.async_response
async def ws_checkpoint_recorder_replay(hass, connection, msg):
    """Export one checkpoint replay; never write Recorder or HEI records."""
    coordinator = _coordinator(hass)
    if coordinator is None:
        connection.send_error(msg["id"], "not_configured", "Integration is not configured")
        return
    try:
        selected = date.fromisoformat(msg["local_date"])
        if selected.isoformat() != msg["local_date"]:
            raise ValueError("Date must use YYYY-MM-DD")
        content = await build_checkpoint_recorder_replay(hass, coordinator, selected,
            msg["equipment_id"], msg["checkpoint_start_utc"])
    except (ValueError, TypeError) as error:
        connection.send_error(msg["id"], "invalid_export", str(error))
        return
    except Exception:
        connection.send_error(msg["id"], "export_failed", "Checkpoint replay failed; no data was changed")
        return
    connection.send_result(msg["id"], {"filename": f"hei-checkpoint-replay-{selected}.json", "json": content})


@websocket_api.websocket_command({
    vol.Required("type"): f"{DOMAIN}/persisted_daily_allocation_export",
    vol.Required("local_date"): str,
})
@websocket_api.require_admin
@websocket_api.async_response
async def ws_persisted_daily_allocation_export(hass, connection, msg):
    """Export exactly one persisted electrical day without writes or recovery."""
    coordinator = _coordinator(hass)
    if coordinator is None:
        connection.send_error(msg["id"], "not_configured", "Integration is not configured")
        return
    try:
        selected = date.fromisoformat(msg["local_date"])
        if selected.isoformat() != msg["local_date"]:
            raise ValueError("Date must use YYYY-MM-DD")
        record, checkpoints = await hass.async_add_executor_job(
            coordinator.database.persisted_daily_with_checkpoints_readonly, selected.isoformat())
        if record is None:
            connection.send_error(msg["id"], "not_found", "No persisted electrical daily record exists for this date")
            return
        mapped = {item.equipment_id: item.energy_entity for item in equipment_from_config(coordinator.config)}
        equipment = [{**item, "energy_entity": mapped.get(item["equipment_id"])} for item in _equipment(coordinator)]
        result = daily_allocation_diagnostic(record, equipment, coordinator.timezone,
            _representative_temperature_source_ids(coordinator), _response_temperature_coverage_minimum(coordinator))
        result["persisted_checkpoints"] = checkpoint_diagnostic(record, equipment, checkpoints, coordinator.timezone,
            int(coordinator.config.get(CONF_CYCLE_HOURS, 6)))
        content = json.dumps(result, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
        if len(content.encode("utf-8")) > 2_000_000:
            raise ValueError("Diagnostic output exceeds size limit")
    except (ValueError, TypeError) as error:
        connection.send_error(msg["id"], "invalid_export", str(error))
        return
    connection.send_result(msg["id"], {"filename": f"hei-daily-allocation-{selected}.json", "json": content})


@websocket_api.websocket_command({
    vol.Required("type"): f"{DOMAIN}/ecodan_increment_trace_export",
    vol.Required("dates"): vol.All([str], vol.Length(min=1, max=7)),
    vol.Required("equipment_id"): str, vol.Required("state_entity"): str,
})
@websocket_api.require_admin
@websocket_api.async_response
async def ws_ecodan_increment_trace_export(hass, connection, msg):
    coordinator = _coordinator(hass)
    if coordinator is None:
        connection.send_error(msg["id"], "not_configured", "Integration is not configured")
        return
    try:
        dates = [date.fromisoformat(value) for value in msg["dates"]]
        if any(value.isoformat() != raw for value, raw in zip(dates, msg["dates"], strict=True)):
            raise ValueError("Dates must use YYYY-MM-DD")
        content = await build_increment_trace_export(hass, coordinator, dates, msg["equipment_id"], msg["state_entity"])
    except ValueError as error:
        connection.send_error(msg["id"], "invalid_export", str(error))
        return
    except Exception:
        connection.send_error(msg["id"], "export_failed", "Trace export failed; check the selected sources")
        return
    connection.send_result(msg["id"], {"filename": "hei-ecodan-increment-trace.json", "json": content})


@websocket_api.websocket_command({
    vol.Required("type"): f"{DOMAIN}/ecodan_evidence_export",
    vol.Optional("start_date", default="2026-10-01"): str,
    vol.Optional("end_date", default="2026-10-31"): str,
    vol.Required("equipment_id"): str, vol.Required("state_entity"): str,
})
@websocket_api.require_admin
@websocket_api.async_response
async def ws_ecodan_evidence_export(hass, connection, msg):
    coordinator = _coordinator(hass)
    if coordinator is None:
        connection.send_error(msg["id"], "not_configured", "Integration is not configured")
        return
    try:
        start, end = _diagnostic_dates(coordinator, msg)
        content = await build_evidence_export(hass, coordinator, start, end, msg["equipment_id"], msg["state_entity"])
    except ValueError as error:
        connection.send_error(msg["id"], "invalid_export", str(error))
        return
    except Exception:
        connection.send_error(msg["id"], "export_failed", "Evidence export failed; check the selected sources and try a shorter range")
        return
    connection.send_result(msg["id"], {"filename": f"hei-ecodan-evidence-{start}-{end}.json", "json": content})


@websocket_api.websocket_command({
    vol.Required("type"): f"{DOMAIN}/historical_energy_preview",
    vol.Required("start_date"): str, vol.Required("end_date"): str,
    vol.Optional("attest_current_mapping", default=False): bool,
    vol.Optional("evidence_only", default=False): bool,
    vol.Optional("include_recovery_plan", default=False): bool,
})
@websocket_api.require_admin
@websocket_api.async_response
async def ws_historical_energy_preview(hass, connection, msg):
    """Read-only preview of at most 31 local days; never starts a backfill."""
    coordinator = _coordinator(hass)
    if coordinator is None:
        connection.send_error(msg["id"], "not_configured", "Integration is not configured")
        return
    try:
        start, end = _diagnostic_dates(coordinator, msg)
        if msg.get("evidence_only", False) and msg["attest_current_mapping"]:
            raise ValueError("evidence-only preview cannot be combined with historical mapping attestation")
        rows = []
        day = start
        while day <= end:
            rows.append(await coordinator.async_preview_historical_energy(
                day, attest_current_mapping=msg["attest_current_mapping"], evidence_only=msg.get("evidence_only", False)))
            day += timedelta(days=1)
    except ValueError as error:
        connection.send_error(msg["id"], "invalid_range_or_mapping", str(error))
        return
    plans = [prepare_recovery_day(row, coordinator.timezone) for row in rows] if msg.get("include_recovery_plan", False) else None
    if plans is not None and hasattr(coordinator, "_electricity_recovery_fingerprint"):
        coordinator._recovery_preview_key = (start.isoformat(), end.isoformat(), msg.get("evidence_only", False),
                                             msg["attest_current_mapping"], coordinator._electricity_recovery_fingerprint())
    connection.send_result(msg["id"], {"start_date": start.isoformat(), "end_date": end.isoformat(),
                                      "preview": True, "evidence_only": msg.get("evidence_only", False),
                                      "historical_mapping_quality": "unverified historical mapping" if msg.get("evidence_only", False) else "normal",
                                      "records": rows, "recovery_dry_run": plans})


@websocket_api.websocket_command({vol.Required("type"): f"{DOMAIN}/electricity_recovery_start",
    vol.Required("start_date"): str, vol.Required("end_date"): str,
    vol.Optional("evidence_only", default=False): bool, vol.Optional("attest_current_mapping", default=False): bool,
    vol.Required("preview_confirmed"): bool})
@websocket_api.require_admin
@websocket_api.async_response
async def ws_electricity_recovery_start(hass, connection, msg):
    coordinator = _coordinator(hass)
    if coordinator is None:
        connection.send_error(msg["id"], "not_configured", "Integration is not configured")
        return
    try:
        start, end = _diagnostic_dates(coordinator, msg)
        result = await coordinator.async_start_electricity_recovery(start, end, evidence_only=msg["evidence_only"],
            attest_current_mapping=msg["attest_current_mapping"], preview_confirmed=msg["preview_confirmed"])
    except ValueError as error:
        connection.send_error(msg["id"], "recovery_invalid", str(error))
        return
    connection.send_result(msg["id"], result)


@websocket_api.websocket_command({vol.Required("type"): f"{DOMAIN}/electricity_recovery_status", vol.Optional("job_id"): int})
@websocket_api.require_admin
@websocket_api.async_response
async def ws_electricity_recovery_status(hass, connection, msg):
    coordinator = _coordinator(hass)
    if coordinator is None:
        connection.send_error(msg["id"], "not_configured", "Integration is not configured")
        return
    result = (await hass.async_add_executor_job(coordinator.database.electricity_recovery_job, msg["job_id"])
              if "job_id" in msg else await hass.async_add_executor_job(coordinator.database.latest_electricity_recovery_job))
    if result is None and "job_id" in msg:
        connection.send_error(msg["id"], "not_found", "Recovery job not found")
        return
    connection.send_result(msg["id"], result)


@websocket_api.websocket_command({vol.Required("type"): f"{DOMAIN}/electricity_recovery_cancel", vol.Required("job_id"): int})
@websocket_api.require_admin
@websocket_api.async_response
async def ws_electricity_recovery_cancel(hass, connection, msg):
    coordinator = _coordinator(hass)
    if coordinator is None:
        connection.send_error(msg["id"], "not_configured", "Integration is not configured")
        return
    cancelled = await hass.async_add_executor_job(coordinator.database.cancel_electricity_recovery_job, msg["job_id"])
    connection.send_result(msg["id"], {"cancel_requested": cancelled})


@websocket_api.websocket_command({
    vol.Required("type"): f"{DOMAIN}/temperature_backfill_preview",
    vol.Optional("start_date"): str, vol.Optional("end_date"): str,
    vol.Optional("attest_current_mapping", default=False): bool,
})
@websocket_api.require_admin
@websocket_api.async_response
async def ws_temperature_backfill_preview(hass, connection, msg):
    await _start_temperature_backfill(hass, connection, msg, dry_run=True)


@websocket_api.websocket_command({
    vol.Required("type"): f"{DOMAIN}/temperature_backfill_start",
    vol.Optional("start_date"): str, vol.Optional("end_date"): str,
    vol.Optional("attest_current_mapping", default=False): bool,
})
@websocket_api.require_admin
@websocket_api.async_response
async def ws_temperature_backfill_start(hass, connection, msg):
    await _start_temperature_backfill(hass, connection, msg, dry_run=False)


@websocket_api.websocket_command({
    vol.Required("type"): f"{DOMAIN}/temperature_backfill_status",
    vol.Required("job_id"): vol.Coerce(int),
})
@websocket_api.require_admin
@websocket_api.async_response
async def ws_temperature_backfill_status(hass, connection, msg):
    coordinator = _coordinator(hass)
    if coordinator is None:
        connection.send_error(msg["id"], "not_configured", "Integration is not configured")
        return
    result = await hass.async_add_executor_job(
        coordinator.database.temperature_backfill_job, msg["job_id"]
    )
    if result is None:
        connection.send_error(msg["id"], "not_found", "Backfill job was not found")
        return
    connection.send_result(msg["id"], result)


@websocket_api.websocket_command({
    vol.Required("type"): f"{DOMAIN}/temperature_backfill_cancel",
    vol.Required("job_id"): vol.Coerce(int),
})
@websocket_api.require_admin
@websocket_api.async_response
async def ws_temperature_backfill_cancel(hass, connection, msg):
    coordinator = _coordinator(hass)
    if coordinator is None:
        connection.send_error(msg["id"], "not_configured", "Integration is not configured")
        return
    requested = await hass.async_add_executor_job(
        coordinator.database.request_temperature_backfill_cancel, msg["job_id"]
    )
    result = await hass.async_add_executor_job(
        coordinator.database.temperature_backfill_job, msg["job_id"]
    )
    if result is None:
        connection.send_error(msg["id"], "not_found", "Backfill job was not found")
        return
    result["cancel_requested"] = bool(requested or result.get("cancel_requested"))
    connection.send_result(msg["id"], result)


@websocket_api.websocket_command({
    vol.Required("type"): f"{DOMAIN}/history_csv",
    vol.Optional("start_date"): str, vol.Optional("end_date"): str,
    vol.Optional("cutoff_utc"): str,
})
@websocket_api.async_response
async def ws_csv(hass, connection, msg):
    """Return authenticated, bounded CSV using the canonical contract."""
    coordinator = _coordinator(hass)
    if coordinator is None:
        connection.send_error(msg["id"], "not_configured", "Integration is not configured")
        return
    start_date, end_date = msg.get("start_date"), msg.get("end_date")
    if not start_date or not end_date:
        first, last = await hass.async_add_executor_job(coordinator.database.daily_bounds)
        start_date, end_date = start_date or first, end_date or last
    records = [] if not start_date or not end_date else await hass.async_add_executor_job(
        coordinator.database.history_period, start_date, end_date
    )
    local_today = datetime.now(UTC).astimezone(ZoneInfo(coordinator.timezone)).date()
    if start_date and end_date and start_date <= local_today.isoformat() <= end_date:
        requested_cutoff = None
        try:
            if msg.get("cutoff_utc"):
                requested_cutoff = datetime.fromisoformat(msg["cutoff_utc"])
                if requested_cutoff.tzinfo is None:
                    raise ValueError("cutoff must include a timezone")
                requested_cutoff = requested_cutoff.astimezone(UTC)
            partial_today, _hours, _coverage, _cutoff, _today = await _current_day_snapshot(
                hass, coordinator, requested_cutoff
            )
        except ValueError as error:
            connection.send_error(msg["id"], "invalid_cutoff", str(error))
            return
        records = replace_with_partial_day(
            records, partial_today, local_date=local_today.isoformat()
        )
    equipment = _equipment(coordinator)
    site_recovery, site_recovery_status = ({}, "unavailable")
    if start_date and end_date:
        site_recovery, site_recovery_status = await _site_recovery_overlay(hass, coordinator, start_date, end_date)
        present_dates = {record.get("local_date") for record in records}
        records.extend({"local_date": day, "quality": "missing", "partial": True,
                        "finalized": False, "temperature_only": True, "recovery_only": True}
                       for day in site_recovery if day not in present_dates)
        records.sort(key=lambda item: item["local_date"])
    output = io.StringIO()
    fields = ["date", "household_kwh", "confirmed_heat_pump_heating_kwh",
              "assumed_heat_pump_heating_kwh", "estimated_heat_pump_heating_kwh", "estimated_dhw_kwh", "confirmed_ac_heating_kwh",
              "selected_ac_heating_kwh", "estimated_ac_heating_kwh", "space_heating_kwh",
              "dhw_kwh", "heating_and_dhw_kwh", "cooling_kwh",
              "idle_kwh", "other_hvac_kwh", "other_household_kwh", "unknown_kwh",
              "unallocated_discrepancy_kwh", "known_space_heating_kwh", "known_dhw_kwh", "known_operational_space_heating_kwh", "known_operational_dhw_kwh",
              "known_cooling_kwh", "known_idle_kwh", "known_other_hvac_kwh",
              "pv_kwh", "import_kwh", "export_kwh", "net_grid_balance_kwh",
              "net_grid_balance_quality", "net_grid_balance_cutoff_utc",
              "complete", "quality", "partial", "finalized", "cutoff_utc",
              "date_coverage_percent", "meter_coverage_percent",
              "allocation_coverage_percent", "allocation_coverage_known",
              "provisional_pv_kwh", "provisional_import_kwh", "provisional_export_kwh",
              "provisional_site_evidence", "site_recovery_status"]
    writer = csv.DictWriter(output, fieldnames=fields)
    writer.writeheader()
    for record in reversed(records):
        record = derive_record_quality(
            record,
            equipment_ids=[item["equipment_id"] for item in equipment if item["enabled"]],
            temperature_source_ids=_representative_temperature_source_ids(coordinator),
            timezone=coordinator.timezone,
            response_temperature_coverage_minimum=(
                _response_temperature_coverage_minimum(coordinator)
            ),
        )
        energy = attach_canonical(record, equipment)["energy"] or {}
        row_coverage = daily_coverage(
            [record], record["local_date"], record["local_date"],
            equipment_ids=[item["equipment_id"] for item in equipment if item["enabled"]],
            temperature_source_ids=_representative_temperature_source_ids(coordinator),
            timezone=coordinator.timezone,
            response_temperature_coverage_minimum=(
                _response_temperature_coverage_minimum(coordinator)
            ),
        )
        allocation_coverage = row_coverage["allocation_coverage"]
        site = site_recovery.get(record["local_date"], {})
        writer.writerow({"date": record["local_date"], **{
            key: energy.get(key) for key in fields if key not in {
                "date", "quality", "partial", "finalized", "cutoff_utc",
                "date_coverage_percent", "meter_coverage_percent",
                "allocation_coverage_percent", "allocation_coverage_known",
                "provisional_pv_kwh", "provisional_import_kwh", "provisional_export_kwh",
                "provisional_site_evidence", "site_recovery_status",
            }
        }, "quality": record.get("quality"), "partial": record.get("partial", False),
           "finalized": record.get("finalized", True),
           "cutoff_utc": record.get("period_end_utc"),
           "date_coverage_percent": 0 if record.get("recovery_only") else row_coverage["date_coverage"]["coverage_percent"],
           "meter_coverage_percent": row_coverage["meter_coverage"]["coverage_percent"],
           "allocation_coverage_percent": allocation_coverage["coverage_percent"],
           "allocation_coverage_known": allocation_coverage["coverage_known"],
           **{f"provisional_{name}_kwh": (site.get(name, {}).get("value_kwh") if site.get(name, {}).get("status") == "provisional_partial" else None) for name in ("pv", "import", "export")},
           "provisional_site_evidence": json.dumps(site, ensure_ascii=False, sort_keys=True),
           "site_recovery_status": site_recovery_status})
    connection.send_result(msg["id"], {
        "filename": "home-energy-intelligence.csv", "csv": output.getvalue(),
        "record_count": len(records), "start_date": start_date, "end_date": end_date,
    })


@websocket_api.websocket_command({vol.Required("type"): f"{DOMAIN}/settings"})
@websocket_api.require_admin
@websocket_api.async_response
async def ws_settings(hass, connection, msg):
    coordinator = _coordinator(hass)
    if coordinator is None:
        connection.send_result(msg["id"], {"configured": False})
        return
    config = coordinator.config
    mapping = []
    for item in equipment_from_config(config):
        for source_type in ("energy", "power", "state", "room_temperature", "supply_temperature", "return_temperature"):
            entity_id = getattr(item, f"{source_type}_entity", None)
            if entity_id:
                mapping.append({"key": f"equipment.{item.equipment_id}.{source_type}",
                                "label": item.display_name, "entity_id": entity_id,
                                "enabled": item.enabled})
    for item in temperatures_from_config(config):
        mapping.append({"key": f"temperature.{item.source_id}", "label": item.display_name,
                        "entity_id": item.entity_id, "enabled": item.enabled})
    for key in (
        "heating_thermal_energy_entity", "dhw_thermal_energy_entity",
        "vendor_heating_electricity_entity", "vendor_dhw_electricity_entity",
    ):
        if config.get(key):
            mapping.append({"key": f"thermal.{key}", "label": key.replace("_", " ").title(),
                            "entity_id": config[key], "enabled": True})
    storage = await hass.async_add_executor_job(coordinator.database.storage_status)
    connection.send_result(msg["id"], {
        "configured": True,
        "entry_id": coordinator.entry.entry_id,
        "timezone": coordinator.timezone,
        "floor_area_m2": config.get("floor_area_m2"),
        "cycle_hours": config.get("cycle_hours", 6),
        "influx_enabled": bool(config.get("influx_enabled", False)),
        "thermal_source_mode": config.get("thermal_source_mode", "manual_only"),
        "ecodan_thermal_equipment_id": config.get("ecodan_thermal_equipment_id"),
        "mapping": mapping,
        "database_size_bytes": storage["database_size_bytes"],
        "storage": storage,
    })
