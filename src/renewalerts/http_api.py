import re
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
import logging
import os
from secrets import compare_digest
from urllib.parse import urlsplit

from .desk import principal
from .domain import ROUTE
from .primitives import Problem, decode, record, stable


LIMIT = 512 * 1024
LOG = logging.getLogger(__name__)


def authorized(header, *, write=False):
    if not header:
        if write:
            raise Problem('OPERATOR_TOKEN_REQUIRED', status=401)
        return principal('reader','anonymous')
    kind, _, value = header.partition(' ')
    if kind == 'Bearer' and value.isascii():
        for role in ('operator','reviewer','reader'):
            token = os.environ.get(f'SERVICE_{role.upper()}_TOKEN')
            if token and token.isascii() and compare_digest(value,token):
                if write and role != 'operator':
                    raise Problem('OPERATOR_ROLE_REQUIRED', status=403)
                return principal(role,'http-'+role)
    raise Problem('INVALID_BEARER_TOKEN', status=401)


class Routes:
    def __init__(self, desk):
        self.desk = desk
        self.reader = {ROUTE:desk.lookup, f'{ROUTE}/batch':desk.lookup_many}
        self.editor = {'/api/import':desk.stage,'/api/publish':desk.release,'/api/rollback':desk.restore,'/api/signals':desk.update}
        self.getters = {'/healthz':desk.health,'/api/state':desk.inspect,'/routes':self.inventory}

    def inventory(self):
        return dict(reads=[f'GET {path}' for path in self.getters]+[f'POST {path}' for path in self.reader],
                    operator=[f'POST {path}' for path in self.editor])

    def request(self, method, route, payload, auth):
        if method == 'GET' and route in self.getters:
            if route == '/api/state':
                authorized(auth,write=True)
            return 200,self.getters[route]()
        if method=='POST' and route in self.editor.keys()|self.reader.keys():
            writes = route in self.editor
            caller = authorized(auth,write=writes)
            section = record(payload,'body')
            result = self.editor[route](section) if writes else self.reader[route](section,caller)
            return 200,result
        if route in self.reader or route in self.editor or route in self.getters:
            raise Problem('METHOD_NOT_ALLOWED',status=405)
        raise Problem('ROUTE_NOT_FOUND',status=404)


def dispatch(desk, method, path, data=None, authorization=None):
    return Routes(desk).request(method,path,data,authorization)


def request_handler(desk):
    router = Routes(desk)
    class Handler(BaseHTTPRequestHandler):
        def setup(self):
            super().setup()
            self.connection.settimeout(8.0)

        def document(self):
            media = self.headers.get_content_type()
            if media != 'application/json' or 'Transfer-Encoding' in self.headers:
                raise Problem('APPLICATION_JSON_REQUIRED',status=415)
            found = self.headers.get_all('Content-Length') or []
            if len(found)!=1 or re.fullmatch(r'[0-9]{1,8}',found[0]) is None:
                raise Problem('VALID_CONTENT_LENGTH_REQUIRED',status=411)
            count = int(found[0])
            if count==0 or count>LIMIT:
                raise Problem('PAYLOAD_TOO_LARGE_OR_EMPTY',status=413)
            raw = self.rfile.read(count)
            if len(raw)!=count:
                raise Problem('INCOMPLETE_REQUEST')
            return decode(raw)

        def handle_command(self):
            try:
                packet = self.document() if self.command=='POST' else None
                path = urlsplit(self.path).path
                code,out = router.request(self.command,path,packet,self.headers.get('Authorization'))
            except Problem as issue:
                code,out = issue.status,issue.response()
            except TimeoutError:
                code,out = 408,{'error':'REQUEST_TIMED_OUT'}
            except Exception:
                LOG.exception('request processing aborted')
                code,out = 500,{'error':'INTERNAL_ERROR'}
            data = stable(out).encode('utf-8')
            self.send_response(code)
            for key,value in (('Content-Type','application/json; charset=utf-8'),('Content-Length',str(len(data))),('Cache-Control','no-store')):
                self.send_header(key,value)
            self.end_headers()
            self.wfile.write(data)

        do_GET = handle_command
        do_POST = handle_command
    return Handler


def server(desk,host,port):
    with ThreadingHTTPServer((host,port),request_handler(desk)) as http:
        print(stable({'listening':str(host),'port':http.server_port,'healthz':'/healthz'}),flush=True)
        http.serve_forever()
