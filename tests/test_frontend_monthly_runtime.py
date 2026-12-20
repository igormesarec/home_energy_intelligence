from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

PANEL = Path(__file__).parents[1] / "custom_components/home_energy_intelligence/frontend/hei-panel.js"


def run_panel(script_body: str, payload: object) -> str:
    if shutil.which("node") is None:
        pytest.skip("Node.js is required for frontend runtime contracts")
    script = r"""
const fs=require('fs'),vm=require('vm');let Panel;
global.HTMLElement=class{attachShadow(){return {}}};
global.customElements={define:(_name,ctor)=>{Panel=ctor}};
global.window={setInterval:()=>0,clearInterval:()=>{},clearTimeout:()=>{},confirm:()=>true};
vm.runInThisContext(fs.readFileSync(process.argv[1],'utf8'));
const input=JSON.parse(fs.readFileSync(0,'utf8'));const panel=new Panel();
""" + script_body
    result = subprocess.run(
        ["node", "-e", script, str(PANEL)], input=json.dumps(payload),
        text=True, capture_output=True, check=True,
    )
    return result.stdout


def test_period_forecast_view_labels_climate_missing_and_saved_versions():
    output = run_panel(r"""
panel.energyForecast={days:[],climate_scenario_c:[0,2,6],periods:{monthly:[{label:'2026-10',start_date:'2026-10-01',end_date:'2026-10-31',actual_kwh:4,weather_kwh:5,climate_kwh:6,projected_kwh:null,forecast_heating_kwh:8,forecast_dhw_kwh:3,forecast_heating_cop:3,forecast_dhw_cop:3,pv_kwh:null,household_kwh:null,quality:'partial',missing_days:1}]},period_versions:{'monthly:2026-10-01:2026-10-31':{original:{issued_at:'first',period:{projected_kwh:null}},latest:{issued_at:'latest',period:{projected_kwh:null}}}}};process.stdout.write(panel.forecastView());
""", {})
    assert '2026-10' in output and '1 missing days' in output
    assert 'not long-range weather forecasts' in output and 'First saved forecast' in output
    assert 'first' in output and 'latest' in output


def test_forecast_evolution_shows_missing_vintages_and_separate_final_actual():
    output = run_panel(r"""
const data={target_date:'2026-10-25',daily_actual_kwh:10,daily_vintages:[{lead_days:6,issuance_date:'2026-10-19',forecast_kwh:12,actual_kwh:10,error_kwh:2,status:'available'},{lead_days:5,issuance_date:'2026-10-20',forecast_kwh:null,actual_kwh:10,error_kwh:null,status:'unavailable'}],daily_accuracy:[{lead_days:6,samples:1,mae:2,rmse:2,bias:2}],period:{horizon:'monthly',start_date:'2026-10-01',end_date:'2026-10-31',actual_to_date_kwh:10,missing_actual_days:1,final_actual_kwh:null,current_day_actual_status:'unavailable',revisions:[],accuracy:[]}};process.stdout.write(panel.forecastEvolutionView(data));
""", {})
    assert 'D-6' in output and 'D-5' in output and 'unavailable' in output
    assert 'Baselines only; intraday nowcasts are separate' in output
    assert 'Forecast revisions and finalized actual electricity' in output
    assert 'finalized actual —' in output and 'MAE kWh' in output


def test_forecast_shows_estimated_weather_and_nonadditive_meter_subtotal():
    output = run_panel(r"""
panel.energyForecast={days:[{date:'2026-12-22',weather_mean_c:5,weather_min_c:2,weather_max_c:8,weather_source:'daily_estimated_mean',weather_uncertainty:'Daily mean estimated from forecast minimum and maximum; additional uncertainty.',quality:'provisional'}],periods:{monthly:[{label:'2026-11',start_date:'2026-11-01',end_date:'2026-11-30',actual_kwh:30.71369,actual_known_kwh:871.78074,actual_known_days:30,actual_exclusion_reasons:{overall_record_quality_not_good:29,equipment_allocation_quality_not_good:10},missing_days:29,quality:'partial'}]}};process.stdout.write(panel.forecastView());
""", {})
    assert 'Estimated daily mean from min/max' in output and 'additional uncertainty' in output
    assert 'Known meter subtotal 871.8 kWh (30 days; includes eligible actual)' in output
    assert 'overall record quality not good: 29' in output and 'equipment allocation quality not good: 10' in output
    assert 'not additive' in output and '29 missing days' in output


def test_reconstruction_is_separate_and_exported_without_mutating_authoritative_values():
    result = json.loads(run_panel(r"""
(async()=>{const source={value_kwh:4,quality:'observed_day_partial_boundaries',first_local:'2026-10-25T00:01+02:00',last_local:'2026-10-25T23:59+01:00',start_gap_min:1,end_gap_min:1};panel.siteReconstruction={month:'2026-10',rows:[{local_date:'2026-10-25',sources:{pv:source,import:source,export:source},household_indicative_kwh:4}]};panel.selectedPeriod={start_date:'2026-10-01',end_date:'2026-10-31'};panel.historySummary={energy:{pv_kwh:10}};const html=panel.reconstructionView();let blob;global.URL={createObjectURL:b=>(blob=b,''),revokeObjectURL:()=>{}};global.document={createElement:()=>({click:()=>{}})};panel.exportReconstructionCsv();process.stdout.write(JSON.stringify({html,csv:await blob.text(),authoritative:panel.historySummary.energy.pv_kwh}));})();
""", {}))
    assert 'non-additive' in result['html'] and 'mapping is unverified' in result['html']
    assert '2026-10-25' in result['html'] and '2026-10-25' in result['csv']
    assert 'source IDs not supplied' in result['csv'] and result['authoritative'] == 10


def test_saved_reconstruction_loads_on_new_panel_without_affecting_history():
    result = json.loads(run_panel(r"""
(async()=>{panel.render=()=>{};panel.loadTemperatureTimeline=async()=>{};panel.loadV02=async()=>{};panel._hass={callWS:async msg=>({overview:{cutoff_local:'2026-10-31',equipment:[],temperature_sources:[]},history:{records:[],summary:{energy:{pv_kwh:12}},selected_period:{}},settings:{configured:true},site_reconstruction_load:{stored:true,month:'2026-10',rows:[]}}[msg.type.split('/').pop()]??null)};await panel.load();process.stdout.write(JSON.stringify({saved:panel.siteReconstruction,history:panel.historySummary}));})();
""", {}))
    assert result["saved"]["stored"] and result["saved"]["month"] == "2026-10"
    assert result["history"]["energy"]["pv_kwh"] == 12


def test_full_monthly_csv_export_ignores_checkbox_selection_and_reports_errors():
    output = run_panel(r"""
(async()=>{
const metrics=Array.from({length:40},(_,i)=>({id:`metric_${i}`,label:`Metric ${i}`,unit:'kWh',axis:'energy'}));
panel.monthlyReport={metric_catalog:metrics,rows:[]};panel.monthlyMetricIds=['metric_1'];panel.monthlyEndMonth='2026-09';panel.equipment=[];
panel.render=()=>{};let sent;let clicked=false;
global.document={createElement:()=>({click:()=>{clicked=true}})};global.URL={createObjectURL:()=>'',revokeObjectURL:()=>{}};
panel._hass={callWS:async msg=>{sent=msg;return {csv:'month',filename:'all.csv'}}};
await panel.exportMonthlyCsv(true);
const controls=panel.monthlyView();
panel._hass.callWS=async()=>{throw new Error('<denied>')};await panel.exportMonthlyCsv(true);
process.stdout.write(JSON.stringify({sent,clicked,selected:panel.monthlyMetricIds,controls,error:panel.monthlyView()}));
})();
""", {})
    result = json.loads(output)
    assert len(result["sent"]["metric_ids"]) == 40 and result["selected"] == ["metric_1"] and result["clicked"]
    assert "Select All" in result["controls"] and "Clear All" in result["controls"] and "Export all metrics CSV" in result["controls"]
    assert "CSV export failed: &lt;denied&gt;" in result["error"]


def test_overview_heating_dhw_partial_subtotal_requires_finite_supported_values():
    output = run_panel(r"""
const cases=[{known_space_heating_kwh:1.24,known_dhw_kwh:2.24},{known_space_heating_kwh:1,known_dhw_kwh:null},{known_space_heating_kwh:null,known_dhw_kwh:null},{known_space_heating_kwh:0,known_dhw_kwh:0},{known_space_heating_kwh:1,known_dhw_kwh:2,heating_and_dhw_kwh:9},{known_space_heating_kwh:Infinity,known_dhw_kwh:2}];
panel.historyPreset='today';panel.overviewData={};panel.equipment=[];panel.temperatureSources=[];panel.history=[];panel.historyCoverage={};panel.v02Report={};
const results=cases.map(energy=>{panel.historySummary={energy};const item=panel.kpis().find(k=>k[1]==='Heating + DHW');const card=panel.overview().split('<article class="card kpi">').find(x=>x.includes('<span>Heating + DHW</span>'));return {value:item[2],known:item[5],card};});process.stdout.write(JSON.stringify(results));
""", {})
    result = json.loads(output)
    assert result[0]['known'] == pytest.approx(3.48) and '3.5 kWh' in result[0]['card']
    assert 'Partial known subtotal. Complete total unavailable.' in result[0]['card']
    assert result[1]['known'] is None and 'Unavailable' in result[1]['card']
    assert result[2]['known'] is None and 'Unavailable' in result[2]['card']
    assert result[3]['known'] == 0 and '0.0 kWh' in result[3]['card']
    assert result[4]['value'] == 9 and '9.0 kWh' in result[4]['card']
    assert 'Partial known subtotal. Complete total unavailable.' not in result[4]['card']
    assert result[5]['known'] is None and 'Unavailable' in result[5]['card']


def test_recovered_chart_shows_provisional_source_without_regression():
    output = run_panel(r"""
panel.overviewData={floor_area_m2:170};panel.v02Report={recovered_heating:{points:[{local_date:'2026-09-28',equipment_id:'ac',display_name:'AC',source_entity_id:'sensor.ac',heating_kwh:1.7,outdoor_mean_c:8,outdoor_coverage_percent:99,meter_coverage_seconds:86400,day_seconds:86400,categories:{heating_selected:1.7}}],excluded:[{local_date:'2026-09-25',source_key:'equipment.hp',reason:'commissioning_date_unknown'}]}};
process.stdout.write(panel.recoveredHeatingChart());
""", {})
    assert '2026-09-28' in output and '1.700 kWh/day' in output
    assert 'provisional' in output and 'commissioning_date_unknown' in output
    assert 'never included in verified regression' in output


