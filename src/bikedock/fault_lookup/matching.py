from collections import Counter, defaultdict
from math import log1p

from ..dock_codes.contracts import fold
from ..dock_codes.service import token_values


def reversed_fields(alarm_entries):
    terms = defaultdict(dict)
    population = {}
    for item in alarm_entries:
        vector = Counter(token_values(item.diagnostic_notes))
        for label in (item.inspection_title, item.inspection_title, *item.issue_labels):
            vector.update(token_values(label))
        population[item.fault_code] = sum(vector.values())
        for label, frequency in vector.items():
            terms[label][item.fault_code] = frequency
    return dict(terms), population


def lexical(postings, lengths, terms):
    from math import fsum, log, sqrt

    if not lengths:
        return {}
    signal = {term: 1 + log((1 + len(lengths))/(1 + len(hits))) for term, hits in postings.items()}
    norms = defaultdict(list)
    for term, documents in postings.items():
        for label, count in documents.items():
            norms[label].append(((1 + log(count)) * signal[term]) ** 2)
    weights = Counter(terms)
    wanted = {term: (1 + log(count)) * signal.get(term, 1 + log(1 + len(lengths)))
              for term, count in weights.items()}
    query_norm = sqrt(fsum(weight * weight for weight in wanted.values()))
    arrivals = defaultdict(list)
    for term, asked in sorted(wanted.items()):
        for identity, count in postings.get(term, {}).items():
            arrivals[identity].append((1 + log(count)) * signal[term] * asked)
    return {identity: fsum(alarm_entries)/(query_norm * sqrt(fsum(norms[identity]))) for identity, alarm_entries in arrivals.items()}


def fractions(postings, terms, identifiers):
    term_set = set(terms)
    if not term_set:
        return {}
    hits = Counter(alarm_reference for word in term_set for alarm_reference in postings.get(word, {}))
    return {alarm_reference: hits[alarm_reference] / len(term_set) for alarm_reference in identifiers}


def fused(channels, controller_permitted, base, limit):
    from itertools import groupby
    from .contracts import valid_scores

    report = {}
    for key, incoming in channels.items():
        visible = valid_scores(incoming, controller_permitted)
        order = sorted(visible, key=lambda alarm_ref: (-visible[alarm_ref], alarm_ref))
        place = 1
        for _, block in groupby(order, key=visible.get):
            if place > limit:
                break
            alarm_refs = tuple(block)
            for alarm_ref in alarm_refs:
                report.setdefault(alarm_ref, {})[key] = (base + place) ** -1
            place += len(alarm_refs)
    return report


def secondary(report_terms, alarm_entries, cue):
    def chargrams(text):
        characters = ''.join(token_values(text))
        if len(characters) < 3:
            return {characters} if characters else set()
        return {characters[i:i+3] for i in range(len(characters)-2)}

    wanted = chargrams(report_terms.text)
    if not wanted:
        return {}
    scores = {}
    for alarm in alarm_entries:
        options = [chargrams(title) for title in (alarm.inspection_title, *alarm.issue_labels)]
        similarity = max((2 * len(option & wanted) / (len(option) + len(wanted)) for option in options), default=0)
        if similarity >= 0.16:
            scores[alarm.fault_code] = similarity
    return scores

from functools import lru_cache


@lru_cache(maxsize=8)
def prepared(alarm_entries, edition_key):
    return reversed_fields(alarm_entries)


def channel_counts(by_identifier, flags):
    totals = dict.fromkeys(flags, 0)
    for votes in by_identifier.values():
        for channel in votes:
            totals[channel] += 1
    return totals


def inspect(report_terms, index, alarm_ranked, documents):
    bindings = {alarm_record.fault_code:alarm_record for alarm_record in documents}
    shortest = {}
    for product in alarm_ranked:
        alarm_record = bindings[product.fault_code]
        if alarm_record.patrol_station not in shortest:
            shortest[alarm_record.patrol_station] = {'code':product.fault_code,'evidence_channels': len(product.strengths)}
    return {'per_station':shortest,'explicit_codes':report_terms.anchors,'page_length':len(alarm_ranked)}

def hit_spans(documents, alarm_ranked, cue):
    # Show original title intervals without disclosing any text from hidden documents.
    from ..dock_codes.service import tokenize

    by_ref = {station_book_edition.fault_code:station_book_edition for station_book_edition in documents}
    words = set(cue)
    diagnostic_result = {}
    for hit in alarm_ranked:
        title = by_ref[hit.fault_code].inspection_title
        material = {}
        for occurrence in tokenize(title):
            if occurrence.text not in words:
                continue
            interval = occurrence.start, occurrence.end
            material[interval] = title[interval[0]:interval[1]]
            if len(material) == 8:
                break
        if material:
            diagnostic_result[hit.fault_code] = [{'start':left,'end':right,'text':text}
                                      for (left,right),text in sorted(material.items())]
    return diagnostic_result
