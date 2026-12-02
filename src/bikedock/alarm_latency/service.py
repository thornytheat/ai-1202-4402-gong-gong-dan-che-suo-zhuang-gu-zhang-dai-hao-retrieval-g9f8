from .history import freshness, partition_observations, reconcile, select, selection_counts


class AlarmLatencyObservations:
    def __init__(self, settings):
        self.settings = settings

    def append(self, station_book_transaction, patrol_form):
        latest = station_book_transaction.edition('observations')
        station_book_rows, patrol_rejects = reconcile(latest.value or (), patrol_form.get('rows'))
        actual = station_book_transaction.append('observations', patrol_form.get('expected_generation'), patrol_form.get('effective_at'), station_book_rows)
        return {'edition': actual.marker, 'stored': len(station_book_rows), 'rejected': patrol_rejects}

    def at(self, station_book_transaction, alarm_entries, as_of):
        station_book_edition = station_book_transaction.edition('observations',at=as_of)
        baselines = dict((item.fault_code,item.typical_unlock_ms) for item in alarm_entries)
        available = partition_observations(station_book_edition,alarm_entries)
        results = dict((alarm_ref,select(available[alarm_ref],as_of,default,self.settings)) for alarm_ref,default in baselines.items())
        return station_book_edition.marker, results
