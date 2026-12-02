from collections import Counter
from dataclasses import asdict
import json

from ..storage import Problem, fingerprint
from .contracts import InspectionCardBinding


OUTPUT = 'work_items'


def assemble(report, report_terms, alarm_hits, inspection_review, patrol, binding, lookup):
    diagnostic_result = patrol.describe()
    alarm_candidates = diagnostic_result.pop('items')
    response = {'work_items':alarm_candidates,'outcome':diagnostic_result.pop('status'),'details':diagnostic_result}
    response.update(request_id=report['request_id'],subject=report['subject'],as_of=report['at'])
    response['binding'] = binding.describe()
    response['rejected'] = inspection_review.reasons
    response['eligible_count'] = len(inspection_review.accepted)
    response['retrieval'] = dict(channels=alarm_hits.channels,fallback=alarm_hits.reason,diagnostics=alarm_hits.diagnostics)
    response['query'] = dict(normalized=report_terms.text,replacements=report_terms.replacements,anchors=report_terms.anchors)
    response['referenced_receipt'] = report.get('from_request') if report_terms.continuation else None
    response['context_terms'] = tuple(dict.fromkeys((*report_terms.terms,*report_terms.context_terms)))
    response['selection'] = lookup(alarm_candidates,report,diagnostic_result)
    return response


def verified(diagnostic_result, versions):
    patrol_form = diagnostic_result['binding']
    holder = InspectionCardBinding(patrol_form['query_editions'], patrol_form['live_editions'], patrol_form['retrieval_key'])
    outdated = holder.outdated(versions)
    if outdated:
        raise Problem('edition_changed', ', '.join(outdated), 409)
    return diagnostic_result


def event_target(diagnostic_result, item, kind):
    if kind == 'zero_results':
        if item or diagnostic_result[OUTPUT]:
            raise Problem('unexpected_result_feedback', 'zero_results requires an empty result')
        return ''
    if item not in {line['identifier'] for line in diagnostic_result[OUTPUT]}:
        raise Problem('item_not_presented', 'item is not part of this receipt')
    return diagnostic_result['details'].get('delivery_keys', {}).get(item, item)


def occurrences(station_book_transaction, fitter, subject, at, window, kinds, global_events):
    diagnostic_result = station_book_transaction.sql.execute('SELECT kind,item_id,happened FROM actions '
                            'WHERE happened > :floor AND happened <= :ceiling '
                            "AND (:common OR (principal=:principal AND json_extract(extra,'$.subject')=:subject)) "
                            'ORDER BY happened DESC,action_id',
                            dict(floor=max(0,at-window),ceiling=at,common=global_events,principal=fitter,subject=subject))
    from itertools import islice

    relevant = (dict(event) for event in diagnostic_result if event['kind'] in kinds)
    return tuple(islice(relevant,4000))


def action_signature(action):
    return fingerprint(asdict(action))


def pick_totals(picks):
    patrol_chosen = Counter()
    allocated = 0
    for item in picks:
        patrol_chosen[item['source']] += 1
        allocated += item['quantity']
    return patrol_chosen, allocated


def outcome_view(picks, report, station_book_data):
    return {'inspection_queue': [{'stop': item['district'], 'rule_code': item['identifier'], 'position': position}
                                 for position, item in enumerate(picks, 1)], 'controller': report.get('controller_rev')}
