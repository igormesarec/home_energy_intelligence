from datetime import UTC, datetime, timedelta

import pytest

from custom_components.home_energy_intelligence.allocation import ac_category, allocate_interval, configurable_classifier, counter_delta, ecodan_category
from custom_components.home_energy_intelligence.models import NumericSample, StateSample
from custom_components.home_energy_intelligence.allocation import allocate_historical_counter_increments
from custom_components.home_energy_intelligence.timeutils import local_day_bounds
from datetime import date


START = datetime(2026, 10, 25, tzinfo=UTC)
END = START + timedelta(hours=6)


@pytest.mark.parametrize('day,hours', [(date(2026, 3, 29), 23), (date(2026, 10, 25), 25)])
def test_historical_trace_preserves_whole_range_allocation_and_dst(day, hours):
    start, end = local_day_bounds(day, 'Europe/Ljubljana')
    counters = [NumericSample(start + timedelta(hours=i), float(i)) for i in range(hours+1)]
    modes = [StateSample(start, 'heating'), StateSample(start + timedelta(hours=2, minutes=30), 'dhw')]
    kwargs = dict(start=start, end=end, counter_samples=counters, mode_samples=modes,
                  classifier=lambda sample: sample.state)
    original = allocate_historical_counter_increments(**kwargs)
    trace = []
    traced = allocate_historical_counter_increments(**kwargs, trace=trace)
    assert traced == original and traced.period_seconds == hours * 3600
    assert sum(item['delta_kwh'] for item in trace if item['status'] == 'accepted') == pytest.approx(traced.meter_kwh)
    assert sum(traced.allocations_kwh.values()) == pytest.approx(traced.meter_kwh)
    assert any(item.get('reason') == 'unsupported_transition' and item.get('category') == 'unknown' for item in trace)


def test_historical_trace_preserves_reset_and_gap_rejections():
    start = START
    counters = [NumericSample(start, 100), NumericSample(start+timedelta(minutes=10), 0),
                NumericSample(start+timedelta(minutes=20), 100.1), NumericSample(start+timedelta(hours=3), 101)]
    kwargs = dict(start=start, end=start+timedelta(hours=4), counter_samples=counters,
                  mode_samples=[], classifier=lambda s:s.state)
    trace = []
    assert allocate_historical_counter_increments(**kwargs, trace=trace) == allocate_historical_counter_increments(**kwargs)
    assert [item['reason'] for item in trace] == ['transient_reset_sequence', 'transient_reset_sequence', 'counter_gap_or_nonpositive_duration']


def test_historical_trace_power_supported_mixed_mode_reconciles():
    start = START
    kwargs = dict(start=start, end=start+timedelta(hours=1),
                  counter_samples=[NumericSample(start, 10), NumericSample(start+timedelta(hours=1), 11)],
                  mode_samples=[StateSample(start, 'heating'), StateSample(start+timedelta(minutes=30), 'dhw')],
                  power_samples=[NumericSample(start, 1000), NumericSample(start+timedelta(minutes=30), 1000), NumericSample(start+timedelta(hours=1), 1000)],
                  classifier=lambda sample: sample.state)
    trace = []
    result = allocate_historical_counter_increments(**kwargs, trace=trace)
    assert result == allocate_historical_counter_increments(**kwargs)
    assert trace[0]['reason'] == 'power_supported_transition' and trace[0]['power_supported']
    assert trace[0]['split_allocations_kwh'] == pytest.approx(result.allocations_kwh)


def power_samples(watts=1000):
    return [NumericSample(START + timedelta(minutes=30 * i), watts) for i in range(13)]


def test_multiple_mode_changes_allocate_measured_power_and_conserve():
    modes = [
        StateSample(START - timedelta(hours=1), "idle"),
        StateSample(START + timedelta(hours=1), "heating_zones"),
        StateSample(START + timedelta(hours=3), "heating_water"),
        StateSample(START + timedelta(hours=4), "unavailable"),
        StateSample(START + timedelta(hours=5), "idle"),
    ]
    result = allocate_interval(
        start=START, end=END, mode_samples=modes, power_samples=power_samples(),
        counter_samples=[NumericSample(START, 100), NumericSample(END, 106)],
        classifier=ecodan_category,
    )
    assert result.allocations_kwh == pytest.approx({
        "idle": 2, "confirmed_heating": 2, "dhw": 1, "heating_assumed": 1,
    })
    assert sum(result.allocations_kwh.values()) + result.residual_kwh == pytest.approx(result.meter_kwh)
    assert result.quality == "uncertain"


def test_unknown_ecodan_is_assumed_heating_but_idle_is_not():
    assert ecodan_category(StateSample(START, "unknown")) == "heating_assumed"
    assert ecodan_category(StateSample(START, "idle")) == "idle"


