from datetime import datetime, UTC

import pytest

from custom_components.home_energy_intelligence.database import EnergyDatabase
from custom_components.home_energy_intelligence.monthly import (
    normalize_ftc_monthly_totals, build_rolling_month_report, latest_monthly_snapshots, monthly_metric_catalog,
)


def entry(**kwargs):
    return {"ecodan_equipment_id": "hp", "meter_identity": "FTC", "report_month": "2026-11",
            "source_label": "FTC controller", "unit": "kWh",
            "heating_thermal_kwh": 3174, "dhw_thermal_kwh": 377,
            "vendor_heating_electricity_kwh": 773, "vendor_dhw_electricity_kwh": 129,
            "vendor_combined_thermal_kwh": 3551, "vendor_combined_electricity_kwh": 903, **kwargs}


def test_ftc_november_component_and_controller_cop_are_separate():
    item = normalize_ftc_monthly_totals(entry(), "Europe/Ljubljana")
    assert item["cutoff_utc"] == "2026-11-30T23:00:00+00:00"
    assert item["source_reference"] == "vendor_monthly_manual"
    item["id"] = 1
    row = build_rolling_month_report(daily_records=[], snapshots=[item],
        equipment=[{"equipment_id": "hp", "kind": "heat_pump", "enabled": True}],
        timezone="Europe/Ljubljana", end_month="2026-11", count=1)["rows"][0]
    assert row["vendor_heating_cop"] == pytest.approx(3174/773)
    assert row["vendor_dhw_cop"] == pytest.approx(377/129)
    assert row["vendor_combined_cop"] == pytest.approx(3551/902)
    assert row["vendor_controller_total_cop"] == pytest.approx(3551/903)
    assert row["vendor_rounding_mismatch_kwh"] == 1
    assert row["primary_combined_cop"] is None
    assert "vendor_controller_total_cop" in {x["id"] for x in monthly_metric_catalog([])}


def test_ftc_ledger_lifecycle_duplicate_and_no_cumulative_endpoint(tmp_path):
    db = EnergyDatabase(tmp_path / "energy.sqlite3")
    db.initialize()
    payload = normalize_ftc_monthly_totals(entry(), "Europe/Ljubljana")
    saved = db.save_monthly_ecodan_snapshot(payload)
    assert db.thermal_readings() == []
    with pytest.raises(ValueError, match="already exist"):
        db.save_monthly_ecodan_snapshot({**payload, "meter_identity": "different"})
    updated = db.save_monthly_ecodan_snapshot({**payload, "note": "verified from display"}, saved["id"])
    assert updated["revision"] == 2
    reloaded = EnergyDatabase(tmp_path / "energy.sqlite3")
    assert reloaded.monthly_ecodan_snapshots()[0]["note"] == "verified from display"
    assert reloaded.delete_monthly_ecodan_snapshot(saved["id"])
    assert db.thermal_readings() == []


def test_ftc_invalid_data_and_zero_denominator():
    for overrides in ({"unit": "Wh"}, {"report_month": "bad"}, {"meter_identity": ""},
                      {"heating_thermal_kwh": -1}, {"heating_thermal_kwh": float("nan")}):
        with pytest.raises(ValueError):
            normalize_ftc_monthly_totals(entry(**overrides), "Europe/Ljubljana")
    with pytest.raises(ValueError, match="commissioning"):
        normalize_ftc_monthly_totals(entry(), "Europe/Ljubljana", "2026-11-02")
    item = normalize_ftc_monthly_totals(entry(vendor_heating_electricity_kwh=0), "Europe/Ljubljana")
    item["id"] = 1
    row = build_rolling_month_report(daily_records=[], snapshots=[item],
        equipment=[{"equipment_id": "hp", "kind": "heat_pump"}],
        timezone="Europe/Ljubljana", end_month="2026-11", count=1)["rows"][0]
    assert row["vendor_heating_cop"] is None


def test_october_dst_boundary_and_ftc_precedence():
    item = normalize_ftc_monthly_totals(entry(report_month="2026-10"), "Europe/Ljubljana")
    assert item["cutoff_utc"] == "2026-10-31T23:00:00+00:00"
    older = dict(item, id=100, source_reference=None)
    item["id"] = 1
    assert latest_monthly_snapshots([older, item], "2026-10")["hp"]["source_reference"] == "vendor_monthly_manual"



@pytest.mark.asyncio
async def test_admin_ledger_exposes_overlap_and_month_bounds(monkeypatch):
    import inspect
    from types import SimpleNamespace
    from unittest.mock import Mock
    from custom_components.home_energy_intelligence import websocket
    item = normalize_ftc_monthly_totals(entry(), "Europe/Ljubljana")
    item["id"] = 1
    db = SimpleNamespace(monthly_ecodan_snapshots=lambda **kwargs: [item.copy()],
        thermal_readings=lambda **kwargs: [{"id": 9, "ecodan_equipment_id": "hp",
            "local_date": "2026-11-30", "heating_thermal_kwh": 3174, "dhw_thermal_kwh": 377}])
    monkeypatch.setattr(websocket, "_coordinator", lambda hass: SimpleNamespace(database=db))
    async def executor(fn, *args): return fn(*args)
    conn = SimpleNamespace(send_result=Mock(), send_error=Mock())
    await inspect.unwrap(websocket.ws_monthly_ecodan_snapshots)(SimpleNamespace(async_add_executor_job=executor), conn, {"id": 1})
    saved = conn.send_result.call_args.args[1]["snapshots"][0]
    assert saved["possible_cumulative_duplicates"] == [9]
    assert saved["period_start_utc"] == "2026-10-31T23:00:00+00:00"
    assert saved["period_end_utc"] == "2026-11-30T23:00:00+00:00"
    assert saved["evidence_provenance"] == "vendor_monthly_manual"


@pytest.mark.asyncio
async def test_csv_retains_ftc_cop_and_provenance(monkeypatch):
    import csv
    import inspect
    import io
    from types import SimpleNamespace
    from unittest.mock import Mock, AsyncMock
    from custom_components.home_energy_intelligence import websocket
    metrics = [{"id": "vendor_component_combined_cop", "unit": "COP"},
               {"id": "vendor_controller_total_cop", "unit": "COP"}]
    monkeypatch.setattr(websocket, "_coordinator", lambda hass: SimpleNamespace())
    monkeypatch.setattr(websocket, "_equipment", lambda coordinator: [])
    monkeypatch.setattr(websocket, "monthly_metric_catalog", lambda equipment: metrics)
    monkeypatch.setattr(websocket, "_monthly_report_payload", AsyncMock(return_value={"metric_catalog": metrics, "rows": [{
        "month": "2026-11", "vendor_component_combined_cop": 3551/902,
        "vendor_controller_total_cop": 3551/903, "vendor_snapshot_provenance": ["vendor_monthly_manual"]}]}))
    conn = SimpleNamespace(send_result=Mock(), send_error=Mock())
    await inspect.unwrap(websocket.ws_monthly_report_csv)(None, conn, {"id": 1, "end_month": "2026-11", "count": 1,
        "metric_ids": [item["id"] for item in metrics]})
    row = next(csv.DictReader(io.StringIO(conn.send_result.call_args.args[1]["csv"])))
    assert float(row["vendor_component_combined_cop (COP)"]) == pytest.approx(3551/902)
    assert "vendor_monthly_manual" in row["vendor_snapshot_provenance"]
