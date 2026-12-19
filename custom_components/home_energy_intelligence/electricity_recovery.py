"""Prepare, but do not write, strict historical preview evidence."""

from __future__ import annotations

from datetime import UTC, date, datetime
import calendar
import csv
from decimal import Decimal, InvalidOperation
import io
import json
from math import isfinite
from typing import Any
from zoneinfo import ZoneInfo

from .timeutils import local_day_bounds


def parse_site_reconstruction(text: str, timezone: str) -> dict[str, Any]:
    """Validate one uploaded month as non-persistent, source-unverified estimates."""
    if not isinstance(text, str) or len(text.encode("utf-8")) > 131072:
        raise ValueError("CSV exceeds the 128 KiB limit")
    reader = csv.DictReader(io.StringIO(text))
    required = {"date", "household_indicative_kwh", "household_all_three_exact_midnight"}
    for key in ("pv", "import", "export"):
        required.update(f"{key}_{suffix}" for suffix in ("first_time_local", "last_time_local", "readings", "first_last_kwh", "candidate_kwh", "quality", "start_gap_min", "end_gap_min", "midnight_reading", "next_midnight_reading", "midnight_to_midnight_kwh"))
    if not reader.fieldnames or len(reader.fieldnames) != len(set(reader.fieldnames)) or not required.issubset(reader.fieldnames):
        raise ValueError("CSV columns are missing or duplicated")
    zone = ZoneInfo(timezone)
    rows = []
    def number(value, label):
        try:
            result = Decimal(value)
        except (InvalidOperation, TypeError, ValueError):
            raise ValueError(f"Invalid {label}") from None
        if not result.is_finite() or result < 0 or not isfinite(float(result)):
            raise ValueError(f"Invalid {label}")
        return result
    for raw in reader:
        if len(rows) >= 31 or None in raw:
            raise ValueError("Invalid row count or unexpected columns")
        try:
            day = date.fromisoformat(raw["date"])
            start, end = local_day_bounds(day, timezone)
            values, details = {}, {}
            for key in ("pv", "import", "export"):
                first = datetime.fromisoformat(raw[f"{key}_first_time_local"])
                last = datetime.fromisoformat(raw[f"{key}_last_time_local"])
                if (first.tzinfo is None or last.tzinfo is None or not start <= first.astimezone(UTC) <= last.astimezone(UTC) < end
                        or first.utcoffset() != first.astimezone(zone).utcoffset() or last.utcoffset() != last.astimezone(zone).utcoffset()):
                    raise ValueError(f"Invalid {key} timestamps for {day}")
                gaps = ((first.astimezone(UTC)-start).total_seconds()/60, (end-last.astimezone(UTC)).total_seconds()/60)
                if any(abs(actual-float(number(raw[f"{key}_{which}_gap_min"], "gap"))) > 0.0001 for actual, which in zip(gaps, ("start", "end"), strict=True)):
                    raise ValueError(f"Invalid {key} boundary gaps for {day}")
                if int(raw[f"{key}_readings"]) < 2:
                    raise ValueError(f"Insufficient {key} readings for {day}")
                quality = raw[f"{key}_quality"]
                if quality not in {"exact_midnight", "observed_day_partial_boundaries"}:
                    raise ValueError(f"Invalid {key} quality for {day}")
                candidate = number(raw[f"{key}_candidate_kwh"], "candidate")
                basis = number(raw[f"{key}_midnight_to_midnight_kwh"] if quality == "exact_midnight" else raw[f"{key}_first_last_kwh"], "basis")
                if candidate != basis:
                    raise ValueError(f"Inconsistent {key} candidate for {day}")
                if quality == "exact_midnight":
                    delta = number(raw[f"{key}_next_midnight_reading"], "end counter") - number(raw[f"{key}_midnight_reading"], "start counter")
                    if abs(delta-basis) > Decimal("0.0001"):
                        raise ValueError(f"Inconsistent {key} counter difference for {day}")
                values[key] = candidate
                details[key] = {"value_kwh": float(candidate), "quality": quality, "first_local": first.isoformat(), "last_local": last.isoformat(), "start_gap_min": gaps[0], "end_gap_min": gaps[1], "source_entity_id": None, "source_identity_status": "not_provided", "endpoint_timestamps_verified": False}
            household = number(raw["household_indicative_kwh"], "household")
            if abs(values["pv"] + values["import"] - values["export"] - household) > Decimal("0.0001"):
                raise ValueError(f"Inconsistent indicative household balance for {day}")
            if raw["household_all_three_exact_midnight"] not in {"True", "False"}:
                raise ValueError(f"Invalid household quality for {day}")
            rows.append({"local_date": day.isoformat(), "sources": details, "household_indicative_kwh": float(household), "household_status": "historical_estimate_unaligned", "authoritative": False})
        except (KeyError, TypeError, OverflowError) as error:
            raise ValueError("Invalid reconstruction row") from error
    if not rows:
        raise ValueError("CSV contains no dates")
    first = date.fromisoformat(rows[0]["local_date"])
    expected = {f"{first.year:04d}-{first.month:02d}-{day:02d}" for day in range(1, calendar.monthrange(first.year, first.month)[1]+1)}
    if len(rows) != len(expected) or {row["local_date"] for row in rows} != expected:
        raise ValueError("CSV must contain every date of one calendar month exactly once")
    rows.sort(key=lambda row: row["local_date"])
    return {"month": first.strftime("%Y-%m"), "timezone": timezone, "rows": rows, "unit": "kWh asserted by CSV column names", "source_identity_status": "not_provided", "stored": False}


