from dataclasses import dataclass

from ..storage import Problem, as_object, key, many, number, whole

MEASURE = 'controller_rev'


def words(station_book_row, field, default=None):
    supplied = station_book_row.get(field, [] if default is None else default)
    return tuple(sorted({key(measurement_value, field) for measurement_value in many(supplied, field, 64)}))


@dataclass(frozen=True)
class AlarmManualsEntry:
    fault_code: str
    inspection_title: str
    diagnostic_notes: str
    source: str
    patrol_station: str
    controller_family: str
    issue_labels: tuple[str, ...]
    visible_crews: tuple[str, ...]
    valid_from: int
    valid_until: int
    check_places: int
    controller_generation: float
    typical_unlock_ms: float
    confirmation_level: float
    controller_rules: tuple[str, ...]
    maintenance_roster: str

    @classmethod
    def read(cls, raw):
        station_book_row = as_object(raw, 'catalog entry')
        opens = whole(station_book_row.get('opens'), 'opens')
        closes = whole(station_book_row.get('closes'), 'closes')
        if closes <= opens:
            raise Problem('invalid_window', 'entry closes must be after opens')
        return cls(
            fault_code=key(station_book_row.get('identifier'), 'identifier'), inspection_title=key(station_book_row.get('title'), 'title', 240),
            diagnostic_notes=key(station_book_row.get('detail'), 'detail', 3000), source=key(station_book_row.get('source'), 'source'),
            patrol_station=key(station_book_row.get('district'), 'district'), controller_family=key(station_book_row.get('category'), 'category'),
            issue_labels=words(station_book_row, 'tags'), visible_crews=words(station_book_row, 'audience', ['public']),
            valid_from=opens, valid_until=closes, check_places=whole(station_book_row.get('capacity'), 'capacity', 0, 1_000_000),
            controller_generation=number(station_book_row.get(MEASURE), MEASURE), typical_unlock_ms=number(station_book_row.get('fallback'), 'fallback'),
            confirmation_level=number(station_book_row.get('quality'), 'quality', 0.0, 1.0), controller_rules=words(station_book_row, 'flags'),
            maintenance_roster=key(station_book_row.get('partner', station_book_row.get('source')), 'partner'),
        )

    @classmethod
    def from_snapshot(cls, station_book_row):
        return cls(**(station_book_row | {field: tuple(station_book_row[field]) for field in ('issue_labels', 'visible_crews', 'controller_rules')}))


@dataclass(frozen=True)
class AlarmManualsChange:
    row: int
    fault_code: str
    sequence: int
    entry: AlarmManualsEntry | None
