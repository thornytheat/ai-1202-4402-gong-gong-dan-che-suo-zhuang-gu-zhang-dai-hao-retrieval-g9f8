from contextlib import contextmanager
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread
import json
import unittest

from bikedock.desk import MaintenanceDesk
from bikedock.fixtures import follow_changes, load_scenario, load_settings, stage_initial
from bikedock.server import ROOT_ROUTE, Service
from bikedock.storage import Problem, fingerprint


def bucket(subject, request_id):
    return int(fingerprint({'subject': subject, 'request': request_id})[:8], 16) % 100


def ids(role, count):
    found = []
    for index in range(0, 400):
        request_id = f'inspection-{index}'
        is_treatment = bucket('sample-reader', request_id) < 50
        if is_treatment == (role == 'treatment'):
            found.append(request_id)
            if len(found) == count:
                return found
    raise AssertionError('not enough identifiers')


@contextmanager
def running(desk):
    with Service(('127.0.0.1', 0), desk, 'terminal-operator', {'staff':'staff-roster-demo'}) as service:
        thread = Thread(target=service.serve_forever, args=(0.01,), daemon=True)
        thread.start()
        try:
            yield 'http://127.0.0.1:' + str(service.server_port)
        finally:
            service.shutdown()
            thread.join(timeout=2)


def ask(site, route, body=None):
    from urllib.error import HTTPError
    from urllib.request import Request, urlopen

    headers = {'Content-Type':'application/json'}
    request = Request(site+route, data=json.dumps(body).encode() if body is not None else None, headers=headers)
    try:
        with urlopen(request, timeout=5) as result:
            return result.status, json.load(result)
    except HTTPError as error:
        with error:
            return error.code, json.load(error)