def _interval_union(intervals):
    result = []
    for start, end in sorted(intervals):
        if result and start <= result[-1][1]:
            result[-1] = (result[-1][0], max(end, result[-1][1]))
        else:
            result.append((start, end))
    return result


def recovery_interval_diagnostics(evidence, occupied, rows, timezone):
    """Compare independently recorded intervals; never infer coverage from totals."""
    occupied = set(occupied)
    by_key = {}
    for item in [*evidence.get("records", []), *evidence.get("ambiguous", [])]:
        key = (item.get("local_date"), item.get("source_key"))
        if key[1] and key[1].startswith("equipment.") and (key in occupied or (key[0], "*") in occupied):
            by_key.setdefault(key, []).append(item)
    by_day = {}
    for row in rows:
        by_day.setdefault(row.get("local_date"), []).append(row)
    result = []
    for (day, key), versions in sorted(by_key.items()):
        if len(versions) != 1 or "source_entity_id" not in versions[0]:
            start, end = local_day_bounds(date.fromisoformat(day), timezone)
            result.append({"local_date": day, "equipment_id": key.removeprefix("equipment."),
                           "source_entity_id": None, "day_seconds": (end-start).total_seconds(),
                           "authoritative_intervals": [], "authoritative_intervals_complete": False,
                           "recovered_intervals": None, "authoritative_kwh": None, "recovered_kwh": None,
                           "overlap_seconds": None, "nonoverlap_seconds": None,
                           "unknown_seconds": (end-start).total_seconds(), "reason": "ambiguous_evidence"})
            continue
        item = versions[0]
        start, end = local_day_bounds(date.fromisoformat(day), timezone)
        duration = (end-start).total_seconds()
        device = key.removeprefix("equipment.")
        windows, daily_values, hourly_values = [], [], []
        uncertain, matched = False, False
        for row in by_day.get(day, []):
            try:
                payload = json.loads(row["payload_json"])
                allocation = payload.get("allocations", {}).get(device)
                if not isinstance(allocation, dict):
                    continue
                meter = allocation.get("meter_kwh")
                if meter is None and not allocation.get("categories"):
                    continue
                matched = True
                value = float(meter) if meter is not None else None
                if value is not None and (not isfinite(value) or value < 0):
                    value = None
                if row["kind"] == "daily":
                    daily_values.append(value)
                    uncertain = True  # A daily meter does not locate its coverage.
                    continue
                left = datetime.fromisoformat(row["start_utc"].replace("Z", "+00:00"))
                right = datetime.fromisoformat(row["end_utc"].replace("Z", "+00:00"))
                if left.tzinfo is None or right.tzinfo is None or left < start or right > end or right <= left:
                    raise ValueError("invalid hourly bounds")
                provenance = allocation.get("source_provenance") or {}
                seconds = (right-left).total_seconds()
                covered = provenance.get("meter_coverage_seconds")
                identity = provenance.get("energy_entity_id")
                if (value is not None and isinstance(covered, (int, float)) and abs(covered-seconds) < 1e-6
                        and allocation.get("quality") == "good" and identity == item.get("source_entity_id")):
                    windows.append((left, right))
                else:
                    uncertain = True
                hourly_values.append((left, right, value))
            except (ValueError, TypeError, KeyError, AttributeError):
                uncertain = True
        merged = _interval_union(windows)
        covered_seconds = sum((b-a).total_seconds() for a, b in merged)
        # Even a daily record is fully located when independent hourly intervals cover the day.
        authoritative_exact = matched and (not uncertain or covered_seconds >= duration)
        recovered = []
        provenance = item.get("source_provenance") or {}
        recorded = provenance.get("meter_supported_intervals_utc")
        try:
            if not isinstance(recorded, list) or provenance.get("energy_entity_id") != item.get("source_entity_id"):
                raise ValueError("no exact recovered intervals")
            for interval in recorded:
                a = datetime.fromisoformat(interval["start"].replace("Z", "+00:00"))
                b = datetime.fromisoformat(interval["end"].replace("Z", "+00:00"))
                if a.tzinfo is None or b.tzinfo is None or a < start or b > end or b <= a:
                    raise ValueError("invalid recovered interval")
                recovered.append((a, b))
            recovered = _interval_union(recovered)
            reported_seconds = float(item["meter_coverage_seconds"])
            if not isfinite(reported_seconds) or abs(sum((b-a).total_seconds() for a, b in recovered) - reported_seconds) > 1e-6:
                raise ValueError("inconsistent coverage")
        except (KeyError, TypeError, ValueError, AttributeError):
            recovered = None
        intersection = None
        nonoverlap = None
        unknown = duration
        if authoritative_exact and recovered is not None:
            intersection = sum(max(0, (min(b, d)-max(a, c)).total_seconds()) for a, b in merged for c, d in recovered)
            supported = sum((b-a).total_seconds() for a, b in recovered)
            nonoverlap = supported - intersection
            unknown = duration - supported
        valid_hours = [v for _, _, v in hourly_values if v is not None]
        hour_windows = [(a, b) for a, b, _ in hourly_values]
        duplicate_hours = sum((b-a).total_seconds() for a, b in hour_windows) != sum((b-a).total_seconds() for a, b in _interval_union(hour_windows))
        authoritative_kwh = daily_values[0] if len(daily_values) == 1 else (sum(valid_hours) if not daily_values and valid_hours and not duplicate_hours else None)
        result.append({"local_date": day, "equipment_id": device, "source_entity_id": item.get("source_entity_id"),
                       "day_seconds": duration, "authoritative_intervals": [{"start": a.astimezone(UTC).isoformat(), "end": b.astimezone(UTC).isoformat()} for a, b in merged],
                       "authoritative_intervals_complete": authoritative_exact,
                       "recovered_intervals": None if recovered is None else [{"start": a.astimezone(UTC).isoformat(), "end": b.astimezone(UTC).isoformat()} for a, b in recovered],
                       "authoritative_kwh": authoritative_kwh, "recovered_kwh": item.get("meter_kwh"),
                       "overlap_seconds": intersection, "nonoverlap_seconds": nonoverlap, "unknown_seconds": unknown})
    return result