def test_current_month_partial_evidence_is_exported_with_coverage_and_missing_snapshot():
    output = run_panel(r"""
(async()=>{panel.overviewData={floor_area_m2:170};panel.profileOutdoorRows=[];panel.selectedPeriod={start_date:'2026-11-01',end_date:'2026-11-30'};panel.historySummary={period_end_utc:'2026-11-08T12:00:00+00:00',energy:{known_household_kwh:357.3,known_confirmed_heat_pump_heating_kwh:100,known_assumed_heat_pump_heating_kwh:41,known_dhw_kwh:26.2,equipment:[{kind:'air_conditioner',known_selected_heating_kwh:22}]}};panel.monthlyReport={rows:[{month:'2026-11',household_electricity_kwh:357.3,known_ecodan_heating_electricity_kwh:141,known_ecodan_dhw_electricity_kwh:26.2,known_ac_heating_electricity_kwh:22,known_whole_house_heating_electricity_kwh:163,known_ac_cooling_electricity_kwh:null,period_coverage:{allocation_coverage:{complete:false},date_coverage:{complete:false,complete_through_available_cutoff:false}},available_daily_dates:['2026-11-01','2026-11-07','2026-11-08'],energy_period_end_utc:'2026-11-08T12:00:00+00:00',source:{electricity:'shelly_classified_daily_records'},snapshot_status:'missing',quality:'partial',recovered_reference_ecodan_assumed_heating_kwh:999}]};let blob;global.URL={createObjectURL:b=>(blob=b,''),revokeObjectURL:()=>{}};global.document={createElement:()=>({click:()=>{}})};panel.exportHouseProfile();process.stdout.write(await blob.text());})();
""", {})
    import csv
    import io
    row = next(csv.DictReader(io.StringIO(output)))
    assert row['ecodan_heating_kwh'] == '141' and row['dhw_shelly_kwh'] == '26.2'
    assert row['ac_heating_kwh'] == '22' and row['household_electricity_kwh'] == '357.3'
    assert row['allocation_evidence_status'] == 'partial known subtotal'
    assert row['snapshot_status'] == 'missing' and row['electricity_source'] == 'shelly_classified_daily_records'
    assert row['energy_period_end_utc'] == '2026-11-08T12:00:00+00:00'
    assert row['recovered_reference_ecodan_assumed_heating_kwh'] == '999'
    assert row['ac_cooling_kwh'] == ''
    assert row['selected_period_ecodan_heating_kwh'] == '141' and row['selected_period_dhw_kwh'] == '26.2'
    assert row['selected_period_ac_heating_kwh'] == '22' and row['selected_period_household_kwh'] == '357.3'


def test_heat_pump_raw_unknown_is_visible_without_adding_it_again():
    output = run_panel(r"""
panel.historySummary={energy:{equipment:[{equipment_id:'hp',display_name:'Heat pump',kind:'heat_pump',known_confirmed_heating_kwh:2,known_assumed_heating_kwh:4,known_dhw_kwh:1,known_idle_kwh:.5,residual_kwh:.4,coverage_percent:80}]},allocations:{hp:{known_categories:{unknown:3}}}};panel.v02Report={};panel.selectedPeriod={};process.stdout.write(panel.wholeHouseEnergyCard());
""", {})
    assert 'raw unknown 3.00 kWh' in output and 'residual 0.40 kWh' in output
    assert 'classification coverage 80.0%' in output and 'Do not add them again' in output


def test_season_cop_uses_ratio_of_sums_and_omits_partial_month():
    output = run_panel(r"""
panel.historyPreset='current_season';panel.selectedPeriod={start_date:'2026-07-01',end_date:'2027-06-30'};panel.equipment=[];panel.v02Report={};panel.monthlyReport={rows:[]};
const row=(month,h,d,vh,vd,sh,sd)=>({month,snapshot_status:'final',provisional_cop_quality:'provisional_controller_proportions',heating_thermal_kwh:h,dhw_thermal_kwh:d,vendor_heating_electricity_kwh:vh,vendor_dhw_electricity_kwh:vd,vendor_combined_electricity_kwh:vh+vd,provisional_shelly_heating_electricity_kwh:sh,provisional_shelly_dhw_electricity_kwh:sd,provisional_shelly_heating_cop:h/sh,provisional_shelly_dhw_cop:d/sd,provisional_shelly_combined_cop:(h+d)/(sh+sd)});
panel.selectedYearReport={rows:[row('2026-09',309,424,72,121,69.44,116.81),row('2027-01',10,10,10,10,10,10),{month:'2026-11',snapshot_status:'partial',provisional_cop_reasons:['monthly snapshot is not final']}]};panel.copOutdoorRows=[];process.stdout.write(panel.copView());
""", {})
    assert 'Energy season Provisional Shelly COP' in output
    assert 'September 2026 to January 2027' in output
    assert '2026-11: monthly snapshot is not final' in output
    assert '3.94' not in output  # Ratio of summed energies, not September's COP.


def test_simple_cop_season_independent_sources_and_paired_elapsed_periods():
    output = run_panel(r"""
panel.overviewData={cutoff_local:'2026-11-08T12:00:00+01:00',energy_season_start_month:7,energy_season_start_day:1};panel.equipment=[];panel.v02Report={};panel.monthlyReport={rows:[]};panel.selectedPeriod={};panel.copReportMode='seasonal';
const row=(month,heat,dhw,he,de)=>({month,snapshot_status:'final',heating_thermal_kwh:heat,dhw_thermal_kwh:dhw,vendor_heating_electricity_kwh:he,vendor_dhw_electricity_kwh:de,vendor_combined_electricity_kwh:he+de,provisional_cop_quality:'unavailable',provisional_cop_reasons:['daily Shelly meter evidence incomplete or unreliable']});
panel.copSimpleData={today:'2026-11-08',monthly:{rows:[row('2026-09',309,424,70,120),row('2025-09',100,100,50,50),{month:'2026-11',snapshot_status:'partial'}]},timeline:null};panel.copReportSource='vendor';const vendor=panel.copView();panel.copReportSource='shelly';const shelly=panel.copView();process.stdout.write(JSON.stringify({vendor,shelly}));
""", {})
    result = json.loads(output)
    assert '2026-07-01 to 2026-11-08' in result['vendor']
    assert 'Previous 2025-07-01–2025-11-08' in result['vendor']
    assert '1 eligible month(s)' in result['vendor'] and 'Comparable 1 matched month position(s)' in result['vendor'] and '4.41' in result['vendor']
    assert 'daily Shelly meter evidence incomplete or unreliable' in result['shelly']
    assert 'partial period' in result['vendor'] and '<details class="cop-advanced"' in result['vendor']


def test_simple_cop_aggregates_energy_not_monthly_ratios():
    output = run_panel(r"""
panel.overviewData={cutoff_local:'2026-11-08T12:00:00+01:00'};panel.copReportMode='yearly';panel.copReportSource='vendor';const row=(month,t,e)=>({month,snapshot_status:'final',heating_thermal_kwh:t,dhw_thermal_kwh:t,vendor_heating_electricity_kwh:e,vendor_dhw_electricity_kwh:e,vendor_combined_electricity_kwh:2*e});panel.copSimpleData={today:'2026-11-08',monthly:{rows:[row('2026-01',10,1),row('2026-02',10,9)]},timeline:null};const model=panel.copSimpleModel();process.stdout.write(JSON.stringify({total:model.aggregate(model.months.filter(x=>x.full).map(x=>x.current)),start:model.start,prior:model.previousStart}));
""", {})
    result = json.loads(output)
    assert result['total']['hcop'] == 2 and result['total']['tcop'] == 2
    assert result['start'] == '2026-01-01' and result['prior'] == '2025-01-01'


def test_simple_season_includes_eligible_september_provisional_cop():
    output = run_panel(r"""
panel.overviewData={cutoff_local:'2026-11-08T12:00:00+01:00',energy_season_start_month:7,energy_season_start_day:1};panel.copReportMode='seasonal';panel.copReportSource='shelly';panel.copSimpleData={today:'2026-11-08',monthly:{rows:[{month:'2026-09',snapshot_status:'final',provisional_cop_quality:'provisional_controller_proportions',heating_thermal_kwh:309,dhw_thermal_kwh:424,vendor_combined_thermal_kwh:734,provisional_shelly_heating_electricity_kwh:309/4.45,provisional_shelly_dhw_electricity_kwh:424/3.63}]},timeline:null};const model=panel.copSimpleModel(),sep=model.months.find(x=>x.current.month==='2026-09').current;process.stdout.write(JSON.stringify({valid:sep.valid,heating:sep.ht/sep.he,dhw:sep.dt/sep.de,total:sep.tt/sep.te}));
""", {})
    result = json.loads(output)
    assert result['valid'] and result['heating'] == pytest.approx(4.45)
    assert result['dhw'] == pytest.approx(3.63) and result['total'] == pytest.approx(3.94, abs=.02)


def test_simple_cop_outdoor_temperature_is_duration_weighted_and_requires_all_dates():
    output = run_panel(r"""
panel.overviewData={cutoff_local:'2026-03-10T12:00:00+01:00'};panel.copReportMode='yearly';panel.copReportSource='vendor';const row={month:'2026-02',snapshot_status:'final',heating_thermal_kwh:20,dhw_thermal_kwh:10,vendor_heating_electricity_kwh:5,vendor_dhw_electricity_kwh:5,vendor_combined_electricity_kwh:10};const intervals=Array.from({length:28},(_,i)=>({local_date:`2026-02-${String(i+1).padStart(2,'0')}`,temperatures:{out:{expected_seconds:i===0?82800:86400,valid_seconds:i===0?82800:86400,mean:i===0?0:10}}}));panel.copSimpleData={today:'2026-03-10',monthly:{rows:[row]},source:{source_id:'out'},timeline:{intervals}};let model=panel.copSimpleModel(),feb=model.months.find(x=>x.current.month==='2026-02').current;panel.copSimpleData.timeline.intervals.pop();let missing=panel.copSimpleModel().months.find(x=>x.current.month==='2026-02').current;process.stdout.write(JSON.stringify({mean:feb.temperature,missing:missing.temperature}));
""", {})
    result = json.loads(output)
    assert result['mean'] == pytest.approx(27 * 86400 * 10 / (27 * 86400 + 82800))
    assert result['missing'] is None


