from dataclasses import dataclass, field
from math import isfinite


@dataclass(frozen=True)
class FaultLookupMatch:
    fault_code: str
    strengths: tuple[tuple[str, float], ...]
    relevance: float
    coverage: float

    def describe(self):
        return {'relevance': round(self.relevance, 8), 'coverage': round(self.coverage, 6),
                'channels': {alarm_name: round(measurement_value, 6) for alarm_name, measurement_value in self.strengths}}


@dataclass(frozen=True)
class FaultLookupRetrieval:
    matches: tuple[FaultLookupMatch, ...]
    context_key: str
    channels: dict[str, int]
    reason: str | None
    diagnostics: dict = field(default_factory=dict)


def valid_scores(scores, controller_permitted):
    return {alarm_reference: measurement_value for alarm_reference, measurement_value in scores.items() if alarm_reference in controller_permitted
            and isfinite(measurement_value) and measurement_value > 0}
