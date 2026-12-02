from ..read_catalog import SnapshotReaders
from ..storage import Problem, key, whole
from .changes import consolidate, restore_heads, visible_entries


class AlarmManualsCatalog:
    def __init__(self):
        self.snapshots = SnapshotReaders(visible_entries)

    def stage(self, station_book_transaction, patrol_form):
        alarm_candidate = dict(draft=key(patrol_form.get('draft'),'draft'),
                         base=whole(patrol_form.get('expected_generation'),'expected_generation'))
        revision = alarm_candidate['base']
        station_book_version = station_book_transaction.edition('catalog',generation=revision)
        if revision > 0 and station_book_version.generation == 0:
            raise Problem('unknown_generation',str(revision),404)
        signal_current = station_book_transaction.edition('catalog')
        if revision != signal_current.generation:
            try:
                station_book_transaction.prepared(alarm_candidate['draft'])
            except Problem as failure:
                if failure.code == 'draft_missing':
                    raise Problem('stale_generation',f'catalog head is {signal_current.generation}',409) from None
                raise
        new_value, failures, applied = consolidate(patrol_form.get('changes'),station_book_version.value or {})
        station_book_transaction.draft(alarm_candidate['draft'],revision,dict(snapshot=new_value,refused=failures,updates=applied))
        return alarm_candidate | {'updated':applied,'rejected':failures}

    def publish(self, station_book_transaction, patrol_form):
        report = {'draft':key(patrol_form.get('draft'),'draft')}
        starts = whole(patrol_form.get('effective_at'),'effective_at')
        key_ = report['draft']
        parent, staged, publication = station_book_transaction.prepared(key_)
        if publication:
            signal_current = station_book_transaction.edition('catalog',generation=publication)
        elif staged['updates']:
            signal_current = station_book_transaction.append('catalog',parent,starts,staged['snapshot'])
            station_book_transaction.mark_promoted(key_,signal_current.generation)
        else:
            raise Problem('no_catalog_changes','no entry was accepted for publication',409)
        if signal_current.starts != starts:
            raise Problem('publication_conflict',key_,409)
        report['edition'] = signal_current.marker
        return report

    def restore(self, station_book_transaction, patrol_form):
        desired = whole(patrol_form.get('target_generation'), 'target_generation', 1)
        baseline = station_book_transaction.edition('catalog', generation=desired)
        if baseline.generation == 0:
            raise Problem('unknown_generation', str(desired), 404)
        latest = station_book_transaction.edition('catalog')
        head = restore_heads(baseline.value, latest.value)
        station_book_edition = station_book_transaction.append('catalog', patrol_form.get('expected_generation'), patrol_form.get('effective_at'), head)
        return {'restored_from': desired, 'edition': station_book_edition.marker}

    def at(self, station_book_transaction, at):
        station_book_version = station_book_transaction.edition('catalog', at=at)
        return station_book_version.marker, self.snapshots.load(station_book_version)
