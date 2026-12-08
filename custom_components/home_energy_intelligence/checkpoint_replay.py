"""Bounded read-only Recorder replay of one persisted checkpoint."""
from __future__ import annotations

from bisect import bisect_left, bisect_right
from dataclasses import asdict
from datetime import datetime, timedelta
from math import isfinite
import logging

from .allocation import allocate_interval, allocate_historical_counter_increments, configurable_classifier
from .historical_modes import historical_heat_pump_modes
from .models import StateSample
from .recorder import RecorderReplayError

_LOGGER = logging.getLogger(__name__)

MAX_OBSERVATIONS = 20000
MAX_RESPONSE_BYTES = 2_000_000


def replay_checkpoint(start, end, *, primary, fallback, actual_dhw, power, counter, state_map,
                      state_attribute=None, freshness=timedelta(hours=1), maximum_power_gap=timedelta(minutes=30),
                      maximum_delta=500.0, persisted=None, climate_selection=False):
    """Use production allocators; diagnostic segment trace never mutates their inputs."""
    classifier = configurable_classifier(state_map, kind="heat_pump", state_attribute=state_attribute)
    normal = allocate_interval(start=start, end=end, mode_samples=primary, power_samples=power,
        counter_samples=counter, classifier=classifier, maximum_power_gap=maximum_power_gap,
        maximum_counter_delta_kwh=maximum_delta)
    normalized = [StateSample(s.timestamp, str(s.attributes.get(state_attribute, "unavailable")), s.attributes)
                  for s in primary] if state_attribute else primary
    strict_fallback = fallback or normalized if climate_selection else fallback
    strict_primary = [] if climate_selection else normalized
    modes = historical_heat_pump_modes(start, end, primary=strict_primary, fallback=strict_fallback, actual_dhw=actual_dhw,
                                       state_map=state_map, maximum_age=freshness)
    strict_trace = []
    strict = allocate_historical_counter_increments(start=start, end=end, mode_samples=modes,
        counter_samples=counter, power_samples=power, classifier=lambda s: s.state,
        maximum_delta_kwh=maximum_delta, trace=strict_trace)
    modes_sorted = sorted((s for s in primary if s.timestamp < end), key=lambda s: s.timestamp)
    power_sorted = sorted((s for s in power if s.timestamp < end), key=lambda s: s.timestamp)
    mt, pt = [s.timestamp for s in modes_sorted], [s.timestamp for s in power_sorted]
    bounds = {start, end}
    bounds.update(s.timestamp for s in modes_sorted if start < s.timestamp < end)
    bounds.update(s.timestamp for s in power_sorted if start < s.timestamp < end)
    for s in power_sorted:
        expiry = s.timestamp + maximum_power_gap
        if start < expiry < end:
            bounds.add(expiry)
    for s in modes_sorted:
        expiry = s.timestamp + freshness
        if start < expiry < end:
            bounds.add(expiry)
    configured_modes = {str(key).lower(): value for key, value in state_map.items()}
    segments = []
    for left, right in zip(sorted(bounds), sorted(bounds)[1:]):
        mi, pi = bisect_right(mt, left)-1, bisect_right(pt, left)-1
        # _at_or_before selects the first sample when timestamps tie.
        mi = bisect_left(mt, mt[mi]) if mi >= 0 else mi
        pi = bisect_left(pt, pt[pi]) if pi >= 0 else pi
        mode = modes_sorted[mi] if mi >= 0 else None
        p = power_sorted[pi] if pi >= 0 else None
        reasons = []
        if mode is None: reasons.append("missing_mode")
        if p is None: reasons.append("missing_power")
        elif p.value is None: reasons.append("unavailable_power")
        elif not isfinite(p.value) or p.value < 0 or p.value > 25000: reasons.append("invalid_power")
        elif left-p.timestamp > maximum_power_gap: reasons.append("stale_power")
        elif left-p.timestamp == maximum_power_gap: reasons.append("power_expired_at_boundary")
        raw_mode = str(mode.attributes.get(state_attribute, "unavailable")) if mode and state_attribute else (mode.state if mode else None)
        checkpoint_category = classifier(mode) if mode else None
        category = checkpoint_category if mode and not reasons else None
        mode_age = left-mode.timestamp if mode else None
        mapped = configured_modes.get(str(raw_mode).lower()) if raw_mode is not None else None
        label = ("unknown_or_unavailable" if str(raw_mode).lower() in {"none", "unknown", "unavailable", ""} or mapped in {None, "unknown"} else
                 "fresh_observation" if mode_age < freshness else "carried_forward_past_freshness")
        seconds = (right-left).total_seconds()
        segments.append({"start_utc": left.isoformat(), "end_utc": right.isoformat(), "duration_seconds": seconds,
            "status": "skipped" if reasons else "allocated", "skip_reasons": reasons,
            "mode": raw_mode, "mode_observation_utc": mode.timestamp.isoformat() if mode else None,
            "mode_age_seconds": mode_age.total_seconds() if mode_age is not None else None,
            "mode_evidence_label": label, "checkpoint_mode_accepted": mode is not None,
            "checkpoint_mode_category": checkpoint_category, "category": category,
            "power_w": p.value if p and p.value is not None and isfinite(p.value) else None,
            "power_observation_utc": p.timestamp.isoformat() if p else None,
            "raw_integrated_kwh": None if reasons else p.value*seconds/3_600_000})
    raw_total = sum(s["raw_integrated_kwh"] for s in segments if s["raw_integrated_kwh"] is not None)
    scale = (normal.meter_kwh/raw_total if normal.meter_kwh is not None and raw_total > 0
             and abs(normal.meter_kwh-raw_total) <= .05 else 1.0)
    for segment in segments:
        segment["reported_allocation_kwh"] = segment["raw_integrated_kwh"]*scale if segment["raw_integrated_kwh"] is not None else None
    p = persisted or {}
    expected_categories = p.get("allocations_kwh") or {}
    differences = {key: normal.allocations_kwh.get(key, 0)-expected_categories.get(key, 0)
                   for key in set(normal.allocations_kwh)|set(expected_categories)}
    coverage_difference = normal.covered_seconds-p.get("covered_seconds", 0) if isinstance(p.get("covered_seconds"), (int,float)) else None
    meter_difference = normal.meter_kwh-p["meter_kwh"] if normal.meter_kwh is not None and isinstance(p.get("meter_kwh"), (int,float)) else None
    residual_difference = (normal.residual_kwh-p["residual_kwh"]
        if normal.residual_kwh is not None and isinstance(p.get("residual_kwh"), (int, float)) else None)
    matches = (coverage_difference is not None and abs(coverage_difference) < 1e-6 and meter_difference is not None
               and abs(meter_difference) < 1e-7 and all(abs(v) < 1e-7 for v in differences.values())
               and (residual_difference is None or abs(residual_difference) < 1e-7)
               and ("reset_count" not in p or normal.reset_count == p["reset_count"])
               and ("rejected_count" not in p or normal.rejected_count == p["rejected_count"])
               and ("quality" not in p or normal.quality == p["quality"]))
    segment_covered = sum(s["duration_seconds"] for s in segments if s["status"] == "allocated")
    return {"current_rules": asdict(normal), "strict_historical": asdict(strict), "strict_increment_trace": strict_trace,
        "segments": segments, "allocation_scaling_factor": scale,
        "segment_trace_matches_allocator_coverage": abs(segment_covered-normal.covered_seconds) < 1e-6,
        "comparison": {"reproduces_persisted": matches, "covered_seconds_difference": coverage_difference,
                       "meter_kwh_difference": meter_difference, "residual_kwh_difference": residual_difference,
                       "reset_count_matches": normal.reset_count == p.get("reset_count") if "reset_count" in p else None,
                       "rejected_count_matches": normal.rejected_count == p.get("rejected_count") if "rejected_count" in p else None,
                       "quality_matches": normal.quality == p.get("quality") if "quality" in p else None,
                       "category_differences_kwh": differences},
        "limitations": ["Recorder-only replay uses current mappings and retained observations; original checkpoint inputs are not stored.",
          "Recorder may supply a boundary state; its timestamp does not independently establish its original update time.",
          "An unchanged Recorder state is not independent proof of a fresh operating observation; fresh means only within the configured historical age threshold.",
          "Power allocations are estimates scaled only under the existing meter reconciliation rule."]}


