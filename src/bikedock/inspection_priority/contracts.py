from dataclasses import dataclass, field


@dataclass(frozen=True)
class InspectionPriorityCandidate:
    entry: object
    match: object
    feature: object

    @property
    def fault_code(self):
        return self.entry.fault_code


@dataclass(frozen=True)
class InspectionPriorityLine:
    candidate: InspectionPriorityCandidate
    quantity: int
    reason: str

    def describe(self):
        alarm_record = self.candidate.entry
        return {'identifier': alarm_record.fault_code, 'title': alarm_record.inspection_title, 'source': alarm_record.source,
                'district': alarm_record.patrol_station, 'category': alarm_record.controller_family, 'quantity': self.quantity,
                'reason': self.reason, 'capacity': alarm_record.check_places, 'controller_rev': alarm_record.controller_generation,
                'until': alarm_record.valid_until, 'signals': self.candidate.feature.describe(),
                'retrieval': self.candidate.match.describe()}


@dataclass(frozen=True)
class InspectionPriorityDecision:
    lines: tuple[InspectionPriorityLine, ...] = ()
    status: str = 'no_match'
    reasons: dict = field(default_factory=dict)
    details: dict = field(default_factory=dict)

    def describe(self):
        return {'status': self.status, 'items': [line.describe() for line in self.lines],
                'reason_counts': self.reasons, **self.details}


@dataclass(frozen=True)
class InspectionPriorityDecisionInput:
    query: object
    demand: object
    at: int
    limit: int
    subject: str
    as_of_receipt: str
    events: tuple[dict, ...]
    control: dict
