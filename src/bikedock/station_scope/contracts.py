from dataclasses import dataclass

from ..storage import Problem, as_object, key, many, number, whole


@dataclass(frozen=True)
class StationScopeGate:
    selector: str
    subject: str
    kind: str
    valid_from: int
    valid_until: int
    reason: str

    @classmethod
    def read(cls, raw):
        station_book_row = as_object(raw, 'restriction')
        selector = station_book_row.get('selector')
        kind = station_book_row.get('kind')
        if selector not in ('identifier', 'source', 'district', 'category', 'audience'):
            raise Problem('unknown_selector', 'restriction selector is not recognized')
        if (kind not in ('suspend', 'allow') or (selector == 'audience') != (kind == 'allow')):
            raise Problem('unknown_rule', 'allow rules require audience and suspension requires a catalog selector')
        opens = whole(station_book_row.get('opens'), 'opens')
        closes = whole(station_book_row.get('closes'), 'closes')
        if opens >= closes:
            raise Problem('invalid_window', 'restriction must have a positive interval')
        return cls(selector, key(station_book_row.get('subject'), 'subject'), kind, opens, closes,
                   key(station_book_row.get('reason'), 'reason'))


@dataclass(frozen=True)
class StationScopeDemand:
    patrol_station: str | None
    controller_family: str | None
    amount: int
    controller_generation: float | None
    actor: str

    @classmethod
    def read(cls, raw, fitter):
        district = key(raw['district'], 'district') if 'district' in raw else None
        category = key(raw['category'], 'category') if 'category' in raw else None
        amount = whole(raw.get('amount', 1), 'amount', 1, 100_000)
        measure = number(raw['controller_rev'], 'controller_rev') if 'controller_rev' in raw else None
        return cls(district, category, amount, measure, fitter)


@dataclass(frozen=True)
class StationScopeReview:
    accepted: tuple
    reasons: dict[str, int]
    edition: dict
