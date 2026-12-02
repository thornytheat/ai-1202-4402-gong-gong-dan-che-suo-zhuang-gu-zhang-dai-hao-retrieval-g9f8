from pathlib import Path
import json


ROOT = Path(__file__).resolve().parents[2]


def load_settings(directory=None):
    location = Path(directory) if directory else ROOT/'configs'/'policy.json'
    with location.open(encoding='utf-8') as handle:
        return json.load(handle)


def load_scenario(dirty=False):
    path = ROOT/'sample_data'/('operational_changes.json' if dirty else 'working_register.json')
    with path.open(encoding='utf-8') as handle:
        return json.load(handle)


def stage_initial(desk, station_book_data):
    with desk.ledger.transaction(writing=True) as station_book_transaction:
        if station_book_transaction.edition('catalog').generation:
            return False
        prepared = desk.catalog.stage(station_book_transaction, station_book_data['catalog'])
        if prepared['rejected']:
            raise ValueError('initial records failed validation')
        desk.catalog.publish(station_book_transaction, station_book_data['publication'])
        desk.rewrite.update(station_book_transaction, station_book_data['lexicon'])
        desk.policies.update(station_book_transaction, station_book_data['policy'])
        desk.features.append(station_book_transaction, station_book_data['observations'])
        if desk.experiments is not None:
            desk.experiments.update(station_book_transaction, station_book_data['experiment'])
    return True


def follow_changes(desk, updates):
    staged = desk.manage('stage', updates['catalog'])
    checked = {'feed': staged, 'publication': desk.manage('publish', updates['publication'])}
    for operation, field in [('lexicon','lexicon'), ('restrictions','policy'), ('observations','observations')]:
        checked[field] = desk.manage(operation, updates[field])
    if desk.experiments is not None and 'experiment' in updates:
        checked['experiment'] = desk.manage('experiment', updates['experiment'])
    return checked


def walkthrough(desk, dirty=False):
    normal = load_scenario()
    if not stage_initial(desk, normal):
        raise ValueError('the walkthrough starts with an empty data file')
    report = normal['query']
    initial = desk.search(report, 'reader')
    out = {'initial': initial}
    if dirty:
        updates = load_scenario(True)
        out['changes'] = follow_changes(desk, updates)
        out['current'] = desk.search(updates['query'], 'reader')
        with desk.ledger.transaction() as station_book_transaction:
            out['observed_versions'] = {alarm_name: station_book_transaction.edition(alarm_name).marker for alarm_name in desk.streams}
    else:
        out['current'] = initial
    return out