def recovered_heating_points(evidence, occupied, daily_records, equipment, outdoor_source, timezone, minimum_coverage):
    """Join independently qualified source-days; never merge them into canonical totals."""
    from math import isfinite

    points, excluded = [], list(evidence.get("ambiguous", []))
    devices = {f"equipment.{item.equipment_id}": item for item in equipment if item.enabled}
    temperatures = {record.get("local_date"): record for record in daily_records}
    occupied = set(occupied)
    for item in evidence.get("records", []):
        key, day = item.get("source_key"), item.get("local_date")
        device = devices.get(key)
        if not device:
            continue
        reason = None
        try:
            local_date = date.fromisoformat(day)
            start, end = local_day_bounds(local_date, timezone)
            if not device.commissioning_date:
                reason = "commissioning_date_unknown"
            elif local_date < date.fromisoformat(device.commissioning_date):
                reason = "before_commissioning"
            mappings = [m for m in device.historical_energy_mappings if date.fromisoformat(m["start_date"]) <= local_date <= (date.fromisoformat(m["end_date"]) if "end_date" in m else date.max)]
            if not reason and (len(mappings) != 1 or mappings[0]["entity_id"] != item.get("source_entity_id")):
                reason = "historical_mapping_unverified_or_mismatched"
            if not reason and ((day, key) in occupied or (day, "*") in occupied):
                reason = "overlapping_authoritative_source_day"
            if not reason and (datetime.fromisoformat(item["interval_start_utc"]) != start or datetime.fromisoformat(item["interval_end_utc"]) != end):
                reason = "electricity_interval_mismatch"
            categories = item.get("categories") or {}
            names = ("confirmed_heating", "heating_assumed") if device.kind == "heat_pump" else ("heating_selected",)
            values = {name: categories[name] for name in names if name in categories}
            if not reason and not values:
                reason = "heating_classification_unavailable"
            if not reason and not sum(values.values()) and (categories.get("unknown", 0) or item.get("residual_kwh")):
                reason = "heating_classification_unavailable"
            temp = (temperatures.get(day, {}).get("temperatures") or {}).get(outdoor_source.source_id, {}) if outdoor_source else {}
            provenance = temp.get("source_provenance") or {}
            mean, coverage = temp.get("mean"), temp.get("coverage_percent")
            if not reason and (not outdoor_source or outdoor_source.role != "outdoor" or provenance.get("role") != "outdoor" or provenance.get("entity_id") != outdoor_source.entity_id or "attribute" not in provenance or provenance.get("attribute") != outdoor_source.attribute):
                reason = "outdoor_source_identity_unverified"
            if not reason:
                effective = provenance.get("mapping_effective_at")
                effective_end = provenance.get("mapping_effective_end")
                if not effective or datetime.fromisoformat(effective.replace("Z", "+00:00")) > start or (effective_end and datetime.fromisoformat(effective_end.replace("Z", "+00:00")) < end):
                    reason = "outdoor_mapping_interval_unverified"
            if not reason and (temp.get("period_start_utc") != start.isoformat() or temp.get("period_end_utc") != end.isoformat()):
                reason = "outdoor_interval_unverified"
            if not reason and (not isinstance(mean, (int, float)) or not isfinite(mean) or mean in (-55, 155) or temp.get("quality") not in ("good", "filtered", "partial") or coverage is None or coverage < minimum_coverage):
                reason = "outdoor_temperature_invalid_or_incomplete"
            if reason:
                detail = reason
                if reason == "historical_mapping_unverified_or_mismatched":
                    detail = "missing_mapping" if not mappings else "ambiguous_mapping" if len(mappings) > 1 else "mismatched_entity_id"
                elif reason == "heating_classification_unavailable" and item.get("residual_kwh"):
                    detail = "source_reconciliation_unresolved"
                excluded.append({"local_date": day, "source_key": key, "reason": reason,
                                 "diagnostic_reason": detail, "meter_kwh": item.get("meter_kwh"),
                                 "source_entity_id": item.get("source_entity_id"),
                                 "mapping_entity_ids": [m.get("entity_id") for m in mappings],
                                 "outdoor_coverage_percent": coverage,
                                 "recovered_meter_coverage_seconds": item.get("meter_coverage_seconds"),
                                 "blocked_source_day_seconds": (end-start).total_seconds() if reason == "overlapping_authoritative_source_day" else None})
                continue
            points.append({"local_date": day, "equipment_id": device.equipment_id, "display_name": device.display_name,
                           "source_entity_id": item["source_entity_id"], "mapping_entity_ids": [mappings[0]["entity_id"]], "meter_kwh": item.get("meter_kwh"), "outdoor_mean_c": mean,
                           "outdoor_coverage_percent": coverage, "heating_kwh": sum(values.values()),
                           "categories": values, "meter_coverage_seconds": item.get("meter_coverage_seconds"),
                           "classification_coverage_seconds": item.get("classification_coverage_seconds"),
                           "day_seconds": (end-start).total_seconds(), "quality": "provisional; historical source mapping confirmed"})
        except (TypeError, ValueError, KeyError, AttributeError):
            excluded.append({"local_date": day, "source_key": key, "reason": "invalid_evidence"})
    # Source-day observations only: do not fill absent or overlapping devices
    # from canonical aggregates whose precise intervals may be unknown.
    required = {item.equipment_id: item.display_name for item in equipment
                if item.enabled and item.kind in ("heat_pump", "air_conditioner")}
    grouped = {}
    for point in points:
        grouped.setdefault(point["local_date"], []).append(point)
    whole_house = []
    for day, components in sorted(grouped.items()):
        present = {item["equipment_id"] for item in components}
        missing = [{"equipment_id": key, "display_name": name,
                    "reason": next((entry.get("reason") or "conflicting_evidence" for entry in excluded
                                    if entry.get("local_date") == day and entry.get("source_key") == f"equipment.{key}"), "source_evidence_unavailable")}
                   for key, name in required.items() if key not in present]
        whole_house.append({"local_date": day, "outdoor_mean_c": components[0]["outdoor_mean_c"],
                            "outdoor_coverage_percent": components[0]["outdoor_coverage_percent"],
                            "known_heating_kwh": sum(item["heating_kwh"] for item in components),
                            "components": components, "missing_sources": missing,
                            "expected_equipment_count": len(required), "quality": "provisional partial known subtotal"})
    return {"points": points, "excluded": excluded, "whole_house": whole_house}


