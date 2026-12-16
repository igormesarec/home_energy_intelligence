from datetime import UTC, date, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock
import inspect
import json

import pytest

from custom_components.home_energy_intelligence.checkpoint_replay import build_checkpoint_recorder_replay, replay_checkpoint
from custom_components.home_energy_intelligence.models import NumericSample, StateSample


START = datetime(2026, 11, 13, 17, tzinfo=UTC)
MAP = {"heating_zones": "confirmed_heating", "heating_water": "dhw"}


def test_replay_preserves_normal_allocation_and_strict_unknown_after_expiry():
    end = START + timedelta(hours=6)
    power = [NumericSample(START+timedelta(minutes=15*i), 1000) for i in range(25)]
    counter = [NumericSample(START+timedelta(hours=i), i) for i in range(7)]
    mode = [StateSample(START, "heating_zones"), StateSample(START+timedelta(hours=3), "heating_water")]
    persisted = {"meter_kwh": 6, "covered_seconds": 21600, "allocations_kwh": {"confirmed_heating": 3, "dhw": 3}}
    result = replay_checkpoint(START, end, primary=mode, fallback=[], actual_dhw=[], power=power, counter=counter, state_map=MAP, persisted=persisted)
    assert result["comparison"]["reproduces_persisted"]
    assert result["current_rules"]["allocations_kwh"] == pytest.approx({"confirmed_heating": 3, "dhw": 3})
    assert result["strict_historical"]["allocations_kwh"]["unknown"] == pytest.approx(4)
    assert sum(s["reported_allocation_kwh"] for s in result["segments"] if s["reported_allocation_kwh"] is not None) == pytest.approx(6)


def test_missing_boundaries_unavailable_mode_and_stale_power_are_explicit():
    end = START+timedelta(minutes=20)
    result = replay_checkpoint(START, end, primary=[StateSample(START+timedelta(minutes=2), "unavailable")],
        fallback=[], actual_dhw=[], power=[NumericSample(START+timedelta(minutes=3), 1000),
        NumericSample(START+timedelta(minutes=12), None)], counter=[], state_map=MAP,
        maximum_power_gap=timedelta(minutes=5))
    skipped = [s for s in result["segments"] if s["status"] == "skipped"]
    assert "missing_mode" in skipped[0]["skip_reasons"]
    assert any("power_expired_at_boundary" in s["skip_reasons"] for s in skipped)
    assert any("unavailable_power" in s["skip_reasons"] for s in skipped)
    assert any(s["mode"] == "unavailable" and s["mode_evidence_label"] == "unknown_or_unavailable" for s in result["segments"])
    assert result["comparison"]["reproduces_persisted"] is False


def test_climate_heat_is_never_strict_confirmed():
    end = START+timedelta(hours=1)
    result = replay_checkpoint(START, end, primary=[StateSample(START, "heat")], fallback=[], actual_dhw=[],
        power=[NumericSample(START, 1000)], counter=[NumericSample(START, 0), NumericSample(end, 1)],
        state_map={"heat": "confirmed_heating"}, maximum_power_gap=timedelta(hours=2), climate_selection=True)
    assert result["strict_historical"]["allocations_kwh"] == {"heating_assumed": 1}


def test_endpoint_rejects_non_admin():
    from homeassistant.exceptions import Unauthorized
    from custom_components.home_energy_intelligence.websocket import ws_checkpoint_recorder_replay
    with pytest.raises(Unauthorized):
        ws_checkpoint_recorder_replay(None, SimpleNamespace(user=SimpleNamespace(is_admin=False)), {"id": 1})


@pytest.mark.asyncio
@pytest.mark.parametrize("day,start,end", [(date(2026, 3, 29), "2026-03-28T23:00:00+00:00", "2026-03-29T04:00:00+00:00"),
                                           (date(2026, 10, 25), "2026-10-24T22:00:00+00:00", "2026-10-25T05:00:00+00:00")])
