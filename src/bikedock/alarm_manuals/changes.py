from collections import defaultdict
from dataclasses import asdict

from ..storage import Problem, as_object, key, many, whole
from .contracts import AlarmManualsChange, AlarmManualsEntry


def change_feed(station_book_rows):
    accepted = defaultdict(list)
    patrol_rejects = []
    for line, raw in enumerate(many(station_book_rows, 'changes'), 1):
        try:
            station_book_row = as_object(raw, 'change')
            alarm_reference = key(station_book_row.get('identifier'), 'identifier')
            operation = station_book_row.get('operation')
            sequence = whole(station_book_row.get('sequence'), 'sequence', 1)
            if operation not in ('upsert', 'withdraw'):
                raise Problem('bad_operation', 'use upsert or withdraw')
            alarm = AlarmManualsEntry.read(station_book_row) if operation == 'upsert' else None
            accepted[alarm_reference].append(AlarmManualsChange(line, alarm_reference, sequence, alarm))
        except Problem as error:
            patrol_rejects.append({'row': line, 'reason': error.code})
    return accepted, patrol_rejects


def consolidate(station_book_rows, station_book_previous):
    accepted, quarantined = change_feed(station_book_rows)
    latest = station_book_previous.copy()
    revised = set()
    for alarm_ref, incoming in accepted.items():
        maximum = max(delta.sequence for delta in incoming)
        latest_rows = [delta for delta in incoming if delta.sequence == maximum]
        payload_groups = defaultdict(list)
        for delta in latest_rows:
            payload_groups[delta.entry].append(delta.row)
        if len(payload_groups) > 1:
            quarantined.extend(dict(row=delta.row, reason='conflicting_change') for delta in latest_rows)
            continue
        [[payload, occurrences]] = list(payload_groups.items())
        saved = station_book_previous.get(alarm_ref)
        if saved is not None:
            checkpoint = saved['sequence']
            if maximum < checkpoint or (maximum == checkpoint and
                    payload != (AlarmManualsEntry.from_snapshot(saved['entry']) if saved['entry'] else None)):
                quarantined.append(dict(row=occurrences[0], reason='stale_row_sequence'))
                continue
            if maximum == checkpoint:
                continue
        latest[alarm_ref] = dict(sequence=maximum, entry=asdict(payload) if payload is not None else None)
        revised.add(alarm_ref)
    return latest, sorted(quarantined, key=lambda station_book_row: station_book_row['row']), sorted(revised)


def restore_heads(prior, latest):
    reset = {alarm_ref: {'sequence': station_book_row['sequence'], 'entry': None} for alarm_ref, station_book_row in latest.items()}
    for alarm_ref, alarm in prior.items():
        seq = max(alarm['sequence'], reset.get(alarm_ref, {}).get('sequence', 0))
        reset[alarm_ref] = {'sequence':seq, 'entry':alarm['entry']}
    return reset


def visible_entries(station_book_version):
    source = station_book_version.value or {}
    return tuple(AlarmManualsEntry.from_snapshot(item['entry']) for _, item in sorted(source.items()) if item['entry'] is not None)