def _mode_observations_v2(samples, start, source_entity, state_attribute=None):
    """Describe Recorder evidence without claiming query-boundary timestamps are real."""
    observations = []
    previous = None
    for sample in sorted(samples, key=lambda item: item.timestamp):
        value = str(sample.attributes.get(state_attribute, "unavailable")) if state_attribute else sample.state
        boundary = sample.timestamp == start
        # Recorder's include_start_time_state may synthesize the start timestamp;
        # an exact-time real event is indistinguishable without a raw row identity.
        if boundary:
            origin = "query_boundary_uncertain"
        elif previous is None:
            origin = "recorded_update_transition_unknown"
        elif value == previous:
            origin = "same_value_update"
        else:
            origin = "state_change"
        unavailable = str(value).lower() in {"unknown", "unavailable", "none", ""}
        observations.append({
            "effective_time": sample.timestamp.isoformat(),
            "evidence_origin": origin,
            "original_observation_time": None if boundary else sample.timestamp.isoformat(),
            "boundary_reconstructed": None if boundary else False,
            "mode_age_known": not boundary,
            "source_entity": source_entity,
            "source_state": value,
            "explicit_unavailable": unavailable,
            "selected_heating": bool(source_entity and source_entity.startswith("climate.")
                                     and str(value).lower() in {"heat", "heating"}),
        })
        previous = value
    return observations


