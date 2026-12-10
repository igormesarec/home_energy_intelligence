from datetime import date, datetime, timedelta
from types import SimpleNamespace
from unittest.mock import Mock
import inspect
import json

import pytest

from custom_components.home_energy_intelligence.daily_allocation_diagnostic import checkpoint_diagnostic, daily_allocation_diagnostic
from custom_components.home_energy_intelligence.database import EnergyDatabase
from custom_components.home_energy_intelligence.models import DailyRecord


EQUIPMENT = [{"equipment_id": "hp", "display_name": "Heat pump", "kind": "heat_pump", "enabled": True, "energy_entity": "sensor.hp"},
             {"equipment_id": "ac", "display_name": "AC", "kind": "air_conditioner", "enabled": True, "energy_entity": "sensor.ac"}]


def daily(covered=86400, quality="good", meter=20):
    hp = {"meter_kwh": meter, "period_seconds": 86400, "covered_seconds": covered, "quality": quality,
          "categories": {"confirmed_heating": 4, "heating_assumed": 3, "dhw": 4, "unknown": 2},
          "reported_assumed_heating_kwh": 12, "residual_kwh": 7, "classification_source": "persisted_checkpoints",
          "checkpoint_source_provenance": [{"energy_entity": "sensor.hp", "password": "hidden"}]}
    ac = {"meter_kwh": 0, "period_seconds": 86400, "covered_seconds": 86400, "quality": "good", "categories": {"heating": 0}}
    return {"local_date": "2026-11-13", "timezone": "Europe/Ljubljana",
            "period_start_utc": "2026-11-12T23:00:00+00:00", "period_end_utc": "2026-11-13T23:00:00+00:00",
            "day_seconds": 86400, "household_kwh": 40, "quality": "partial", "allocations": {"hp": hp, "ac": ac}}


@pytest.mark.parametrize("covered,quality,meter,eligible,gate", [
    (86399, "good", 20, False, "coverage_at_least_99_999_percent"),
    (86400, "good", None, False, "meter_numeric"),
    (86400, "poor", 20, False, "canonical_quality_eligible"),
    (86400, "partial", 20, True, None),
    (86400, "good", 20, True, None),
])
def test_diagnostic_explains_actual_canonical_gates(covered, quality, meter, eligible, gate):
    output = daily_allocation_diagnostic(daily(covered, quality, meter), EQUIPMENT, "Europe/Ljubljana")
    hp = output["equipment"][0]
    assert hp["canonical_equipment_eligible"] is eligible
    assert output["canonical"]["space_heating_kwh"] is None
    assert any("assumed_heating_not_canonical" in item["failed_gates"] for item in output["canonical_heating_unavailable_reasons"])
    assert output["canonical"]["dhw_kwh"] is None
    assert any("assumed_mode_could_include_dhw" in item["failed_gates"] for item in output["canonical_dhw_unavailable_reasons"])
    if gate:
        assert gate in hp["failed_gates"]
        assert gate in output["canonical_dhw_unavailable_reasons"][0]["failed_gates"]
    assert hp["raw_categories_kwh"]["unknown"] == 2
    assert hp["reported_assumed_heating_kwh"] == 12
    assert "password" not in str(output)
    if meter is not None:
        assert output["history_subtotal_reconciliation"]["heating"]["difference_kwh"] == 0
        assert output["history_subtotal_reconciliation"]["dhw"]["difference_kwh"] == 0
    if quality == "partial":
        assert output["quality_layers"]["allocation_coverage"]["complete"] is False
        assert hp["completeness_gates"]["canonical_quality_eligible"] is True


def test_readonly_query_preserves_existing_daily_row(tmp_path, monkeypatch):
    db = EnergyDatabase(tmp_path / "energy.sqlite3")
    db.initialize()
    item = daily()
    record = DailyRecord(local_date=item["local_date"], timezone=item["timezone"],
        period_start_utc=item["period_start_utc"], period_end_utc=item["period_end_utc"], day_seconds=86400,
        household_kwh=40, pv_kwh=None, import_kwh=None, export_kwh=None, non_hvac_kwh=None,
        quality="partial", allocations=item["allocations"])
    db.upsert_daily(record)
    with db.connect_readonly() as connection:
        before = tuple(connection.execute("SELECT payload_json,checksum,revision FROM daily_records").fetchone())
    monkeypatch.setattr(db, "connect", lambda: (_ for _ in ()).throw(AssertionError("writable connection used")))
    assert db.persisted_daily_readonly("2026-11-13")["allocations"]["hp"]["meter_kwh"] == 20
    assert db.persisted_daily_readonly("2026-11-12") is None
    with db.connect_readonly() as connection:
        assert tuple(connection.execute("SELECT payload_json,checksum,revision FROM daily_records").fetchone()) == before


def test_endpoint_requires_administrator():
    from homeassistant.exceptions import Unauthorized
    from custom_components.home_energy_intelligence.websocket import ws_persisted_daily_allocation_export
    with pytest.raises(Unauthorized):
        ws_persisted_daily_allocation_export(None, SimpleNamespace(user=SimpleNamespace(is_admin=False)), {"id": 1})