async def test_dst_replay_and_missing_recorder_are_read_only(day, start, end):
    cp = {"device": "hp", "interval_start_utc": start, "interval_end_utc": end, "updated_at": "2026-11-14T00:00:00+00:00",
          "checksum": "saved-checksum", "payload": {"meter_kwh": 1, "covered_seconds": 0, "allocations_kwh": {}}}
    db = SimpleNamespace(persisted_daily_with_checkpoints_readonly=Mock(return_value=({"local_date": day.isoformat()}, [cp])))
    reader = SimpleNamespace(async_history_limited=AsyncMock(return_value={}))
    coordinator = SimpleNamespace(database=db, reader=reader, timezone="Europe/Ljubljana",
        config={"equipment": [{"equipment_id": "hp", "display_name": "HP", "kind": "heat_pump",
          "energy_entity": "sensor.energy", "power_entity": "sensor.power", "state_entity": "sensor.mode", "state_map": MAP}]})
    async def executor(fn, *args): return fn(*args)
    result = json.loads(await build_checkpoint_recorder_replay(SimpleNamespace(async_add_executor_job=executor), coordinator, day, "hp", start))
    assert result["recorder"]["status"] == "no_retained_observations"
    assert result["persisted_checkpoint"]["checksum"] == "saved-checksum"
    assert result["replay"] is None
    assert result["contract_version"] == 2
    assert result["mode_evidence"] is None
    assert result["recorder"]["observation_count"] == 0
    db.persisted_daily_with_checkpoints_readonly.assert_called_once_with(day.isoformat())
    reader.async_history_limited.assert_awaited_once()


@pytest.mark.asyncio
async def test_recorder_limits_and_mismatched_source_are_rejected(monkeypatch):
    from custom_components.home_energy_intelligence import checkpoint_replay as module
    cp = {"device": "hp", "interval_start_utc": START.isoformat(), "interval_end_utc": (START+timedelta(hours=6)).isoformat(),
          "checksum": "x", "updated_at": START.isoformat(), "payload": {"source_provenance": {"energy_entity": "sensor.other"}}}
    db = SimpleNamespace(persisted_daily_with_checkpoints_readonly=Mock(return_value=({"local_date": "2026-11-13"}, [cp])))
    reader = SimpleNamespace(async_history_limited=AsyncMock(return_value={}))
    coordinator = SimpleNamespace(database=db, reader=reader, timezone="Europe/Ljubljana",
        config={"equipment": [{"equipment_id": "hp", "display_name": "HP", "kind": "heat_pump",
          "energy_entity": "sensor.energy", "power_entity": "sensor.power", "state_entity": "sensor.mode", "state_map": MAP}]})
    async def executor(fn, *args): return fn(*args)
    hass = SimpleNamespace(async_add_executor_job=executor)
    with pytest.raises(ValueError, match="does not match"):
        await build_checkpoint_recorder_replay(hass, coordinator, date(2026, 11, 13), "hp", START.isoformat())
    reader.async_history_limited.assert_not_awaited()
    cp["payload"]["source_provenance"] = {}
    monkeypatch.setattr(module, "MAX_OBSERVATIONS", 0)
    reader.async_history_limited.return_value = {"sensor.mode": [SimpleNamespace(last_updated=START, state="heat", attributes={})]}
    with pytest.raises(ValueError, match="observation limit"):
        await build_checkpoint_recorder_replay(hass, coordinator, date(2026, 11, 13), "hp", START.isoformat())
    monkeypatch.setattr(module, "MAX_OBSERVATIONS", 20000)
    monkeypatch.setattr(module, "MAX_RESPONSE_BYTES", 1)
    reader.async_history_limited.return_value = {}
    with pytest.raises(ValueError, match="size limit"):
        await build_checkpoint_recorder_replay(hass, coordinator, date(2026, 11, 13), "hp", START.isoformat())


@pytest.mark.asyncio
async def test_websocket_returns_json_and_no_recovery_calls(monkeypatch):
    from custom_components.home_energy_intelligence import websocket
    result = AsyncMock(return_value='{"status":"read-only"}')
    monkeypatch.setattr(websocket, "_coordinator", lambda hass: SimpleNamespace())
    monkeypatch.setattr(websocket, "build_checkpoint_recorder_replay", result)
    conn = SimpleNamespace(send_result=Mock(), send_error=Mock())
    handler = inspect.unwrap(websocket.ws_checkpoint_recorder_replay)
    await handler(None, conn, {"id": 1, "local_date": "2026-11-13", "equipment_id": "hp", "checkpoint_start_utc": START.isoformat()})
    assert json.loads(conn.send_result.call_args.args[1]["json"])["status"] == "read-only"
    result.assert_awaited_once()