def prepare_recovery_day(preview: dict[str, Any], timezone: str) -> dict[str, Any]:
    """Build provisional day evidence without modifying the preview or database."""
    day = date.fromisoformat(preview["local_date"])
    start, end = local_day_bounds(day, timezone)
    records, skipped = [], []
    common = {"local_date": day.isoformat(), "timezone": timezone,
              "interval_start_utc": start.isoformat(), "interval_end_utc": end.isoformat(),
              "verification_status": "provisional", "calculation_version": "historical-preview-v1",
              "historical_mapping_quality": "unverified historical mapping",
              "preview_mapping_context": preview.get("historical_mapping_quality", "unverified")}
    for device, allocation in preview.get("allocations", {}).items():
        identity = allocation.get("source_provenance", {}).get("energy_entity_id")
        meter = allocation.get("meter_kwh")
        if not identity or not isinstance(meter, (int, float)) or not isfinite(meter) or meter < 0:
            skipped.append({"source_key": f"equipment.{device}", "reason": "missing_identity_or_meter"})
            continue
        records.append({**common, "source_key": f"equipment.{device}", "source_entity_id": identity,
                        "meter_kwh": meter, "categories": allocation.get("categories", {}),
                        "residual_kwh": allocation.get("residual_kwh"),
                        "meter_coverage_seconds": allocation.get("source_provenance", {}).get("meter_coverage_seconds"),
                        "classification_coverage_seconds": allocation.get("classification_coverage_seconds"),
                        "source_provenance": allocation.get("source_provenance", {}),
                        "counter_source": allocation.get("authoritative_counter_source"),
                        "quality": allocation.get("quality"), "reset_count": allocation.get("reset_count"),
                        "rejected_count": allocation.get("rejected_count"),
                        "errors": [item for item in preview.get("errors", []) if item.get("source", "").startswith(f"equipment.{device}.")]})
    for key, site in preview.get("site", {}).items():
        identity, meter = site.get("entity_id"), site.get("meter_kwh")
        if not identity or not isinstance(meter, (int, float)) or not isfinite(meter) or meter < 0:
            skipped.append({"source_key": f"site.{key}", "reason": "missing_identity_or_meter"})
            continue
        records.append({**common, "source_key": f"site.{key}", "source_entity_id": identity,
                        "meter_kwh": meter, "categories": {}, "residual_kwh": None,
                        "source_provenance": {"energy_entity_id": identity, "strict_influx_identity": bool(preview.get("evidence_only"))},
                        "meter_coverage_seconds": site.get("covered_seconds"), "quality": site.get("status"),
                        "counter_source": site.get("source"), "rejected_count": site.get("rejected_count"),
                        "reset_count": site.get("reset_count")})
    return {"local_date": day.isoformat(), "records": records, "skipped": skipped}