def test_cop_panels_keep_independent_totals_and_limit_comparison_to_matched_months():
    output = run_panel(r"""
panel.overviewData={cutoff_local:'2026-11-08T12:00:00+01:00',energy_season_start_month:7,energy_season_start_day:1};panel.equipment=[];panel.v02Report={};panel.monthlyReport={rows:[]};panel.selectedPeriod={};
const row=(month,h,d,he,de)=>({month,snapshot_status:'final',heating_thermal_kwh:h,dhw_thermal_kwh:d,vendor_heating_electricity_kwh:he,vendor_dhw_electricity_kwh:de,vendor_combined_electricity_kwh:he+de});
const current=[row('2026-08',100,90,25,30),row('2026-09',40,30,10,10)];const previous=[row('2025-08',50,60,25,30),row('2025-10',20,20,10,10)];
const view=rows=>{panel.copSimpleData={today:'2026-11-08',monthly:{rows},timeline:null};return panel.copView().split('<details class="cop-advanced"')[0];};
const out={current:view(current),previous:view(previous),both:view([...current,...previous])};panel.copReportMode='yearly';out.yearly=view(current);process.stdout.write(JSON.stringify(out));
""", {})
    result = json.loads(output)
    assert '2 eligible month(s)' in result['current'] and '165.00' not in result['current']
    assert '75.00' in result['current'] and '260.00' in result['current']
    assert 'Comparison unavailable' in result['current']
    assert '2 eligible month(s)' in result['previous'] and 'Comparison unavailable' in result['previous']
    assert 'Comparable 1 matched month position(s)' in result['both']
    assert 'Heating COP 100.0%' in result['both'] and 'DHW COP 50.0%' in result['both']
    assert all(label in result['both'] for label in ['DHW COP', 'Heating COP', 'Total COP', 'Electricity kWh', 'Thermal kWh'])
    assert '2026-01-01 to 2026-11-08' in result['yearly']


def test_cop_outdoor_partial_coverage_uses_only_valid_elapsed_seconds():
    output = run_panel(r"""
panel.overviewData={cutoff_local:'2026-03-10T12:00:00+01:00'};panel.copReportMode='yearly';panel.copReportSource='vendor';panel.equipment=[];panel.v02Report={};panel.monthlyReport={rows:[]};panel.selectedPeriod={};const row={month:'2026-02',snapshot_status:'final',heating_thermal_kwh:20,dhw_thermal_kwh:10,vendor_heating_electricity_kwh:5,vendor_dhw_electricity_kwh:5};const intervals=Array.from({length:28},(_,i)=>({local_date:`2026-02-${String(i+1).padStart(2,'0')}`,temperatures:{out:{expected_seconds:86400,valid_seconds:i===0?43200:86400,mean:i===0?0:10}}}));panel.copSimpleData={today:'2026-03-10',monthly:{rows:[row]},source:{source_id:'out'},timeline:{intervals}};const model=panel.copSimpleModel(),total=model.aggregate(model.months.filter(x=>x.full).map(x=>x.current));process.stdout.write(JSON.stringify({total,view:panel.copView()}));
""", {})
    result = json.loads(output)
    assert result['total']['temperature'] == pytest.approx(27 * 86400 * 10 / (27 * 86400 + 43200))
    assert result['total']['temperature_coverage'] == pytest.approx(27.5 / 28 * 100)
    assert '98.2% coverage · partial' in result['view']


def test_monthly_provisional_temperature_plot_requires_qualified_evidence():
    output = run_panel(r"""
panel.copOutdoorRows=[{key:'2026-09',mean:11,coverage:99,complete_dates:true}];const row={month:'2026-09',snapshot_status:'final',provisional_cop_quality:'provisional_controller_proportions',provisional_shelly_heating_cop:4.45};process.stdout.write(panel.monthlyCopTemperatureChart('heating',[row])+'\n---\n'+panel.monthlyCopTemperatureChart('dhw',[row]));
""", {})
    assert '4.45' in output and 'One eligible month; no fitted curve' in output
    assert 'Unavailable: no final provisional monthly COP' in output


def test_previous_season_and_monthly_plot_do_not_promote_provisional_to_primary():
    output = run_panel(r"""
panel.historyPreset='previous_season';panel.selectedPeriod={start_date:'2025-07-01',end_date:'2026-06-30'};panel.equipment=[];panel.v02Report={};panel.monthlyReport={rows:[]};panel.selectedYearReport={rows:[{month:'2026-04',snapshot_status:'final',provisional_cop_quality:'provisional_controller_proportions',heating_thermal_kwh:12,dhw_thermal_kwh:8,vendor_heating_electricity_kwh:4,vendor_dhw_electricity_kwh:4,vendor_combined_electricity_kwh:8,provisional_shelly_heating_electricity_kwh:3,provisional_shelly_dhw_electricity_kwh:4,provisional_shelly_heating_cop:4,provisional_shelly_dhw_cop:2,provisional_shelly_combined_cop:20/7}]};panel.copOutdoorRows=[{key:'2026-04',mean:10,coverage:99,complete_dates:true}];process.stdout.write(panel.copView());
""", {})
    assert '2026-04' in output and 'Energy season Provisional Shelly COP' in output
    assert 'monthly estimates do not create curve points' in output
    assert 'One eligible month; no fitted curve' in output


def test_ecodan_evidence_download_and_error():
    output = run_panel(r"""
(async()=>{panel.equipment=[{equipment_id:'hp',display_name:'HP',kind:'heat_pump'}];
panel.shadowRoot={querySelector:s=>({' .unused':null,'.evidence-export-equipment':{value:'hp'},'.evidence-export-entity':{value:'sensor.operation'},'.evidence-export-start':{value:'2026-10-01'},'.evidence-export-end':{value:'2026-10-31'}}[s])};panel.render=()=>{};let clicked=false;global.document={createElement:()=>({click:()=>{clicked=true}})};global.URL={createObjectURL:()=>'',revokeObjectURL:()=>{}};panel._hass={callWS:async()=>({json:'{}',filename:'evidence.json'})};await panel.downloadEcodanEvidence();const success=panel.evidenceExportStatus.state;panel._hass.callWS=async()=>{throw {code:'invalid_export',message:'bad range'}};await panel.downloadEcodanEvidence();process.stdout.write(JSON.stringify({success,clicked,error:panel.evidenceExportControls()}));})();
""", {})
    result = json.loads(output)
    assert result['success'] == 'success' and result['clicked']
    assert 'invalid_export' in result['error'] and 'bad range' in result['error']


@pytest.mark.parametrize("start,end,expected", [
    ("2026-11-13", "2026-11-13", ["2026-11-13"]),
    ("2026-10-24", "2026-10-26", ["2026-10-24", "2026-10-25", "2026-10-26"]),
    ("2026-10-22", "2026-10-28", [f"2026-10-{day:02}" for day in range(22, 29)]),
    ("2026-10-29", "2026-10-29", ["2026-10-29"]),
    ("2028-02-28", "2028-03-01", ["2028-02-28", "2028-02-29", "2028-03-01"]),
    ("2026-12-31", "2027-01-01", ["2026-12-31", "2027-01-01"]),
])
def test_increment_trace_download_uses_selected_dates(start, end, expected):
    result = json.loads(run_panel(r"""
(async()=>{panel.shadowRoot={querySelector:s=>({'.evidence-export-equipment':{value:'hp'},'.evidence-export-entity':{value:'sensor.operation'},'.evidence-export-start':{value:input.start},'.evidence-export-end':{value:input.end}}[s])};panel.render=()=>{};let request;global.document={createElement:()=>({click:()=>{}})};global.URL={createObjectURL:()=>'',revokeObjectURL:()=>{}};panel._hass={callWS:async msg=>(request=msg,{json:'{}',filename:'trace.json'})};await panel.downloadEcodanEvidence(true);process.stdout.write(JSON.stringify({request,status:panel.evidenceExportStatus}));})();
""", {"start": start, "end": end}))
    assert result["request"]["type"] == "home_energy_intelligence/ecodan_increment_trace_export"
    assert result["request"]["dates"] == expected
    assert result["status"]["state"] == "success"


@pytest.mark.parametrize("start,end", [("", "2026-11-13"), ("2026-11-13", ""),
    ("2026-02-30", "2026-03-01"), ("2026-11-14", "2026-11-13"),
    ("2026-11-01", "2026-11-08")])
def test_increment_trace_rejects_bad_ranges_before_websocket(start, end):
    result = json.loads(run_panel(r"""
(async()=>{panel.shadowRoot={querySelector:s=>({'.evidence-export-equipment':{value:'hp'},'.evidence-export-entity':{value:'sensor.operation'},'.evidence-export-start':{value:input.start},'.evidence-export-end':{value:input.end}}[s])};panel.render=()=>{};let calls=0;panel._hass={callWS:async()=>{calls++;}};await panel.downloadEcodanEvidence(true);process.stdout.write(JSON.stringify({calls,status:panel.evidenceExportStatus}));})();
""", {"start": start, "end": end}))
    assert result["calls"] == 0
    assert result["status"]["state"] == "error"
    assert result["status"]["message"]


def test_recovered_monthly_table_separates_sources_categories_and_scope():
    output = run_panel(r"""
panel.equipment=[{equipment_id:'hp',display_name:'Heat pump'}];
panel.monthlyReport={provisional_recovered:{rows:[{month:'2026-09',source_key:'equipment.hp',source_entity_id:'sensor.hp',meter_kwh:1.23456,days:2,categories:{heating_selected:.12345,cooling_estimated:.2,standby:0,unknown:.9},residual_kwh:-.0008,residual_unknown_days:1,mapping_statuses:['historical mapping applicability verified']}],reference_rows:[{month:'2026-09',source_key:'equipment.hp',source_entity_id:'sensor.hp',meter_kwh:2,days:1,categories:{dhw:2},mapping_statuses:['historical mapping unverified']}],skipped:[{local_date:'2026-09-25',reason:'existing_electrical_record'},{local_date:'2026-09-26',reason:'current_source_identity_mismatch'}]}};
process.stdout.write(panel.recoveredMonthlyTable());
""", {})
    assert 'Heat pump' in output and 'sensor.hp' in output and '<details>' in output
    assert '1.235' in output and 'Selected: 0.123' in output and 'Estimated: 0.200' in output
    assert 'Standby: 0.000' in output and 'Unknown: 0.900' in output and '-0.001' in output
    assert 'Included provisional' in output and 'Overlapping reference (non-additive)' in output
    assert 'historical mapping applicability verified' in output and 'recovery remains provisional' in output
    assert '1 other excluded source-days; 1 overlapping source-days' in output
    assert 'full rolling monthly report' in output and 'overflow-x:auto' in output


