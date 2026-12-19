"""Conservative forecast calculations and independent snapshot persistence."""

from datetime import date, timedelta
import inspect
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock
import pytest

from custom_components.home_energy_intelligence.forecast import daily_weather_forecast, electricity, heating_cop, heating_demand
from custom_components.home_energy_intelligence.database import EnergyDatabase
from custom_components.home_energy_intelligence.timeutils import local_day_bounds


def test_heating_demand_and_separate_cop():
    assert heating_demand(23, 3, 24) == pytest.approx(124.8)
    assert heating_demand(20, 25, 24) == 0
    assert heating_demand(23, 3, 24, gains=1) == pytest.approx(100.8)
    assert heating_cop(0, 45) < heating_cop(0, 35)
    assert electricity(12, 3) == 4
    assert electricity(12, 0) is None
    with pytest.raises(ValueError):
        heating_demand(23, 3, -1)


@pytest.mark.parametrize(('day','hours'), [('2026-03-29',23), ('2026-10-25',25)])
def test_seven_days_dst_and_missing_weather(day, hours):
    current = date.fromisoformat(day)
    start, end = local_day_bounds(current, 'Europe/Ljubljana')
    items = [{'datetime':(start+timedelta(hours=i)).isoformat(),'temperature':3} for i in range(hours)]
    result = daily_weather_forecast(items, current, 'Europe/Ljubljana')
    assert len(result) == 7 and result[0]['expected_seconds'] == hours*3600
    assert result[0]['heating_thermal_kwh'] == pytest.approx(0.26*20*hours)
    assert result[0]['total_electricity_kwh'] is None and result[0]['dhw_cop'] is None
    assert all(row['quality']=='unavailable' for row in result[1:])
    assert end-start == timedelta(hours=hours)
    assert daily_weather_forecast(items[:2]+items[3:], current, 'Europe/Ljubljana')[0]['heating_thermal_kwh'] is None


def test_snapshots_immutable_deduplicated_and_isolated(tmp_path):
    db = EnergyDatabase(tmp_path/'energy.sqlite3')
    db.initialize()
    first = {'issued_at':'2026-10-01T00:05:00+00:00','input_checksum':'a','days':[]}
    db.save_energy_forecast(first)
    db.save_energy_forecast({**first,'issued_at':'2026-10-01T01:05:00+00:00'})
    db.save_energy_forecast({**first,'issued_at':'2026-10-01T02:05:00+00:00','input_checksum':'b'})
    reopened = EnergyDatabase(db.path)
    assert [row['input_checksum'] for row in reopened.recent_energy_forecasts()] == ['b','a']
    assert reopened.recent_energy_forecasts()[1]['issued_at'] == first['issued_at']
    with db.connect_readonly() as conn:
        assert conn.execute('SELECT COUNT(*) FROM daily_records').fetchone()[0] == 0


@pytest.mark.asyncio
async def test_weather_failure_returns_seven_unavailable_dates_and_does_not_write(monkeypatch):
    from custom_components.home_energy_intelligence import websocket
    database = SimpleNamespace(recent_energy_forecasts=Mock(return_value=[]), save_energy_forecast=Mock())
    monkeypatch.setattr(websocket, '_coordinator', lambda _: SimpleNamespace(timezone='Europe/Ljubljana', config={}, database=database))
    async def executor(fn, *args): return fn(*args)
    conn = SimpleNamespace(send_result=Mock(), send_error=Mock())
    await inspect.unwrap(websocket.ws_energy_forecast)(SimpleNamespace(async_add_executor_job=executor), conn, {'id':1})
    result = conn.send_result.call_args.args[1]
    assert len(result['days']) == 7 and all(day['quality'] == 'unavailable' for day in result['days'])
    assert result['weather_error'] == 'No weather entity configured'
    database.save_energy_forecast.assert_not_called()