def summarize_provisional_evidence(evidence: dict[str, Any], excluded_dates: set,
                                   source_entities: dict[str, str]) -> dict[str, Any]:
    """Summarize separate provisional evidence without merging it into measured totals."""
    groups: dict[tuple[str, str], dict[str, Any]] = {}
    references: dict[tuple[str, str], dict[str, Any]] = {}
    skipped = list(evidence.get("ambiguous", []))
    for record in evidence.get("records", []):
        day, key = record.get("local_date", ""), record.get("source_key", "")
        if not source_entities.get(key) or source_entities[key] != record.get("source_entity_id"):
            skipped.append({"local_date": day, "source_key": key, "reason": "current_source_identity_mismatch"})
            continue
        overlap = day in excluded_dates or (day, key) in excluded_dates or (day, "*") in excluded_dates
        if overlap:
            skipped.append({"local_date": day, "source_key": key, "reason": "existing_electrical_record"})
        group = (references if overlap else groups).setdefault((day[:7], key), {"month": day[:7], "source_key": key,
            "source_entity_id": record["source_entity_id"], "meter_kwh": 0.0, "categories": {}, "residual_kwh": None, "days": 0,
            "coverage_seconds": None, "expected_seconds": 0.0, "coverage_unknown_days": 0, "sources": [], "mapping_statuses": [], "residual_unknown_days": 0,
            "quality": ("overlapping historical reference; non-additive; historical mapping unverified" if overlap else "provisional partial subtotal; historical mapping unverified")})
        group["meter_kwh"] += record["meter_kwh"]
        group["days"] += 1
        covered = record.get("meter_coverage_seconds")
        if isinstance(covered, (int, float)):
            group["coverage_seconds"] = (group["coverage_seconds"] or 0.0) + covered
        else:
            group["coverage_unknown_days"] += 1
        group["expected_seconds"] += (datetime.fromisoformat(record["interval_end_utc"]) - datetime.fromisoformat(record["interval_start_utc"])).total_seconds()
        source = record.get("counter_source")
        if source and source not in group["sources"]:
            group["sources"].append(source)
        applicability = record.get("mapping_applicability") or {}
        mapping_status = ("historical mapping unverified" if record.get("historical_mapping_quality") == "unverified historical mapping"
                          else "historical mapping applicability verified" if applicability.get("status") == "verified"
                          else "historical mapping status unavailable")
        if mapping_status not in group["mapping_statuses"]:
            group["mapping_statuses"].append(mapping_status)
        if record.get("residual_kwh") is not None:
            group["residual_kwh"] = (group["residual_kwh"] or 0.0) + record["residual_kwh"]
        else:
            group["residual_unknown_days"] += 1
        for category, value in record.get("categories", {}).items():
            group["categories"][category] = group["categories"].get(category, 0.0) + value
    return {"rows": list(groups.values()), "reference_rows": list(references.values()), "skipped": skipped}