@pytest.mark.asyncio
async def test_endpoint_exports_selected_persisted_day(monkeypatch):
    from custom_components.home_energy_intelligence import websocket
    db = SimpleNamespace(persisted_daily_with_checkpoints_readonly=Mock(return_value=(daily(), [])))
    coordinator = SimpleNamespace(database=db, timezone="Europe/Ljubljana", config={"equipment": EQUIPMENT})
    monkeypatch.setattr(websocket, "_coordinator", lambda hass: coordinator)
    async def executor(fn, *args): return fn(*args)
    conn = SimpleNamespace(send_result=Mock(), send_error=Mock())
    await inspect.unwrap(websocket.ws_persisted_daily_allocation_export)(SimpleNamespace(async_add_executor_job=executor), conn, {"id": 1, "local_date": "2026-11-13"})
    assert not conn.send_error.called, conn.send_error.call_args
    result = conn.send_result.call_args.args[1]
    assert result["filename"] == "hei-daily-allocation-2026-11-13.json"
    assert json.loads(result["json"])["equipment"][0]["energy_entity"] == "sensor.hp"
    db.persisted_daily_with_checkpoints_readonly.assert_called_once_with("2026-11-13")


@pytest.mark.asyncio
async def test_endpoint_rejects_bad_date_and_absent_electrical_row(monkeypatch):
    from custom_components.home_energy_intelligence import websocket
    db = SimpleNamespace(persisted_daily_with_checkpoints_readonly=Mock(return_value=(None, [])))
    monkeypatch.setattr(websocket, "_coordinator", lambda hass: SimpleNamespace(database=db))
    async def executor(fn, *args): return fn(*args)
    conn = SimpleNamespace(send_result=Mock(), send_error=Mock())
    handler = inspect.unwrap(websocket.ws_persisted_daily_allocation_export)
    await handler(SimpleNamespace(async_add_executor_job=executor), conn, {"id": 1, "local_date": "2026-02-30"})
    assert conn.send_error.call_args.args[1] == "invalid_export"
    db.persisted_daily_with_checkpoints_readonly.assert_not_called()
    await handler(SimpleNamespace(async_add_executor_job=executor), conn, {"id": 2, "local_date": "2026-11-13"})
    assert conn.send_error.call_args.args[1] == "not_found"
    assert not conn.send_result.called


def test_checkpoint_export_uses_readonly_snapshot_and_preserves_rows(tmp_path, monkeypatch):
    from custom_components.home_energy_intelligence.timeutils import cycle_boundaries
    db = EnergyDatabase(tmp_path / "energy.sqlite3")
    db.initialize()
    item = daily(covered=86388.280211)
    item["allocations"]["hp"]["checkpoint_intervals"] = 4
    record = DailyRecord(local_date=item["local_date"], timezone=item["timezone"],
        period_start_utc=item["period_start_utc"], period_end_utc=item["period_end_utc"], day_seconds=86400,
        household_kwh=40, pv_kwh=None, import_kwh=None, export_kwh=None, non_hvac_kwh=None,
        quality="partial", allocations=item["allocations"])
    db.upsert_daily(record)
    bounds = cycle_boundaries(date(2026, 11, 13), "Europe/Ljubljana")
    for i, (start, end) in enumerate(zip(bounds, bounds[1:])):
        db.upsert_checkpoint(start, end, "2026-11-13", "hp", {"meter_kwh": 5,
            "allocations_kwh": {"confirmed_heating": 4, "dhw": 1}, "residual_kwh": 0,
            "covered_seconds": 21600-(11.719789 if i == 1 else 0), "period_seconds": 21600,
            "quality": "good", "source_provenance": {"energy_entity": "sensor.hp", "password": "hidden"}})
    with db.connect_readonly() as connection:
        before_daily = tuple(connection.execute("SELECT payload_json,checksum,revision FROM daily_records").fetchone())
        before_cp = [tuple(row) for row in connection.execute("SELECT payload_json,checksum,updated_at FROM checkpoints ORDER BY interval_start_utc")]
    monkeypatch.setattr(db, "connect", lambda: (_ for _ in ()).throw(AssertionError("writable connection used")))
    stored, checkpoints = db.persisted_daily_with_checkpoints_readonly("2026-11-13")
    result = checkpoint_diagnostic(stored, EQUIPMENT, checkpoints, "Europe/Ljubljana")
    hp = result["equipment"][0]
    assert hp["current_boundary_matches"] == 4
    assert hp["covered_seconds_difference"] == pytest.approx(0, abs=1e-8)
    assert hp["checkpoints"][1]["uncovered_seconds"] == pytest.approx(11.719789)
    assert hp["checkpoints"][1]["uncovered_intervals"] is None
    assert "password" not in str(result)
    with db.connect_readonly() as connection:
        assert tuple(connection.execute("SELECT payload_json,checksum,revision FROM daily_records").fetchone()) == before_daily
        assert [tuple(row) for row in connection.execute("SELECT payload_json,checksum,updated_at FROM checkpoints ORDER BY interval_start_utc")] == before_cp


@pytest.mark.parametrize("day,hours", [(date(2026, 3, 29), 23), (date(2026, 10, 25), 25)])
def test_checkpoint_expected_boundaries_follow_dst(day, hours):
    from custom_components.home_energy_intelligence.timeutils import local_day_bounds
    start, end = local_day_bounds(day, "Europe/Ljubljana")
    record = {**daily(), "local_date": day.isoformat()}
    result = checkpoint_diagnostic(record, EQUIPMENT, [], "Europe/Ljubljana")
    missing = result["equipment"][0]["missing_current_boundaries"]
    assert len(missing) == 4
    assert sum((datetime.fromisoformat(x["end_utc"])-datetime.fromisoformat(x["start_utc"])).total_seconds() for x in missing) == hours*3600