def test_heating_diagnostics_and_thermal_profile_show_provisional_evidence():
    output = run_panel(r"""
panel.overviewData={floor_area_m2:170};panel.responseProfileData={points:[]};
panel.v02Report={whole_house_heating:[],ac_cooling:[],recovered_heating:{points:[],whole_house:[{local_date:'2026-10-25',outdoor_mean_c:5,outdoor_coverage_percent:99,known_heating_kwh:2,components:[],missing_sources:[]}],excluded:[{local_date:'2026-10-25',source_key:'equipment.hp',diagnostic_reason:'overlapping_authoritative_source_day',source_entity_id:'sensor.hp',mapping_entity_ids:['sensor.hp'],meter_kwh:12,blocked_source_day_seconds:90000,outdoor_coverage_percent:99}]}};
panel.periodControls=panel.wholeHouseEnergyCard=panel.responseCurve=panel.monthlyHouseProfile=panel.recoveredMonthlyTable=()=>'';
process.stdout.write(panel.thermalView());
""", {})
    assert 'provisional partial known subtotal' in output
    assert 'Recovery eligibility by month and equipment' in output
    assert 'sensor.hp' in output and 'blocked source-day 25.0 h' in output
    assert 'actual overlap unknown' in output


def test_recovery_interval_diagnostics_shows_unknown_and_nonadditive_totals():
    output = run_panel(r"""
panel.v02Report={recovered_heating:{interval_diagnostics:[{local_date:'2026-10-25',equipment_id:'hp',source_entity_id:'sensor.hp',day_seconds:90000,authoritative_intervals:[],authoritative_intervals_complete:false,recovered_intervals:null,authoritative_kwh:2,recovered_kwh:12,overlap_seconds:null,nonoverlap_seconds:null,unknown_seconds:90000}]}};
process.stdout.write(panel.recoveryIntervalDiagnostics());
""", {})
    assert 'sensor.hp' in output and '25.00' in output
    assert 'Unknown' in output and 'non-additive' in output


def test_pv_chart_discloses_pagination_and_missing_october_fields():
    output = run_panel(r"""
panel.historyTotal=95;panel.history=Array.from({length:90},(_,i)=>({local_date:i===0?'2026-10-25':'2026-10-24',energy:i===0?{pv_kwh:1,import_kwh:null,export_kwh:0}:{pv_kwh:2}}));
process.stdout.write(panel.overviewSeries('pv'));
""", {})
    assert 'Showing 90 loaded dates of 95' in output
    assert 'other dates are on History pages, not necessarily missing' in output
    assert '2026-10-25' in output and 'Import' in output
    assert 'dates without records have no chart position' in output


def test_whole_house_provisional_points_are_plotted_without_affecting_trend():
    output = run_panel(r"""
panel.overviewData={floor_area_m2:170};panel.responseProfileData={points:[{status:'validated',outdoor_mean_c:1,heating_electricity_kwh:8,local_date:'2026-09-01'},{status:'validated',outdoor_mean_c:2,heating_electricity_kwh:7,local_date:'2026-09-02'},{status:'validated',outdoor_mean_c:3,heating_electricity_kwh:6,local_date:'2026-09-03'}]};
const before=panel.scatterChart();panel.v02Report={recovered_heating:{whole_house:[{local_date:'2026-09-28',outdoor_mean_c:5,outdoor_coverage_percent:99,known_heating_kwh:17,components:[{display_name:'HP',source_entity_id:'sensor.hp',heating_kwh:17,meter_coverage_seconds:86400,day_seconds:86400}],missing_sources:[{display_name:'AC',reason:'source_evidence_unavailable'}]}]}};
process.stdout.write(JSON.stringify({before,after:panel.scatterChart()}));
""", {})
    result = json.loads(output)
    assert '17.000 kWh/day' in result['after'] and 'provisional partial known subtotal' in result['after']
    assert 'source_evidence_unavailable' in result['after'] and 'sensor.hp' in result['after']
    assert 'y = -1.0000x + 9.0000' in result['before'] and 'y = -1.0000x + 9.0000' in result['after']


def test_recovered_september_values_render_as_provisional_in_both_monthly_charts():
    output = run_panel(r"""
panel.overviewData={floor_area_m2:170};
panel.monthlyMetricIds=['recovered_ac_selected_heating_kwh'];
panel.monthlyReport={metric_catalog:[{id:'recovered_ac_selected_heating_kwh',group:'recovered',axis:'energy',label:'Recovered AC selected heating subtotal',unit:'kWh'}],rows:[{month:'2026-09',quality:'partial',snapshot_status:'partial',recovered_ac_selected_heating_kwh:11.7,recovered_ac_selected_cooling_kwh:78.7,recovered_ecodan_unknown_kwh:4,recovered_metric_evidence:{recovered_ac_selected_heating_kwh:[{source_entity_id:'sensor.ac',coverage_seconds:3600,quality:'provisional'}]},recovered_excluded:[{local_date:'2026-09-18',reason:'existing_electrical_record'}]}]};
process.stdout.write(panel.monthlyHistogram()+panel.monthlyHouseProfile());
""", {})
    assert '11.700' in output and '78.70' in output
    assert 'Recovered provisional AC selected heat' in output
    assert 'sensor.ac' in output and 'existing_electrical_record' in output
    assert 'stroke-dasharray="3 2"' in output and 'Provisional partial' in output


def test_recovered_ac_meter_and_unknown_render_as_provisional():
    output = run_panel(r"""
panel.overviewData={floor_area_m2:170};
panel.monthlyMetricIds=['recovered_ac_meter_kwh','recovered_ac_unknown_kwh'];
panel.monthlyReport={metric_catalog:panel.monthlyMetricIds.map(id=>({id,group:'recovered',axis:'energy',label:id,unit:'kWh'})),rows:[{month:'2026-09',quality:'partial',snapshot_status:'partial',recovered_ac_meter_kwh:5,recovered_ac_unknown_kwh:2,recovered_metric_evidence:{recovered_ac_meter_kwh:[{source_entity_id:'sensor.ac'}]},recovered_excluded:[]}]};
process.stdout.write(panel.monthlyHistogram()+panel.monthlyHouseProfile());
""", {})
    assert 'Recovered provisional AC meter' in output and 'Recovered provisional AC unknown' in output
    assert '5.000' in output and '2.000' in output and 'sensor.ac' in output
    assert 'stroke-dasharray="3 2"' in output and 'Provisional partial' in output


def test_partial_whole_house_months_and_missing_zero_render_truthfully():
    output = run_panel(r"""
panel.overviewData={floor_area_m2:170};
panel.monthlyReport={rows:[['2026-07',null],['2026-08',74.48593],['2026-09',197.767433],['2026-10',94.060806],['2026-11',59.918257],['2026-12',0]].map(([month,value])=>({month,known_whole_house_heating_electricity_kwh:value,period_coverage:{allocation_coverage:{complete:false},date_coverage:{complete:false}},quality:'partial'}))};
process.stdout.write(panel.monthlyHouseProfile());
""", {})
    assert '74.486' in output and '197.767' in output and '94.061' in output and '59.918' in output
    assert 'Partial known subtotal' in output and 'Unavailable' in output
    assert '2026-12 · Whole-house: 0.000' not in output
    assert output.count('stroke="var(--divider-color,#b9c6d5)"') >= 5


def test_overlapping_historical_references_render_with_distinct_style_and_reasons():
    output = run_panel(r"""
panel.overviewData={floor_area_m2:170};
panel.monthlyMetricIds=['recovered_reference_ecodan_meter_kwh','recovered_reference_ac_meter_kwh'];
panel.monthlyReport={metric_catalog:panel.monthlyMetricIds.map(id=>({id,group:'recovered_reference',axis:'energy',label:id,unit:'kWh'})),rows:[{month:'2026-09',quality:'partial',snapshot_status:'partial',recovered_reference_ecodan_meter_kwh:12.073,recovered_reference_ac_meter_kwh:2.741,recovered_metric_evidence:{recovered_reference_ac_meter_kwh:[{source_entity_id:'sensor.ac',coverage_seconds:3600}]},recovered_excluded:[{local_date:'2026-09-25',reason:'existing_electrical_record'}]}]};
process.stdout.write(panel.monthlyHistogram()+panel.monthlyHouseProfile());
""", {})
    assert '12.073' in output and '2.741' in output
    assert 'stroke-dasharray="1 3"' in output and 'non-additive' in output
    assert 'sensor.ac' in output and 'existing_electrical_record' in output


def test_pv_recovered_site_evidence_stays_separate_and_compact():
    output = run_panel(r"""
panel.monthlyReport={rows:[{month:'2026-01',recovered_pv_kwh:33.006,recovered_reference_import_kwh:61.51,recovered_metric_evidence:{recovered_pv_kwh:[{source_entity_id:'sensor.pv',coverage_seconds:10800,expected_seconds:10800,days:3}]},recovered_excluded:Array.from({length:100},()=>({reason:'existing_electrical_record'}))}]};
panel.equipment=[];process.stdout.write(panel.pvPeriodMetrics({energy:{pv_kwh:2}})+panel.recoveredSiteEvidence()+panel.monthlyView());
""", {})
    assert '33.006' in output and '61.510' in output
    assert 'provisional partial' in output and 'overlapping reference, non-additive' in output
    assert 'sensor.pv' in output and '100.0% coverage' in output
    assert 'PV generation' in output and '2.0' in output
    assert 'existing_electrical_record 100' in output and '&quot;reason&quot;' not in output


def test_read_only_historical_preview_renders_unknown_and_partial_evidence():
    output = run_panel(r"""
panel.settings={configured:true,mapping:[]};panel.overviewData={cutoff_local:'2026-11-02T12:00:00+01:00'};
panel.historicalEnergyPreview={records:[{local_date:'2026-09-28',errors:[],allocations:{ac:{meter_kwh:1.99,categories:{unknown:1.99},residual_kwh:0,quality:'partial',coverage_percent:0,source_provenance:{energy_entity_id:'sensor.ac',meter_coverage_seconds:3600,meter_expected_seconds:86400}}}}]};
process.stdout.write(panel.settingsView());
""", {})
    assert 'Preview historical energy' in output
    assert '1.990' in output and 'sensor.ac' in output and 'partial' in output
    assert 'Unknown / residual' in output


@pytest.mark.parametrize("failure", [False, True])
def test_historical_preview_shows_status_and_preserves_selection(failure):
    result = json.loads(run_panel(r"""
panel.settings={configured:true,mapping:[]};panel.overviewData={cutoff_local:'2026-11-02T12:00:00+01:00'};
panel.shadowRoot={querySelector:(selector)=>({'.temperature-start':{value:'2026-09-01'},'.temperature-end':{value:'2026-09-30'},'.temperature-attest':{checked:true}}[selector])};
let resolve,reject,request; const frames=[];
panel.render=()=>frames.push(panel.settingsView());
panel._hass={callWS:(msg)=>{request=msg;return new Promise((ok,fail)=>{resolve=ok;reject=fail})}};
(async()=>{const pending=panel.previewHistoricalEnergy();
if(input.failure)reject({code:'bad_<code>',message:'Invalid <range>'});else resolve({records:[]});
await pending;process.stdout.write(JSON.stringify({frames,request}));})();
""", {"failure": failure}))
    loading, final = result["frames"]
    assert 'Loading historical energy preview' in loading
    assert 'historical-energy-preview" disabled' in loading
    for frame in (loading, final):
        assert 'value="2026-09-01"' in frame and 'value="2026-09-30"' in frame
        assert 'class="temperature-attest" type="checkbox" checked' in frame
    assert result["request"]["attest_current_mapping"] is True
    if failure:
        assert 'Preview failed (bad_&lt;code&gt;): Invalid &lt;range&gt;' in final
        assert 'role="alert"' in final
    else:
        assert 'Historical energy preview completed.' in final
        assert 'No configured equipment evidence.' in final


