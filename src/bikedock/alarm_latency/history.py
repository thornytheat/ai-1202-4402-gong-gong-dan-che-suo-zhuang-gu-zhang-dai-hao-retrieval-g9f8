from collections import Counter, defaultdict
from dataclasses import asdict

from ..storage import Problem, many
from .contracts import CURRENT, LEGACY, AlarmLatencyFeature, AlarmLatencyObservation


def reconcile(existing, supplied):
    from itertools import groupby

    station_book = {AlarmLatencyObservation(**station_book_data).unique_key: station_book_data for station_book_data in existing}
    invalid = []
    changes = []
    for offset, patrol_form in enumerate(many(supplied, 'rows'), start=1):
        try:
            station_book_row = AlarmLatencyObservation.read(patrol_form)
        except Problem as rejected:
            invalid.append(dict(row=offset, reason=rejected.code))
            continue
        changes.append((station_book_row.unique_key, offset, asdict(station_book_row)))
    for alarm_ref, batch in groupby(sorted(changes, key=lambda change: change[:2]), key=lambda change: change[0]):
        gathered = list(batch)
        representative = gathered[0][2]
        if (alarm_ref in station_book and station_book[alarm_ref] != representative) or any(answer != representative for _, _, answer in gathered):
            invalid += [dict(row=offset, reason='conflicting_observation') for _, offset, _ in gathered]
        else:
            station_book[alarm_ref] = representative
    return [station_book[alarm_ref] for alarm_ref in sorted(station_book)], sorted(invalid, key=lambda issue: issue['row'])


def normalized(station_book_row, settings):
    if station_book_row.schema == 2 and station_book_row.unit == CURRENT:
        measurement_value = station_book_row.value
    elif station_book_row.schema == 1 and station_book_row.unit == LEGACY:
        measurement_value = station_book_row.value * settings['legacy_factor']
    else:
        return None
    if not 0 <= measurement_value <= settings['signal_max']:
        return None
    return round(measurement_value, 8)


def select(station_book_history, at, measurement_baseline, settings):
    reverse = sorted(station_book_history, key=lambda station_book_row: -station_book_row.sampled)
    reasons = {'no_observation_as_of': 0, 'expired_observation': 0, 'incompatible_schema': 0}
    ready = []
    for measurement_value in reverse:
        if measurement_value.received > at or measurement_value.sampled > at:
            reasons['no_observation_as_of'] += 1
        elif measurement_value.sampled <= at - settings['feature_ttl']:
            reasons['expired_observation'] += 1
        else:
            measure = normalized(measurement_value, settings)
            if measure is None:
                reasons['incompatible_schema'] += 1
            else:
                ready.append((measurement_value, measure))
    if ready:
        return live_feature(ready, at, settings)
    failure = next((tag for tag in reversed(reasons) if reasons[tag]), 'no_observation_as_of')
    return AlarmLatencyFeature(measurement_baseline, 'baseline', None, failure)


def live_feature(usable, at, settings):
    authority = settings['preferred_observer']
    station_book_row, measurement_value = max(usable, key=lambda item: (item[0].origin == authority, item[0].sampled,
                                                item[0].schema, item[0].received, item[0].origin))
    label = 'registered_origin' if station_book_row.origin == authority else 'other_origin'
    return AlarmLatencyFeature(measurement_value, label, at - station_book_row.sampled, None, ((station_book_row.origin, station_book_row.sampled),))


def partition_observations(station_book_version, requested):
    """Bridge one edition to the current possible items and drop all unrelated histories."""
    alarm_candidates = {alarm.fault_code: [] for alarm in requested}
    for snapshot in station_book_version.value or ():
        alarm_ref = snapshot['fault_code']
        if alarm_ref in alarm_candidates:
            alarm_candidates[alarm_ref].append(AlarmLatencyObservation(**snapshot))
    return alarm_candidates


def selection_counts(measurement_signals):
    active = {key: measurement_feature for key, measurement_feature in measurement_signals.items() if measurement_feature.reason is None}
    unavailable = [key for key in sorted(measurement_signals) if key not in active]
    report = {'needs_controller_logging': unavailable}
    measured = sorted(item.value for item in active.values())
    report['controller_latency_ms'] = {'minimum':measured[0], 'maximum':measured[-1]} if measured else None
    controller = sorted((reading.value,key) for key,reading in active.items())
    if controller:
        position = (len(controller)*9+9)//10-1
        report['p90_unlock_delay_ms'] = controller[position][0]
        report['delay_over_500_ms'] = [key for lag,key in controller if lag>500]
    else:
        report['p90_unlock_delay_ms'] = None
    report['factory_clock_required'] = any(item.age is None for item in measurement_signals.values())
    return report


def freshness(measurement_signals, horizon):
    updated = []
    near_expiry = []
    unsampled = []
    for reference, measurement in sorted(measurement_signals.items()):
        if measurement.age is None:
            unsampled.append(reference)
            continue
        if measurement.age * 2 >= horizon:
            near_expiry.append(reference)
        else:
            updated.append(reference)
    return {'within_half_ttl': updated, 'older_readings': near_expiry, 'baseline_only': unsampled}
