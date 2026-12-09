"""Tests for v3 live, read-only mode-reporting evidence."""

from datetime import UTC, datetime, timedelta
from types import SimpleNamespace

import pytest

from custom_components.home_energy_intelligence.live_mode_evidence import build_live_mode_evidence

NOW = datetime(2026, 12, 8, 21, 11, tzinfo=UTC)
EARLIER = NOW - timedelta(minutes=19)
MAP = {"heating_zones": "confirmed_heating", "heating_water": "dhw"}


def snapshot(state, **kwargs):
    return build_live_mode_evidence(
        equipment_id="hp", entity_id="sensor.test_operation", state=state,
        mapping=MAP, state_attribute=None, owner_domain="melcloud_home",
        registry_linked=True, now=NOW, **kwargs
    )


def test_unchanged_mode_reported_again_is_not_a_device_heartbeat():
    state = SimpleNamespace(
        state="heating_zones", attributes={},
        last_changed=EARLIER, last_updated=EARLIER,
        last_reported=NOW - timedelta(seconds=20),
    )
    result = snapshot(state)
    assert result["contract_version"] == 3
    assert result["source_registration"]["ownership_status"] == "verified_melcloud_home_domain"
    assert result["mode_evidence"]["configured_category"] == "confirmed_heating"
    assert result["mode_evidence"]["seconds_since_last_changed"] == 1140
    assert result["mode_evidence"]["seconds_since_last_updated"] == 1140
    assert result["reporting_evidence"]["seconds_since_last_reported"] == 20
    assert result["communication_evidence"]["device_observation_freshness"] == "unknown"
    assert result["reporting_evidence"]["original_device_observation_time_utc"] is None
    assert all(value is False for key, value in result["scope"].items() if key != "read_only")


def test_attribute_only_update_preserves_changed_updated_distinction():
    state = SimpleNamespace(state="heating_zones", attributes={},
        last_changed=EARLIER, last_updated=NOW - timedelta(minutes=2),
        last_reported=NOW - timedelta(minutes=1))
    result = snapshot(state)
    assert result["mode_evidence"]["seconds_since_last_changed"] == 1140
    assert result["mode_evidence"]["seconds_since_last_updated"] == 120
    assert result["reporting_evidence"]["seconds_since_last_reported"] == 60


@pytest.mark.parametrize("value", ["unknown", "unavailable", "", None])
def test_missing_or_unavailable_is_never_confirmed(value):
    state = SimpleNamespace(state=value, attributes={},
        last_changed=EARLIER, last_updated=EARLIER, last_reported=NOW) if value is not None else None
    result = snapshot(state)
    assert result["mode_evidence"]["configured_category"] is None
    assert result["mode_evidence"]["state_continuity"] == "not_established"
    assert result["mode_evidence"]["entity_state_status"] == (
        "missing_entity" if value is None else "explicit_unknown_or_unavailable"
    )


def test_missing_last_reported_does_not_fall_back_to_last_updated():
    state = SimpleNamespace(state="heating_zones", attributes={},
        last_changed=EARLIER, last_updated=EARLIER)
    result = snapshot(state)
    assert result["reporting_evidence"]["last_reported_available"] is False
    assert result["reporting_evidence"]["last_reported_utc"] is None
    assert result["reporting_evidence"]["seconds_since_last_reported"] is None


def test_device_integration_ownership_is_not_assumed():
    state = SimpleNamespace(state="heating_water", attributes={},
        last_changed=NOW, last_updated=NOW, last_reported=NOW)
    result = build_live_mode_evidence(equipment_id="hp", entity_id="sensor.mode", state=state,
        mapping=MAP, state_attribute=None, owner_domain="melcloudhome", registry_linked=True, now=NOW)
    assert result["source_registration"]["ownership_status"] == "verified_other_integration"
    assert result["mode_evidence"]["configured_category"] == "dhw"
    result = build_live_mode_evidence(equipment_id="hp", entity_id="sensor.mode", state=state,
        mapping=MAP, state_attribute=None, owner_domain=None, registry_linked=False, now=NOW)
    assert result["source_registration"]["ownership_status"] == "not_verified"


def test_selected_climate_heat_cannot_be_promoted_to_confirmed_operation():
    state = SimpleNamespace(state="heat", attributes={},
        last_changed=NOW, last_updated=NOW, last_reported=NOW)
    result = build_live_mode_evidence(equipment_id="hp", entity_id="climate.heat", state=state,
        mapping={}, state_attribute=None, owner_domain="melcloud_home", registry_linked=True, now=NOW)
    assert result["mode_evidence"]["configured_category"] is None
    assert result["communication_evidence"]["device_communication_health"] == "not_independently_verified"


