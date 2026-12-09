"""Read-only explanation of persisted History allocation and canonical gates."""
from __future__ import annotations

from datetime import date, datetime
from math import isfinite

from .analytics import _classification_coverage, _number, attach_canonical, daily_coverage, derive_record_quality
from .timeutils import cycle_boundaries


PROVENANCE_KEYS = ("energy_entity", "energy_entity_id", "state_entity", "state_entity_id",
                   "power_entity", "equipment_id", "source_units", "normalized_units",
                   "historical_mode_source", "fallback_entity", "mapping_attested",
                   "historical_mapping_quality", "meter_evidence_status")


def _provenance(value):
    if not isinstance(value, dict):
        return None
    return {key: value[key] for key in PROVENANCE_KEYS if key in value}


def daily_allocation_diagnostic(record, equipment, timezone, temperature_ids=(), response_minimum=95.0):
    """Explain the same per-record canonical result as the History endpoint."""
    day = str(record["local_date"])
    enabled = [item for item in equipment if item.get("enabled", True)]
    ids = [str(item["equipment_id"]) for item in enabled]
    args = {"equipment_ids": ids, "temperature_source_ids": temperature_ids, "timezone": timezone,
            "response_temperature_coverage_minimum": response_minimum}
    quality = daily_coverage([record], day, day, **args)
    derived = derive_record_quality(record, **args)
    energy = attach_canonical(derived, equipment)["energy"] or {}
    canonical_parts = {str(item.get("equipment_id")): item for item in energy.get("equipment", [])}
    coverage = record.get("period_coverage") or record.get("interval_coverage") or {}
    interval_complete = bool(coverage.get("complete", True))
    date_coverage = coverage.get("date_coverage") or {}
    temporal = bool(date_coverage.get("complete_through_available_cutoff", date_coverage.get("complete", interval_complete)))
    rows = []
    for item in equipment:
        equipment_id = str(item["equipment_id"])
        allocation = (record.get("allocations") or {}).get(equipment_id)
        exists = isinstance(allocation, dict)
        allocation = allocation if exists else {}
        category = allocation.get("categories") if isinstance(allocation.get("categories"), dict) else {}
        percentage = _classification_coverage(allocation)
        meter = _number(allocation.get("meter_kwh"))
        stored_quality = allocation.get("quality")
        enabled_device = item.get("enabled", True)
        gates = {"enabled": enabled_device, "temporal_complete_through_cutoff": temporal,
                 "allocation_present": exists, "meter_numeric": meter is not None,
                 "coverage_known": percentage is not None,
                 "coverage_at_least_99_999_percent": percentage is not None and percentage >= 99.999,
                 "canonical_quality_eligible": stored_quality not in {"missing", "poor", "missing_counter", "unreconciled"}}
        canonical = canonical_parts.get(equipment_id) or {}
        details = {key: allocation.get(key) for key in (
            "meter_kwh", "residual_kwh", "raw_residual_before_reconciliation_kwh", "uncertain_residual_kwh", "reported_assumed_heating_kwh",
            "heating_assumed_unknown_mode_kwh", "heating_assumed_residual_kwh",
            "raw_unassigned_before_fallback_kwh", "remaining_unassigned_after_fallback_kwh",
            "positive_reconciliation_residual_kwh", "signed_overallocation_or_reconciliation_error_kwh",
            "covered_seconds", "period_seconds", "expected_seconds", "quality",
            "classification_source", "authoritative_counter_source", "checkpoint_intervals",
            "assumed_heating_reporting", "assumed_mode_reasons_kwh", "reset_count", "rejected_count")}
        details["raw_categories_kwh"] = category
        raw_values = [_number(value) for value in category.values()]
        details["meter_minus_raw_categories_kwh"] = (meter - sum(raw_values)
            if meter is not None and raw_values and all(value is not None for value in raw_values) else None)
        details["classification_coverage_percent"] = percentage
        details["source_provenance"] = _provenance(allocation.get("source_provenance"))
        details["checkpoint_source_provenance"] = [_provenance(value) for value in (allocation.get("checkpoint_source_provenance") or []) if isinstance(value, dict)]
        details["canonical_known"] = {key: canonical.get(key) for key in ("known_confirmed_heating_kwh", "known_assumed_heating_kwh",
            "known_selected_heating_kwh", "known_estimated_heating_kwh", "known_dhw_kwh", "known_idle_kwh", "unknown_kwh", "residual_kwh")}
        details["completeness_gates"] = gates
        details["canonical_equipment_eligible"] = bool(all(gates.values()))
        details["failed_gates"] = [name for name, passed in gates.items() if not passed]
        rows.append({**item, **details})
    def failure_reasons(kinds):
        failures = [{"equipment_id": item["equipment_id"], "failed_gates": item["failed_gates"]}
                    for item in rows if item.get("enabled", True) and item.get("kind") in kinds and item["failed_gates"]]
        if "heat_pump" in kinds and not any(item.get("enabled", True) and item.get("kind") == "heat_pump" for item in rows):
            failures.append({"equipment_id": None, "failed_gates": ["no_enabled_heat_pump"]})
        return failures
    heating_failures = failure_reasons({"heat_pump", "air_conditioner"})
    for item in rows:
        known = item.get("canonical_known") or {}
        if item.get("enabled", True) and item.get("kind") == "heat_pump" and (_number(known.get("known_assumed_heating_kwh")) or 0) > 0:
            heating_failures.append({"equipment_id": item["equipment_id"], "failed_gates": ["assumed_heating_not_canonical"]})
    dhw_failures = failure_reasons({"heat_pump"})
    for item in heating_failures:
        if "assumed_heating_not_canonical" in item["failed_gates"]:
            dhw_failures.append({"equipment_id": item["equipment_id"], "failed_gates": ["assumed_mode_could_include_dhw"]})
    # Sum only canonical known components; never add raw residual or unknown again.
    def component_sum(keys, kind=None):
        parts = [item for item in rows if item.get("enabled", True) and (kind is None or item.get("kind") == kind)]
        present = [item for item in parts if item.get("canonical_known") and
                   any(_number(item["canonical_known"].get(key)) is not None for key in keys)]
        return sum(sum(_number(item["canonical_known"].get(key)) or 0.0 for key in keys) for item in present) if present else None
    calculated_heating = component_sum(("known_confirmed_heating_kwh", "known_assumed_heating_kwh",
                                        "known_selected_heating_kwh", "known_estimated_heating_kwh"))
    calculated_dhw = component_sum(("known_dhw_kwh",), "heat_pump")
    def comparison(key, calculated):
        displayed = energy.get(key)
        return {"history_subtotal_kwh": displayed, "equipment_components_kwh": calculated,
                "difference_kwh": displayed-calculated if _number(displayed) is not None and calculated is not None else None}
    relevant = ("household_kwh", "known_space_heating_kwh", "known_dhw_kwh", "space_heating_kwh",
                "dhw_kwh", "heating_and_dhw_kwh", "known_hvac_meter_kwh", "unknown_kwh")
    return {"local_date": day, "timezone": timezone, "record_revision": record.get("revision"),
            "period_start_utc": record.get("period_start_utc"), "period_end_utc": record.get("period_end_utc"),
            "stored_quality": record.get("quality"), "derived_quality": derived.get("quality"),
            "quality_layers": quality, "canonical": {**{key: energy.get(key) for key in relevant},
                "completeness": energy.get("completeness"), "complete": energy.get("complete"),
                "incompleteness_reasons": energy.get("incompleteness_reasons")},
            "history_subtotal_reconciliation": {"heating": comparison("known_space_heating_kwh", calculated_heating),
                                                "dhw": comparison("known_dhw_kwh", calculated_dhw)},
            "equipment": rows, "canonical_heating_unavailable_reasons": heating_failures if energy.get("space_heating_kwh") is None else [],
            "canonical_dhw_unavailable_reasons": dhw_failures if energy.get("dhw_kwh") is None else [],
            "notes": ["Known subtotals are the canonical History values; assumed and residual evidence can overlap and must not be added twice.",
                      "A stored partial quality can make daily quality partial while the separate canonical equipment quality gate remains eligible."]}


