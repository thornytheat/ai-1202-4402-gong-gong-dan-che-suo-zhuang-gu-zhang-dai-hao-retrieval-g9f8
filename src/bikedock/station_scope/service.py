from dataclasses import asdict
from itertools import groupby

from ..storage import Problem, many
from .contracts import StationScopeGate, StationScopeReview
from .eligibility import prefilter


def compiled_gates(station_book_rows):
    warnings = []
    parsed = []
    for position, station_book_row in enumerate(many(station_book_rows, 'rules'), 1):
        try:
            gate = StationScopeGate.read(station_book_row)
            if gate.kind == 'allow':
                parts = gate.subject.split(':')
                if len(parts) != 2 or not all(parts) or parts[0] == 'reader':
                    raise Problem('invalid_grant', 'grant subject must be principal:role')
            parsed.append(gate)
        except Problem as error:
            warnings.append({'row': position, 'reason': error.code})
    ordered = sorted(parsed, key=lambda rule: (rule.selector, rule.subject, rule.kind, rule.reason, rule.valid_from, rule.valid_until))
    compiled = []
    for station_book_row in ordered:
        signature = (station_book_row.selector,station_book_row.subject,station_book_row.kind,station_book_row.reason)
        if compiled:
            prior = compiled[-1]
            station_book_previous = (prior.selector,prior.subject,prior.kind,prior.reason)
            if station_book_previous == signature and prior.valid_until >= station_book_row.valid_from:
                compiled[-1] = StationScopeGate(*signature[:2], signature[2], prior.valid_from, max(prior.valid_until,station_book_row.valid_until), signature[-1])
                continue
        compiled.append(station_book_row)
    return compiled, warnings



class StationScopeRestrictions:
    def __init__(self, settings):
        self.settings = settings

    def update(self, station_book_transaction, patrol_form):
        rules = patrol_form.get('rules')
        parsed, patrol_rejects = compiled_gates(rules)
        # An invalid replacement must never silently drop an active closure or ACL.
        if patrol_rejects:
            raise Problem('invalid_restrictions', f'invalid policy rows: {patrol_rejects}')
        station_book_edition = station_book_transaction.append('restrictions', patrol_form.get('expected_generation'), patrol_form.get('effective_at'),
                            [asdict(gate) for gate in parsed])
        return {'edition': station_book_edition.marker, 'rules': len(parsed), 'rejected': patrol_rejects}

    def apply(self, station_book_transaction, alarm_entries, report_terms, report_demand, at):
        station_book_edition = station_book_transaction.edition('restrictions', at=at)
        gates = tuple(StationScopeGate(**rule) for rule in station_book_edition.value or ())
        patrol_issued, patrol_rejects = prefilter(alarm_entries, gates, report_terms, report_demand, at, self.settings)
        return StationScopeReview(patrol_issued, patrol_rejects, station_book_edition.marker)

    def covers(self, station_book_transaction, fitter_principal, alarm_entries, at):
        from .eligibility import active_policy, blocked

        stored = station_book_transaction.edition('restrictions', at=at)
        grants, suspended = active_policy(tuple(StationScopeGate(**station_book_row) for station_book_row in stored.value or ()), at, fitter_principal)
        return {alarm.fault_code for alarm in alarm_entries if alarm.valid_from <= at < alarm.valid_until and
                grants.intersection(alarm.visible_crews) and not blocked(alarm, suspended)}