def daily_site_recovery_evidence(evidence: dict[str, Any], occupied: set,
                                 source_entities: dict[str, str], timezone: str) -> dict[str, dict[str, Any]]:
    """Expose non-additive source-day subtotals without inventing matching intervals."""
    result: dict[str, dict[str, Any]] = {}
    for rejected in evidence.get("ambiguous", []):
        day, key = rejected.get("local_date"), rejected.get("source_key", "")
        if day and key in {"site.pv", "site.import", "site.export"}:
            result.setdefault(day, {})[key.removeprefix("site.")] = {"status": "excluded", "reason": rejected.get("reason", "ambiguous_versions")}
    for record in evidence.get("records", []):
        day, key = record.get("local_date"), record.get("source_key")
        if not day or key not in {"site.pv", "site.import", "site.export"}:
            continue
        field = key.removeprefix("site.")
        if field in result.get(day, {}):
            result[day][field] = {"status": "excluded", "reason": "ambiguous_versions"}
            continue
        entry: dict[str, Any] = {"status": "excluded", "source_entity_id": record.get("source_entity_id")}
        try:
            expected_start, expected_end = local_day_bounds(date.fromisoformat(day), timezone)
            begin = datetime.fromisoformat(record["interval_start_utc"])
            end = datetime.fromisoformat(record["interval_end_utc"])
            seconds = (expected_end - expected_start).total_seconds()
            value, covered = record.get("meter_kwh"), record.get("meter_coverage_seconds")
            if source_entities.get(key) != record.get("source_entity_id") or not source_entities.get(key):
                raise ValueError("source_identity_mismatch")
            if begin.tzinfo is None or end.tzinfo is None or begin != expected_start or end != expected_end:
                raise ValueError("local_day_interval_mismatch")
            if not isinstance(value, (int, float)) or isinstance(value, bool) or not isfinite(value) or value < 0:
                raise ValueError("invalid_meter_value")
            if not isinstance(covered, (int, float)) or isinstance(covered, bool) or not isfinite(covered) or covered <= 0 or covered > seconds + 1e-6:
                raise ValueError("invalid_meter_coverage")
            overlap = (day, key) in occupied or (day, "*") in occupied or day in occupied
            entry.update({"status": "overlapping_reference" if overlap else "provisional_partial",
                          "value_kwh": value, "coverage_seconds": covered, "expected_seconds": seconds,
                          "interval_start_utc": begin.isoformat(), "interval_end_utc": end.isoformat(),
                          "missing_interval_details": "not_recorded", "counter_source": record.get("counter_source"),
                          "mapping_status": record.get("historical_mapping_quality") or ("verified" if (record.get("mapping_applicability") or {}).get("status") == "verified" else "unavailable"),
                          "quality": record.get("quality"), "rejected_count": record.get("rejected_count")})
            recorded = (record.get("source_provenance") or {}).get("meter_supported_intervals_utc")
            if recorded is not None:
                if not isinstance(recorded, list) or not recorded:
                    raise ValueError("invalid_supported_intervals")
                windows = []
                for interval in recorded:
                    left = datetime.fromisoformat(interval["start"].replace("Z", "+00:00"))
                    right = datetime.fromisoformat(interval["end"].replace("Z", "+00:00"))
                    if left.tzinfo is None or right.tzinfo is None or not (expected_start <= left < right <= expected_end):
                        raise ValueError("invalid_supported_intervals")
                    windows.append((left, right))
                merged = _interval_union(windows)
                if abs(sum((right-left).total_seconds() for left, right in merged) - covered) > 1e-3:
                    raise ValueError("supported_interval_coverage_mismatch")
                missing, cursor = [], expected_start
                for left, right in merged:
                    if left > cursor:
                        missing.append({"start_utc": cursor.isoformat(), "end_utc": left.isoformat()})
                    cursor = max(cursor, right)
                if cursor < expected_end:
                    missing.append({"start_utc": cursor.isoformat(), "end_utc": expected_end.isoformat()})
                entry["missing_interval_details"] = "recorded"
                entry["missing_intervals_utc"] = missing
            if overlap:
                entry["reason"] = "existing_electrical_record"
        except (AttributeError, KeyError, TypeError, ValueError, OverflowError) as error:
            entry = {"status": "excluded", "source_entity_id": record.get("source_entity_id")}
            entry["reason"] = str(error) if isinstance(error, ValueError) else "invalid_evidence"
        result.setdefault(day, {})[field] = entry
    return result


