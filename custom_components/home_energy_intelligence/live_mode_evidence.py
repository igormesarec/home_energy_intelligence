"""Read-only, point-in-time Home Assistant reporting evidence for an HVAC mode source.

This is diagnostic provenance, never an allocation or device-health decision.
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any


_UNAVAILABLE = frozenset({"unknown", "unavailable", "none", ""})


def _timestamp(value: Any) -> str | None:
    """Return a real, timezone-aware HA timestamp without inventing a fallback."""
    if not isinstance(value, datetime) or value.tzinfo is None or value.utcoffset() is None:
        return None
    return value.astimezone(UTC).isoformat()


def _age_seconds(value: Any, now: datetime) -> float | None:
    if _timestamp(value) is None:
        return None
    age = (now - value.astimezone(UTC)).total_seconds()
    return round(age, 3) if age >= 0 else None


def build_live_mode_evidence(
    *,
    equipment_id: str,
    entity_id: str,
    state: Any | None,
    mapping: dict[str, str],
    state_attribute: str | None,
    owner_domain: str | None,
    registry_linked: bool,
    now: datetime,
) -> dict[str, Any]:
    """Describe a single HA state snapshot; do not infer physical-device freshness.

    ``owner_domain`` comes from HA's entity registry/config entry, not from an
    entity ID prefix, the device name or MELCloud documentation.
    """
    if _timestamp(now) is None:
        raise ValueError("An aware snapshot time is required")
    now = now.astimezone(UTC)
    raw_state = (
        state.attributes.get(state_attribute)
        if state is not None and state_attribute
        else state.state if state is not None else None
    )
    state_value = str(raw_state).strip() if raw_state is not None else None
    if state is None:
        status = "missing_entity"
    elif (str(state.state).lower() in _UNAVAILABLE
          or state_value is None or state_value.lower() in _UNAVAILABLE):
        status = "explicit_unknown_or_unavailable"
    else:
        status = "reported_value"
    map_lower = {str(key).lower(): val for key, val in mapping.items()}
    mapped = map_lower.get(state_value.lower()) if status == "reported_value" else None
    if registry_linked and owner_domain == "melcloud_home":
        ownership = "verified_melcloud_home_domain"
    elif registry_linked and owner_domain:
        ownership = "verified_other_integration"
    else:
        ownership = "not_verified"

    last_changed = getattr(state, "last_changed", None)
    last_updated = getattr(state, "last_updated", None)
    last_reported = getattr(state, "last_reported", None)
    return {
        "contract_version": 3,
        "diagnostic_type": "live_mode_reporting_snapshot",
        "captured_at_utc": _timestamp(now),
        "equipment_id": equipment_id,
        "source_registration": {
            "entity_id": entity_id,
            "entity_registry_linked_to_config_entry": registry_linked,
            "config_entry_domain": owner_domain,
            "ownership_status": ownership,
        },
        "mode_evidence": {
            "entity_state_status": status,
            "reported_state": state_value,
            "state_attribute": state_attribute,
            "configured_category": mapped,
            "last_changed_utc": _timestamp(last_changed),
            "last_updated_utc": _timestamp(last_updated),
            "seconds_since_last_changed": _age_seconds(last_changed, now),
            "seconds_since_last_updated": _age_seconds(last_updated, now),
            "state_continuity": "last_known_value" if status == "reported_value" else "not_established",
        },
        "reporting_evidence": {
            "last_reported_utc": _timestamp(last_reported),
            "seconds_since_last_reported": _age_seconds(last_reported, now),
            "last_reported_available": _timestamp(last_reported) is not None,
            "report_proves": "home_assistant_entity_write_only",
            "original_device_observation_time_utc": None,
        },
        "communication_evidence": {
            "device_communication_health": "not_independently_verified",
            "device_observation_freshness": "unknown",
            "device_communication_last_success_utc": None,
            "cloud_connection_health": "not_measured",
        },
        "scope": {
            "read_only": True,
            "persists_observations": False,
            "historical_reprocessing": False,
            "changes_heating_dhw_allocation": False,
            "changes_cop_eligibility": False,
            "changes_completeness_threshold": False,
        },
        "limitations": [
            "This is a live HA state snapshot, not historical Recorder evidence.",
            "last_reported proves an entity write, not a fresh physical Ecodan reading.",
            "An unchanged mode may be valid even when last_changed is old.",
            "No independent cloud/device communication-health source was queried.",
            "Unknown timestamps remain null and future timestamps do not produce negative ages.",
        ],
    }