def test_ac_action_selected_mode_and_explicit_seasonal_fallback_are_distinct():
    assert ac_category(StateSample(START, "heat", {"hvac_action": "heating"})) == "heating_selected"
    assert ac_category(StateSample(START, "heat", {})) == "heating_selected"
    assert ac_category(StateSample(START, "unknown", {}), seasonal_fallback=True) == "heating_estimated"


@pytest.mark.parametrize(
    ("selected", "action", "expected"),
    [
        ("heat", "idle", "heating_selected"),
        ("cool", "idle", "cooling_selected"),
        ("off", "heating", "standby"),
        ("dry", "cooling", "dry_fan"),
        ("fan_only", "heating", "dry_fan"),
        ("auto", "heating", "heating"),
        ("unavailable", "idle", "standby"),
        ("auto", "idle", "standby"),
        ("auto", "", "unknown"),
    ],
)
def test_ac_selected_mode_has_priority_over_hvac_action(selected, action, expected):
    assert ac_category(StateSample(START, selected, {"hvac_action": action})) == expected


def test_missing_power_is_unallocatable_residual_not_time_prorated():
    result = allocate_interval(
        start=START, end=END,
        mode_samples=[StateSample(START, "heating_zones")], power_samples=[],
        counter_samples=[NumericSample(START, 10), NumericSample(END, 12)],
        classifier=ecodan_category,
    )
    assert result.allocations_kwh == {}
    assert result.residual_kwh == 2
    assert result.quality == "poor"


def test_counter_reset_is_explicit_and_delta_continues():
    delta, resets, rejected = counter_delta([
        NumericSample(START, 99), NumericSample(START + timedelta(hours=2), 100),
        NumericSample(START + timedelta(hours=3), 0.5), NumericSample(END, 2.0),
    ], START, END)
    assert delta == pytest.approx(3.0)
    assert resets == 1
    assert rejected == 0


def test_counter_transient_drop_and_rebound_is_unavailable():
    delta, resets, rejected = counter_delta([
        NumericSample(START, 310), NumericSample(START + timedelta(hours=2), 0),
        NumericSample(END, 310.06),
    ], START, END)
    assert delta is None
    assert resets == 1 and rejected == 1


def test_counter_spike_is_rejected():
    delta, _resets, rejected = counter_delta([
        NumericSample(START, 0), NumericSample(END, 1000),
    ], START, END, maximum_delta_kwh=100)
    assert delta == 0
    assert rejected == 1


def test_non_melcloud_heat_pump_state_mapping_is_configurable():
    classifier = configurable_classifier(
        {"space_heat": "confirmed_heating", "hot_water": "dhw", "stopped": "idle"},
        kind="heat_pump",
    )
    assert classifier(StateSample(START, "space_heat")) == "confirmed_heating"
    assert classifier(StateSample(START, "hot_water")) == "dhw"
    assert classifier(StateSample(START, "vendor_new_state")) == "heating_assumed"


def test_live_freshness_splits_confirmed_dhw_and_assumed_without_losing_meter():
    start = datetime(2026, 11, 13, 17, tzinfo=UTC)
    end = start + timedelta(hours=6)
    mode = [StateSample(start, "heating_zones"),
            StateSample(start + timedelta(hours=2), "heating_zones"),
            StateSample(start + timedelta(hours=4), "heating_water"),
            StateSample(start + timedelta(hours=4, minutes=30), "unavailable")]
    result = allocate_interval(start=start, end=end, mode_samples=mode,
        power_samples=[NumericSample(start, 1000)],
        counter_samples=[NumericSample(start, 0), NumericSample(end, 6)],
        classifier=configurable_classifier({"heating_zones": "confirmed_heating", "heating_water": "dhw"}, kind="heat_pump"),
        maximum_power_gap=timedelta(hours=7), maximum_mode_gap=timedelta(hours=1),
        assume_missing_mode=True, boundary_mode_unverified=True)
    assert result.meter_kwh == 6
    assert result.allocations_kwh == pytest.approx({"confirmed_heating": 1, "dhw": 0.5, "heating_assumed": 4.5})
    assert result.residual_kwh == 0
    assert result.assumed_mode_reasons_kwh == pytest.approx({"boundary_timestamp_unverified": 2, "expired_mode": 1, "unavailable_mode": 1.5})
    assert result.covered_seconds == 21600