def test_attribute_mode_and_clock_skew_handled_without_inventing_freshness():
    state = SimpleNamespace(state="ok", attributes={"operation_mode": "heating_zones"},
        last_changed=NOW, last_updated=NOW, last_reported=NOW + timedelta(seconds=30))
    result = build_live_mode_evidence(equipment_id="hp", entity_id="sensor.mode", state=state,
        mapping=MAP, state_attribute="operation_mode", owner_domain="melcloud_home", registry_linked=True, now=NOW)
    assert result["mode_evidence"]["reported_state"] == "heating_zones"
    assert result["reporting_evidence"]["last_reported_utc"] is not None
    assert result["reporting_evidence"]["seconds_since_last_reported"] is None


def test_naive_snapshot_time_is_rejected():
    with pytest.raises(ValueError, match="aware"):
        build_live_mode_evidence(equipment_id="hp", entity_id="sensor.mode", state=None,
            mapping={}, state_attribute=None, owner_domain=None, registry_linked=False,
            now=datetime(2026, 12, 8))


def test_live_endpoint_blocks_non_admin_user():
    pytest.importorskip("homeassistant")
    from homeassistant.exceptions import Unauthorized
    from custom_components.home_energy_intelligence.websocket import ws_live_mode_evidence

    with pytest.raises(Unauthorized):
        ws_live_mode_evidence(None, SimpleNamespace(user=SimpleNamespace(is_admin=False)), {"id": 1})


@pytest.mark.asyncio
async def test_live_endpoint_only_reads_mapped_entity_and_exposes_registry_owner(monkeypatch):
    pytest.importorskip("homeassistant")
    from unittest.mock import Mock
    from homeassistant.helpers import entity_registry
    from custom_components.home_energy_intelligence import websocket

    state = SimpleNamespace(state="heating_zones", attributes={},
        last_changed=EARLIER, last_updated=EARLIER,
        last_reported=NOW-timedelta(seconds=10))
    getter = Mock(return_value=state)
    conn = SimpleNamespace(user=SimpleNamespace(is_admin=True),
        send_error=Mock(), send_result=Mock())
    registered = SimpleNamespace(config_entry_id="owned")
    monkeypatch.setattr(entity_registry, "async_get", lambda _h: SimpleNamespace(
        async_get=lambda entity_id: registered if entity_id == "sensor.mode" else None))
    coordinator = SimpleNamespace(config={"equipment": [{
        "equipment_id": "hp", "kind": "heat_pump", "display_name": "Pump",
        "enabled": True, "state_entity": "sensor.mode", "state_map": MAP}]})
    monkeypatch.setattr(websocket, "_coordinator", lambda _h: coordinator)
    hass = SimpleNamespace(states=SimpleNamespace(get=getter),
        config_entries=SimpleNamespace(async_get_entry=lambda _id: SimpleNamespace(domain="melcloud_home")))

    import inspect
    handler = inspect.unwrap(websocket.ws_live_mode_evidence)
    await handler(hass, conn, {"id": 7, "equipment_id": "hp"})
    conn.send_error.assert_not_called()
    conn.send_result.assert_called_once()
    import json
    response = conn.send_result.call_args.args[1]
    result = json.loads(response["json"])
    assert result["contract_version"] == 3
    assert result["source_registration"]["ownership_status"] == "verified_melcloud_home_domain"
    assert result["source_registration"]["entity_id"] == "sensor.mode"
    assert "owned" not in response["json"]
    assert "@" not in response["json"]
    assert result["communication_evidence"]["device_communication_health"] == "not_independently_verified"
    getter.assert_called_once_with("sensor.mode")


def test_unavailable_entity_does_not_expose_stale_attribute_as_current_mode():
    state = SimpleNamespace(state="unavailable", attributes={"operation_mode": "heating_zones"},
        last_changed=EARLIER, last_updated=EARLIER, last_reported=NOW)
    result = build_live_mode_evidence(equipment_id="hp", entity_id="sensor.mode", state=state,
        mapping=MAP, state_attribute="operation_mode", owner_domain=None, registry_linked=False, now=NOW)
    assert result["mode_evidence"]["entity_state_status"] == "explicit_unknown_or_unavailable"
    assert result["mode_evidence"]["configured_category"] is None
    assert result["mode_evidence"]["state_continuity"] == "not_established"