@pytest.mark.asyncio
async def test_retained_recorder_replay_reproduces_checkpoint_without_writes():
    end = START + timedelta(hours=6)
    cp = {"device": "hp", "interval_start_utc": START.isoformat(), "interval_end_utc": end.isoformat(),
          "checksum": "stored", "updated_at": end.isoformat(), "payload": {"meter_kwh": 6,
          "covered_seconds": 21600, "period_seconds": 21600, "allocations_kwh": {"confirmed_heating": 6},
          "residual_kwh": 0, "quality": "good", "reset_count": 0, "rejected_count": 0,
          "source_provenance": {"energy_entity": "sensor.energy", "power_entity": "sensor.power", "state_entity": "sensor.mode"}}}
    db = SimpleNamespace(persisted_daily_with_checkpoints_readonly=Mock(return_value=({"local_date": "2026-11-13"}, [cp])))
    def state(t, value, unit=None):
        return SimpleNamespace(last_updated=t, state=str(value), attributes={"unit_of_measurement": unit} if unit else {})
    rows = {"sensor.mode": [state(START, "heating_zones")],
            "sensor.power": [state(START+timedelta(minutes=15*i), 1000, "W") for i in range(25)],
            "sensor.energy": [state(START+timedelta(hours=i), i, "kWh") for i in range(7)]}
    reader = SimpleNamespace(async_history_limited=AsyncMock(return_value=rows))
    coordinator = SimpleNamespace(database=db, reader=reader, timezone="Europe/Ljubljana",
        config={"equipment": [{"equipment_id": "hp", "display_name": "HP", "kind": "heat_pump",
          "energy_entity": "sensor.energy", "power_entity": "sensor.power", "state_entity": "sensor.mode", "state_map": MAP}]})
    async def executor(fn, *args): return fn(*args)
    result = json.loads(await build_checkpoint_recorder_replay(SimpleNamespace(async_add_executor_job=executor), coordinator,
        date(2026, 11, 13), "hp", START.isoformat()))
    assert result["replay"]["comparison"]["reproduces_persisted"] is True
    assert result["replay"]["comparison"]["original_input_identity_verified"] is False
    assert result["contract_version"] == 2
    assert result["mode_evidence"]["primary"][0]["original_observation_time"] is None
    assert result["mode_evidence"]["primary"][0]["source_entity"] == "sensor.mode"
    assert result["replay"]["segment_trace_matches_allocator_coverage"] is True
    assert result["replay"]["strict_historical"]["allocations_kwh"]["unknown"] == pytest.approx(5)
    assert result["persisted_checkpoint"]["checksum"] == "stored"
    db.persisted_daily_with_checkpoints_readonly.assert_called_once()
    reader.async_history_limited.assert_awaited_once()


@pytest.mark.asyncio
async def test_recorder_preflight_bounds_all_state_rows_without_dropping_attributes(monkeypatch):
    from contextlib import contextmanager
    from sqlalchemy import create_engine, text
    from sqlalchemy.orm import Session
    from homeassistant.components import recorder as ha_recorder
    from homeassistant.components.recorder import history, util
    from custom_components.home_energy_intelligence.recorder import RecorderReader
    engine = create_engine("sqlite://")
    with engine.begin() as connection:
        connection.execute(text("CREATE TABLE states_meta (metadata_id INTEGER PRIMARY KEY, entity_id TEXT)"))
        connection.execute(text("CREATE TABLE states (state_id INTEGER PRIMARY KEY, metadata_id INTEGER, last_updated_ts FLOAT)"))
        connection.execute(text("INSERT INTO states_meta VALUES (1, 'sensor.mode')"))
        for i in range(3):
            connection.execute(text("INSERT INTO states VALUES (:id, 1, :stamp)"), {"id": i+1, "stamp": START.timestamp()+i+1})
    session = Session(engine)
    @contextmanager
    def readonly_session(**kwargs):
        assert kwargs["read_only"] is True
        yield session
    async def executor(fn, *args): return fn(*args)
    instance = SimpleNamespace(states_meta_manager=SimpleNamespace(active=True), async_add_executor_job=executor)
    monkeypatch.setattr(ha_recorder, "get_instance", lambda hass: instance)
    monkeypatch.setattr(util, "session_scope", readonly_session)
    supplied = {"sensor.mode": [SimpleNamespace(attributes={"hvac_action": "heating"})]}
    read = Mock(return_value=supplied)
    monkeypatch.setattr(history, "get_significant_states_with_session", read)
    reader = RecorderReader(SimpleNamespace())
    with pytest.raises(ValueError, match="observation limit"):
        await reader.async_history_limited(["sensor.mode"], START, START+timedelta(minutes=1), 3)
    read.assert_not_called()
    assert await reader.async_history_limited(["sensor.mode"], START, START+timedelta(minutes=1), 5) == supplied
    assert read.call_args.kwargs["significant_changes_only"] is False
    assert read.call_args.kwargs["no_attributes"] is False
    # Current HA managers no longer expose the legacy active flag.
    instance.states_meta_manager = SimpleNamespace()
    assert await reader.async_history_limited(["sensor.mode"], START, START+timedelta(minutes=1), 5) == supplied
    read.side_effect = AttributeError("sensitive failure")
    from custom_components.home_energy_intelligence.recorder import RecorderReplayError
    with pytest.raises(RecorderReplayError) as query_failure:
        await reader.async_history_limited(["sensor.mode"], START, START+timedelta(minutes=1), 5)
    assert (query_failure.value.stage, query_failure.value.error_type) == ("history_query", "AttributeError")
    assert "sensitive failure" not in str(query_failure.value)
    read.side_effect = None
    instance.states_meta_manager = SimpleNamespace(active=False)
    from custom_components.home_energy_intelligence.recorder import RecorderReplayError
    with pytest.raises(RecorderReplayError) as failure:
        await reader.async_history_limited(["sensor.mode"], START, START+timedelta(minutes=1), 5)
    assert failure.value.stage == "recorder_instance"
    session.close()


