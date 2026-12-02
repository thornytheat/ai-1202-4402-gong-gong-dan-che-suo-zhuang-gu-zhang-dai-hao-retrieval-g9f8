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
        if station_book_data.get('experiment'):
            desk.experiments.update(station_book_transaction, station_book_data['experiment'])
    return True

def follow_changes(desk, updates):
    staged = desk.manage('stage', updates['catalog'])
    checked = {'feed': staged, 'publication': desk.manage('publish', updates['publication'])}
    for operation, field in [('lexicon','lexicon'), ('restrictions','policy'), ('observations','observations')]:
        checked[field] = desk.manage(operation, updates[field])
    if 'experiment' in updates:
        checked['experiment'] = desk.manage('experiment', updates['experiment'])
    if 'withdrawal' in updates:
        checked['withdrawal'] = desk.manage('withdrawal', updates['withdrawal'])
    return checked


def walkthrough(desk, dirty=False):
    normal = load_scenario()

    def clock(at):
        desk.clock = lambda: at
        return desk

    clock(normal['query']['at'])
    if not stage_initial(desk, normal):
        raise ValueError('the walkthrough starts with an empty data file')
    report = normal['query']
    initial = desk.search(report, 'reader')
    out = {'initial': initial, 'initial_effects': desk.effects('reader')}
    if dirty:
        updates = load_scenario(True)
        # 试投撤回前的发卡与处理：证明试投内促成的处理能计入原卡。
        clock(updates['publication']['effective_at'] + 10)
        out['changes'] = follow_changes(desk, updates)
        if updates.get('trial_query'):
            clock(updates['trial_query']['at'])
            out['trial'] = desk.search(updates['trial_query'], 'reader')
        if updates.get('trial_feedback'):
            clock(updates['trial_query']['at'] + 5)
            out['trial_feedback'] = [desk.feedback('reader', row) for row in updates['trial_feedback']]
        clock(updates['query']['at'])
        out['current'] = desk.search(updates['query'], 'reader')
        if updates.get('continuation'):
            clock(updates['continuation']['at'])
            out['continuation'] = desk.search(updates['continuation'], 'reader')
        if updates.get('feedback'):
            clock(updates['continuation']['at'] + 5 if updates.get('continuation') else updates['query']['at'] + 5)
            out['feedback'] = [desk.feedback('reader', row) for row in updates['feedback']]
        clock(updates['continuation']['at'] + 10 if updates.get('continuation') else updates['query']['at'] + 10)
        out['current_effects'] = desk.effects('reader')
        with desk.ledger.transaction() as station_book_transaction:
            out['observed_versions'] = {alarm_name: station_book_transaction.edition(alarm_name).marker for alarm_name in desk.streams}
    else:
        out['current'] = initial
    return out
