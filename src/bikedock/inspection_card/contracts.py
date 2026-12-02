from dataclasses import dataclass

from ..storage import Problem, as_object, key


@dataclass(frozen=True)
class InspectionCardAction:
    action_id: str
    request_id: str
    kind: str
    item_id: str
    note: str | None
    subject: str | None = None

    @classmethod
    def read(cls, patrol_payload):
        station_book_row = as_object(patrol_payload, 'feedback')
        description = key(station_book_row['note'], 'note', 400) if station_book_row.get('note') else None
        kind = key(station_book_row.get('kind'), 'kind')
        item = station_book_row.get('item_id')
        owner = station_book_row.get('subject')
        return cls(key(station_book_row.get('action_id'), 'action_id'), key(station_book_row.get('request_id'), 'request_id'),
                   kind, key(item, 'item_id') if item is not None else '', description,
                   key(owner, 'subject') if owner is not None else None)


@dataclass(frozen=True)
class InspectionCardBinding:
    decision_versions: dict
    live_versions: dict
    retrieval_key: str

    def outdated(self, measurement_observed):
        return sorted(section for section, expected in self.live_versions.items() if measurement_observed.get(section) != expected)

    def describe(self):
        return {'query_editions': self.decision_versions, 'live_editions': self.live_versions,
                'retrieval_key': self.retrieval_key}