def _quality_evidence_v2(replay, start, *, primary, fallback, actual_dhw, power,
                         energy_entity, power_entity, state_entity, fallback_entity, dhw_entity,
                         state_attribute, freshness, climate_selection):
    """Add compact provenance diagnostics without changing allocator results."""
    primary_rows = _mode_observations_v2(primary, start, state_entity, state_attribute)
    observed = {row["effective_time"]: row for row in reversed(primary_rows)}
    durations = {"fresh_observation": 0.0, "carried_forward_past_freshness": 0.0,
                 "boundary_age_unknown": 0.0, "unknown_or_unavailable": 0.0}
    amounts = {key: 0.0 for key in durations}
    intervals = []
    power_covered = 0.0
    power_reasons = {"missing_power", "unavailable_power", "invalid_power", "stale_power", "power_expired_at_boundary"}
    for segment in replay["segments"]:
        duration = segment["duration_seconds"]
        if not power_reasons.intersection(segment["skip_reasons"]):
            power_covered += duration
        row = observed.get(segment["mode_observation_utc"])
        if row is None or row["explicit_unavailable"] or segment["mode_evidence_label"] == "unknown_or_unavailable":
            status = "unknown_or_unavailable"
        elif not row["mode_age_known"]:
            status = "boundary_age_unknown"
        else:
            age = datetime.fromisoformat(segment["start_utc"]) - datetime.fromisoformat(row["original_observation_time"])
            status = "fresh_observation" if age < freshness else "carried_forward_past_freshness"
        durations[status] += duration
        if segment["reported_allocation_kwh"] is not None:
            amounts[status] += segment["reported_allocation_kwh"]
        key = (segment["mode_observation_utc"], status, segment["checkpoint_mode_category"])
        if intervals and intervals[-1]["_key"] == key and intervals[-1]["end_utc"] == segment["start_utc"]:
            intervals[-1]["end_utc"] = segment["end_utc"]
        else:
            intervals.append({"_key": key, "start_utc": segment["start_utc"], "end_utc": segment["end_utc"],
                "observation_time": segment["mode_observation_utc"], "confidence": status,
                "mode_age_seconds_at_start": ((datetime.fromisoformat(segment["start_utc"]) -
                    datetime.fromisoformat(row["original_observation_time"])).total_seconds()
                    if row and row["mode_age_known"] else None),
                "checkpoint_mode_category": segment["checkpoint_mode_category"],
                "selected_heating": bool(climate_selection and segment["mode"] in {"heat", "heating"})})
    for interval in intervals:
        del interval["_key"]
    normal = replay["current_rules"]
    return {
        "contract_version": 2,
        "meter_evidence": {"source_entity": energy_entity, "meter_kwh": normal["meter_kwh"],
                           "reset_count": normal["reset_count"], "rejected_count": normal["rejected_count"]},
        "power_evidence": {"source_entity": power_entity, "valid_seconds": power_covered,
                           "period_seconds": normal["period_seconds"],
                           "uncovered_seconds": max(0.0, normal["period_seconds"] - power_covered)},
        "mode_evidence": {"primary": primary_rows,
                          "fallback": _mode_observations_v2(fallback, start, fallback_entity),
                          "actual_dhw": _mode_observations_v2(actual_dhw, start, dhw_entity),
                          "intervals": intervals, "seconds_by_confidence": durations,
                          "allocated_kwh_by_confidence": amounts,
                          "freshness_seconds": freshness.total_seconds()},
        "reconciliation_evidence": {"residual_kwh": normal["residual_kwh"],
                                    "allocation_scaling_factor": replay["allocation_scaling_factor"]},
        "unresolved_evidence": {"power_gap_energy_kwh": None,
            "note": "Power-gap energy and original boundary observation times cannot be inferred from these data."},
    }


