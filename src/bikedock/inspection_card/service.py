import json

from ..storage import Problem, encoded, fingerprint
from .audit import action_signature, assemble, event_target, occurrences, outcome_view, verified
from .contracts import InspectionCardAction


class InspectionCardReceipts:
    def __init__(self, settings):
        self.settings = settings

    def request_key(self, report):
        # An omitted time stays absent from the retry signature.
        return fingerprint(report)

    def cached(self, station_book_transaction, fitter, request_id, digest, editions):
        station_book_previous = station_book_transaction.receipt(fitter, request_id)
        if station_book_previous is None:
            return None
        token, diagnostic_result = station_book_previous
        if digest != token:
            raise Problem('request_conflict', 'same request_id with different parameters', 409)
        return verified(diagnostic_result, editions)

    def retrieve(self, station_book_transaction, fitter, request_id, editions):
        stored = station_book_transaction.receipt(fitter, request_id)
        if stored is None:
            raise Problem('receipt_missing', 'no receipt for the current reader', 404)
        return verified(stored[1], editions)

    def write(self, station_book_transaction, fitter, report, digest, report_terms, alarm_hits, inspection_review, patrol, binding):
        diagnostic_result = assemble(report, report_terms, alarm_hits, inspection_review, patrol, binding, outcome_view)
        station_book_transaction.save_receipt(fitter, report['request_id'], digest, diagnostic_result)
        return json.loads(encoded(diagnostic_result))

    def recheck(self, station_book_transaction, diagnostic_result, fitter, now, station_book, inspection_constraints):
        saved = {line['identifier'] for line in diagnostic_result['work_items']}
        if not saved:
            return diagnostic_result
        generation = diagnostic_result['binding']['query_editions']['catalog']['generation']
        published, current_entries = station_book.at(station_book_transaction, now)
        if generation != published['generation'] and not self.settings['citations']:
            current_entries = station_book.at(station_book_transaction, diagnostic_result['as_of'])[1]
        targets = tuple(alarm for alarm in current_entries if alarm.fault_code in saved)
        controller_permitted = inspection_constraints.covers(station_book_transaction, fitter, targets, now)
        if saved != controller_permitted:
            raise Problem('eligibility_changed', 'cited or selected entries are no longer available', 409)
        return diagnostic_result

    def history(self, station_book_transaction, fitter, subject, at):
        return occurrences(station_book_transaction, fitter, subject, at, self.settings['event_horizon'], self.settings['actions'],
                           self.settings['shared_history'])

    def feedback(self, station_book_transaction, fitter, raw, time, editions, recheck, attribution=None):
        action = InspectionCardAction.read(raw)
        if self.settings['shared_history'] and fitter not in self.settings['feedback_authorities']:
            raise Problem('feedback_authority_required', 'shared attendance requires staff', 403)
        if action.kind not in self.settings['actions']:
            raise Problem('unknown_feedback', action.kind)
        signature = action_signature(action)
        station_book_previous = station_book_transaction.action(fitter, action.action_id)
        if station_book_previous is not None:
            if json.loads(station_book_previous['extra'])['signature'] != signature:
                raise Problem('action_conflict', action.action_id, 409)
            extra = json.loads(station_book_previous['extra'])
            return {'action_id': action.action_id, 'recorded_at': station_book_previous['happened'], 'duplicate': True,
                    'attribution': extra.get('attribution')}
        answer = recheck(self.retrieve(station_book_transaction, fitter, action.request_id, editions))
        if time < answer['as_of']:
            raise Problem('early_feedback', 'feedback cannot precede the decision')
        controller_target = event_target(answer, action.item_id, action.kind)
        routing = answer['details'].get('routing', {})
        # 由系统判定这笔处理能否计入原试投；晚到的反馈仍按发卡时的原卡归因。
        attribution = attribution(action.action_id, action.request_id, action.item_id) if attribution else None
        station_book_transaction.save_action(fitter, action.action_id, action.request_id, controller_target, action.kind, time,
                       {'signature': signature, 'subject': answer['subject'], 'note': action.note,
                        'variant': routing.get('variant'), 'experiment': routing.get('name'),
                        'attribution': attribution})
        return {'action_id': action.action_id, 'recorded_at': time, 'duplicate': False, 'attribution': attribution}
