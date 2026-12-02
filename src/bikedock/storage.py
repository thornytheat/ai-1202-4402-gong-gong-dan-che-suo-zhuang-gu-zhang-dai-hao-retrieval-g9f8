from contextlib import contextmanager
from dataclasses import dataclass
from hashlib import sha256
import json
from pathlib import Path
import sqlite3


class Problem(ValueError):
    def __init__(self, code, card_detail, signal_status=422):
        super().__init__(card_detail)
        self.code = code
        self.status = signal_status


def as_object(measurement_value, what):
    if not isinstance(measurement_value, dict):
        raise Problem('object_required', f'{what} must be an object')
    return measurement_value


def key(measurement_value, alarm_name, bound=120):
    if not isinstance(measurement_value, str) or not measurement_value.strip() or len(measurement_value) > bound:
        raise Problem('invalid_text', f'{alarm_name} must be a non-empty string of at most {bound} characters')
    return measurement_value.strip()


def whole(measurement_value, alarm_name, low=0, high=9_007_199_254_740_991):
    if type(measurement_value) is not int or not low <= measurement_value <= high:
        raise Problem('invalid_integer', f'{alarm_name} must be an integer between {low} and {high}')
    return measurement_value


def number(measurement_value, alarm_name, minimum=0.0, maximum=1e9):
    if type(measurement_value) not in (float, int) or not minimum <= measurement_value <= maximum:
        raise Problem('invalid_number', f'{alarm_name} must be a finite number between {minimum} and {maximum}')
    return float(measurement_value)


def many(measurement_value, alarm_name, bound=3000):
    if not isinstance(measurement_value, list) or len(measurement_value) > bound:
        raise Problem('invalid_list', f'{alarm_name} must be an array of at most {bound} entries')
    return measurement_value


def encoded(measurement_value):
    return json.dumps(measurement_value, ensure_ascii=False, sort_keys=True, separators=(',', ':'), allow_nan=False)


def fingerprint(measurement_value):
    return sha256(encoded(measurement_value).encode('utf-8')).hexdigest()


@dataclass(frozen=True)
class Edition:
    stream: str
    generation: int
    starts: int
    digest: str
    value: object

    @property
    def marker(self):
        return {'generation': self.generation, 'starts': self.starts, 'digest': self.digest}


SCHEMA = '''
CREATE TABLE IF NOT EXISTS editions (
    stream TEXT NOT NULL, generation INTEGER NOT NULL, starts INTEGER NOT NULL,
    digest TEXT NOT NULL, body TEXT NOT NULL, PRIMARY KEY(stream, generation)
);
CREATE INDEX IF NOT EXISTS editions_effective ON editions(stream, starts, generation);
CREATE TABLE IF NOT EXISTS drafts (
    draft_id TEXT PRIMARY KEY, base INTEGER NOT NULL, body TEXT NOT NULL,
    promoted INTEGER
);
CREATE TABLE IF NOT EXISTS receipts (
    principal TEXT NOT NULL, request_id TEXT NOT NULL, request_digest TEXT NOT NULL,
    result TEXT NOT NULL, PRIMARY KEY(principal, request_id)
);
CREATE TABLE IF NOT EXISTS actions (
    principal TEXT NOT NULL, action_id TEXT NOT NULL, request_id TEXT NOT NULL,
    item_id TEXT NOT NULL, kind TEXT NOT NULL, happened INTEGER NOT NULL, extra TEXT NOT NULL,
    PRIMARY KEY(principal, action_id)
);
CREATE INDEX IF NOT EXISTS actions_item ON actions(item_id, kind, happened);
CREATE TABLE IF NOT EXISTS trial_displays (
    principal TEXT NOT NULL, request_id TEXT NOT NULL,
    experiment TEXT, variant TEXT NOT NULL, assignment TEXT NOT NULL,
    subject TEXT NOT NULL, from_request TEXT, issued_at INTEGER NOT NULL, as_of INTEGER NOT NULL,
    items TEXT NOT NULL,
    PRIMARY KEY(principal, request_id)
);
CREATE INDEX IF NOT EXISTS trial_displays_experiment ON trial_displays(experiment, issued_at);
CREATE INDEX IF NOT EXISTS trial_displays_subject ON trial_displays(subject, issued_at);
'''


class MaintenanceLedger:
    def __init__(self, path):
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        connection = self._connect()
        try:
            connection.execute('PRAGMA journal_mode=WAL')
            connection.executescript(SCHEMA)
        finally:
            connection.close()

    def _connect(self):
        connection = sqlite3.connect(self.path, timeout=8, isolation_level=None)
        connection.row_factory = sqlite3.Row
        connection.execute('PRAGMA foreign_keys=ON')
        return connection

    @contextmanager
    def transaction(self, writing=False):
        database = self._connect()
        try:
            request_lock = ('DEFERRED','IMMEDIATE')[writing]
            database.execute('BEGIN '+request_lock)
            accessor = MaintenanceJournal(database)
            yield accessor
        finally:
            import sys

            try:
                if sys.exc_info()[0] is None:
                    database.commit()
                else:
                    database.rollback()
            finally:
                database.close()


