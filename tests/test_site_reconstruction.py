"""Read-only site reconstruction validation contracts."""

import csv
import io
from datetime import date, datetime, time, timedelta
from zoneinfo import ZoneInfo
from types import SimpleNamespace
from unittest.mock import Mock
import inspect

import pytest

from custom_components.home_energy_intelligence.electricity_recovery import parse_site_reconstruction


def reconstruction_csv():
    zone = ZoneInfo("Europe/Ljubljana")
    rows = []
    for day in range(1, 32):
        current = date(2026, 10, day)
        start = datetime.combine(current, time.min, zone)
        end = datetime.combine(current + timedelta(days=1), time.min, zone)
        row = {"date": current.isoformat(), "household_indicative_kwh": "5", "household_all_three_exact_midnight": "False"}
        for key, value in (("pv", 4), ("import", 3), ("export", 2)):
            row.update({f"{key}_first_time_local": start.isoformat(), f"{key}_last_time_local": (end-timedelta(minutes=1)).isoformat(), f"{key}_readings": "2", f"{key}_first_last_kwh": str(value), f"{key}_candidate_kwh": str(value), f"{key}_quality": "observed_day_partial_boundaries", f"{key}_start_gap_min": "0", f"{key}_end_gap_min": "1", f"{key}_midnight_reading": "", f"{key}_next_midnight_reading": "", f"{key}_midnight_to_midnight_kwh": ""})
        rows.append(row)
    out = io.StringIO(newline="")
    writer = csv.DictWriter(out, fieldnames=rows[0].keys())
    writer.writeheader()
    writer.writerows(rows)
    return out.getvalue()


def test_reconstruction_is_non_authoritative_and_handles_dst():
    result = parse_site_reconstruction(reconstruction_csv(), "Europe/Ljubljana")
    assert len(result["rows"]) == 31 and result["stored"] is False
    day = result["rows"][24]
    assert day["local_date"] == "2026-10-25"
    assert day["sources"]["pv"]["first_local"].endswith("+02:00")
    assert day["sources"]["pv"]["last_local"].endswith("+01:00")
    assert day["sources"]["pv"]["source_entity_id"] is None
    assert day["authoritative"] is False


@pytest.mark.parametrize("corrupt", [lambda s: s.replace("2026-10-31", "2026-10-30"), lambda s: s.replace("2026-10-25T00:00:00+02:00", "2026-10-25T00:00:00+01:00"), lambda s: s.replace("observed_day_partial_boundaries", "verified", 1), lambda s: s.replace(",5,False,", ",6,False,", 1), lambda s: s + "x"*131072])
def test_invalid_or_incomplete_reconstruction_rejected(corrupt):
    with pytest.raises(ValueError):
        parse_site_reconstruction(corrupt(reconstruction_csv()), "Europe/Ljubljana")


def test_preview_requires_admin():
    from homeassistant.exceptions import Unauthorized
    from custom_components.home_energy_intelligence.websocket import ws_site_reconstruction_preview
    with pytest.raises(Unauthorized):
        ws_site_reconstruction_preview(None, SimpleNamespace(user=SimpleNamespace(is_admin=False)), {"id": 1})


@pytest.mark.asyncio
async def test_preview_does_not_access_storage(monkeypatch):
    from custom_components.home_energy_intelligence import websocket
    coordinator = SimpleNamespace(timezone="Europe/Ljubljana", database=Mock())
    monkeypatch.setattr(websocket, "_coordinator", lambda _: coordinator)
    connection = SimpleNamespace(send_result=Mock(), send_error=Mock())
    await inspect.unwrap(websocket.ws_site_reconstruction_preview)(None, connection, {"id": 1, "csv": reconstruction_csv()})
    assert connection.send_result.call_args.args[1]["stored"] is False
    assert coordinator.database.mock_calls == []


def test_save_and_remove_require_admin():
    from homeassistant.exceptions import Unauthorized
    from custom_components.home_energy_intelligence.websocket import ws_site_reconstruction_save, ws_site_reconstruction_remove
    for command in (ws_site_reconstruction_save, ws_site_reconstruction_remove):
        with pytest.raises(Unauthorized):
            command(None, SimpleNamespace(user=SimpleNamespace(is_admin=False)), {"id": 1})


@pytest.mark.asyncio
async def test_saved_estimate_survives_reopen_and_remove_preserves_other_records(tmp_path, monkeypatch):
    import base64
    import hashlib
    from custom_components.home_energy_intelligence import websocket
    from custom_components.home_energy_intelligence.database import EnergyDatabase
    db = EnergyDatabase(tmp_path / "energy.sqlite3")
    db.initialize()
    with db.connect() as conn:
        conn.execute("INSERT INTO model_parameters(key,value_json,updated_at) VALUES (?,?,?)", ("other", "{}", "before"))
        before = list(conn.execute("SELECT * FROM daily_records"))
    coordinator = SimpleNamespace(timezone="Europe/Ljubljana", database=db)
    monkeypatch.setattr(websocket, "_coordinator", lambda _: coordinator)
    async def executor(fn, *args): return fn(*args)
    hass = SimpleNamespace(async_add_executor_job=executor)
    conn = SimpleNamespace(send_result=Mock(), send_error=Mock())
    raw = reconstruction_csv().encode()
    await inspect.unwrap(websocket.ws_site_reconstruction_save)(hass, conn, {"id": 1, "csv_base64": base64.b64encode(raw).decode()})
    reopened = EnergyDatabase(db.path).load_site_reconstruction()
    assert reopened["csv_sha256"] == hashlib.sha256(raw).hexdigest()
    assert reopened["stored"] and reopened["contract_version"] == 1 and len(reopened["rows"]) == 31
    assert reopened["source_quality_limitations"]
    await inspect.unwrap(websocket.ws_site_reconstruction_remove)(hass, conn, {"id": 2})
    assert EnergyDatabase(db.path).load_site_reconstruction() is None
    with db.connect_readonly() as conn:
        assert list(conn.execute("SELECT * FROM daily_records")) == before
        assert conn.execute("SELECT value_json FROM model_parameters WHERE key='other'").fetchone()[0] == "{}"