def checkpoint_diagnostic(record, equipment, checkpoints, timezone, cycle_hours=6):
    """Describe current stored checkpoint payloads; do not infer missing intervals."""
    boundaries = cycle_boundaries(date.fromisoformat(record["local_date"]), timezone, cycle_hours)
    expected = [(a.isoformat(), b.isoformat()) for a, b in zip(boundaries, boundaries[1:])]
    output = []
    for item in equipment:
        equipment_id = str(item["equipment_id"])
        stored = [row for row in checkpoints if row.get("device") == equipment_id]
        slots = {(row["interval_start_utc"], row["interval_end_utc"]): row for row in stored}
        matched = [slots[slot] for slot in expected if slot in slots]
        entries = []
        for row in stored:
            payload = row.get("payload") if isinstance(row.get("payload"), dict) else {}
            covered, period = _number(payload.get("covered_seconds")), _number(payload.get("period_seconds"))
            gap = (period-covered if covered is not None and period is not None and isfinite(covered)
                   and isfinite(period) and 0 <= covered <= period else None)
            after_daily = None
            try:
                after_daily = datetime.fromisoformat(row["updated_at"]) > datetime.fromisoformat(record["updated_at"])
            except (KeyError, ValueError, TypeError):
                pass
            entries.append({"interval_start_utc": row["interval_start_utc"], "interval_end_utc": row["interval_end_utc"],
                "matches_current_cycle_boundaries": (row["interval_start_utc"], row["interval_end_utc"]) in expected,
                "meter_kwh": payload.get("meter_kwh"), "categories_kwh": payload.get("allocations_kwh"),
                "residual_kwh": payload.get("residual_kwh"), "covered_seconds": covered, "period_seconds": period,
                "uncovered_seconds": gap, "coverage_percent": payload.get("coverage_percent"), "quality": payload.get("quality"),
                "reset_count": payload.get("reset_count"), "rejected_count": payload.get("rejected_count"),
                "source_provenance": _provenance(payload.get("source_provenance")), "collected_at": payload.get("collected_at"),
                "updated_at": row.get("updated_at"), "updated_after_daily_record": after_daily, "checksum": row.get("checksum"),
                "uncovered_intervals": None, "uncovered_interval_reason": "not recorded in checkpoint payload"})
        covered_values = [_number((row.get("payload") if isinstance(row.get("payload"), dict) else {}).get("covered_seconds")) for row in matched]
        coverage_sum = (sum(covered_values) if matched and all(v is not None and isfinite(v) for v in covered_values) else None)
        daily_allocation = (record.get("allocations") or {}).get(equipment_id) or {}
        daily_covered = _number(daily_allocation.get("covered_seconds"))
        comparable = bool(expected and len(matched) == len(expected)
                          and daily_allocation.get("checkpoint_intervals") == len(expected))
        output.append({"equipment_id": equipment_id, "enabled": item.get("enabled", True),
            "current_boundary_matches": len(matched), "daily_record_checkpoint_count": daily_allocation.get("checkpoint_intervals"),
            "missing_current_boundaries": [{"start_utc": a, "end_utc": b} for a,b in expected if (a,b) not in slots],
            "current_matched_covered_seconds": coverage_sum, "daily_record_covered_seconds": daily_covered,
            "covered_seconds_difference": coverage_sum-daily_covered if comparable and coverage_sum is not None and daily_covered is not None else None,
            "coverage_comparison_status": "current_full_set_only_not_historical_identity" if comparable else "incomplete_or_unknown_checkpoint_set",
            "checkpoints": entries})
    return {"current_cycle_hours": cycle_hours, "equipment": output,
            "limitations": ["Matching uses the current cycle configuration, which may differ from the configuration used at daily aggregation.",
                "Current checkpoint rows may have changed since daily aggregation; matching boundaries and totals do not prove historical identity.",
                "Checkpoint payloads do not store the times or reasons for uncovered intervals, nor the original power or mode observations.",
                "Recorder evidence must be inspected separately; this export does not query or reprocess it."]}
