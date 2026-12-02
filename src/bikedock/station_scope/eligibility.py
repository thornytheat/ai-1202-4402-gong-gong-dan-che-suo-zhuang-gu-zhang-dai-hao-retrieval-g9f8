from collections import Counter, defaultdict

from ..dock_codes.contracts import fold


def active_policy(gates, at, fitter):
    suspended = defaultdict(list)
    audience = {'public'}
    for gate in gates:
        if not gate.valid_from <= at < gate.valid_until:
            continue
        if gate.kind == 'allow':
            fitter_principal, role = gate.subject.split(':', 1)
            if fitter_principal == fitter:
                audience.add(role)
        else:
            suspended[(gate.selector, gate.subject)].append(gate.reason)
    return audience, suspended


def blocked(alarm, policies):
    # Item-level documentation wins over location-wide restrictions in explanations.
    for alarm_name in ('identifier', 'source', 'district', 'category'):
        alarm_hits = policies.get((alarm_name, getattr(alarm, {'identifier': 'fault_code', 'district': 'patrol_station', 'category': 'controller_family'}.get(alarm_name, alarm_name))))
        if alarm_hits:
            return sorted(alarm_hits)[0]
    return None


def prefilter(alarm_entries, gates, report_terms, report_demand, at, settings):
    public, inspection_constraints = active_policy(gates, at, report_demand.actor)
    passed = []
    reasons = Counter()
    for alarm in alarm_entries:
        if not public.intersection(alarm.visible_crews):
            continue
        reason = blocked(alarm, inspection_constraints) or structural_reason(alarm, report_demand, report_terms, at)
        reason = reason or domain_reason(alarm, report_demand, settings)
        if reason:
            reasons[reason] += 1
        else:
            passed.append(alarm)
    return tuple(passed), dict(sorted(reasons.items()))


def structural_reason(alarm, report_demand, report_terms, at):
    if not alarm.valid_from <= at < alarm.valid_until:
        return 'window_closed'
    if report_demand.patrol_station and alarm.patrol_station != report_demand.patrol_station:
        return 'district_mismatch'
    if report_demand.controller_family and alarm.controller_family != report_demand.controller_family:
        return 'category_mismatch'
    if alarm.check_places <= 0:
        return 'no_capacity'
    source = fold(' '.join((alarm.fault_code, alarm.inspection_title, alarm.diagnostic_notes, *alarm.issue_labels)))
    if report_terms.anchors and not all(anchor in source for anchor in report_terms.anchors):
        return 'wrong_model'
    if any(term in source for term in report_terms.excluded):
        return 'excluded_phrase'
    return None


def domain_reason(alarm, report_demand, settings):
    if 'retired_controller' in alarm.controller_rules:
        return 'controller_decommissioned'
    revision = report_demand.controller_generation
    if revision is not None and alarm.controller_generation != revision:
        backward = alarm.controller_generation - revision == 1 and 'backward_compatible' in alarm.controller_rules
        if not backward:
            return 'controller_generation_mismatch'
    return None
