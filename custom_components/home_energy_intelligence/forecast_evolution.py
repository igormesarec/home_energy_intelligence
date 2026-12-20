"""Read-only comparisons of immutable forecasts with finalized meter evidence."""

from __future__ import annotations

from datetime import date, datetime, timedelta
import math
from zoneinfo import ZoneInfo

from .forecast import valid_daily_meter


def finite_kwh(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) or value < 0:
        return None
    return float(value)


def accuracy(errors: list[float]) -> dict:
    """Signed error is forecast minus actual; empty samples are unavailable."""
    count = len(errors)
    return {'samples': count, 'mae': sum(abs(e) for e in errors)/count if count else None,
            'rmse': math.sqrt(sum(e*e for e in errors)/count) if count else None,
            'bias': sum(errors)/count if count else None}


def build_evolution(target_day: date, today: date, timezone: str, equipment_id: str | None,
                    entity_id: str | None, records: list[dict], snapshots: dict,
                    horizon: str, start: date, end: date, current_actual: tuple[float, datetime] | None = None) -> dict:
    """Join matching vintages only; actuals require a fully completed local day."""
    by_day = {row.get('local_date'): row for row in records}
    def actual(day):
        if day >= today or not equipment_id or not entity_id:
            return None
        row = by_day.get(day.isoformat())
        if not row or row.get('provisional') is True or row.get('temperature_only') is True:
            return None
        allocation = (row.get('allocations') or {}).get(equipment_id) or {}
        if allocation.get('authoritative_counter_source') not in {'recorder_states','recorder_statistics','daily_recorder','checkpoints'}:
            return None
        return valid_daily_meter(row, day, timezone, equipment_id, entity_id)
    baseline_by_date = {}
    for snapshot in snapshots.get('baselines', []):
        if snapshot.get('issuance_kind') != 'daily_baseline':
            continue
        try:
            issued = datetime.fromisoformat(snapshot['issued_at'].replace('Z','+00:00'))
            issued_date = date.fromisoformat(snapshot['issuance_date'])
            if issued.tzinfo is None or issued.astimezone(ZoneInfo(timezone)).date() != issued_date:
                continue
        except (KeyError, TypeError, ValueError):
            continue
        baseline_by_date.setdefault(issued_date, []).append(snapshot)
    target_actual = actual(target_day)
    def matching_source(snapshot):
        return bool(equipment_id and entity_id and snapshot and snapshot.get('equipment_id') == equipment_id and snapshot.get('energy_entity') == entity_id and snapshot.get('timezone') == timezone)
    vintages = []
    daily_errors = {lead: [] for lead in range(7)}
    for lead in range(6, -1, -1):
        issued = target_day - timedelta(days=lead)
        matches = baseline_by_date.get(issued, [])
        snapshot = matches[0] if len(matches) == 1 else None
        rows = [r for r in (snapshot or {}).get('days', []) if r.get('date') == target_day.isoformat()]
        prediction = finite_kwh(rows[0].get('total_electricity_kwh')) if len(rows) == 1 and rows[0].get('quality') == 'provisional' else None
        error = prediction-target_actual if prediction is not None and target_actual is not None and matching_source(snapshot) else None
        vintages.append({'lead_days':lead, 'issuance_date':issued.isoformat(), 'issued_at':snapshot.get('issued_at') if snapshot else None,
                         'forecast_kwh':prediction, 'actual_kwh':target_actual, 'error_kwh':error,
                         'error_percent':100*error/target_actual if error is not None and target_actual > 0 else None,
                         'status':'ambiguous_baseline' if len(matches)>1 else 'source_unverified' if prediction is not None and not matching_source(snapshot) else 'available' if prediction is not None else 'unavailable'})
    # Evaluate each distinct baseline date and matching finalized target, grouped by lead.
    for issued, matches in baseline_by_date.items():
        if len(matches) != 1 or not matching_source(matches[0]):
            continue
        rows = matches[0].get('days', [])
        for row in rows:
            try:
                day = date.fromisoformat(row['date']); lead = (day-issued).days
            except (KeyError, TypeError, ValueError):
                continue
            if sum(item.get('date') == row.get('date') for item in rows) != 1 or not 0 <= lead <= 6 or not today-timedelta(days=90) <= day < today or row.get('quality') != 'provisional':
                continue
            prediction, measured = finite_kwh(row.get('total_electricity_kwh')), actual(day)
            if prediction is not None and measured is not None:
                daily_errors[lead].append(prediction-measured)
    known, missing, total = 0, 0, 0.0
    day = start
    while day <= min(end, today-timedelta(days=1)):
        value = actual(day)
        if value is None: missing += 1
        else: known += 1; total += value
        day += timedelta(days=1)
    final = total if end < today and missing == 0 and known == (end-start).days+1 else None
    cutoff = None
    if start <= today <= end and current_actual is not None:
        total += current_actual[0]; known += 1; cutoff = current_actual[1].isoformat()
    target = f'{horizon}:{start.isoformat()}:{end.isoformat()}'
    revisions = []; grouped = {}
    for snapshot in snapshots.get('revisions', []):
        period = snapshot.get('period') or {}
        if snapshot.get('target') != target or snapshot.get('horizon') != horizon or period.get('start_date') != start.isoformat() or period.get('end_date') != end.isoformat():
            continue
        try:
            stamp = datetime.fromisoformat(snapshot['issued_at'].replace('Z','+00:00'))
            if stamp.tzinfo is None: continue
            local_issued = stamp.astimezone(ZoneInfo(timezone)).date()
            if local_issued > end: continue
            lead = (start-local_issued).days
        except (KeyError, TypeError, ValueError):
            continue
        prediction = finite_kwh(period.get('projected_kwh')) if period.get('missing_days') == 0 else None
        error = prediction-final if prediction is not None and final is not None and matching_source(snapshot) else None
        if error is not None: grouped.setdefault(lead, []).append(error)
        revisions.append({'issued_at':snapshot['issued_at'], 'lead_days':lead, 'forecast_kwh':prediction, 'error_kwh':error, 'source_verified':matching_source(snapshot),
                          'error_percent':100*error/final if error is not None and final > 0 else None})
    revisions.sort(key=lambda row: datetime.fromisoformat(row['issued_at'].replace('Z','+00:00')).timestamp())
    origin = snapshots.get('origin') or {}
    origin_period = origin.get('period') or {}
    if origin.get('target') != target or origin.get('horizon') != horizon or origin_period.get('start_date') != start.isoformat() or origin_period.get('end_date') != end.isoformat():
        origin = None
    else:
        origin = {**origin, 'period':{**origin_period, 'projected_kwh':finite_kwh(origin_period.get('projected_kwh')) if origin_period.get('missing_days') == 0 else None}}
    return {'target_date':target_day.isoformat(), 'daily_actual_kwh':target_actual, 'daily_vintages':vintages,
            'baselines_truncated':snapshots.get('baselines_truncated',False),
            'daily_accuracy':[{'lead_days':lead, **accuracy(daily_errors[lead])} for lead in range(6,-1,-1)] if not snapshots.get('baselines_truncated') else [],
            'period':{'horizon':horizon,'start_date':start.isoformat(),'end_date':end.isoformat(),
                      'actual_to_date_kwh':total if known else None, 'actual_days':known, 'missing_actual_days':missing,
                      'actual_cutoff_utc':cutoff, 'current_day_actual_status':'measured_to_cutoff' if cutoff else 'unavailable' if start <= today <= end else 'not_applicable', 'final_actual_kwh':final,'original':origin, 'revisions':revisions,
                      'revisions_truncated':snapshots.get('revisions_truncated',False),
                      'accuracy':[{'lead_days':lead, **accuracy(errors)} for lead,errors in sorted(grouped.items(),reverse=True)] if not snapshots.get('revisions_truncated') else [],
                      'accuracy_status':'unavailable_revisions_truncated' if snapshots.get('revisions_truncated') else 'available' if grouped else 'unavailable'}}