def test_skipped_boundary_duration_is_exact_and_meter_reconciliation_is_visible():
    end = START + timedelta(hours=6)
    first_power = START + timedelta(seconds=11.719789)
    result = replay_checkpoint(START, end, primary=[StateSample(START, "heating_zones")],
        fallback=[], actual_dhw=[], power=[NumericSample(first_power, 1000)],
        counter=[NumericSample(START, 0), NumericSample(end, 6)], state_map=MAP,
        maximum_power_gap=timedelta(hours=7))
    skipped = [segment for segment in result["segments"] if segment["status"] == "skipped"]
    assert len(skipped) == 1 and skipped[0]["skip_reasons"] == ["missing_power"]
    assert skipped[0]["duration_seconds"] == pytest.approx(11.719789)
    assert result["current_rules"]["covered_seconds"] == pytest.approx(21588.280211)
    assert result["current_rules"]["meter_kwh"] == 6
    assert result["allocation_scaling_factor"] > 1
    assert result["segment_trace_matches_allocator_coverage"] is True


def test_mode_evidence_splits_at_freshness_without_changing_allocation():
    end = START + timedelta(hours=2)
    result = replay_checkpoint(START, end, primary=[StateSample(START, "heating_zones")],
        fallback=[], actual_dhw=[], power=[NumericSample(START, 1000)],
        counter=[NumericSample(START, 0), NumericSample(end, 2)], state_map=MAP,
        freshness=timedelta(minutes=30), maximum_power_gap=timedelta(hours=3))
    segments = result["segments"]
    assert [(s["duration_seconds"], s["mode_evidence_label"]) for s in segments] == [
        (1800, "fresh_observation"), (5400, "carried_forward_past_freshness")]
    assert all(s["checkpoint_mode_accepted"] and s["checkpoint_mode_category"] == "confirmed_heating" for s in segments)
    assert result["current_rules"]["allocations_kwh"] == {"confirmed_heating": 2}
    assert result["segment_trace_matches_allocator_coverage"] is True


def test_power_exact_expiry_is_skipped_without_losing_coverage():
    end = START + timedelta(minutes=20)
    result = replay_checkpoint(START, end, primary=[StateSample(START, "heating_zones")],
        fallback=[], actual_dhw=[], power=[NumericSample(START, 1000)], counter=[], state_map=MAP,
        maximum_power_gap=timedelta(minutes=10))
    allocated, expired = result["segments"]
    assert allocated["status"] == "allocated" and allocated["duration_seconds"] == 600
    assert expired["start_utc"] == (START + timedelta(minutes=10)).isoformat()
    assert expired["skip_reasons"] == ["power_expired_at_boundary"]
    assert sum(s["duration_seconds"] for s in result["segments"] if s["status"] == "allocated") == result["current_rules"]["covered_seconds"] == 600
    assert result["segment_trace_matches_allocator_coverage"] is True


