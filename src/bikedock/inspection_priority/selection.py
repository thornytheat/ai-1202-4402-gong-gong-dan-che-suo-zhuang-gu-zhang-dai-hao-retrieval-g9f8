from collections import Counter
from dataclasses import replace
from itertools import groupby
from math import log1p

from .contracts import InspectionPriorityDecision, InspectionPriorityLine


def ordered(alarm_candidates, penalty):
    return sorted(alarm_candidates, key=lambda item: (*penalty(item), -item.match.relevance, item.fault_code))


def allocate(alarm_candidates, limit, amount, reason):
    remaining = amount
    accepted = []
    for alarm_candidate in alarm_candidates:
        allocated = min(remaining, alarm_candidate.entry.check_places)
        if allocated > 0:
            accepted.append(InspectionPriorityLine(alarm_candidate, allocated, reason))
            remaining -= allocated
        if remaining == 0 or len(accepted) == limit:
            break
    return tuple(accepted), remaining


def placed(stop_records, limit, quantity, why):
    return tuple(InspectionPriorityLine(item, quantity, why) for item in stop_records[:limit])


def diversify(stop_records, limit, per_group, attribute, penalty):
    remaining = list(stop_records)
    used = Counter()
    patrol_issued = []
    while remaining and len(patrol_issued) < limit:
        valid = [item for item in remaining if used[getattr(item.entry, attribute)] < per_group]
        if not valid:
            break
        choice = min(valid, key=lambda c: (*penalty(c, used[getattr(c.entry, attribute)]),
                                           -c.match.relevance, c.fault_code))
        used[getattr(choice.entry, attribute)] += 1
        remaining.remove(choice)
        patrol_issued.append(choice)
    return patrol_issued, dict(used)


def plan(alarm_candidates, view, settings):
    if not alarm_candidates:
        return InspectionPriorityDecision(reasons={'no_candidates': 1})
    return decide(alarm_candidates, view, settings)


def decide(alarm_candidates, view, settings):
    def incident_priority(item):
        exact = int(item.entry.controller_generation == view.demand.controller_generation)
        urgent = int('out_of_service' in item.entry.controller_rules)
        return (-exact, -urgent, item.feature.value)

    arranged = ordered(alarm_candidates, incident_priority)
    stations = set()
    route = []
    for item in arranged:
        if item.entry.patrol_station in stations:
            continue
        stations.add(item.entry.patrol_station)
        route.append(item)
        if len(route) == view.limit:
            break
    return InspectionPriorityDecision(placed(route, view.limit, 1, 'inspection_by_station'), 'inspection_assigned',
                    details={'station_sequence': [item.entry.patrol_station for item in route], 'model_codes': view.query.anchors})


def explain(plan, alarm_candidates, view):
    reported = {}
    for card in plan.lines:
        job = card.candidate
        reported[job.entry.patrol_station] = {'fault_time_ms':job.feature.value,'model_generation':job.entry.controller_generation}
    due = [item.fault_code for item in alarm_candidates if 'out_of_service' in item.entry.controller_rules]
    return {'controllers_to_visit':reported,'closure_priority_codes':sorted(due)}
