"""Authenticated search-head REST adapter. Never trust identity in the body."""
import json
import os
import sys

# persistconn imports this file by path without putting bin on sys.path.
_BIN = os.path.dirname(os.path.abspath(__file__))
for _path in (_BIN, os.path.join(os.path.dirname(_BIN), 'lib')):
    if _path not in sys.path:
        sys.path.insert(0, _path)

from splunk.persistconn.application import PersistentServerConnectionApplication
from solnlib.splunkenv import get_splunkd_access_info
from solnlib.splunk_rest_client import SplunkRestClient
from mispfuse_lib.access import AccessDenied
from mispfuse_lib.read_gateway import handle_read


class ReadHandler(PersistentServerConnectionApplication):
    def __init__(self, command_line, command_arg):
        super().__init__()

    def handle(self, in_string):
        try:
            request = json.loads(in_string)
            if request.get('method') != 'POST':
                return {'status': 405, 'payload': 'POST required'}
            token = request['session']['authtoken']
            system = request['system_authtoken']
            if not token or not system:
                raise AccessDenied()
            scheme, host, port = get_splunkd_access_info(system)
            caller = SplunkRestClient(token, 'mispfuse', owner='nobody',
                                      scheme=scheme, host=host, port=port)
            result = handle_read(caller, system, request['payload'])
            return {'status': 200, 'payload': json.dumps(result, ensure_ascii=False, allow_nan=False)}
        except AccessDenied:
            return {'status': 403, 'payload': 'Account access denied'}
        except (KeyError, ValueError, TypeError):
            return {'status': 400, 'payload': 'Invalid read request'}
        except Exception:
            return {'status': 502, 'payload': 'MISPFuse read unavailable'}