def test_evidence_only_preview_sends_option_and_labels_unverified_results():
    result = json.loads(run_panel(r"""
panel.settings={configured:true,mapping:[]};panel.overviewData={cutoff_local:'2026-11-02T12:00:00+01:00'};
panel.shadowRoot={querySelector:(s)=>({'.temperature-start':{value:'2026-09-01'},'.temperature-end':{value:'2026-09-30'},'.temperature-attest':{checked:false},'.historical-evidence-only':{checked:true}}[s])};
let request;panel.render=()=>{};panel._hass={callWS:async(msg)=>{request=msg;return {evidence_only:true,records:[]}}};
(async()=>{await panel.previewHistoricalEnergy();process.stdout.write(JSON.stringify({request,html:panel.settingsView()}));})();
""", {}))
    assert result["request"]["evidence_only"] is True
    assert result["request"]["attest_current_mapping"] is False
    assert "unverified historical mapping" in result["html"]
    assert 'class="historical-evidence-only" type="checkbox" checked' in result["html"]


def test_provisional_recovery_progress_and_categories_are_visible():
    output = run_panel(r"""
panel.settings={configured:true,mapping:[]};panel.overviewData={cutoff_local:'2026-11-02T12:00:00+01:00'};
panel.historicalEnergyPreview={recovery_dry_run:[{records:[{}],skipped:[]}],records:[]};
panel.electricityRecoveryJob={id:1,status:'running',details_json:JSON.stringify({processed_days:2,inserted:3,skipped:1})};
panel.monthlyReport={provisional_recovered:{rows:[{month:'2026-09',source_key:'equipment.hp',source_entity_id:'sensor.hp',meter_kwh:12,categories:{unknown:12},days:1}],skipped:[]}};
process.stdout.write(panel.settingsView()+panel.recoveredMonthlyTable());
""", {})
    assert "Start provisional recovery" in output and "Cancel recovery" in output
    assert "processed 2 days" in output and "provisional partial subtotals" in output
    assert "sensor.hp" in output and "unknown" in output


def monthly_payload():
    months = [f"2025-{month:02d}" for month in range(10, 13)] + [
        f"2026-{month:02d}" for month in range(1, 11)
    ]
    return {
        "months": months,
        "rows": [{
            "month": month,
            "ecodan_heating_electricity_kwh": 10 + index,
            "heating_thermal_kwh": 30 + index,
            "primary_heating_cop": 3 + index / 100,
            "shelly_minus_vendor_percent": -2 + index / 10,
            "quality": "good", "primary_cop_quality": "measured_exact_cutoff",
            "snapshot_status": "final", "cutoff_match": True,
            "snapshot_cutoff_utc": f"{month}-28T23:00:00+00:00",
        } for index, month in enumerate(months)],
        "metric_catalog": [
            {"id": "ecodan_heating_electricity_kwh", "label": "Shelly heating", "unit": "kWh", "axis": "energy"},
            {"id": "heating_thermal_kwh", "label": "Heating thermal", "unit": "kWh", "axis": "energy"},
            {"id": "primary_heating_cop", "label": "Primary heating COP", "unit": "COP", "axis": "cop"},
            {"id": "shelly_minus_vendor_percent", "label": "Difference", "unit": "%", "axis": "percent", "group": "vendor"},
        ],
        "default_metric_ids": [
            "ecodan_heating_electricity_kwh", "heating_thermal_kwh",
            "primary_heating_cop", "shelly_minus_vendor_percent",
        ],
    }


def test_monthly_cop_is_separate_from_verified_interval_reports():
    output = run_panel(r"""
panel.selectedPeriod={start_date:'2026-09-01',end_date:'2026-09-30'};
panel.selectedMonthReport={month:'2026-09',provisional_shelly_heating_cop:4.45,provisional_shelly_dhw_cop:3.63,provisional_shelly_combined_cop:3.94};
panel.v02Report={ecodan_reports:{},ecodan_space_heating:[],ecodan_dhw:[]};
panel.periodControls=()=>'';panel.monthlyView=()=>'';
process.stdout.write(panel.copView());
panel.selectedPeriod={start_date:'2026-09-02',end_date:'2026-09-30'};
process.stdout.write('\n---\n'+panel.copView());
""", {})
    full, partial = output.split("\n---\n")
    assert "Provisional monthly COP" in full and "4.45" in full and "3.63" in full and "3.94" in full
    assert "Space heating COP<b>Unavailable" in full
    assert "matching intervals" in full and "No matched measured intervals" in full
    assert "Provisional monthly COP" not in partial


def test_temperature_analysis_uses_duration_weighted_percentiles_and_preserves_mean():
    output = run_panel(r"""
const item=(mean,seconds,min,max)=>({mean,valid_seconds:seconds,expected_seconds:seconds,minimum:min,maximum:max});
panel.analysisData={mode:'year',period:'2026-03',source:{source_id:'outdoor'},daily:{intervals:[{local_date:'2026-03-29',temperatures:{outdoor:item(8,23*3600,7,29)}},{local_date:'2026-03-30',temperatures:{outdoor:item(10,3600,10,10)}}]},hourly:{intervals:[{local_date:'2026-03-29',temperatures:{outdoor:item(7,22*3600,7,7)}},{local_date:'2026-03-29',temperatures:{outdoor:item(29,3600,29,29)}},{local_date:'2026-03-30',temperatures:{outdoor:item(10,3600,10,10)}}]},cop:{rows:[{month:'2026-03',vendor_combined_cop:3.8}]}};
panel.analysisLower=0;panel.analysisUpper=5;const a=panel.temperatureCopRows();panel.analysisLower=10;panel.analysisUpper=0;const b=panel.temperatureCopRows();panel.analysisData.hourly.intervals=[];const c=panel.temperatureCopRows();
process.stdout.write(JSON.stringify({a:a[2],b:b[2],c:c[2],count:a.length}));
""", {})
    result = json.loads(output)
    assert result["count"] == 12
    assert result["a"]["mean"] == pytest.approx((8 * 23 + 10) / 24)
    assert result["a"]["high"] == 10
    assert result["b"]["high"] == 29
    assert result["a"]["mean"] == result["b"]["mean"]
    assert result["c"]["low"] is None
    assert result["a"]["cop"]["vendor_combined_cop"] == 3.8


def test_no_selected_cop_evidence_has_explicit_empty_state():
    output = run_panel(r"""
panel.analysisData={mode:'month',period:'2026-10',source:{source_id:'outdoor'},daily:{intervals:[]},hourly:{intervals:[]},cop:{rows:[{month:'2026-10',vendor_combined_cop:null}]}};
panel.analysisMetrics=['vendor_combined_cop'];process.stdout.write(panel.temperatureCopAnalysis());
""", {})
    assert "No selected COP evidence available" in output
    assert 'aria-label="Monthly COP"' not in output


def test_temperature_recovery_dates_survive_old_job_status():
    output = run_panel(r"""
panel.settings={configured:true,mapping:[]};panel.overviewData={cutoff_local:'2026-11-02T12:00:00+01:00'};
panel.temperatureRecoveryStart='2026-09-01';panel.temperatureRecoveryEnd='2026-09-30';
panel.temperatureBackfillJob={start_date:'2026-08-01',end_date:'2026-08-10',status:'completed'};
process.stdout.write(panel.settingsView());
""", {})
    assert 'class="temperature-start" type="date" value="2026-09-01"' in output
    assert 'class="temperature-end" type="date" value="2026-09-30"' in output


def test_temperature_cop_charts_render_grids_and_selected_series():
    output = run_panel(r"""
panel.analysisData={mode:'month',period:'2026-10',source:{source_id:'outside'},cop:{rows:[{vendor_heating_cop:3.2,primary_dhw_cop:2.1}]}};
panel.analysisMetrics=['vendor_heating_cop','primary_dhw_cop'];
panel.temperatureCopRows=()=>[{key:'2026-10-01',min:-2,max:12,mean:5,low:0,high:10,coverage:100,valid:3600,expected:3600,qualities:[]}];
process.stdout.write(panel.temperatureCopAnalysis());
""", {})
    assert "Outdoor temperature" in output and "COP by selected metric" in output
    assert output.count('class="analysis-grid"') >= 8
    assert "Vendor heating: 3.20 COP" in output and "Verified Primary DHW: 2.10 COP" in output
    assert output.count('class="analysis-plot"') == 2
    assert output.count('class="analysis-metric"') == 9


def test_yesterday_history_survives_optional_thermal_report_failure():
    output = run_panel(r"""
panel.shadowRoot={querySelector:(selector)=>selector==='.period-select'?{value:'yesterday'}:null};
panel.render=()=>{};panel.loadTemperatureTimeline=async()=>{};
panel.loadV02=async()=>{throw new Error('thermal unavailable')};
panel._hass={callWS:async()=>({records:[{local_date:'2026-10-31',energy:{household_kwh:44.2}}],total:1,summary:{energy:{household_kwh:44.2}},selected_period:{start_date:'2026-10-31',end_date:'2026-10-31'}})};
(async()=>{await panel.loadPeriod();process.stdout.write(JSON.stringify({selected:panel.selectedRecord(),error:panel.refreshError,report:panel.v02Report}));})();
""", {})
    result = json.loads(output)
    assert result["selected"]["energy"]["household_kwh"] == 44.2
    assert "thermal unavailable" in result["error"] and result["report"] is None


def test_net_grid_balance_is_export_minus_import_in_overview():
    output = run_panel(r"""
const record={local_date:'2026-10-31',energy:{import_kwh:13.6,export_kwh:.1,net_grid_balance_kwh:-13.5,net_grid_balance_quality:'complete',net_grid_balance_cutoff_utc:'2026-11-01T00:00:00+00:00'}};
panel.history=[record];process.stdout.write(panel.pvPeriodMetrics(record)+'\n'+panel.overviewSeries('pv')+'\n'+panel.recentTable([record]));
""", {})
    assert "-13.5 kWh" in output
    assert "Net grid balance -13.50 kWh" in output
    assert "export" in output and "import" in output


