from ..storage import fingerprint
from .contracts import FaultLookupMatch, FaultLookupRetrieval
from .matching import channel_counts, fractions, fused, hit_spans, inspect, lexical, prepared, secondary


class FaultLookupFinder:
    def __init__(self, settings):
        self.settings = settings

    def search(self, report_terms, alarm_entries, versions):
        # The key describes the filtered index, not any hidden documents or other requests.
        cue = tuple(dict.fromkeys((*report_terms.terms, *report_terms.context_terms)))
        support = [alarm.fault_code for alarm in alarm_entries]
        context = fingerprint({'query': cue, 'index_inputs': versions, 'eligible': sorted(support)})
        if not alarm_entries:
            return FaultLookupRetrieval((), context, {}, 'all_candidates_filtered')
        postings, lengths = prepared(tuple(alarm_entries), fingerprint(versions))
        phrase = lexical(postings, lengths, cue)
        extra = secondary(report_terms, alarm_entries, cue)
        head = self.settings['per_channel']
        channels = {'terms': phrase, 'title_neighborhood': extra}
        if report_terms.context_terms and not set(report_terms.context_terms) <= set(report_terms.terms):
            channels['prior_turn'] = lexical(postings, lengths, report_terms.context_terms)
        return self.combine(channels, set(support), (postings,lengths), cue, context, head, report_terms, alarm_entries)

    def combine(self, channels, controller_permitted, index, cue, context, head, report_terms, alarm_entries):
        station_book_rows = fused(channels, controller_permitted, self.settings['rrf_floor'], head)
        portion = fractions(index[0], cue, station_book_rows)
        picks = []
        for alarm_reference, values in station_book_rows.items():
            relevance = sum(values[channel] * self.settings['weights'].get(channel, 1.0) for channel in values)
            picks.append(FaultLookupMatch(alarm_reference, tuple(sorted(values.items())), relevance, portion.get(alarm_reference, 0.0)))
        picks.sort(key=lambda item: (-item.relevance, -item.coverage, item.fault_code))
        patrol_issued = tuple(picks[:self.settings['candidate_limit']])
        counts = channel_counts(station_book_rows, channels)
        return FaultLookupRetrieval(patrol_issued, context, counts, None if patrol_issued else 'no_relevant_terms',
                         inspect(report_terms,index,patrol_issued,alarm_entries) | {'title_matches':hit_spans(alarm_entries,patrol_issued,cue)})