def test_new_power_at_exact_expiry_preserves_full_coverage():
    end = START + timedelta(minutes=20)
    result = replay_checkpoint(START, end, primary=[StateSample(START, "heating_zones")],
        fallback=[], actual_dhw=[], power=[NumericSample(START, 1000),
            NumericSample(START + timedelta(minutes=10), 1200)], counter=[], state_map=MAP,
        maximum_power_gap=timedelta(minutes=10))
    assert all(s["status"] == "allocated" for s in result["segments"])
    assert sum(s["duration_seconds"] for s in result["segments"]) == result["current_rules"]["covered_seconds"] == 1200
    assert result["segment_trace_matches_allocator_coverage"] is True


def test_unmapped_and_missing_modes_are_not_labelled_fresh():
    end = START + timedelta(minutes=5)
    result = replay_checkpoint(START, end, primary=[StateSample(START + timedelta(minutes=1), "unexpected")],
        fallback=[], actual_dhw=[], power=[NumericSample(START, 500)], counter=[], state_map=MAP,
        maximum_power_gap=timedelta(minutes=10))
    missing, unmapped = result["segments"]
    assert missing["mode_evidence_label"] == "unknown_or_unavailable"
    assert missing["checkpoint_mode_accepted"] is False
    assert unmapped["mode_evidence_label"] == "unknown_or_unavailable"
    assert unmapped["checkpoint_mode_accepted"] is True
    assert unmapped["checkpoint_mode_category"] == "heating_assumed"
    assert result["segment_trace_matches_allocator_coverage"] is True


@pytest.mark.asyncio
async def test_recorder_failure_is_logged_and_replay_is_unavailable(caplog):
    cp = {"device": "hp", "interval_start_utc": START.isoformat(),
          "interval_end_utc": (START + timedelta(hours=6)).isoformat(),
          "checksum": "saved", "payload": {"meter_kwh": 6.74988}}
    db = SimpleNamespace(persisted_daily_with_checkpoints_readonly=Mock(return_value=({"local_date": "2026-11-13"}, [cp])))
    reader = SimpleNamespace(async_history_limited=AsyncMock(side_effect=AttributeError("secret-value")))
    coordinator = SimpleNamespace(database=db, reader=reader, timezone="Europe/Ljubljana",
        config={"equipment": [{"equipment_id": "hp", "display_name": "HP", "kind": "heat_pump",
          "energy_entity": "sensor.energy", "power_entity": "sensor.power", "state_entity": "sensor.mode", "state_map": MAP}]})
    async def executor(fn, *args): return fn(*args)
    raw = await build_checkpoint_recorder_replay(SimpleNamespace(async_add_executor_job=executor), coordinator, date(2026, 11, 13), "hp", START.isoformat())
    result = json.loads(raw)
    assert result["recorder"]["status"] == "error"
    assert result["recorder"]["error"] == "AttributeError"
    assert result["recorder"]["error_stage"] == "recorder_read"
    assert result["recorder"]["observation_count"] is None
    assert result["replay"] is None
    assert result["persisted_checkpoint"]["meter_kwh"] == 6.74988
    assert "secret-value" not in raw
    assert any(record.exc_info for record in caplog.records)
    db.persisted_daily_with_checkpoints_readonly.assert_called_once()


@pytest.mark.parametrize("offset", [0, 6, 12, 18])
def test_v2_boundary_provenance_does_not_change_checkpoint_allocations(offset):
    from custom_components.home_energy_intelligence.checkpoint_replay import _quality_evidence_v2
    start = START + timedelta(hours=offset)
    end = start + timedelta(hours=6)
    primary = [StateSample(start, "heating_zones"),
               StateSample(start + timedelta(hours=2), "heating_zones"),
               StateSample(start + timedelta(hours=3), "unavailable"),
               StateSample(start + timedelta(hours=4), "heating_water")]
    power = [NumericSample(start, 1000)]
    replay = replay_checkpoint(start, end, primary=primary, fallback=[], actual_dhw=[], power=power,
        counter=[NumericSample(start, 0), NumericSample(end, 6)], state_map=MAP,
        maximum_power_gap=timedelta(hours=7))
    original = json.dumps(replay, sort_keys=True)
    quality = _quality_evidence_v2(replay, start, primary=primary, fallback=[], actual_dhw=[], power=power,
        energy_entity="sensor.energy", power_entity="sensor.power", state_entity="sensor.mode",
        fallback_entity=None, dhw_entity=None, state_attribute=None, freshness=timedelta(hours=1), climate_selection=False)
    assert json.dumps(replay, sort_keys=True) == original
    assert quality["contract_version"] == 2
    boundary, same, unavailable, dhw = quality["mode_evidence"]["primary"]
    assert boundary["evidence_origin"] == "query_boundary_uncertain"
    assert boundary["boundary_reconstructed"] is None and not boundary["mode_age_known"]
    assert boundary["original_observation_time"] is None
    assert same["evidence_origin"] == "same_value_update"
    assert unavailable["explicit_unavailable"] and dhw["evidence_origin"] == "state_change"
    assert quality["mode_evidence"]["seconds_by_confidence"]["boundary_age_unknown"] == 7200
    assert quality["meter_evidence"]["meter_kwh"] == replay["current_rules"]["meter_kwh"]


