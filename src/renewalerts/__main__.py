import argparse
import json
import os
from pathlib import Path
import sys
from tempfile import TemporaryDirectory

from .desk import Desk, principal
from .domain import COMMAND, TITLE
from .http_api import server
from .primitives import Problem, decode, record
from .domain import replay, sample_document


ACTIONS = {'import':'stage','publish':'release','rollback':'restore','signal':'update',COMMAND:'lookup'}


def parser():
    command_line = argparse.ArgumentParser(description=TITLE)
    command_line.add_argument('--db', default=os.getenv('DESK_DB','state/catalog.sqlite3'))
    choices = command_line.add_subparsers(dest='operation', required=True)
    for action in ('status','bootstrap','demo',*ACTIONS):
        route = choices.add_parser(action)
        if action in ACTIONS:
            route.add_argument('--input', default=None, type=Path)
            route.set_defaults(binding=ACTIONS[action])
        if action == COMMAND:
            route.add_argument('--role', choices=('reader','reviewer','operator'), default='reader')
    listener = choices.add_parser('serve')
    listener.add_argument('--bind',metavar='ADDRESS',default='127.0.0.1')
    listener.add_argument('--port',metavar='TCP',type=int,default=8000)
    return command_line


def load(filename):
    content = sys.stdin.buffer.read() if filename is None or str(filename)=='-' else filename.read_bytes()
    return record(decode(content), 'input')


def perform(args):
    if args.operation == 'demo':
        with TemporaryDirectory() as fresh:
            return replay(Desk(Path(fresh).joinpath('demo.sqlite3')))
    ledger = Desk(args.db)
    dispatch = {'serve':lambda:server(ledger,args.bind,args.port), 'status':ledger.inspect,
                'bootstrap':lambda:ledger.bootstrap(sample_document())}
    if args.operation in dispatch:
        return dispatch[args.operation]()
    function = getattr(ledger,args.binding)
    message = load(args.input)
    if args.binding == 'lookup':
        return function(message,principal(args.role))
    return function(message)


def main(argv=None):
    args = parser().parse_args(argv)
    try:
        result = perform(args)
    except Problem as error:
        print(json.dumps(error.response(),ensure_ascii=False),file=sys.stderr)
        return 2
    except OSError as error:
        print(json.dumps({'error':'LOCAL_IO_ERROR','detail':str(error)},ensure_ascii=False),file=sys.stderr)
        return 2
    except KeyboardInterrupt:
        return 130
    if result is not None:
        print(json.dumps(result,ensure_ascii=False,allow_nan=False,indent=2))
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