def test_provisional_net_grid_uses_backend_matched_evidence_in_card_and_chart():
    output = run_panel(r"""
const record={local_date:'2026-11-01',partial:true,finalized:false,energy:{import_kwh:13.6,export_kwh:.1,net_grid_balance_kwh:-13.5,net_grid_balance_quality:'provisional_through_cutoff',net_grid_balance_cutoff_utc:'2026-11-01T10:00:00+00:00'}};
panel.history=[record];process.stdout.write(panel.pvPeriodMetrics(record)+'\n'+panel.overviewSeries('pv')+'\n'+panel.recentTable([record]));
""", {})
    assert "-13.5 kWh" in output
    assert 'opacity="0.55"><title>2026-11-01 · Net grid balance -13.50 kWh' in output
    assert "provisional through cutoff" in output and "2026-11-01T10:00:00+00:00" in output
def test_annual_cop_uses_matched_months_and_ratio_of_sums():
    output = run_panel(r"""
panel.historyPreset='this_year';panel.selectedPeriod={start_date:'2026-01-01',end_date:'2026-10-31'};
const row=(month,heat,dhw,vh,vd,sh,sd)=>({month,snapshot_status:'final',provisional_cop_quality:'provisional_controller_proportions',heating_thermal_kwh:heat,dhw_thermal_kwh:dhw,vendor_heating_electricity_kwh:vh,vendor_dhw_electricity_kwh:vd,vendor_combined_electricity_kwh:vh+vd,provisional_shelly_heating_electricity_kwh:sh,provisional_shelly_dhw_electricity_kwh:sd,provisional_shelly_heating_cop:heat/sh,provisional_shelly_dhw_cop:dhw/sd,provisional_shelly_combined_cop:(heat+dhw)/(sh+sd)});
panel.selectedYearReport={rows:[row('2026-08',100,200,30,50,29,49),row('2026-09',200,300,50,70,49,68),{month:'2026-10',snapshot_status:'partial'}]};
panel.v02Report={ecodan_reports:{},ecodan_space_heating:[],ecodan_dhw:[]};panel.periodControls=()=>'';panel.monthlyView=()=>'';
process.stdout.write(panel.copView());
""", {})
    assert "August to September 2026, 2 eligible months" in output
    assert "2026-08, 2026-09" in output
    assert "Combined<b>4.00" in output
    assert "Combined<b>4.10" in output
    assert "COP for available months" in output
    assert "Temperature & COP Analysis" in output
    assert "Space heating COP<b>Unavailable" in output


def test_house_profile_uses_configured_area_qualified_points_and_separate_thermal():
    output = run_panel(r"""
panel.overviewData={floor_area_m2:170};panel.heatingIntensity=true;
panel.responseProfileData={points:Array.from({length:10},(_,i)=>({status:'validated',outdoor_mean_c:i,heating_electricity_kwh:17+i*1.7,local_date:`2026-01-${String(i+1).padStart(2,'0')}`,outdoor_coverage_percent:100,equipment_heating:[]})).concat([{status:'excluded',outdoor_mean_c:50,heating_electricity_kwh:999,exclusion_reasons:['partial']}])};
panel.monthlyReport={rows:[{month:'2026-09',period_coverage:{allocation_coverage:{complete:true},date_coverage:{complete_through_available_cutoff:true}},ecodan_heating_electricity_kwh:10,ac_heating_electricity_kwh:7,whole_house_heating_electricity_kwh:17,heating_thermal_kwh:34,dhw_thermal_kwh:8,ecodan_dhw_electricity_kwh:3,ac_cooling_electricity_kwh:2,quality:'good',snapshot_status:'final'},{month:'2026-10',period_coverage:{allocation_coverage:{complete:false},date_coverage:{complete_through_available_cutoff:true}},ecodan_heating_electricity_kwh:0,quality:'partial',snapshot_status:'partial'}]};
process.stdout.write(panel.scatterChart()+'\n'+panel.monthlyHouseProfile());
panel.responseProfileData.points=panel.responseProfileData.points.slice(0,2);process.stdout.write('\n---\n'+panel.scatterChart());
""", {})
    output, insufficient = output.split("\n---\n")
    assert "Configured area: 170 m" in output
    assert "0.100 kWh/m" in output
    assert "y = 0.0100x + 0.1000" in output and "1.000" in output
    assert "1 excluded day(s)" in output
    assert "0.10" in output and "34.00" in output
    assert "AC units provide measured electrical consumption" in output
    assert "DHW controller kWh" in output and "Unavailable" in output
    assert "max-width:100%;overflow-x:auto" in output
    assert "Trendline: Unavailable" in insufficient


def test_monthly_profile_loads_weighted_outdoor_and_separates_dhw_sources():
    output = run_panel(r"""
(async()=>{
panel.overviewData={floor_area_m2:170};panel.monthlyProfileNormalized=true;
panel.representativeSource=()=>({source_id:'outdoor',entity_id:'sensor.outdoor'});
panel.monthlyReport={months:['2026-09'],rows:[{month:'2026-09',period_coverage:{allocation_coverage:{complete:true},date_coverage:{complete_through_available_cutoff:true}},whole_house_heating_electricity_kwh:17,heating_thermal_kwh:34,dhw_thermal_kwh:8,ecodan_dhw_electricity_kwh:0,provisional_shelly_dhw_electricity_kwh:5,vendor_dhw_electricity_kwh:6,ecodan_assumed_heating_kwh:10,quality:'partial',snapshot_status:'final'}]};
panel._hass={callWS:async(msg)=>({intervals:[{local_date:'2026-09-01',temperatures:{outdoor:{mean:10,valid_seconds:82800,expected_seconds:82800}}},{local_date:'2026-09-02',temperatures:{outdoor:{mean:20,valid_seconds:3600,expected_seconds:90000}}}]})};
await panel.loadProfileOutdoor();process.stdout.write(panel.monthlyHouseProfile());
})();
""", {})
    assert "10.42" in output and "50% coverage" in output
    assert "0.200 kWh thermal/m" in output
    assert "DHW: 8.000 kWh thermal" in output
    assert "Provisional Shelly DHW: 5.000 kWh" in output
    assert "Vendor-reported DHW: 6.000 kWh" in output
    assert "Classified Shelly DHW: 0.000" not in output
    assert "alternative evidence, not additive" in output


def test_rolling_13_month_chart_table_and_distinct_snapshot_form_render():
    output = run_panel(r"""
panel.monthlyReport=input.report;panel.monthlyMetricIds=input.report.default_metric_ids;
panel.monthlyEndMonth='2026-10';panel.equipment=[{equipment_id:'hp',display_name:'Heat pump',kind:'heat_pump'}];
panel.overviewData={cutoff_local:'2026-10-31T00:29:00+01:00'};
panel.monthlyLedger={snapshots:[]};process.stdout.write(panel.monthlyView());
""", {"report": monthly_payload()})
    assert output.count('class="month-label"') == 13
    assert "Rolling 13-Month Ecodan Analytics" in output
    assert "Primary heating COP" in output
    assert "Vendor electricity and vendor COP are secondary" in output
    assert "Monthly / Month-to-Date Ecodan report snapshots" in output
    assert "separate from cumulative lifetime thermal" in output
    assert "monthly-form" in output
    assert 'name="entry_local_date" value="2026-10-31"' in output
    assert 'name="entry_local_time" value="00:29:00"' in output
    assert "2025-10" in output and "2026-10" in output
    assert "zero-line" in output


def test_monthly_missing_values_and_house_card_do_not_render_false_zero():
    report = monthly_payload()
    report["rows"][-1]["heating_thermal_kwh"] = None
    output = run_panel(r"""
panel.monthlyReport=input.report;panel.monthlyMetricIds=input.report.default_metric_ids;
panel.monthlyEndMonth='2026-10';panel.equipment=[];panel.monthlyLedger=null;
const monthly=panel.monthlyView();panel.selectedRecord=()=>({energy:{}});panel.v02Report={ecodan_space_heating:[{heating_thermal_delta_kwh:null,dhw_thermal_delta_kwh:null}]};
process.stdout.write(monthly+'\n'+panel.wholeHouseEnergyCard());
""", {"report": report})
    assert "2026-10</td><td>22.000</td><td>" in output
    assert "0.0 kWh thermal" not in output
    assert "Known measured subtotals are shown without filling gaps" in output
    assert "Administrator access is required" in output


def test_monthly_mobile_contract_has_scroll_and_touch_sized_controls():
    source = PANEL.read_text(encoding="utf-8")
    assert ".monthly-chart{width:100%;min-width:900px" in source
    assert ".monthly-chart-wrap{max-width:100%;overflow-x:auto" in source
    assert ".monthly-controls input{min-height:44px}" in source
    assert "monthly_report_csv" in source


def test_house_profile_shows_partial_ac_and_only_proven_zero_dhw():
    output = run_panel(r"""
panel.overviewData={floor_area_m2:170};panel.profileOutdoorRows=[];
const coverage={date_coverage:{complete_through_available_cutoff:true},allocation_coverage:{complete:true}};
panel.monthlyReport={rows:[
 {month:'2026-09',period_coverage:{},known_ac_heating_electricity_kwh:11.7,known_ac_cooling_electricity_kwh:78.7,known_ecodan_heating_electricity_kwh:null,quality:'partial'},
 {month:'2026-10',period_coverage:coverage,ecodan_dhw_electricity_kwh:0,ecodan_dhw_zero_proven:true,quality:'good'},
 {month:'2026-11',period_coverage:coverage,ecodan_dhw_electricity_kwh:0,ecodan_dhw_zero_proven:false,quality:'partial'}]};
process.stdout.write(panel.monthlyHouseProfile());
""", {})
    assert "11.70" in output and "78.70" in output
    assert "Partial known subtotal" in output
    september = output.split('<tr><td>2026-09</td>', 1)[1].split('</tr>', 1)[0]
    october = output.split('<tr><td>2026-10</td>', 1)[1].split('</tr>', 1)[0]
    november = output.split('<tr><td>2026-11</td>', 1)[1].split('</tr>', 1)[0]
    assert "Unavailable" in september
    assert "<td>0.00</td>" in october
    assert "<td>0.00</td>" not in november


def test_scatter_rejects_positive_slope_and_uses_configured_area():
    output = run_panel(r"""
panel.overviewData={floor_area_m2:170};panel.heatingIntensity=true;
panel.responseProfileData={points:Array.from({length:10},(_,i)=>({status:'validated',local_date:`2026-09-${String(i+1).padStart(2,'0')}`,outdoor_mean_c:i,heating_electricity_kwh:17+i,outdoor_coverage_percent:100,equipment_heating:[]}))};
process.stdout.write(panel.scatterChart());
""", {})
    assert "Exploratory statistical fit, not a validated physical model" in output
    assert "1.000" in output and "10 qualified days" in output
    assert "0.100 kWh/m" in output and "170 m" in output
    assert "observed 0.0" in output and "9.0" in output


