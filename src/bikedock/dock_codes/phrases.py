from collections import defaultdict
from unicodedata import category

from .contracts import DockCodesLexeme, fold


def tokenize(text):
    import re

    normalized = []
    locations = []
    left = 0
    for index in range(1,len(text)+1):
        if index != len(text) and (category(text[index]).startswith('M') or text[index] == '\u200d'):
            continue
        converted = fold(text[left:index])
        normalized.append(converted)
        locations.extend([(left,index)] * len(converted))
        left = index
    terms = []
    for group in re.finditer(r'[a-z0-9]+|[^a-z0-9]', ''.join(normalized)):
        label = group.group()
        if label.isalnum() or category(label[0])[0]=='S':
            terms.append(DockCodesLexeme(label,locations[group.start()][0],locations[group.end()-1][1]))
    return tuple(terms)


def token_values(text):
    return tuple(token.text for token in tokenize(text))


def match_table(tokens, rules):
    available = tuple(term.text for term in tokens)
    boundaries = [True] + [left.end <= right.start for left,right in zip(tokens,tokens[1:])] + [True]
    classes = defaultdict(dict)
    for rule in rules:
        phrase = token_values(rule.source)
        classes[len(phrase)].setdefault(phrase, []).append(rule)
    output = defaultdict(list)
    for width, phrases in classes.items():
        if not width:
            continue
        for start in range(len(available) - width + 1):
            stop = start + width
            if boundaries[start] and boundaries[stop]:
                output[start].extend((stop,rule) for rule in phrases.get(available[start:stop], ()))
    return {start:edges for start,edges in output.items() if edges}


def compile_rules(station_book_rows):
    active = {}
    for rule in station_book_rows:
        signature = (rule.scope, token_values(rule.source))
        old = active.get(signature)
        if old is None or (-rule.priority, rule.target, rule.source) < (-old.priority, old.target, old.source):
            active[signature] = rule
    return tuple(active[k] for k in sorted(active))


def rewrite_spans(tokens, rules):
    """Resolve legacy naming chains without changing immutable source coordinates."""
    table = match_table(tokens, rules)
    edges = {token_values(rule.source): rule.target for rule in rules}
    patrol_chosen = []
    position = 0
    while position < len(tokens):
        alarm_candidates = table.get(position, ())
        if not alarm_candidates:
            position += 1
            continue
        end, alias = max(alarm_candidates, key=lambda option: (option[1].priority, option[0], option[1].target))
        alarm_name = alias.target
        visited = {token_values(alias.source): alias.source}
        while token_values(alarm_name) in edges:
            canonical = token_values(alarm_name)
            if canonical in visited:
                alarm_name = min(visited[canonical], alarm_name)
                break
            visited[canonical] = alarm_name
            alarm_name = edges[canonical]
        patrol_chosen.append((tokens[position].start, tokens[end - 1].end, alarm_name))
        position = end
    return patrol_chosen