RECOVERED_METRICS = {
    "recovered_ecodan_meter_kwh": ("heat_pump", None),
    "recovered_ecodan_confirmed_heating_kwh": ("heat_pump", "confirmed_heating"),
    "recovered_ecodan_assumed_heating_kwh": ("heat_pump", "heating_assumed"),
    "recovered_ecodan_dhw_kwh": ("heat_pump", "dhw"),
    "recovered_ecodan_unknown_kwh": ("heat_pump", "unknown"),
    "recovered_ac_selected_heating_kwh": ("air_conditioner", "heating_selected"),
    "recovered_ac_selected_cooling_kwh": ("air_conditioner", "cooling_selected"),
    "recovered_ac_meter_kwh": ("air_conditioner", None),
    "recovered_ac_unknown_kwh": ("air_conditioner", "unknown"),
    "recovered_pv_kwh": ("site.pv", None),
    "recovered_import_kwh": ("site.import", None),
    "recovered_export_kwh": ("site.export", None),
}


def add_recovered_presentation_metrics(report: dict[str, Any], summary: dict[str, Any], equipment: list[dict[str, Any]]) -> None:
    """Attach separate known subtotals and coverage, without changing canonical totals."""
    kinds = {f"equipment.{item['equipment_id']}": item.get("kind") for item in equipment if item.get("enabled", True)}
    kinds.update({key: key for key in ("site.pv", "site.import", "site.export")})
    # A generic heat-pump mapping cannot identify Ecodan when multiple heat pumps exist.
    unique_heat_pump = sum(kind == "heat_pump" for kind in kinds.values()) == 1
    rows = {row["month"]: row for row in report.get("rows", [])}
    for is_reference, item in [(False, item) for item in summary.get("rows", [])] + [(True, item) for item in summary.get("reference_rows", [])]:
        row = rows.get(item.get("month"))
        if row is None:
            continue
        for metric, (kind, category) in RECOVERED_METRICS.items():
            if kinds.get(item.get("source_key")) != kind or (kind == "heat_pump" and not unique_heat_pump):
                continue
            value = item.get("meter_kwh") if category is None else item.get("categories", {}).get(category)
            if value is None:
                continue
            if is_reference:
                metric = metric.replace("recovered_", "recovered_reference_", 1)
            row[metric] = (row.get(metric) or 0.0) + value
            row.setdefault("recovered_metric_evidence", {}).setdefault(metric, []).append({
                "source_key": item["source_key"], "source_entity_id": item["source_entity_id"],
                "sources": item.get("sources", []), "coverage_seconds": item.get("coverage_seconds"),
                "expected_seconds": item.get("expected_seconds"), "days": item.get("days"),
                "coverage_unknown_days": item.get("coverage_unknown_days", 0),
                "recovery_kind": "overlapping_reference" if is_reference else "non_overlapping_provisional",
                "quality": item.get("quality")})
    for row in rows.values():
        row["recovered_excluded"] = [item for item in summary.get("skipped", []) if str(item.get("local_date", "")).startswith(row["month"])]
