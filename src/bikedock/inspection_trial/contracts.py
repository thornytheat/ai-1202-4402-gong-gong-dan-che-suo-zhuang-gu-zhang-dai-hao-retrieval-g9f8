from dataclasses import dataclass

CONTROL = 'control'
TREATMENT = 'treatment'


@dataclass(frozen=True)
class InspectionTrialDisplay:
    """一次发卡的试投归属，用于核对成效并追溯反馈。"""

    request_id: str
    principal: str
    experiment: str | None
    variant: str
    assignment: str
    subject: str
    from_request: str | None
    issued_at: int
    as_of: int
    items: tuple[dict, ...]

    @property
    def identifiers(self):
        return {item['identifier'] for item in self.items}

    @classmethod
    def from_row(cls, row):
        return cls(row['request_id'], row['principal'], row['experiment'], row['variant'], row['assignment'],
                   row['subject'], row['from_request'], row['issued_at'], row['as_of'], tuple(row['items']))

    def describe(self):
        return {'request_id': self.request_id, 'experiment': self.experiment, 'variant': self.variant,
                'assignment': self.assignment, 'subject': self.subject, 'from_request': self.from_request,
                'issued_at': self.issued_at, 'as_of': self.as_of,
                'items': [dict(item) for item in self.items]}
