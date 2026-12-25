import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'package' / 'bin'))
from mispfuse_lib import read_gateway as gateway
from mispfuse_lib.client import MispApiError, SearchPage


class ReadGatewayTests(unittest.TestCase):
    def test_build_keeps_generated_ucc_routes_and_installs_read_once(self):
        import post_build
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'restmap.conf'
            path.write_text('[admin:mispfuse_configuration]\n', encoding='utf-8')
            with self.assertRaises(ValueError):
                post_build._install_read_handler(directory)
            path.write_text('[admin:mispfuse_configuration]\n[admin_external:mispfuse_account]\n'
                            '[admin_external:mispfuse_settings]\n', encoding='utf-8')
            for _ in range(2):
                post_build._install_read_handler(directory)
            self.assertEqual(len(post_build._load(str(path)).sections()), 4)

    def setUp(self):
        self.caller = Mock()
        self.caller.get.return_value.body.read.return_value = json.dumps({
            'entry': [{'content': {'roles': ['soc'], 'capabilities': ['mispfuse_read']}}]})
        self.caller.confs = {'mispfuse_access': {'lab': SimpleNamespace(content={'read_roles': 'soc'})}}
        self.request = dict(account='lab', resource='attributes', payload=dict(page=1, limit=100),
                            max_bytes=1024, timeout=10)
        p = patch.object(gateway, 'configured_client')
        self.load = p.start()
        self.addCleanup(p.stop)

    def dispatch(self, **overrides):
        return gateway.handle_read(self.caller, 'service-token', json.dumps(dict(self.request, **overrides)))

    def test_denies_before_loading_credentials(self):
        for account in ('other', '../lab', ''):
            with self.assertRaises(gateway.AccessDenied):
                self.dispatch(account=account)
        self.caller.confs['mispfuse_access']['lab'].content['read_roles'] = 'another'
        with self.assertRaises(gateway.AccessDenied):
            self.dispatch()
        self.load.assert_not_called()

    def test_no_custom_endpoint_body_or_unbounded_search(self):
        for args in [dict(resource='events/add'), dict(payload=dict(page=1, limit=100, url='x')),
                     dict(timeout=31), dict(max_bytes=100000000), dict(system_authtoken='fake'),
                     dict(payload=dict(page=1, limit=5000)), dict(payload=dict(page=1, limit=2, type={})),
                     dict(payload=dict(page=1, limit=5, withAttachments=True))]:
            with self.subTest(args=args), self.assertRaises(ValueError):
                self.dispatch(**args)
        self.load.assert_not_called()

    def test_canonical_page_and_probe_redaction(self):
        search = self.load.return_value.search_page
        search.return_value = SearchPage([{'value': 'a.test'}], 100)
        self.assertEqual(self.dispatch()['items'], [{'value': 'a.test'}])
        self.load.assert_called_once_with('service-token', 'lab')
        self.assertEqual(search.call_args[0][1]['order'], 'Attribute.id asc')
        result = self.dispatch(payload=dict(page=1, limit=100, to_ids=1, enforceWarninglist=False))
        self.assertEqual(result['items'], [{}])

    def test_error_does_not_relay_transport_messages(self):
        self.load.return_value.search_page.side_effect = MispApiError('private', status=403)
        self.assertEqual(self.dispatch(), {'error': 'read', 'status': 403, 'size': 0})

    def test_client_sends_only_page_and_label_to_fixed_route(self):
        self.caller.post.return_value.body.read.return_value = '{"items": [], "size": 20}'
        client = gateway.ReadClient(self.caller, 'lab')
        self.assertEqual(client.search_page('attributes', self.request['payload']), SearchPage([], 20))
        path, options = self.caller.post.call_args
        self.assertEqual(path, ('/servicesNS/nobody/mispfuse/mispfuse_read',))
        self.assertEqual(set(json.loads(options['body'])), set(self.request))