def test_monthly_outdoor_mean_uses_valid_elapsed_seconds_and_keeps_gaps():
    output = run_panel(r"""
panel.monthlyReport={months:['2026-10']};panel.representativeSource=()=>({source_id:'out'});
panel._hass={callWS:async()=>({intervals:[
 {local_date:'2026-10-24',temperatures:{out:{mean:5,valid_seconds:86400,expected_seconds:86400}}},
 {local_date:'2026-10-25',temperatures:{out:{mean:10,valid_seconds:3600,expected_seconds:90000}}},
 {local_date:'2026-10-26',temperatures:{out:{mean:null,valid_seconds:0,expected_seconds:86400}}}]})};
(async()=>{await panel.loadProfileOutdoor();process.stdout.write(JSON.stringify(panel.profileOutdoorRows));})();
""", {})
    result = json.loads(output)[0]
    assert result["mean"] == pytest.approx((5 * 86400 + 10 * 3600) / 90000)
    assert result["coverage"] == pytest.approx(100 * 90000 / 262800)


def test_overview_partial_pv_and_signed_net_grid():
    output = run_panel(r"""
panel.historySummary={known_pv_kwh:20,energy:{pv_kwh:null,import_kwh:30,export_kwh:40,net_grid_balance_kwh:10,net_grid_balance_quality:'complete'}};
process.stdout.write(JSON.stringify(panel.kpis())+'\n'+panel.pvPeriodMetrics(panel.historySummary));
""", {})
    assert '"PV Generation",null,"amber","kWh",20' in output
    assert "known subtotal" in output and "10.0 kWh" in output
    assert "Self-sufficiency" in output and "Unavailable" in output


def test_pv_coverage_separates_missing_records_and_measurements():
    output = run_panel(r"""
panel.historyCoverage={meter_coverage:{fields:{pv_kwh:{complete:false,coverage_percent:50,available_days:2,missing_record_dates:['2026-10-01'],missing_measurement_dates:['2026-10-02'],invalid_measurement_dates:['2026-10-03']}}}};
panel.historySummary={known_pv_kwh:20,energy:{pv_kwh:null}};
process.stdout.write(panel.pvPeriodMetrics(panel.historySummary));
""", {})
    assert "Partial" in output and "50.0%" in output
    assert "2026-10-01" in output and "2026-10-02" in output and "2026-10-03" in output


def test_overview_series_uses_independent_meter_and_equipment_evidence():
    output = run_panel(r"""
panel.history=[{local_date:'2026-10-01',quality:'partial',energy:{pv_kwh:12,household_kwh:20,import_kwh:8,export_kwh:3},provenance:{counter_collection:{'site.pv':'recorder_states','site.import':'recorder_states_unreliable','site.export':'recorder_states'}}}];
panel.v02Report={whole_house_heating:[{local_date:'2026-10-01',calendar_period_finalized:true,complete_through_cutoff:true,classification_complete:false,heat_pumps:[{display_name:'HP',electricity_kwh:3,heating_evidence_complete:false,quality:'partial'}],air_conditioners:[{display_name:'AC',electricity_kwh:2,heating_evidence_complete:true,quality:'good'}]}]};
process.stdout.write(panel.overviewSeries('pv')+'\n'+panel.overviewSeries('heating'));
""", {})
    assert 'opacity="1"><title>2026-10-01 · PV 12.00 kWh' in output
    assert 'Import 8.00 kWh' not in output and 'Net grid 5.00 kWh' not in output
    assert 'opacity="0.55"><title>2026-10-01 · Heat pump heating 3.00 kWh' in output
    assert 'opacity="1"><title>2026-10-01 · AC heating 2.00 kWh' in output


def test_heating_series_distinguishes_finalized_cutoff_partial_and_estimates():
    output = run_panel(r"""
const device=(v,complete=true,extra={})=>({display_name:'Device',electricity_kwh:v,heating_evidence_complete:complete,quality:'good',...extra});
panel.v02Report={whole_house_heating:[
 {local_date:'2026-10-01',calendar_period_finalized:true,complete_through_cutoff:true,heat_pumps:[device(2)],air_conditioners:[device(0)]},
 {local_date:'2026-10-02',calendar_period_finalized:false,complete_through_cutoff:true,cutoff_utc:'2026-10-02T12:00:00Z',heat_pumps:[device(3)],air_conditioners:[device(1)]},
 {local_date:'2026-10-03',calendar_period_finalized:false,complete_through_cutoff:false,heat_pumps:[device(4)],air_conditioners:[device(1),device(null,false)]},
 {local_date:'2026-10-04',calendar_period_finalized:true,complete_through_cutoff:true,heat_pumps:[device(5,true,{assumed_kwh:2})],air_conditioners:[device(2,true,{selected_kwh:1})]},
 {local_date:'2026-10-05',calendar_period_finalized:true,complete_through_cutoff:true,heat_pumps:[device(null,false)],air_conditioners:[]} ]};
process.stdout.write(panel.overviewSeries('heating'));
""", {})
    assert 'opacity="1"><title>2026-10-01 · Heat pump heating 2.00 kWh · complete finalized day' in output
    assert 'opacity="1"><title>2026-10-01 · AC heating 0.00 kWh · complete finalized day' in output
    assert 'opacity="0.55"><title>2026-10-02 · Heat pump heating 3.00 kWh · provisional through cutoff' in output
    assert '2026-10-03 · AC heating 1.00 kWh · partial known subtotal' in output
    assert '2026-10-04 · Heat pump heating 5.00 kWh · estimated or assumed heating' in output
    assert '2026-10-04 · AC heating 2.00 kWh · estimated or assumed heating' in output
    assert '<title>2026-10-05 · Heat pump heating' not in output


def test_ftc_form_and_component_cop_in_season_and_year():
    result = json.loads(run_panel(r"""
panel.monthlyLedger={snapshots:[{id:2,source_reference:'vendor_monthly_manual',report_month:'2026-11',ecodan_equipment_id:'hp',source_label:'FTC',meter_identity:'controller',heating_thermal_kwh:3174,dhw_thermal_kwh:377,vendor_heating_electricity_kwh:773,vendor_dhw_electricity_kwh:129,vendor_combined_electricity_kwh:903,vendor_combined_thermal_kwh:3551,possible_cumulative_duplicates:[4]}]};panel.equipment=[{equipment_id:'hp',kind:'heat_pump',display_name:'Heat pump'}];panel.overviewData={cutoff_local:'2026-12-07T12:00:00+01:00'};panel.monthlyReport={rows:[]};panel.copReportSource='vendor';const row={month:'2026-11',snapshot_status:'final',heating_thermal_kwh:3174,dhw_thermal_kwh:377,vendor_heating_electricity_kwh:773,vendor_dhw_electricity_kwh:129,vendor_combined_thermal_kwh:3551,vendor_combined_electricity_kwh:903};panel.copSimpleData={today:'2026-12-07',monthly:{rows:[row]},timeline:null};panel.copReportMode='yearly';const yearly=panel.copSimpleModel().months.find(x=>x.current.month==='2026-11').current;panel.copReportMode='seasonal';const season=panel.copSimpleModel().months.find(x=>x.current.month==='2026-11').current;process.stdout.write(JSON.stringify({form:panel.ftcMonthlyView(),yearly,season}));
""", {}))
    assert "Monthly Ecodan FTC totals" in result["form"]
    assert "Possible duplicate cumulative reading" in result["form"]
    assert result["yearly"]["tt"] == 3551 and result["yearly"]["te"] == 902
    assert result["season"]["tt"] == 3551 and result["season"]["te"] == 902


@pytest.mark.parametrize("month,cutoff", [("2026-11", "2026-12-01"), ("2026-12", "2027-01-01")])
def test_ftc_save_constructs_next_month_cutoff(month, cutoff):
    result = json.loads(run_panel(r"""
(async()=>{global.FormData=class{entries(){return Object.entries({report_month:input.month,ecodan_equipment_id:'hp',meter_identity:'FTC',source_label:'FTC',heating_thermal_kwh:'1'})}};panel.render=()=>{};panel.loadMonthly=async()=>{};panel.active='monthly';let sent;panel._hass={callWS:async msg=>(sent=msg,{possible_cumulative_duplicates:[]})};await panel.saveFtcMonthly({preventDefault:()=>{},currentTarget:{}});process.stdout.write(JSON.stringify({sent,error:panel.ftcError}));})();
""", {"month": month}))
    assert result["sent"]["cutoff_local_date"] == cutoff
    assert result["sent"]["entry_kind"] == "vendor_monthly_manual"
    assert result["error"] is None


def test_ftc_save_rejects_invalid_month_before_websocket():
    result = json.loads(run_panel(r"""
(async()=>{global.FormData=class{entries(){return Object.entries({report_month:'2026-13'})}};panel.render=()=>{};let calls=0;panel._hass={callWS:async()=>{calls++}};await panel.saveFtcMonthly({preventDefault:()=>{},currentTarget:{}});process.stdout.write(JSON.stringify({calls,error:panel.ftcError}));})();
""", {}))
    assert result["calls"] == 0
    assert "valid calendar month" in result["error"]


def test_persisted_daily_diagnostic_download_uses_start_date():
    result = json.loads(run_panel(r"""
(async()=>{panel.shadowRoot={querySelector:s=>({'.evidence-export-start':{value:'2026-11-13'},'.evidence-export-end':{value:'2026-11-19'},'.evidence-export-entity':{value:'sensor.operation'}}[s])};panel.render=()=>{};panel.equipment=[];let request;global.document={createElement:()=>({click:()=>{}})};global.URL={createObjectURL:()=>'',revokeObjectURL:()=>{}};panel._hass={callWS:async msg=>(request=msg,{json:'{}',filename:'daily.json'})};await panel.downloadPersistedDailyAllocation();process.stdout.write(JSON.stringify({request,status:panel.evidenceExportStatus,controls:panel.evidenceExportControls()}));})();
""", {}))
    assert result["request"] == {"type": "home_energy_intelligence/persisted_daily_allocation_export", "local_date": "2026-11-13"}
    assert result["status"]["state"] == "success"
    assert "Download persisted daily allocation JSON (Start date)" in result["controls"]


