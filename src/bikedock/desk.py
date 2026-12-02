from dataclasses import replace
from time import time

from .storage import MaintenanceLedger, Problem, as_object, fingerprint, key, number, whole
from .dock_codes.service import DockCodesRewriter
from .alarm_manuals.service import AlarmManualsCatalog
from .station_scope.contracts import StationScopeDemand
from .station_scope.service import StationScopeRestrictions
from .fault_lookup.service import FaultLookupFinder
from .alarm_latency.service import AlarmLatencyObservations, freshness, selection_counts
from .inspection_priority.service import InspectionPriorityDeskDecision
from .inspection_trial.service import InspectionTrial
from .inspection_card.contracts import InspectionCardBinding
from .inspection_card.service import InspectionCardReceipts



class MaintenanceDesk:
    def __init__(self, path, settings, clock=None):
        self.clock = clock or (lambda: int(time()))
        self.settings = settings
        self.ledger = MaintenanceLedger(path)
        self.rewrite = DockCodesRewriter()
        self.catalog = AlarmManualsCatalog()
        self.policies = StationScopeRestrictions(settings)
        self.finder = FaultLookupFinder(settings)
        self.features = AlarmLatencyObservations(settings)
        self.decider = InspectionPriorityDeskDecision(settings)
        self.receipts = InspectionCardReceipts(settings)
        self.experiments = InspectionTrial(settings)
        self.commands = {'stage': self.catalog.stage, 'publish': self.catalog.publish, 'restore': self.catalog.restore,
                         'lexicon': self.rewrite.update, 'restrictions': self.policies.update,
                         'observations': self.features.append, 'experiment': self.experiments.update,
                         'withdrawal': self.withdraw_experiment}
        self.streams = ['catalog', 'lexicon', 'restrictions', 'observations', 'experiments']
        # 试投不是回执证据来源，但不妨碍 editions 列出版本。
        self.evidence_streams = ['catalog', 'lexicon', 'restrictions', 'observations']

    def withdraw_experiment(self, station_book_transaction, patrol_form):
        return self.experiments.withdraw(station_book_transaction, patrol_form)

    def manage(self, action, patrol_form):
        inspection_endpoint = self.commands.get(action)
        if inspection_endpoint is None:
            raise Problem('operation_missing', action, 404)
        with self.ledger.transaction(writing=True) as station_book_transaction:
            return inspection_endpoint(station_book_transaction, as_object(patrol_form, 'administrative document'))

    def editions(self):
        with self.ledger.transaction() as station_book_transaction:
            now = self.clock()
            return {alarm_name: {'active': station_book_transaction.edition(alarm_name, at=now).marker, 'head': station_book_transaction.edition(alarm_name).marker}
                    for alarm_name in self.streams}

    def _live(self, station_book_transaction, now):
        # 试投只影响排序，不构成回执证据：撤回不得使已发出的卡失效。
        live = {alarm_name: station_book_transaction.edition(alarm_name, at=now).marker for alarm_name in self.evidence_streams}
        return live | {'settings': fingerprint(self.settings)}

    def _request(self, patrol_form, now):
        station_book_data = as_object(patrol_form, 'query')
        controller_permitted = {'text', 'scope', 'request_id', 'subject', 'at', 'amount', 'limit', 'district', 'category',
                   'controller_rev', 'from_request', 'experiment'}
        unknown = sorted(station_book_data.keys() - controller_permitted)
        if unknown:
            raise Problem('unrecognized_query_field', ', '.join(unknown))
        diagnostic_result = {alarm_name: key(station_book_data[alarm_name], alarm_name) for alarm_name in ('scope', 'district', 'category', 'from_request', 'experiment') if alarm_name in station_book_data}
        diagnostic_result['request_id'] = key(station_book_data.get('request_id'), 'request_id')
        diagnostic_result['subject'] = key(station_book_data.get('subject', diagnostic_result['request_id']), 'subject')
        diagnostic_result['text'] = key(station_book_data.get('text'), 'text', 420)
        diagnostic_result['limit'] = whole(station_book_data.get('limit', 4), 'limit', 1, self.settings['display_limit'])
        diagnostic_result['amount'] = whole(station_book_data.get('amount', 1), 'amount', 1, self.settings['max_request'])
        if 'controller_rev' in station_book_data:
            diagnostic_result['controller_rev'] = number(station_book_data['controller_rev'], 'controller_rev')
        if 'at' in station_book_data:
            diagnostic_result['at'] = whole(station_book_data['at'], 'at', high=now)
        return diagnostic_result

    def search(self, patrol_form, fitter):
        fitter = key(fitter, 'actor')
        with self.ledger.transaction(writing=True) as station_book_transaction:
            now = self.clock()
            report = self._request(patrol_form, now)
            digest = self.receipts.request_key(report)
            report.setdefault('at', now)
            live = self._live(station_book_transaction, now)
            existing = self.receipts.cached(station_book_transaction, fitter, report['request_id'], digest, live)
            if existing is not None:
                return self.receipts.recheck(station_book_transaction, existing, fitter, now, self.catalog, self.policies)
            return self.execute(station_book_transaction, fitter, report, now, live, digest)

    def candidates_at(self, station_book_transaction, report_demand, as_of, now):
        station_book_version, alarm_entries = self.catalog.at(station_book_transaction, as_of)
        if as_of != now:
            # Grant history is usable only when the principal still has access.
            permitted = self.policies.covers(station_book_transaction, report_demand.actor, alarm_entries, now)
            alarm_entries = tuple(item for item in alarm_entries if item.fault_code in permitted)
            if self.settings['citations']:
                signal_current = {item.fault_code: item for item in self.catalog.at(station_book_transaction, now)[1]}
                alarm_entries = tuple(item for item in alarm_entries if signal_current.get(item.fault_code) == item)
        return station_book_version, alarm_entries

    def execute(self, station_book_transaction, fitter, report, now, live, digest):
        requested_at = report['at']
        report_demand = StationScopeDemand.read(report, fitter)
        memory = []
        if report.get('from_request'):
            station_book_previous = self.receipts.retrieve(station_book_transaction, fitter, report['from_request'], live)
            self.receipts.recheck(station_book_transaction, station_book_previous, fitter, now, self.catalog, self.policies)
            if (station_book_previous['subject'], station_book_previous['as_of'] <= requested_at) != (report['subject'], True):
                raise Problem('invalid_conversation','turn cannot reference an unrelated request',409)
            memory.extend(station_book_previous['context_terms'])
        rewritten = self.rewrite.prepare(station_book_transaction, report, requested_at, memory)
        head, published = self.candidates_at(station_book_transaction,report_demand,requested_at,now)
        gates = self.policies.apply(station_book_transaction,published,rewritten,report_demand,requested_at)
        revisions = dict(lexicon=rewritten.edition,restrictions=gates.edition,catalog=head)
        recall = self.finder.search(rewritten,gates.accepted,revisions)
        recalled = {hit.fault_code for hit in recall.matches}
        usable = [patrol_form for patrol_form in gates.accepted if patrol_form.fault_code in recalled]
        measurement_observed, values = self.features.at(station_book_transaction,usable,requested_at)
        revisions['observations'] = measurement_observed
        patrol_selection = self.decide_live(station_book_transaction, report_demand, report, live, revisions, now, rewritten, recall, usable, values)
        revisions_used = InspectionCardBinding(revisions,live,recall.context_key)
        return self.receipts.write(station_book_transaction,fitter,report,digest,rewritten,recall,gates,patrol_selection,revisions_used)

    def decide_live(self, station_book_transaction, report_demand, report, live, revisions, now, words, recall, alarm_entries, values):
        when = report['at']
        card_events = self.receipts.history(station_book_transaction, report_demand.actor, report['subject'], when)
        trial = self.experiments
        # 是否试投、是否已撤回，按发卡时刻判定；历史 as-of 不改变新发卡的排序。
        control = trial.assignment(station_book_transaction, report, report_demand, now, now)
        withdrawn = False
        if control is None:
            control = trial.control_receipt(station_book_transaction, report, now)
            withdrawn = control is not None
        picked = self.decider.choose(alarm_entries,recall.matches,values,words,report_demand,report,when,card_events,control)
        if not withdrawn and control is not None and control.get('weighted'):
            picked = trial.apply(picked, control)
        if control is not None:
            # 撤回后的新卡立即恢复常规排序，但仍登记一张控制卡用于追溯。
            picked.details['routing'] = {'name': control.get('name'), 'variant': control['variant'],
                                         'assignment': control['assignment'], 'weighted': control['weighted']}
        if control is not None and picked.lines:
            trial.log_display(station_book_transaction, report_demand.actor, report, control, picked, now)
        picked.details['experiment'] = self.experiment_view(station_book_transaction, report, now, control, withdrawn)
        picked.details['signal_summary'] = selection_counts(values)
        picked.details['signal_freshness'] = freshness(values,self.settings['feature_ttl'])
        return picked

    def experiment_view(self, station_book_transaction, report, at, control, withdrawn):
        policy = self.experiments.policy(station_book_transaction, at) or {}
        return {'name': policy.get('name'), 'variant': control['variant'] if control else None,
                'assignment': control['assignment'] if control else None,
                'withdrawn': withdrawn, 'active': None if withdrawn else policy.get('name')}

    def receipt(self, fitter, request_id):
        with self.ledger.transaction() as station_book_transaction:
            now = self.clock()
            diagnostic_result = self.receipts.retrieve(station_book_transaction, fitter, key(request_id, 'request_id'), self._live(station_book_transaction, now))
            return self.receipts.recheck(station_book_transaction, diagnostic_result, fitter, now, self.catalog, self.policies)

    def effects(self, fitter, request_id=None):
        fitter = key(fitter, 'actor')
        with self.ledger.transaction() as station_book_transaction:
            now = self.clock()
            if request_id is not None:
                row = station_book_transaction.display(fitter, key(request_id, 'request_id'))
                if row is None:
                    raise Problem('receipt_missing', 'no trial card for the current reader', 404)
                return self.effects_for(station_book_transaction, fitter, row)
            # 成效明细默认只列本读者发出的卡，避免跨读者泄露。
            return self.experiments.effects(station_book_transaction, now, now - self.settings['event_horizon'],
                                            fitter)

    def effects_for(self, station_book_transaction, fitter, row):
        from .inspection_trial.contracts import InspectionTrialDisplay

        return self.experiments.card(station_book_transaction, InspectionTrialDisplay.from_row(row))

    def feedback(self, fitter, patrol_form):
        with self.ledger.transaction(writing=True) as station_book_transaction:
            now = self.clock()
            return self.receipts.feedback(station_book_transaction, fitter, patrol_form, now, self._live(station_book_transaction, now),
                                          lambda diagnostic_result: self.receipts.recheck(station_book_transaction, diagnostic_result, fitter, now, self.catalog, self.policies),
                                          lambda action_id, request_id, item_id: self.experiments.attribution(station_book_transaction, fitter, request_id, item_id, now))
