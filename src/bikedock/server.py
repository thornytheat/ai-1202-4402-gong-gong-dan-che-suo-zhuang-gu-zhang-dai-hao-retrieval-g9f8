from hmac import compare_digest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import json
import logging
import os
from urllib.parse import parse_qs, urlsplit

from .storage import Problem, encoded


ROOT_ROUTE = '/api/maintenance'
MAX_BODY = 1_000_000
LOG = logging.getLogger(__name__)


class Service(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, address, desk, operator=None, readers=None):
        self.desk = desk
        self.operator = operator
        self.readers = readers or {}
        super().__init__(address, JSONHandler)

    def principal(self, authorization, operator=False):
        from re import fullmatch, IGNORECASE

        if authorization is None and not operator:
            return 'reader'
        matched = fullmatch(r'Bearer ([!-~]+)',authorization or '',IGNORECASE)
        if matched is None:
            raise Problem('unauthenticated','request bearer key is missing',401)
        value = matched[1]
        if not operator:
            for name in self.readers:
                if compare_digest(value,self.readers[name]):
                    return name
            raise Problem('unauthenticated','reader not recognized',401)
        if compare_digest(value,self.operator or ''):
            return 'operator'
        raise Problem('operator_required','valid operator proof required',403)

    def routes(self):
        base = ['GET /healthz', 'GET /routes', f'POST {ROOT_ROUTE}', f'GET {ROOT_ROUTE}/receipt?request_id=…',
                f'GET {ROOT_ROUTE}/effects?request_id=…', f'POST {ROOT_ROUTE}/feedback', 'GET /api/admin/editions']
        return base + [f'POST /api/admin/{name}' for name in self.desk.commands]


class JSONHandler(BaseHTTPRequestHandler):
    def setup(self):
        super().setup()
        self.connection.settimeout(12)

    def log_message(self, format, *args):
        if len(args) >= 2:
            LOG.info('HTTP %s %s', self.command, args[1])

    def send_json(self, status, response):
        payload = str.encode(encoded(response))
        self.send_response(status)
        for name,value in [('Content-Type','application/json; charset=utf-8'),('Cache-Control','no-store'),
                           ('Content-Length',str(len(payload)))]:
            self.send_header(name,value)
        self.end_headers()
        self.wfile.write(payload)

    def payload(self):
        scheme = self.headers.get('Content-Type')
        if not scheme or self.headers.get_content_type() not in {'application/json'}:
            raise Problem('invalid_content_type','body format must be application/json',415)
        bound = self.headers.get('Content-Length','').encode('ascii','ignore')
        if len(bound)>12 or not bound.isdigit() or len(bound)!=len(self.headers.get('Content-Length','')):
            raise Problem('length_required','a bounded byte count is required',411)
        wanted = int(bound)
        if wanted < 1 or MAX_BODY < wanted:
            raise Problem('oversize_body','unacceptable body size',413)
        raw = self.rfile.read(wanted)
        if len(raw) != wanted:
            raise Problem('invalid_json','incomplete document',400)
        try:
            text = raw.decode(encoding='utf-8')
            return json.loads(text,parse_constant=reject_number)
        except (ValueError,RecursionError) as exc:
            raise Problem('invalid_json','could not parse JSON body',400) from exc

    def dispatch(self):
        endpoint = urlsplit(self.path)
        server = self.server
        desk = server.desk
        path = endpoint.path
        if self.command == 'GET':
            if path == '/healthz':
                return {'service':'bikedock','engine':'sqlite-wal','status':'ok'}
            if path == '/routes':
                return {'routes':server.routes()}
        if path.startswith('/api/admin/'):
            server.principal(self.headers.get('Authorization'),operator=True)
            action = path[len('/api/admin/'):]
            if action == 'editions' and self.command == 'GET':
                return desk.editions()
            if action in desk.commands and self.command == 'POST':
                return desk.manage(action,self.payload())
        if path.removeprefix(ROOT_ROUTE) != path:
            resource = path[len(ROOT_ROUTE):]
            if resource not in ('','/receipt','/feedback','/effects'):
                raise Problem('route_missing','unknown resource',404)
            reader = server.principal(self.headers.get('Authorization'))
            if (resource,self.command) == ('','POST'):
                return desk.search(self.payload(),reader)
            if (resource,self.command) == ('/feedback','POST'):
                return desk.feedback(reader,self.payload())
            if (resource,self.command) == ('/receipt','GET'):
                keys = parse_qs(endpoint.query,max_num_fields=8,keep_blank_values=True).get('request_id',())
                if len(keys) == 1:
                    return desk.receipt(reader,keys[0])
                raise Problem('invalid_request_id','receipt requires a request identifier',400)
            if (resource,self.command) == ('/effects','GET'):
                # 成效明细逐张卡可回读发卡与反馈；不带编号时按当前读者列出。
                keys = parse_qs(endpoint.query,max_num_fields=8,keep_blank_values=True).get('request_id',())
                if len(keys) > 1:
                    raise Problem('invalid_request_id','effects accepts at most one identifier',400)
                return desk.effects(reader, keys[0] if keys else None)
        raise Problem('route_missing','consult the routes index',404)

    def respond(self):
        try:
            answer = 200, self.dispatch()
        except Problem as refused:
            answer = refused.status, dict(error=refused.code, detail=str(refused))
        except (ValueError, TimeoutError):
            answer = 400, dict(error='bad_request')
        try:
            self.send_json(*answer)
        except (BrokenPipeError, ConnectionResetError):
            return

    do_GET = respond
    do_POST = respond


def reject_number(value):
    raise ValueError(f'{value} is not a JSON number')


def credentials():
    operator = os.getenv('SEARCH_OPERATOR_KEY') or None
    tokens = json.loads(os.getenv('SEARCH_READER_KEYS') or '{}')
    if not isinstance(tokens, dict) or any(not isinstance(key, str) or not key.isascii() or not key
                                           for key in tokens.values()):
        raise ValueError('SEARCH_READER_KEYS must map principal names to ASCII keys')
    if operator and not operator.isascii():
        raise ValueError('SEARCH_OPERATOR_KEY must be ASCII')
    if len(set(tokens.values())) != len(tokens) or (operator is not None and operator in tokens.values()):
        raise ValueError('reader and operator keys must be distinct')
    if 'reader' in tokens:
        raise ValueError('reader is reserved for anonymous public access')
    return operator, tokens