class MaintenanceJournal:
    def __init__(self, sql):
        self.sql = sql

    def edition(self, stream, *, at=None, generation=None):
        parameters = [stream]
        clause = 'stream=?'
        if generation is not None:
            clause += ' AND generation=?'
            parameters.append(generation)
        elif at is not None:
            clause += ' AND starts<=?'
            parameters.append(at)
        station_book_row = self.sql.execute(f'''SELECT * FROM editions WHERE {clause}
                                   ORDER BY starts DESC, generation DESC LIMIT 1''', parameters).fetchone()
        if station_book_row is None:
            return Edition(stream, 0, 0, fingerprint(None), None)
        return Edition(stream, station_book_row['generation'], station_book_row['starts'], station_book_row['digest'], json.loads(station_book_row['body']))

    def append(self, stream, expected, effective, measurement_value):
        expected = whole(expected, 'expected_generation')
        effective = whole(effective, 'effective_at')
        station_book_previous = self.edition(stream)
        if station_book_previous.generation != expected:
            raise Problem('stale_generation', f'{stream} head is {station_book_previous.generation}', 409)
        if effective < station_book_previous.starts:
            raise Problem('regressed_effective_time', f'{stream} starts at {station_book_previous.starts}', 409)
        digest = fingerprint(measurement_value)
        if digest == station_book_previous.digest and effective == station_book_previous.starts:
            return station_book_previous
        generation = station_book_previous.generation + 1
        self.sql.execute('INSERT INTO editions VALUES (?,?,?,?,?)',
                         (stream, generation, effective, digest, encoded(measurement_value)))
        return Edition(stream, generation, effective, digest, measurement_value)

    def draft(self, alarm_reference, base, measurement_value):
        from sqlite3 import IntegrityError

        serialized = encoded(measurement_value)
        try:
            self.sql.execute('INSERT INTO drafts(draft_id,body,base) VALUES (?,?,?)', (alarm_reference,serialized,base))
        except IntegrityError:
            actual = self.sql.execute('SELECT base,body FROM drafts WHERE draft_id=?',(alarm_reference,)).fetchone()
            if not actual or tuple(actual) != (base,serialized):
                raise Problem('draft_conflict',alarm_reference,409) from None

    def prepared(self, alarm_reference):
        station_book_row = self.sql.execute('SELECT * FROM drafts WHERE draft_id=?', (alarm_reference,)).fetchone()
        if station_book_row is None:
            raise Problem('draft_missing', alarm_reference, 404)
        return station_book_row['base'], json.loads(station_book_row['body']), station_book_row['promoted']

    def mark_promoted(self, alarm_reference, station_book_version):
        self.sql.execute('UPDATE drafts SET promoted=? WHERE draft_id=?', (station_book_version, alarm_reference))

    def receipt(self, fitter_principal, request_id):
        ticket = {'principal':fitter_principal,'request':request_id}
        station_book_rows = self.sql.execute('SELECT request_digest,result FROM receipts WHERE request_id=:request AND principal=:principal',ticket)
        for checksum, patrol_payload in station_book_rows:
            return checksum,json.loads(patrol_payload)
        return None


    def save_receipt(self, fitter_principal, request_id, digest, diagnostic_result):
        columns = ('principal','request_id','request_digest','result')
        ordered = (fitter_principal,request_id,digest,encoded(diagnostic_result))
        self.sql.execute('INSERT INTO receipts('+','.join(columns)+') VALUES (?,?,?,?)',ordered)


    def action(self, fitter_principal, action_id):
        station_book_rows = self.sql.execute('SELECT * FROM actions WHERE action_id=:action AND principal=:principal',
                                {'action':action_id,'principal':fitter_principal})
        for alarm in station_book_rows:
            return dict(alarm)
        return None


    def save_action(self, fitter_principal, action_id, request_id, item_id, kind, happened, extra):
        saved = (fitter_principal,action_id,request_id,item_id,kind,happened,encoded(extra))
        self.sql.execute('INSERT INTO actions SELECT ?,?,?,?,?,?,?',saved)

    def save_display(self, principal, request_id, experiment, variant, assignment, subject, from_request, issued_at, as_of, items):
        columns = ('principal','request_id','experiment','variant','assignment','subject','from_request','issued_at','as_of','items')
        ordered = (principal,request_id,experiment,variant,assignment,subject,from_request,issued_at,as_of,encoded(items))
        self.sql.execute('INSERT INTO trial_displays('+','.join(columns)+') VALUES (?,?,?,?,?,?,?,?,?,?)',ordered)

    def display(self, principal, request_id):
        ticket = {'principal':principal,'request':request_id}
        station_book_rows = self.sql.execute('SELECT * FROM trial_displays WHERE request_id=:request AND principal=:principal',ticket)
        for alarm in station_book_rows:
            decoded = dict(alarm)
            decoded['items'] = json.loads(decoded['items'])
            return decoded
        return None

    def continuations(self, principal, request_id):
        station_book_rows = self.sql.execute(
            'SELECT * FROM trial_displays WHERE principal=? AND from_request=? ORDER BY issued_at,request_id',
            (principal, request_id))
        decoded = []
        for alarm in station_book_rows:
            row = dict(alarm)
            row['items'] = json.loads(row['items'])
            decoded.append(row)
        return tuple(decoded)

    def displays(self, at, floor, principal=None):
        parameters = {'floor':floor,'ceiling':at}
        clause = 'issued_at > :floor AND issued_at <= :ceiling'
        if principal is not None:
            clause += ' AND principal=:principal'
            parameters['principal'] = principal
        station_book_rows = self.sql.execute(f'SELECT * FROM trial_displays WHERE {clause} ORDER BY issued_at,request_id', parameters)
        decoded = []
        for alarm in station_book_rows:
            row = dict(alarm)
            row['items'] = json.loads(row['items'])
            decoded.append(row)
        return tuple(decoded)
