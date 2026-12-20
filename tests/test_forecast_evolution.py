"""Forecast comparisons require matching snapshots and finalized measurements."""

from datetime import date, datetime, timedelta
import inspect
from types import SimpleNamespace
from unittest.mock import Mock
from zoneinfo import ZoneInfo
import math
import pytest

from custom_components.home_energy_intelligence.database import EnergyDatabase
from custom_components.home_energy_intelligence.forecast_evolution import accuracy, build_evolution
from custom_components.home_energy_intelligence.timeutils import local_day_bounds


ZONE = 'Europe/Ljubljana'


def measured(day, value, **extra):
    start,end=local_day_bounds(day,ZONE)
    return {'local_date':day.isoformat(),'period_start_utc':start.isoformat(),'period_end_utc':end.isoformat(),'quality':'good',
            'allocations':{'hp':{'meter_kwh':value,'quality':'good','measured':True,'source_provenance':{'energy_entity':'sensor.hp'},'authoritative_counter_source':'recorder_states'}}, **extra}


def baseline(issue, target, prediction, **extra):
    return {'issuance_kind':'daily_baseline','issuance_date':issue.isoformat(),
            'issued_at':datetime.combine(issue,datetime.min.time(),ZoneInfo(ZONE)).isoformat(),
            'equipment_id':'hp','energy_entity':'sensor.hp','timezone':ZONE,
            'days':[{'date':target.isoformat(),'quality':'provisional','total_electricity_kwh':prediction}], **extra}


def test_accuracy_and_seven_vintages_exclude_unmatched_or_incomplete():
    target=date(2026,10,25); today=date(2026,10,27)
    one=baseline(target-timedelta(days=6),target,12)
    legacy=baseline(target-timedelta(days=4),target,11,energy_entity=None)
    noactual=baseline(date(2026,10,26),date(2026,10,26),100)
    nowcast=baseline(target-timedelta(days=2),target,99,issuance_kind='intraday_nowcast')
    result=build_evolution(target,today,ZONE,'hp','sensor.hp',[measured(target,10),measured(date(2026,10,26),4,partial=True)],
                           {'baselines':[one,legacy,noactual,nowcast]},'monthly',date(2026,10,1),date(2026,10,31))
    assert [row['lead_days'] for row in result['daily_vintages']] == list(range(6,-1,-1))
    assert result['daily_vintages'][0]['error_kwh'] == 2
    assert result['daily_vintages'][2]['status'] == 'source_unverified' and result['daily_vintages'][2]['error_kwh'] is None
    assert result['daily_vintages'][4]['forecast_kwh'] is None
    assert result['daily_accuracy'][0]['samples'] == 1 and result['daily_accuracy'][0]['mae'] == 2
    assert sum(row['samples'] for row in result['daily_accuracy']) == 1
    assert accuracy([1,-3]) == {'samples':2,'mae':2,'rmse':math.sqrt(5),'bias':-1}
    assert accuracy([])['mae'] is None


def test_period_exact_target_finalization_and_forecast_source():
    start=date(2026,10,24);end=date(2026,10,25);today=date(2026,10,26)
    period={'start_date':start.isoformat(),'end_date':end.isoformat(),'projected_kwh':22,'missing_days':0}
    revision={'target':f'monthly:{start}:{end}','horizon':'monthly','period':period,'issued_at':'2026-10-23T12:00:00+02:00','equipment_id':'hp','energy_entity':'sensor.hp','timezone':ZONE}
    wrong={**revision,'target':'monthly:2026-09-01:2026-09-30'}
    legacy={**revision,'issued_at':'2026-10-24T12:00:00+02:00','energy_entity':None}
    data={'baselines':[],'revisions':[wrong,revision,legacy],'origin':revision}
    result=build_evolution(end,today,ZONE,'hp','sensor.hp',[measured(start,10),measured(end,10)],data,'monthly',start,end)
    p=result['period']
    assert p['final_actual_kwh'] == 20 and len(p['revisions']) == 2
    assert p['revisions'][0]['error_kwh'] == 2 and p['revisions'][1]['error_kwh'] is None
    assert p['accuracy'][0]['samples'] == 1 and p['accuracy'][0]['bias'] == 2
    missing=build_evolution(end,today,ZONE,'hp','sensor.hp',[measured(start,10)],data,'monthly',start,end)['period']
    assert missing['actual_to_date_kwh'] == 10 and missing['final_actual_kwh'] is None and missing['accuracy'] == []
    assert missing['missing_actual_days'] == 1


