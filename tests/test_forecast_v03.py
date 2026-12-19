"""Conservative forecast calculations and independent snapshot persistence."""

from datetime import UTC, date, datetime, timedelta
import inspect
from types import SimpleNamespace
from unittest.mock import AsyncMock, Mock
import pytest

from custom_components.home_energy_intelligence.forecast import daily_weather_forecast, dhw_forecast, electricity, heating_cop, heating_demand, measured_through_cutoff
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
    assert result[0]['total_electricity_kwh'] == pytest.approx(result[0]['heating_electricity_kwh'] + result[0]['dhw_electricity_kwh'])
    assert all(row['quality']=='unavailable' for row in result[1:])
    assert end-start == timedelta(hours=hours)
    assert daily_weather_forecast(items[:2]+items[3:], current, 'Europe/Ljubljana')[0]['heating_thermal_kwh'] is None


def test_dhw_and_daily_weather_fallback_are_explicit():
    assert dhw_forecast(date(2026, 8, 1)) == pytest.approx((12, 3.8, 12/3.8))
    assert dhw_forecast(date(2026, 11, 1), .5) == pytest.approx((6, 3, 2))
    forecast = [{'datetime':'2026-11-01T00:00:00+01:00','temperature':10,'templow':2,'temperature_mean':6}]
    row = daily_weather_forecast([], date(2026, 11, 1), 'Europe/Ljubljana', daily_items=forecast)[0]
    assert row['weather_source'] == 'daily' and row['weather_mean_c'] == 6 and row['quality'] == 'provisional'
    del forecast[0]['temperature_mean']
    row = daily_weather_forecast([], date(2026, 11, 1), 'Europe/Ljubljana', daily_items=forecast)[0]
    assert row['weather_mean_c'] is None and row['total_electricity_kwh'] is None and row['weather_min_c'] == 2


def test_measured_cutoff_requires_contiguous_source_and_forecast_starts_at_cutoff():
    day=date(2026, 10, 25)
    start,end=local_day_bounds(day,'Europe/Ljubljana')
    def row(i):
        return {'period_start_utc':(start+timedelta(hours=i)).isoformat(),'period_end_utc':(start+timedelta(hours=i+1)).isoformat(),'quality':'good','allocations':{'hp':{'meter_kwh':2,'measured':True,'quality':'good','source_provenance':{'energy_entity':'sensor.hp'},'authoritative_counter_source':'recorder_states'}}}
    actual=measured_through_cutoff([row(0),row(1)],start,end,'hp','sensor.hp')
    assert actual == (4,start+timedelta(hours=2))
    assert measured_through_cutoff([row(0),row(2)],start,end,'hp','sensor.hp') is None
    assert measured_through_cutoff([row(0)],start,end,'hp','sensor.other') is None
    weather=[{'datetime':(start+timedelta(hours=i)).isoformat(),'temperature':3} for i in range(25)]
    forecast=daily_weather_forecast(weather,day,'Europe/Ljubljana',today_cutoff=actual[1])[0]
    assert forecast['expected_seconds'] == 23*3600
    assert forecast['heating_thermal_kwh'] == pytest.approx(.26*20*23)
    assert forecast['dhw_thermal_kwh'] == pytest.approx(12*23/25)


def test_daily_baseline_is_immutable_and_separate_from_nowcast(tmp_path):
    db=EnergyDatabase(tmp_path/'baseline.sqlite3');db.initialize()
    base={'issued_at':'2026-10-25T00:05:00+02:00','issuance_date':'2026-10-25','issuance_kind':'daily_baseline','input_checksum':'a','days':[]}
    db.save_energy_forecast(base)
    db.save_energy_forecast({**base,'issued_at':'2026-10-25T01:05:00+02:00','input_checksum':'b'})
    db.save_energy_forecast({**base,'issuance_kind':'intraday_nowcast','input_checksum':'c'})
    reopened=EnergyDatabase(db.path)
    assert reopened.has_energy_forecast_baseline('2026-10-25')
    assert reopened.recent_energy_forecast_baselines() == [base]
    assert len(reopened.recent_energy_forecasts()) == 2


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


@pytest.mark.asyncio
async def test_baseline_schedule_checks_local_date_and_never_replaces(monkeypatch):
    from custom_components.home_energy_intelligence import async_run_forecast_baseline
    from custom_components.home_energy_intelligence import __name__ as module_name
    import importlib
    module = importlib.import_module(module_name)
    generate = AsyncMock()
    monkeypatch.setattr(module, 'async_generate_energy_forecast', generate)
    has = Mock(return_value=False)
    coord = SimpleNamespace(database=SimpleNamespace(has_energy_forecast_baseline=has))
    async def executor(fn, *args): return fn(*args)
    hass = SimpleNamespace(config=SimpleNamespace(time_zone='Europe/Ljubljana'), async_add_executor_job=executor)
    instant = datetime(2026, 10, 24, 22, 5, tzinfo=UTC)
    await async_run_forecast_baseline(hass, coord, instant)
    has.assert_called_with('2026-10-25')
    generate.assert_awaited_once_with(hass, coord, instant, kind='daily_baseline')
    has.return_value = True
    await async_run_forecast_baseline(hass, coord, instant + timedelta(hours=1))
    assert generate.await_count == 1


@pytest.mark.asyncio
async def test_nowcast_combines_exact_measured_cutoff_and_remaining_weather(tmp_path):
    from custom_components.home_energy_intelligence.websocket import async_generate_energy_forecast
    day=date(2026,10,25);start,end=local_day_bounds(day,'Europe/Ljubljana');cutoff=start+timedelta(hours=2)
    def row(i):
        return {'period_start_utc':(start+timedelta(hours=i)).isoformat(),'period_end_utc':(start+timedelta(hours=i+1)).isoformat(),'quality':'good','allocations':{'hp':{'meter_kwh':2,'measured':True,'quality':'good','source_provenance':{'energy_entity':'sensor.hp'},'authoritative_counter_source':'recorder_states'}}}
    db=EnergyDatabase(tmp_path/'nowcast.sqlite3');db.initialize()
    db.hourly_range=Mock(return_value=[row(0),row(1)])
    config={'weather_entity':'weather.home','equipment':[{'equipment_id':'hp','display_name':'Ecodan','kind':'heat_pump','energy_entity':'sensor.hp'}]}
    coordinator=SimpleNamespace(timezone='Europe/Ljubljana',config=config,database=db)
    weather=[{'datetime':(start+timedelta(hours=i)).isoformat(),'temperature':3} for i in range(25)]
    async def service(domain, name, data, **kwargs):
        return {'weather.home':{'forecast':weather if data['type']=='hourly' else []}}
    async def executor(fn,*args): return fn(*args)
    hass=SimpleNamespace(states=SimpleNamespace(get=lambda _:SimpleNamespace(state='sunny',attributes={'temperature_unit':'°C'})),services=SimpleNamespace(async_call=service),async_add_executor_job=executor)
    result=await async_generate_energy_forecast(hass,coordinator,cutoff+timedelta(minutes=5))
    today=result['days'][0]
    assert today['actual_ecodan_kwh'] == 4 and today['actual_cutoff_utc'] == cutoff.isoformat()
    assert today['total_electricity_kwh'] == pytest.approx(4 + today['remaining_electricity_kwh'])
    assert today['expected_seconds'] == 23*3600
    assert len(result['days']) == 7