def test_live_missing_mode_is_assumed_and_power_gaps_remain_uncovered():
    start = datetime(2026, 11, 13, 17, tzinfo=UTC)
    a = start + timedelta(minutes=42, seconds=9, microseconds=190143)
    b = start + timedelta(minutes=42, seconds=19, microseconds=635809)
    c = start + timedelta(minutes=43, seconds=8, microseconds=585921)
    d = start + timedelta(minutes=43, seconds=9, microseconds=860044)
    end = start + timedelta(hours=6)
    result = allocate_interval(start=start, end=end, mode_samples=[],
        power_samples=[NumericSample(start, 1000), NumericSample(a, None), NumericSample(b, 1000),
                       NumericSample(c, None), NumericSample(d, 1000)],
        counter_samples=[NumericSample(start, 0), NumericSample(end, 6)],
        classifier=lambda sample: "confirmed_heating", maximum_power_gap=timedelta(hours=7),
        maximum_mode_gap=timedelta(hours=1), assume_missing_mode=True, boundary_mode_unverified=True)
    assert result.meter_kwh == 6
    assert result.covered_seconds == pytest.approx(21600 - 11.719789)
    assert result.allocations_kwh == pytest.approx({"heating_assumed": 6})
    assert result.assumed_mode_reasons_kwh == pytest.approx({"missing_mode": 6})
    assert result.raw_residual_kwh == pytest.approx(11.719789 / 3600)
    assert result.quality == "uncertain"


def test_selected_climate_heat_is_assumed_even_if_mapping_claims_confirmed():
    classifier = configurable_classifier({"heat": "confirmed_heating"}, kind="heat_pump", selected_heat_only=True)
    assert classifier(StateSample(START, "heat")) == "heating_assumed"

def test_opt_in_operational_mode_policy_is_bounded_and_conserves_meter():
    start = datetime(2026, 12, 11, tzinfo=UTC)
    end = start + timedelta(hours=6)
    modes = [StateSample(start - timedelta(minutes=30), 'heating_zones'),
             StateSample(start + timedelta(hours=2), 'heating_water'),
             StateSample(start + timedelta(hours=4), 'unavailable')]
    result = allocate_interval(start=start, end=end, mode_samples=modes,
        power_samples=[NumericSample(start + timedelta(minutes=30*i), 1000) for i in range(13)],
        counter_samples=[NumericSample(start, 100), NumericSample(end, 106)],
        classifier=configurable_classifier({'heating_zones': 'confirmed_heating', 'heating_water': 'dhw'}, kind='heat_pump'),
        maximum_mode_gap=timedelta(minutes=60), estimated_mode_maximum_age=timedelta(minutes=120),
        assume_missing_mode=True, boundary_mode_unverified=True)
    assert result.allocations_kwh == pytest.approx({'confirmed_heating': .5, 'heating_estimated': 1, 'unknown': 2.5, 'dhw': 1, 'dhw_estimated': 1})
    assert result.meter_kwh == pytest.approx(6)
    assert sum(result.allocations_kwh.values()) + result.residual_kwh == pytest.approx(result.meter_kwh)


def test_opt_in_boundary_state_without_original_time_remains_unknown():
    result = allocate_interval(start=START, end=START+timedelta(hours=1),
        mode_samples=[StateSample(START, 'heating_water')],
        power_samples=[NumericSample(START,1000)],
        counter_samples=[NumericSample(START,0),NumericSample(START+timedelta(hours=1),1)],
        classifier=configurable_classifier({'heating_water':'dhw'},kind='heat_pump'),
        maximum_power_gap=timedelta(hours=1),maximum_mode_gap=timedelta(hours=1),
        estimated_mode_maximum_age=timedelta(hours=2),assume_missing_mode=True,
        boundary_mode_unverified=True)
    assert result.allocations_kwh == pytest.approx({'unknown': 1})

@pytest.mark.parametrize('day,hours', [(date(2026,3,29),23),(date(2026,10,25),25)])
def test_operational_estimator_respects_dst_boundaries(day,hours):
    start,end=local_day_bounds(day,'Europe/Ljubljana')
    result=allocate_interval(start=start,end=end,
        mode_samples=[StateSample(start-timedelta(minutes=1),'heating_water')],
        power_samples=[NumericSample(start+timedelta(minutes=30*i),1000) for i in range(hours*2+1)],
        counter_samples=[NumericSample(start,0),NumericSample(end,hours)],
        classifier=configurable_classifier({'heating_water':'dhw'},kind='heat_pump'),
        maximum_mode_gap=timedelta(hours=1),estimated_mode_maximum_age=timedelta(hours=2),
        assume_missing_mode=True,boundary_mode_unverified=True)
    assert result.period_seconds == hours*3600
    assert sum(result.allocations_kwh.values()) + result.residual_kwh == pytest.approx(hours)
    assert result.allocations_kwh['unknown'] > 0