def test_checkpoint_replay_download_uses_selected_date_and_utc_start():
    result=json.loads(run_panel(r"""
(async()=>{panel.shadowRoot={querySelector:s=>({'.evidence-export-equipment':{value:'hp'},'.evidence-export-start':{value:'2026-11-13'},'.evidence-export-end':{value:'2026-11-13'},'.evidence-export-entity':{value:'sensor.mode'},'.checkpoint-replay-start':{value:'2026-11-13T17:00:00Z'}}[s])};panel.render=()=>{};let request;global.document={createElement:()=>({click:()=>{}})};global.URL={createObjectURL:()=>'',revokeObjectURL:()=>{}};panel._hass={callWS:async msg=>(request=msg,{json:'{}',filename:'replay.json'})};await panel.downloadCheckpointReplay();process.stdout.write(JSON.stringify({request,status:panel.evidenceExportStatus}));})();
""", {}))
    assert result["request"]["local_date"] == "2026-11-13"
    assert result["request"]["checkpoint_start_utc"] == "2026-11-13T17:00:00Z"
    assert result["request"]["type"] == "home_energy_intelligence/checkpoint_recorder_replay"
    assert result["status"]["state"] == "success"


def test_live_mode_evidence_download_and_error():
    result = json.loads(run_panel(r"""
(async()=>{panel.equipment=[{equipment_id:'hp',display_name:'HP',kind:'heat_pump',enabled:true}];
panel.shadowRoot={querySelector:s=>s==='.live-mode-equipment'?{value:'hp'}:null};panel.render=()=>{};
let clicked=false,request;global.document={createElement:()=>({click:()=>{clicked=true}})};
global.URL={createObjectURL:()=>'',revokeObjectURL:()=>{}};
panel._hass={callWS:async msg=>(request=msg,{json:'{}',filename:'evidence.json'})};
await panel.downloadLiveModeEvidence();const success=panel.liveModeStatus.state;
panel._hass.callWS=async()=>{throw {code:'unauthorized',message:'Admin required'}};
await panel.downloadLiveModeEvidence();process.stdout.write(JSON.stringify({request,success,clicked,error:panel.liveModeExportControls()}));})();
""", {}))
    assert result['request'] == {'type': 'home_energy_intelligence/live_mode_evidence', 'equipment_id': 'hp'}
    assert result['success'] == 'success' and result['clicked']
    assert 'unauthorized' in result['error'] and 'Admin required' in result['error']

def test_scatter_partial_daily_evidence_and_overlaps_do_not_change_regression():
    output = run_panel(r"""
panel.overviewData={floor_area_m2:170};panel.responseProfileData={points:[{status:'validated',outdoor_mean_c:1,heating_electricity_kwh:8,local_date:'2026-12-01'},{status:'validated',outdoor_mean_c:2,heating_electricity_kwh:7,local_date:'2026-12-02'},{status:'validated',outdoor_mean_c:3,heating_electricity_kwh:6,local_date:'2026-12-03'},{status:'excluded',outdoor_mean_c:3,supported_heating_subtotal_kwh:17,local_date:'2026-12-04',exclusion_reasons:['assumed_selected_or_estimated_heating'],equipment_heating:[{display_name:'HP',space_heating_kwh:17,confirmed_heating_kwh:5,uncertain_heating_kwh:12}]},{status:'excluded',outdoor_mean_c:null,supported_heating_subtotal_kwh:8,local_date:'2026-12-05',exclusion_reasons:['outdoor_temperature_unavailable']},{status:'excluded',outdoor_mean_c:4,supported_heating_subtotal_kwh:null,local_date:'2026-12-06',exclusion_reasons:['incomplete_heating_classification']}]};
panel.v02Report={recovered_heating:{whole_house:[{local_date:'2026-12-04',outdoor_mean_c:3,known_heating_kwh:50,components:[],missing_sources:[]}]}};
const energy=panel.scatterChart();panel.heatingIntensity=true;const intensity=panel.scatterChart();process.stdout.write(JSON.stringify({energy,intensity}));
""", {})
    result=json.loads(output)
    assert '17.000 kWh/day' in result['energy'] and '50.000 kWh/day' not in result['energy']
    assert '0.100 kWh/m²/day' in result['intensity']
    assert 'y = -1.0000x + 9.0000' in result['energy']
    assert 'Partial / provisional 1' in result['energy'] and 'Unavailable 2' in result['energy']
    assert '2026-12-05' in result['energy'] and '2026-12-06' in result['energy']

def test_same_cutoff_partial_values_are_labeled_and_never_subtracted():
    output = run_panel(r"""
panel.historyPreset='today';panel.historyCoverage={complete:false};panel.historySummary={energy:{space_heating_kwh:null,known_space_heating_kwh:26.3,dhw_kwh:null,known_dhw_kwh:.1,heating_and_dhw_kwh:null},temperatures:{}};
panel.overviewData={today_interval_coverage:{complete:true,expected_seconds:3600},yesterday_interval_coverage:{complete:true,expected_seconds:3600},yesterday_same_cutoff:{energy:{space_heating_kwh:null,known_space_heating_kwh:20,dhw_kwh:null,known_dhw_kwh:.2,heating_and_dhw_kwh:null}},yesterday_full:{energy:{}}};
panel.history=[];panel.equipment=[];panel.temperatureSources=[];process.stdout.write(panel.overview());
""", {})
    assert 'Yesterday same cutoff 20.0 kWh · partial known subtotal; comparison unavailable' in output
    assert 'Yesterday same cutoff 0.2 kWh · partial known subtotal; comparison unavailable' in output
    assert 'Yesterday same cutoff 20.2 kWh · partial known subtotal; comparison unavailable' in output
    assert 'Δ' not in output


def test_same_cutoff_difference_requires_comparable_intervals():
    output = run_panel(r"""
process.stdout.write(panel.comparisonText(10,8,15,'kWh',null,false)+'\n'+panel.comparisonText(10,8,15,'kWh',null,true)+'\n'+panel.comparisonText(null,null,null,'kWh',0,true));
""", {})
    lines=output.splitlines()
    assert 'comparison unavailable' in lines[0] and 'Δ' not in lines[0]
    assert 'Δ +2.0 kWh' in lines[1]
    assert '0.0 kWh · partial known subtotal' in lines[2]

def test_estimated_ecodan_values_are_visibly_provisional():
    output = run_panel(r"""
panel.historySummary={energy:{equipment:[{equipment_id:'hp',display_name:'Heat pump',kind:'heat_pump',known_confirmed_heating_kwh:2,known_assumed_heating_kwh:0,known_estimated_hp_heating_kwh:3,known_dhw_kwh:1,known_estimated_dhw_kwh:4,known_idle_kwh:.5,residual_kwh:.1,coverage_percent:100,operational_reconciliation:{within_target:false}}]},allocations:{hp:{categories:{unknown:2}}}};panel.v02Report={};panel.selectedPeriod={};process.stdout.write(panel.wholeHouseEnergyCard());
""", {})
    assert 'estimated heating 3.00 kWh' in output
    assert 'estimated DHW 4.00 kWh' in output
    assert 'raw unknown 2.00 kWh' in output and 'residual 0.10 kWh' in output
    assert 'outside 1% target' in output

def test_operational_heating_dhw_uses_both_estimates_without_unknown_or_residual():
    output = run_panel(r"""
panel.historySummary={local_date:'2026-12-11',energy:{space_heating_kwh:null,dhw_kwh:null,heating_and_dhw_kwh:null,known_operational_space_heating_kwh:1.5,known_space_heating_kwh:1.5,known_operational_dhw_kwh:2,known_dhw_kwh:1,known_confirmed_heat_pump_heating_kwh:.5,known_assumed_heat_pump_heating_kwh:0,estimated_heat_pump_heating_kwh:1,unknown_kwh:2.5,equipment:[{equipment_id:'hp',kind:'heat_pump',known_confirmed_heating_kwh:.5,known_estimated_hp_heating_kwh:1,known_dhw_kwh:1,known_estimated_dhw_kwh:1,residual_kwh:0}]},allocations:{hp:{categories:{confirmed_heating:.5,heating_estimated:1,dhw:1,dhw_estimated:1,unknown:2.5}}}};panel.v02Report={};panel.selectedPeriod={};
process.stdout.write(JSON.stringify({kpis:panel.kpis(),history:panel.recentTable([panel.historySummary]),house:panel.wholeHouseEnergyCard()}));
""", {})
    data=json.loads(output)
    rows={row[1]:row for row in data['kpis']}
    assert rows['Heating Electricity'][5] == 1.5
    assert rows['DHW Electricity'][5] == 2
    assert rows['Heating + DHW'][2] is None
    assert rows['Heating + DHW'][5] == 3.5
    assert '3.5 kWh' in data['history'] and 'known subtotal' in data['history']
    assert 'estimated DHW 1.00 kWh' in data['house']
    assert 'raw unknown 2.50 kWh' in data['house']


def test_operational_combined_subtotal_stays_unavailable_if_component_missing():
    output=run_panel(r"""
panel.historySummary={energy:{known_operational_space_heating_kwh:1.5,known_operational_dhw_kwh:null}};
process.stdout.write(JSON.stringify(panel.kpis()));
""", {})
    rows={row[1]:row for row in json.loads(output)}
    assert rows['Heating + DHW'][5] is None

def test_house_estimated_heating_missing_is_not_treated_as_zero():
    output=run_panel(r"""
panel.historySummary={energy:{confirmed_heat_pump_heating_kwh:1,assumed_heat_pump_heating_kwh:0,known_confirmed_heat_pump_heating_kwh:1,known_assumed_heat_pump_heating_kwh:0,estimated_heat_pump_heating_kwh:null,equipment:[]}};panel.v02Report={};panel.selectedPeriod={};process.stdout.write(panel.wholeHouseEnergyCard());
""", {})
    assert 'Ecodan space heating</td><td><span class="missing">Unavailable</span>' in output

def test_recovered_site_bars_are_separate_from_canonical_household():
    output=run_panel(r"""
panel.history=[{local_date:'2026-10-01',quality:'missing',energy:{pv_kwh:null,household_kwh:null,import_kwh:null,export_kwh:null},provisional_site:{pv:{status:'provisional_partial',value_kwh:47.248,source_entity_id:'sensor.pv',coverage_seconds:40020,expected_seconds:86400,mapping_status:'unverified historical mapping'},import:{status:'overlapping_reference',value_kwh:20},export:{status:'excluded',reason:'ambiguous_versions'}}}];panel.historyTotal=1;panel.historySummary={};
process.stdout.write(panel.recentTable(panel.history)+panel.overviewSeries('pv')+panel.pvHistoryChart());
""",{})
    assert '47.2 kWh' in output and 'provisional partial' in output
    assert 'sensor.pv' in output and 'exact missing intervals not recorded' in output
    assert 'ambiguous_versions' in output and 'Recovered reference 20.0 kWh, non-additive' in output
