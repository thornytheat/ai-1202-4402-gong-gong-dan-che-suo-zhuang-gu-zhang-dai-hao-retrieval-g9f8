import json
from collections import Counter

from ..storage import Problem, fingerprint
from .contracts import CONTROL, TREATMENT, InspectionTrialDisplay


class InspectionTrial:
    """新版排序的隔离试投；负责发卡归属、成效核对与反馈追溯。"""

    def __init__(self, settings):
        self.settings = settings

    def update(self, station_book_transaction, patrol_form):
        plan = self.read_plan(patrol_form)
        station_book_edition = station_book_transaction.append('experiments', patrol_form.get('expected_generation'),
                               patrol_form.get('effective_at'), plan)
        return {'edition': station_book_edition.marker, 'experiment': plan['name'], 'allocation': plan['allocation']}

    def withdraw(self, station_book_transaction, patrol_form):
        from ..storage import key, whole

        current = self.policy(station_book_transaction, whole(patrol_form.get('effective_at'), 'effective_at'))
        name = key(patrol_form.get('name') or (current or {}).get('name'), 'name')
        station_book_edition = station_book_transaction.append('experiments', patrol_form.get('expected_generation'),
                               patrol_form.get('effective_at'), {'name': name, 'withdrawn': True})
        return {'edition': station_book_edition.marker, 'experiment': name, 'withdrawn': True}

    def read_plan(self, patrol_form):
        from ..storage import as_object, key, number, whole

        station_book_data = as_object(patrol_form, 'experiment')
        name = key(station_book_data.get('name'), 'name')
        allocation = station_book_data.get('allocation')
        if allocation is None:
            # 允许只给试点占比；其余自动作为对照。
            share = whole(station_book_data.get('share', station_book_data.get('percent', 50)), 'share', 0, 100)
            allocation = {TREATMENT: share, CONTROL: 100 - share}
        if not isinstance(allocation, dict):
            raise Problem('invalid_experiment', 'allocation must map variants to shares', 422)
        shares = {}
        for variant, share in allocation.items():
            if variant not in (CONTROL, TREATMENT):
                raise Problem('invalid_experiment', 'allocation uses control and treatment', 422)
            shares[variant] = whole(share, 'share', 0, 100)
        shares.setdefault(TREATMENT, 0)
        shares.setdefault(CONTROL, 100 - shares[TREATMENT])
        if sum(shares.values()) != 100:
            raise Problem('invalid_experiment', 'allocation shares must sum to 100', 422)
        weights = station_book_data.get('weights')
        if weights is None:
            # 不提供权重时按等权融合，已是与常规排序不同的新版次序。
            weights = {'terms': 1.0, 'title_neighborhood': 1.0}
        if not isinstance(weights, dict):
            raise Problem('invalid_experiment', 'weights must be an object', 422)
        channel_weights = {key(alarm_name, 'weight channel'): number(measurement_value, 'weight')
                           for alarm_name, measurement_value in weights.items()}
        limit = whole(station_book_data.get('limit', self.settings['display_limit']), 'limit', 1, 1000)
        return {'name': name, 'version': whole(station_book_data.get('version', 1), 'version', 1),
                'allocation': shares, 'weights': channel_weights, 'limit': limit}

    def policy(self, station_book_transaction, at):
        station_book_edition = station_book_transaction.edition('experiments', at=at)
        value = station_book_edition.value
        if not value or value.get('withdrawn'):
            return None
        return value

    def withdrawn(self, station_book_transaction, at):
        value = station_book_transaction.edition('experiments', at=at).value
        return bool(value and value.get('withdrawn'))

    def bucket(self, subject, request_id):
        digest = fingerprint({'subject': subject, 'request': request_id})
        return int(digest[:8], 16) % 100

    def assignment(self, station_book_transaction, report, report_demand, at, now):
        policy = self.policy(station_book_transaction, at)
        if policy is None:
            return None
        if report.get('experiment') and report['experiment'] != policy['name']:
            # 显式点名其他试投时留作常规对照，避免把两版排序混算。
            return {'name': policy['name'], 'variant': CONTROL, 'assignment': 'requested_other', 'weighted': False}
        bucket = self.bucket(report['subject'], report['request_id'])
        variant = TREATMENT if bucket < policy['allocation'].get(TREATMENT, 0) else CONTROL
        return {'name': policy['name'], 'variant': variant, 'assignment': 'trial' if variant == TREATMENT else 'control',
                'weighted': variant == TREATMENT, 'weights': policy['weights'], 'limit': policy['limit']}

    def control_receipt(self, station_book_transaction, report, at):
        """撤回后新发的卡立即恢复常规排序，但仍记一张控制卡用于核对与追溯。"""
        if not self.withdrawn(station_book_transaction, at):
            return None
        return {'name': None, 'variant': CONTROL, 'assignment': 'withdrawal_control', 'weighted': False}

    def apply(self, selection, control):
        """只重排试投内的顺序；撤回后新发的卡不传 control，直接走常规排序。"""
        if not control or not control.get('weighted'):
            return selection
        weights = control.get('weights') or {}
        if not weights:
            return selection
        ranked = sorted(selection.lines, key=lambda line: self.relevance(line, weights))
        lines = tuple(ranked[:control.get('limit', len(ranked))])
        details = dict(selection.details, routing={'name': control['name'], 'variant': control['variant'],
                                                    'assignment': control['assignment'], 'weighted': True},
                       station_sequence=[line.candidate.entry.patrol_station for line in lines])
        return type(selection)(lines, selection.status, selection.reasons, details)

    def relevance(self, line, weights):
        routes = dict(line.candidate.match.strengths)
        blended = sum(weight * routes.get(channel, 0.0) for channel, weight in weights.items())
        return (-blended, -line.candidate.match.relevance, line.candidate.fault_code)

    def log_display(self, station_book_transaction, fitter, report, control, picked, now):
        if not control:
            return
        items = tuple({'identifier': line.candidate.fault_code, 'quantity': line.quantity, 'reason': line.reason,
                       'district': line.candidate.entry.patrol_station,
                       'evidence': fingerprint(line.candidate.match.strengths)}
                      for line in picked.lines)
        station_book_transaction.save_display(fitter, report['request_id'], control.get('name'), control['variant'],
                                              control['assignment'], report['subject'], report.get('from_request'),
                                              now, report['at'], items)

    def attribution(self, station_book_transaction, fitter, request_id, item_id, happened):
        """由系统判定这笔处理能否计入原试投；晚到的反馈仍归试投时发出的原卡。"""
        row = station_book_transaction.display(fitter, request_id)
        if row is None:
            return None
        return self.attribute(station_book_transaction, fitter, InspectionTrialDisplay.from_row(row), item_id, happened)

    def attribute(self, station_book_transaction, fitter, display, item_id, happened):
        if not display.items:
            return self.outcome(display, item_id, 'no_recommendation', False)
        if item_id and item_id not in display.identifiers:
            return self.outcome(display, item_id, 'not_presented', False)
        if display.experiment is None:
            # 撤回后新发的常规卡：处理归常规，不计入试投。
            return self.outcome(display, item_id, 'withdrawal_control', False)
        if display.variant != TREATMENT:
            return self.outcome(display, item_id, 'control', False)
        successor = self.successor(station_book_transaction, fitter, display.request_id, item_id, happened)
        if successor is not None:
            # 撤回后新发的常规卡也推荐了同一故障条：处理可能由常规排序促成，不把它算给试投。
            return self.outcome(display, item_id, 'successor_control', False, retained=True,
                                successor={'request_id': successor['request_id'], 'issued_at': successor['issued_at'],
                                           'evidence': next(item.get('evidence') for item in successor['items']
                                                            if item['identifier'] == item_id)})
        return self.outcome(display, item_id, 'trial', True)

    def outcome(self, display, item_id, basis, counted, retained=False, successor=None):
        return {'request_id': display.request_id, 'subject': display.subject, 'variant': display.variant,
                'assignment': display.assignment, 'item_id': item_id, 'counted': counted,
                'basis': basis, 'retained': retained, 'experiment': display.experiment, 'successor': successor}

    def successor(self, station_book_transaction, fitter, request_id, item_id, happened):
        """找到撤回后、这笔处理发生前已发出的常规续查卡，并保留旧卡的贡献依据。"""
        for candidate in station_book_transaction.continuations(fitter, request_id):
            if candidate['issued_at'] > happened:
                break
            if candidate['experiment'] is not None:
                continue
            if item_id in {item['identifier'] for item in candidate['items']}:
                return candidate
        return None

    def card(self, station_book_transaction, display):
        """一张卡的成效明细：逐条推荐的处理与归因，且能追回发卡与反馈。"""
        events = self.events(station_book_transaction, display.request_id)
        effect = []
        for item in display.items:
            matching = [event for event in events if event['item_id'] == item['identifier']]
            promoted = bool(matching)
            counted = any(self.attribute(station_book_transaction, display.principal, display, item['identifier'],
                                         event['happened'])['counted'] for event in matching)
            # 处理不应由续查卡促成时，仍在原卡保留这条有依据的贡献。
            verdict = self.attribute(station_book_transaction, display.principal, display, item['identifier'],
                                     max((event['happened'] for event in matching), default=display.issued_at))
            for event in matching:
                event['attribution'] = self.attribute(station_book_transaction, display.principal, display,
                                                      item['identifier'], event['happened'])
            effect.append(dict(item, outcome='promoted' if promoted else 'pending', counted=counted,
                               retained=bool(verdict['retained']) and not counted, attribution=verdict,
                               feedback=matching))
        return dict(display.describe(), effect=effect,
                    recommended=len(effect),
                    promoted=sum(1 for row in effect if row['outcome'] == 'promoted'),
                    counted=sum(1 for row in effect if row['counted']))

    def effects(self, station_book_transaction, at, floor, principal=None):
        """成效明细：逐张卡列出推荐，以及能追到发卡与反馈的促成处理。

        推荐次数按卡去重（并发重试只会回读同一张回执，不会多记一次）。
        处理促成的计数由系统按归因判定：晚到反馈归原卡，但若撤回后的常规卡
        也推荐了同一故障条，则不能算给试投，仅在原卡保留其有依据的贡献。
        """
        policy = self.policy(station_book_transaction, at)
        requests = []
        for row in station_book_transaction.displays(at, floor, principal):
            requests.append(self.card(station_book_transaction, InspectionTrialDisplay.from_row(row)))
        return {'experiment': policy['name'] if policy else None, 'requests': requests,
                'view': self.card_view(requests)}

    def card_view(self, requests):
        """按卡汇总：试投只计可归因给试投的处理，其余卡作为常规对照单独计。"""
        trial = [card for card in requests if card['variant'] == TREATMENT and card['experiment']]
        control = [card for card in requests if not (card['variant'] == TREATMENT and card['experiment'])]
        return {'trial_cards': len(trial), 'control_cards': len(control),
                'recommended': self.totals(trial, control, 'recommended'),
                'promoted': self.totals(trial, control, 'promoted'),
                'counted': self.totals(trial, control, 'counted')}

    def totals(self, trial, control, field):
        return {'trial': sum(card[field] for card in trial), 'control': sum(card[field] for card in control)}

    def events(self, station_book_transaction, request_id):
        rows = station_book_transaction.sql.execute(
            "SELECT action_id,request_id,item_id,kind,happened,extra FROM actions WHERE request_id=? "
            "ORDER BY happened,action_id", (request_id,))
        events = []
        for row in rows:
            event = dict(row)
            event['note'] = json.loads(event['extra']).get('note') if event['extra'] else None
            event.pop('extra', None)
            events.append(event)
        return events