def test_continuous_mode_heating_for_72_hours_without_expiry():
    start = datetime(2026, 12, 12, tzinfo=UTC)
    end = start + timedelta(hours=72)
    result = allocate_interval(start=start, end=end,
        mode_samples=[StateSample(start, 'heating_zones')],
        power_samples=[NumericSample(start+timedelta(minutes=30*i),1000) for i in range(145)],
        counter_samples=[NumericSample(start,0),NumericSample(end,72)],
        classifier=configurable_classifier({'heating_zones':'confirmed_heating'},kind='heat_pump'),
        maximum_mode_gap=timedelta(minutes=60),continuous_mode=True,
        assume_missing_mode=True,reconciliation_tolerance_kwh=0)
    assert result.allocations_kwh == pytest.approx({'confirmed_heating':1, 'heating_estimated':71})
    assert result.residual_kwh == 0 and result.meter_kwh == 72


def test_continuous_mode_switches_exactly_and_unavailable_interrupts():
    start=datetime(2026,12,11,8,tzinfo=UTC); end=start+timedelta(hours=6)
    modes=[StateSample(start-timedelta(hours=2),'heating_zones'),StateSample(start+timedelta(hours=3,minutes=10),'heating_water'),
           StateSample(start+timedelta(hours=4,minutes=30),'heating_zones'),StateSample(start+timedelta(hours=5),'unavailable')]
    result=allocate_interval(start=start,end=end,mode_samples=modes,
        power_samples=[NumericSample(start+timedelta(minutes=30*i),1000) for i in range(13)],
        counter_samples=[NumericSample(start,0),NumericSample(end,6)],
        classifier=configurable_classifier({'heating_zones':'confirmed_heating','heating_water':'dhw'},kind='heat_pump'),
        maximum_mode_gap=timedelta(hours=1),continuous_mode=True,assume_missing_mode=True,reconciliation_tolerance_kwh=0)
    assert result.allocations_kwh['heating_estimated'] == pytest.approx(3+10/60)
    assert result.allocations_kwh['dhw'] == pytest.approx(1)
    assert result.allocations_kwh['dhw_estimated'] == pytest.approx(20/60)
    assert result.allocations_kwh['confirmed_heating'] == pytest.approx(.5)
    assert result.allocations_kwh['unknown'] == pytest.approx(1)
    assert sum(result.allocations_kwh.values()) + result.residual_kwh == pytest.approx(result.meter_kwh)

def test_continuous_mode_across_four_checkpoints_and_midnight():
    start=datetime(2026,12,11,18,tzinfo=UTC)
    results=[]
    prior=StateSample(start-timedelta(hours=10),'heating_zones')
    for i in range(4):
        left=start+timedelta(hours=6*i);right=left+timedelta(hours=6)
        result=allocate_interval(start=left,end=right,mode_samples=[prior],
            power_samples=[NumericSample(left+timedelta(minutes=30*j),1000) for j in range(13)],
            counter_samples=[NumericSample(left,100+6*i),NumericSample(right,106+6*i)],
            classifier=configurable_classifier({'heating_zones':'confirmed_heating'},kind='heat_pump'),
            maximum_mode_gap=timedelta(hours=1),continuous_mode=True,assume_missing_mode=True,
            boundary_mode_unverified=True,reconciliation_tolerance_kwh=0)
        results.append(result)
    assert sum(r.allocations_kwh['heating_estimated'] for r in results) == pytest.approx(24)
    assert all(r.residual_kwh == 0 for r in results)


def test_continuous_no_prior_and_unavailable_then_valid():
    start=START;end=start+timedelta(hours=3)
    result=allocate_interval(start=start,end=end,
        mode_samples=[StateSample(start+timedelta(hours=1),'unavailable'),StateSample(start+timedelta(hours=2),'heating_zones')],
        power_samples=[NumericSample(start+timedelta(minutes=30*i),1000) for i in range(7)],
        counter_samples=[NumericSample(start,0),NumericSample(end,3)],
        classifier=configurable_classifier({'heating_zones':'confirmed_heating'},kind='heat_pump'),
        maximum_mode_gap=timedelta(hours=1),continuous_mode=True,assume_missing_mode=True,reconciliation_tolerance_kwh=0)
    assert result.allocations_kwh == pytest.approx({'unknown':2,'confirmed_heating':1})

@pytest.mark.parametrize('day,hours', [(date(2026,3,29),23),(date(2026,10,25),25)])
def test_continuous_mode_dst_day_remains_provisional(day,hours):
    start,end=local_day_bounds(day,'Europe/Ljubljana')
    result=allocate_interval(start=start,end=end,mode_samples=[StateSample(start-timedelta(days=3),'heating_water')],
        power_samples=[NumericSample(start+timedelta(minutes=30*i),1000) for i in range(hours*2+1)],
        counter_samples=[NumericSample(start,0),NumericSample(end,hours)],
        classifier=configurable_classifier({'heating_water':'dhw'},kind='heat_pump'),
        maximum_mode_gap=timedelta(hours=1),continuous_mode=True,assume_missing_mode=True,reconciliation_tolerance_kwh=0)
    assert result.allocations_kwh == pytest.approx({'dhw_estimated':hours})
    assert result.residual_kwh == 0