def test_evolution_database_exact_target_and_immutability(tmp_path):
    db=EnergyDatabase(tmp_path/'evolution.sqlite3');db.initialize()
    day=date(2026,10,25);first=baseline(day-timedelta(days=1),day,12)
    db.save_energy_forecast({**first,'input_checksum':'a'})
    period={'start_date':'2026-10-01','end_date':'2026-10-31','projected_kwh':200,'missing_days':0}
    db.save_period_forecasts('2026-10-24T00:05:00+02:00','v1',{'monthly':[period]},'2026-10-24',None,'hp','sensor.hp',ZONE)
    result=EnergyDatabase(db.path).forecast_evolution_snapshots('2026-10-19','2026-10-25','monthly:2026-10-01:2026-10-31')
    assert len(result['baselines']) == 1 and len(result['revisions']) == 1 and result['origin']
    assert not result['revisions_truncated'] and not result['baselines_truncated']
    with db.connect_readonly() as conn:
        assert conn.execute('SELECT COUNT(*) FROM daily_records').fetchone()[0] == 0


def test_zero_actual_and_unfinalized_days_are_not_fabricated():
    target=date(2026,10,25);today=date(2026,10,26)
    snap=baseline(target,target,0)
    result=build_evolution(target,today,ZONE,'hp','sensor.hp',[measured(target,0)],{'baselines':[snap]},'monthly',target,target)
    assert result['daily_vintages'][-1]['error_kwh'] == 0
    assert result['daily_vintages'][-1]['error_percent'] is None
    incomplete=build_evolution(target,today,ZONE,'hp','sensor.hp',[measured(target,0,finalized=False)],{'baselines':[snap]},'monthly',target,target)
    assert incomplete['daily_actual_kwh'] is None and incomplete['daily_vintages'][-1]['error_kwh'] is None


@pytest.mark.asyncio
async def test_evolution_endpoint_is_read_only_and_enforces_exact_selection(monkeypatch):
    from custom_components.home_energy_intelligence import websocket
    from custom_components.home_energy_intelligence.forecast import period_ranges
    today=datetime.now(ZoneInfo(ZONE)).date(); target=today-timedelta(days=1)
    previous=period_ranges(today)['monthly'][0]
    db=SimpleNamespace(forecast_evolution_snapshots=Mock(return_value={'baselines':[baseline(target,target,12)],'revisions':[]}),
                       history_period=Mock(return_value=[measured(target,10)]), hourly_range=Mock())
    coord=SimpleNamespace(timezone=ZONE,config={'equipment':[{'equipment_id':'hp','display_name':'Ecodan','kind':'heat_pump','energy_entity':'sensor.hp'}]},database=db)
    monkeypatch.setattr(websocket,'_coordinator',lambda _:coord)
    async def executor(fn,*args): return fn(*args)
    conn=SimpleNamespace(send_result=Mock(),send_error=Mock())
    command=inspect.unwrap(websocket.ws_forecast_evolution)
    await command(SimpleNamespace(async_add_executor_job=executor),conn,{'id':1,'target_date':target.isoformat(),'horizon':'monthly','period_start':previous[1].isoformat()})
    assert conn.send_result.call_args.args[1]['daily_vintages'][-1]['error_kwh'] == 2
    db.hourly_range.assert_not_called()
    await command(SimpleNamespace(async_add_executor_job=executor),conn,{'id':2,'target_date':'1900-01-01','horizon':'monthly','period_start':previous[1].isoformat()})
    assert conn.send_error.call_args.args[1] == 'invalid_evolution'