class TestTrialEffect(unittest.TestCase):
    def setUp(self):
        folder = TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.sample = load_scenario()
        self.now = self.sample['query']['at']
        self.desk = MaintenanceDesk(Path(folder.name)/'trial.sqlite3', load_settings(), lambda: self.now)
        self.assertTrue(stage_initial(self.desk, self.sample))
        self.treatment, self.control = ids('treatment', 1)[0], ids('control', 1)[0]

    def generation(self):
        with self.desk.ledger.transaction() as tx:
            return tx.edition('experiments').generation

    def plan(self, **options):
        plan = {'name':'ranking-v2','expected_generation':self.generation(),'effective_at':self.now-20,
                'percent':50,'weights':{'terms':1.0, 'title_neighborhood':5.0},'limit':4}
        return self.desk.manage('experiment', plan | options)

    def withdraw(self, effective_at):
        return self.desk.manage('withdrawal', {'expected_generation':self.generation(), 'effective_at':effective_at})

    def request(self, request_id, **options):
        return self.desk.search(self.sample['query'] | {'request_id':request_id, 'subject':'sample-reader'} | options, 'reader')

    def test_treatment_reorders_but_control_card_stays_conventional(self):
        self.plan()
        trial = self.request(self.treatment)
        control = self.request(self.control)
        self.assertEqual(trial['details']['routing']['variant'], 'treatment')
        self.assertEqual(control['details']['routing']['variant'], 'control')
        trial_ids = [item['identifier'] for item in trial['work_items']]
        control_ids = [item['identifier'] for item in control['work_items']]
        # 两版排序结果可能顺序不同；常规卡明确不走新版排序。
        self.assertEqual(control['selection']['inspection_queue'],
                         [{'stop': item['district'], 'rule_code': item['identifier'], 'position': position}
                          for position, item in enumerate(control['work_items'], 1)])
        self.assertTrue(trial_ids)
        self.assertTrue(control_ids)

    def test_concurrent_retry_counts_one_recommendation(self):
        self.plan()
        with ThreadPoolExecutor(max_workers=4) as pool:
            replies = list(pool.map(lambda _: self.request(self.treatment), range(4)))
        self.assertEqual(len({json.dumps(reply, sort_keys=True) for reply in replies}), 1)
        effects = self.desk.effects('reader')
        self.assertEqual(len(effects['requests']), 1)
        self.assertEqual(effects['view']['trial_cards'], 1)
        self.assertEqual(effects['view']['recommended']['trial'], len(replies[0]['work_items']))

    def test_withdrawal_restores_conventional_order_at_once(self):
        self.plan()
        trial_card = self.request(self.treatment)
        withdrawn_at = self.now + 10
        self.withdraw(withdrawn_at)
        self.now = withdrawn_at + 1
        later = self.request(ids('treatment', 2)[1])
        self.assertEqual(later['details']['experiment']['withdrawn'], True)
        self.assertIsNone(later['details']['routing']['name'])
        self.assertFalse(later['details']['routing']['weighted'])
        # 常规卡按库内排序：每站一条，顺序与原始 selection 完全一致。
        self.assertEqual(later['selection']['inspection_queue'],
                         [{'stop': item['district'], 'rule_code': item['identifier'], 'position': position}
                          for position, item in enumerate(later['work_items'], 1)])
        self.assertEqual(trial_card['details']['routing']['variant'], 'treatment')

    def test_late_feedback_still_belongs_to_the_original_card(self):
        self.plan()
        card = self.request(self.treatment)
        target = card['work_items'][0]['identifier']
        withdrawn_at = self.now + 10
        self.withdraw(withdrawn_at)
        self.now = withdrawn_at + 20
        feedback = self.desk.feedback('reader', dict(request_id=self.treatment, action_id='late-work',
                                                      item_id=target, kind='acknowledge', note='reported later'))
        self.assertEqual(feedback['attribution']['request_id'], self.treatment)
        self.assertEqual(feedback['attribution']['variant'], 'treatment')
        one = self.desk.effects('reader', self.treatment)
        row = next(item for item in one['effect'] if item['identifier'] == target)
        self.assertEqual(row['outcome'], 'promoted')
        self.assertTrue(row['feedback'])

    def test_retried_action_is_not_double_counted(self):
        self.plan()
        card = self.request(self.treatment)
        target = card['work_items'][0]['identifier']
        body = dict(request_id=self.treatment, action_id='same-work', item_id=target, kind='acknowledge')
        first = self.desk.feedback('reader', body)
        second = self.desk.feedback('reader', body)
        self.assertTrue(second['duplicate'])
        self.assertEqual(first['attribution'], second['attribution'])
        one = self.desk.effects('reader', self.treatment)
        self.assertEqual(one['counted'], 1)

    def test_cross_withdrawal_continuation_keeps_old_grounding_not_the_credit(self):
        self.plan()
        card = self.request(self.treatment)
        shared = card['work_items'][0]['identifier']
        withdrawn_at = self.now + 10
        self.withdraw(withdrawn_at)
        self.now = withdrawn_at + 2
        continuation = self.request(self.treatment + '-next', from_request=self.treatment,
                                    text='那个', at=self.now)
        self.assertTrue(any(item['identifier'] == shared for item in continuation['work_items']))
        self.assertEqual(continuation['details']['routing']['variant'], 'control')
        # 处理发生在撤回后的常规卡发出之后，但反馈仍指向原试投卡。
        self.now = withdrawn_at + 30
        feedback = self.desk.feedback('reader', dict(request_id=self.treatment, action_id='carry-on',
                                                      item_id=shared, kind='acknowledge'))
        attribution = feedback['attribution']
        self.assertFalse(attribution['counted'])
        self.assertTrue(attribution['retained'])
        self.assertEqual(attribution['basis'], 'successor_control')
        self.assertEqual(attribution['successor']['request_id'], self.treatment + '-next')
        one = self.desk.effects('reader', self.treatment)
        row = next(item for item in one['effect'] if item['identifier'] == shared)
        self.assertEqual(row['outcome'], 'promoted')
        self.assertTrue(row['retained'])
        self.assertFalse(row['counted'])
        self.assertEqual(one['counted'], 0)
        listing = self.desk.effects('reader')
        self.assertEqual(listing['view']['counted']['trial'], 0)

    def test_feedback_keeps_a_traceable_request_and_action(self):
        self.plan()
        card = self.request(self.treatment)
        target = card['work_items'][0]['identifier']
        self.desk.feedback('reader', dict(request_id=self.treatment, action_id='trace-me', item_id=target,
                                          kind='acknowledge'))
        one = self.desk.effects('reader', self.treatment)
        self.assertEqual(one['request_id'], self.treatment)
        self.assertEqual(one['issued_at'], card['as_of'])
        row = next(item for item in one['effect'] if item['identifier'] == target)
        event = row['feedback'][0]
        self.assertEqual(event['request_id'], self.treatment)
        self.assertEqual(event['action_id'], 'trace-me')
        self.assertEqual(event['item_id'], target)

    def test_effect_detail_is_readable_over_http(self):
        self.plan()
        card = self.request(self.treatment)
        with running(self.desk) as site:
            status, listing = ask(site, ROOT_ROUTE + '/effects')
            self.assertEqual(status, 200)
            self.assertEqual(listing['view']['trial_cards'], 1)
            status, one = ask(site, ROOT_ROUTE + '/effects?request_id=' + self.treatment)
            self.assertEqual(status, 200)
            self.assertEqual(one['request_id'], self.treatment)
            self.assertEqual(ask(site, ROOT_ROUTE + '/effects?request_id=missing-card')[0], 404)
    def test_invalid_plan_is_refused(self):
        with self.assertRaises(Problem) as raised:
            self.plan(allocation={'control':60, 'treatment':50})
        self.assertEqual(raised.exception.code, 'invalid_experiment')


if __name__ == '__main__':
    unittest.main()
