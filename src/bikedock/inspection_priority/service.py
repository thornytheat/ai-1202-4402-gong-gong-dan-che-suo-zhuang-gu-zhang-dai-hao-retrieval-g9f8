from math import isfinite

from ..storage import Problem
from .contracts import InspectionPriorityCandidate, InspectionPriorityDecisionInput
from .selection import explain, plan


class InspectionPriorityDeskDecision:
    def __init__(self, settings):
        self.settings = settings

    def choose(self, alarm_entries, alarm_hits, measurement_signals, inquiry, report_demand, report, at, card_events, control=None):
        by_identifier = {alarm.fault_code: alarm for alarm in alarm_entries}
        alarm_candidates = []
        for match in alarm_hits:
            item = by_identifier.get(match.fault_code)
            measurement_feature = measurement_signals.get(match.fault_code)
            if item is None or measurement_feature is None:
                raise Problem('candidate_context_changed', 'inconsistent catalog, retrieval or feature input', 409)
            alarm_candidates.append(InspectionPriorityCandidate(item, match, measurement_feature))
        environment = InspectionPriorityDecisionInput(inquiry, report_demand, at, report['limit'], report['subject'],
                                    report['request_id'], tuple(card_events), control or {})
        patrol_selection = plan(tuple(alarm_candidates), environment, self.settings)
        self.validate(patrol_selection, by_identifier, environment)
        patrol_selection.details['allocation_notes'] = explain(patrol_selection, alarm_candidates, environment)
        return patrol_selection

    def validate(self, plan_result, indexed, report):
        encountered = {}
        for line in plan_result.lines:
            alarm_candidate = line.candidate
            item = alarm_candidate.fault_code
            if item in encountered or len(encountered) >= report.limit:
                raise Problem('invalid_selection_count','too many recommendations',409)
            if not (0 < line.quantity <= indexed[item].check_places and isfinite(alarm_candidate.feature.value)):
                raise Problem('invalid_selection_quantity','quantity exceeds catalog',409)
            encountered[item] = line.quantity
        if self.settings.get('collective_amount') and report.demand.amount < sum(encountered.values()):
            raise Problem('invalid_selection_quantity','suggested units exceed requested units',409)
        self.verify_evidence(plan_result,indexed)

    def verify_evidence(self, plan_result, indexed):
        identifiers = [line.candidate.fault_code for line in plan_result.lines]
        if not self.settings['citations']:
            return
        source_ids = []
        for span in plan_result.details.get('citations', ()):
            alarm_ref = span['identifier']
            alarm = indexed.get(alarm_ref)
            if alarm is None or alarm.diagnostic_notes[span['start']:span['end']] != span['quote']:
                raise Problem('citation_changed', 'citation no longer maps to its exact source', 409)
            source_ids.append(alarm_ref)
        if source_ids != identifiers:
            raise Problem('citation_missing', 'every answer must have the matching source span', 409)