def test_v2_power_gaps_are_independent_from_mode_and_energy():
    from custom_components.home_energy_intelligence.checkpoint_replay import _quality_evidence_v2
    end = START + timedelta(hours=6)
    a = START + timedelta(minutes=42, seconds=9, microseconds=190143)
    b = START + timedelta(minutes=42, seconds=19, microseconds=635809)
    c = START + timedelta(minutes=43, seconds=8, microseconds=585921)
    d = START + timedelta(minutes=43, seconds=9, microseconds=860044)
    mode = [StateSample(START, "heating_zones")]
    power = [NumericSample(START, 1000), NumericSample(a, None), NumericSample(b, 1000),
             NumericSample(c, None), NumericSample(d, 1000)]
    replay = replay_checkpoint(START, end, primary=mode, fallback=[], actual_dhw=[], power=power,
        counter=[NumericSample(START, 0), NumericSample(end, 6)], state_map=MAP,
        maximum_power_gap=timedelta(hours=7))
    quality = _quality_evidence_v2(replay, START, primary=mode, fallback=[], actual_dhw=[], power=power,
        energy_entity="sensor.energy", power_entity="sensor.power", state_entity="sensor.mode",
        fallback_entity=None, dhw_entity=None, state_attribute=None, freshness=timedelta(hours=1), climate_selection=False)
    assert quality["power_evidence"]["uncovered_seconds"] == pytest.approx(11.719789)
    assert quality["unresolved_evidence"]["power_gap_energy_kwh"] is None
    assert quality["mode_evidence"]["seconds_by_confidence"]["boundary_age_unknown"] == pytest.approx(21600)
    assert replay["current_rules"]["meter_kwh"] == 6

@pytest.mark.asyncio
async def test_last_mode_before_restart_preserves_unavailable_and_original_timestamp(monkeypatch):
    from contextlib import contextmanager
    from sqlalchemy import create_engine, text
    from sqlalchemy.orm import Session
    from homeassistant.components import recorder as ha_recorder
    from homeassistant.components.recorder import util
    from custom_components.home_energy_intelligence.recorder import RecorderReader
    db = create_engine('sqlite://')
    with db.begin() as conn:
        conn.execute(text('CREATE TABLE states_meta (metadata_id INTEGER PRIMARY KEY, entity_id TEXT)'))
        conn.execute(text('CREATE TABLE state_attributes (attributes_id INTEGER PRIMARY KEY, shared_attrs TEXT)'))
        conn.execute(text('CREATE TABLE states (state_id INTEGER PRIMARY KEY, metadata_id INTEGER, state TEXT, last_updated_ts FLOAT, attributes_id INTEGER)'))
        conn.execute(text("INSERT INTO states_meta VALUES (1, 'sensor.mode')"))
        conn.execute(text("INSERT INTO states VALUES (1,1,'heating_zones',:t,NULL)"), {'t': START.timestamp()-72*3600})
        conn.execute(text("INSERT INTO states VALUES (2,1,'unavailable',:t,NULL)"), {'t': START.timestamp()-3600})
    session=Session(db)
    @contextmanager
    def readonly_session(**kwargs):
        assert kwargs['read_only'] is True
        yield session
    async def executor(fn, *args): return fn(*args)
    monkeypatch.setattr(ha_recorder,'get_instance',lambda hass: SimpleNamespace(async_add_executor_job=executor))
    monkeypatch.setattr(util,'session_scope',readonly_session)
    reader=RecorderReader(SimpleNamespace())
    prior=await reader.async_last_mode_before(['sensor.mode'],START)
    assert prior['sensor.mode'].state == 'unavailable'
    assert prior['sensor.mode'].timestamp == START-timedelta(hours=1)
    assert await reader.async_last_mode_before(['sensor.missing'],START) == {}
    session.close()