async def build_checkpoint_recorder_replay(hass, coordinator, local_date, equipment_id, start_utc):
    """Read one stored checkpoint and only its configured Recorder entities."""
    import json
    from datetime import UTC
    from functools import partial
    from zoneinfo import ZoneInfo
    from .configuration import equipment_from_config
    from .recorder import states_to_modes, states_to_numeric

    start = datetime.fromisoformat(start_utc.replace("Z", "+00:00"))
    if start.tzinfo is None:
        raise ValueError("Checkpoint start must include a timezone")
    start = start.astimezone(UTC)
    equipment = [item for item in equipment_from_config(coordinator.config)
                 if item.enabled and item.kind == "heat_pump" and item.equipment_id == equipment_id]
    if len(equipment) != 1:
        raise ValueError("Select one configured enabled heat pump")
    item = equipment[0]
    if not item.energy_entity or not item.power_entity or not item.state_entity:
        raise ValueError("Energy, power and operating-state entities must be configured")
    record, checkpoints = await hass.async_add_executor_job(
        coordinator.database.persisted_daily_with_checkpoints_readonly, local_date.isoformat())
    if record is None:
        raise ValueError("No persisted electrical daily record exists for this date")
    matches = [row for row in checkpoints if row.get("device") == equipment_id
               and datetime.fromisoformat(row["interval_start_utc"]).astimezone(UTC) == start]
    if len(matches) != 1:
        raise ValueError("Select exactly one existing checkpoint start")
    row = matches[0]
    end = datetime.fromisoformat(row["interval_end_utc"]).astimezone(UTC)
    zone = ZoneInfo(coordinator.timezone)
    local_start, local_end = start.astimezone(zone), end.astimezone(zone)
    if (local_start.date() != local_date or end <= start or end-start > timedelta(hours=7)
            or local_end.replace(tzinfo=None)-local_start.replace(tzinfo=None) != timedelta(hours=6)):
        raise ValueError("Checkpoint must span exactly six local-clock hours")
    persisted = row.get("payload")
    if not isinstance(persisted, dict):
        raise ValueError("Stored checkpoint payload is invalid")
    stored_source = persisted.get("source_provenance") or {}
    if not isinstance(stored_source, dict):
        raise ValueError("Stored checkpoint source provenance is invalid")
    for key, current in (("energy_entity", item.energy_entity), ("power_entity", item.power_entity), ("state_entity", item.state_entity)):
        if stored_source.get(key) and stored_source[key] != current:
            raise ValueError("Configured source does not match stored checkpoint " + key)
    try:
        mappings = json.loads(coordinator.config.get("influx_mapping_json", "{}") or "{}")
        if not isinstance(mappings, dict): mappings = {}
    except (TypeError, ValueError):
        mappings = {}
    base = "equipment." + equipment_id
    fallback_mapping = mappings.get(base + ".fallback_state")
    dhw_mapping = mappings.get(base + ".actual_dhw_state")
    fallback_entity = fallback_mapping.get("entity_id") if isinstance(fallback_mapping, dict) else None
    dhw_entity = dhw_mapping.get("entity_id") if isinstance(dhw_mapping, dict) and dhw_mapping.get("actual_operation") is True else None
    entities = list(dict.fromkeys(value for value in (item.energy_entity, item.power_entity, item.state_entity, fallback_entity, dhw_entity) if value))
    if len(entities) > 5:
        raise ValueError("Too many diagnostic source entities")
    try:
        history = await coordinator.reader.async_history_limited(entities, start, end, MAX_OBSERVATIONS)
        recorder_error = recorder_error_stage = None
    except RecorderReplayError as error:
        history, recorder_error, recorder_error_stage = {}, error.error_type, error.stage
    except ValueError:
        raise
    except Exception as error:
        _LOGGER.exception("Recorder checkpoint replay failed at recorder_read")
        history, recorder_error, recorder_error_stage = {}, type(error).__name__, "recorder_read"
    count = sum(len(history.get(entity, [])) for entity in entities)
    if count > MAX_OBSERVATIONS:
        raise ValueError("Recorder observation limit exceeded; replay unavailable without truncation")
    primary = states_to_modes(history.get(item.state_entity, []))
    fallback = states_to_modes(history.get(fallback_entity, [])) if fallback_entity else []
    dhw = states_to_modes(history.get(dhw_entity, [])) if dhw_entity else []
    power = states_to_numeric(history.get(item.power_entity, []), dimension="power")
    counter = states_to_numeric(history.get(item.energy_entity, []), dimension="energy")
    freshness = int(coordinator.config.get("historical_mode_freshness_minutes", 60))
    if not 1 <= freshness <= 1440:
        raise ValueError("Historical freshness configuration is invalid")
    replay = None
    if count and not recorder_error:
        replay = await hass.async_add_executor_job(partial(
            replay_checkpoint, start, end, primary=primary, fallback=fallback, actual_dhw=dhw,
            power=power, counter=counter, state_map=item.state_map, state_attribute=item.state_attribute,
            freshness=timedelta(minutes=freshness),
            maximum_power_gap=timedelta(minutes=int(coordinator.config.get("maximum_power_gap_minutes", 30))),
            maximum_delta=float(coordinator.config.get("counter_jump_limit_kwh", 500)), persisted=persisted,
            climate_selection=item.state_entity.startswith("climate.")))
        source_verified = all(stored_source.get(key) == value for key, value in (("energy_entity", item.energy_entity),
            ("power_entity", item.power_entity), ("state_entity", item.state_entity)))
        replay["comparison"]["source_identity_status"] = "matched" if source_verified else "unverified"
        replay["comparison"]["original_input_identity_verified"] = False
        replay["comparison"]["note"] = "Matching totals alone cannot prove original input identity or historical mapping validity."
    quality_v2 = _quality_evidence_v2(replay, start, primary=primary, fallback=fallback, actual_dhw=dhw,
        power=power, energy_entity=item.energy_entity, power_entity=item.power_entity, state_entity=item.state_entity,
        fallback_entity=fallback_entity, dhw_entity=dhw_entity, state_attribute=item.state_attribute,
        freshness=timedelta(minutes=freshness), climate_selection=item.state_entity.startswith("climate.")) if replay else {
            "contract_version": 2, "meter_evidence": None, "power_evidence": None, "mode_evidence": None,
            "reconciliation_evidence": None, "unresolved_evidence": {"reason": "recorder_history_unavailable"}}
    fields = ("meter_kwh", "allocations_kwh", "residual_kwh", "covered_seconds", "period_seconds",
              "coverage_percent", "quality", "reset_count", "rejected_count", "collected_at")
    result = {**quality_v2, "local_date": local_date.isoformat(), "equipment_id": equipment_id,
        "interval_start_utc": start.isoformat(), "interval_end_utc": end.isoformat(),
        "persisted_checkpoint": {**{key: persisted.get(key) for key in fields},
                                 "checksum": row.get("checksum"), "updated_at": row.get("updated_at")},
        "source_entities": {"energy": item.energy_entity, "power": item.power_entity, "primary": item.state_entity,
                            "fallback": fallback_entity, "actual_dhw": dhw_entity},
        "recorder": {"status": "error" if recorder_error else "available" if count else "no_retained_observations",
                     "error": recorder_error, "error_stage": recorder_error_stage,
                     "observation_count": None if recorder_error else count,
                     "source_counts": None if recorder_error else {entity: len(history.get(entity, [])) for entity in entities},
                     "query_start_utc": start.isoformat(), "query_end_utc": end.isoformat(),
                     "boundary_evidence": None if recorder_error else {"mode_at_or_before_start": any(s.timestamp <= start for s in primary),
                         "power_at_or_before_start": any(s.timestamp <= start for s in power),
                         "counter_at_or_before_start": any(s.timestamp <= start for s in counter),
                         "counter_at_end": any(s.timestamp == end for s in counter)},
                     "boundary_state_limitation": "Recorder include_start_time_state can return a boundary state; original observation time may be unavailable.",
                     "query_limit": "one existing six-local-hour checkpoint, at most five entities, with a bounded all-state preflight and a post-read observation limit"},
        "replay": replay}
    serialized = json.dumps(result, ensure_ascii=False, allow_nan=False, separators=(",", ":"))
    if len(serialized.encode("utf-8")) > MAX_RESPONSE_BYTES:
        raise ValueError("Replay output exceeds size limit; no observations were truncated")
    return serialized
