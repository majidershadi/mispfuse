import importlib
import io
import json
import sys
import types
import unittest
from pathlib import Path
from unittest.mock import Mock, patch
import xml.etree.ElementTree as ET

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / 'package' / 'bin'))
from mispfuse_lib.access import AccessDenied, authorize
from mispfuse_lib.intelligence import ReadResult
from mispfuse_lib import read_commands
from mispfuse_lib.search_filters import search_filters
from mispfuse_lib.client import SearchPage


def service(roles=('soc',), capabilities=('mispfuse_read',), allowed='soc'):
    context = {'entry': [{'content': {'roles': list(roles), 'capabilities': list(capabilities)}}]}
    result = Mock()
    result.get.return_value.body = io.BytesIO(json.dumps(context).encode())
    result.confs = {'mispfuse_access': {'lab': types.SimpleNamespace(content={'read_roles': allowed})}}
    return result


class AccessTests(unittest.TestCase):
    def test_role_matrix_requires_exact_action_and_account(self):
        actions = ('read', 'collect', 'contribute', 'publish')
        for granted in actions:
            for requested in actions:
                for account in ('lab', 'other'):
                    with self.subTest(granted=granted, requested=requested, account=account):
                        instance = service(capabilities=('mispfuse_' + granted,))
                        instance.confs['mispfuse_access'] = {
                            'lab': types.SimpleNamespace(content={granted + '_roles': 'soc'}),
                            'other': types.SimpleNamespace(content={granted + '_roles': 'separate_team'})}
                        if requested == granted and account == 'lab':
                            authorize(instance, account, requested)
                        else:
                            with self.assertRaises(AccessDenied):
                                authorize(instance, account, requested)

    def test_capability_and_account_role_are_both_required(self):
        authorize(service(), 'lab')
        for instance in (service(capabilities=()), service(roles=('other',)), service(allowed='')):
            with self.assertRaises(AccessDenied):
                authorize(instance, 'lab')

    def test_unknown_account_action_and_context_fail_closed(self):
        for name, action in [('missing', 'read'), ('../lab', 'read'), ('lab', 'delete')]:
            with self.assertRaises(AccessDenied):
                authorize(service(), name, action)
        broken = Mock()
        broken.get.side_effect = Exception('secret-token')
        with self.assertRaises(AccessDenied) as caught:
            authorize(broken, 'lab')
        self.assertNotIn('secret', str(caught.exception))


class CommandTests(unittest.TestCase):
    def command(self):
        return types.SimpleNamespace(account='lab', resource='attributes', maxrecords=100,
                                     field='ioc', ioc_type='domain', value=None, eventid=None,
                                     last=None, write_warning=Mock(), write_error=Mock())

    def test_setup_error_has_status_even_without_data(self):
        with patch.object(read_commands, 'authorized_client', side_effect=Exception('secret')):
            records = list(read_commands.execute(self.command()))
        self.assertEqual(records[0]['mispfuse_status'], 'error')
        self.assertNotIn('secret', str(records))

    def test_scoped_detection_search_options(self):
        command = self.command()
        command.ioc_type = 'domain, ip-dst,domain'
        command.published = 'true'
        command.to_ids = '1'
        command.tags = 'tlp:amber,tlp:green'
        command.last = '7d'
        command.category = 'Network activity'
        command.timestamp = '1700000000,1700002000'
        self.assertEqual(search_filters(command), {
            'type': ['domain', 'ip-dst'], 'category': 'Network activity',
            'tags': ['tlp:amber', 'tlp:green'], 'last': '7d', 'published': 1,
            'timestamp': ['1700000000', '1700002000'], 'to_ids': 1, 'enforceWarninglist': True})

    def test_false_filters_are_not_treated_as_omitted(self):
        command = self.command()
        command.ioc_type = command.tags = command.warninglist = '*'
        command.published, command.to_ids = '0', 'False'
        self.assertEqual(search_filters(command), {'published': 0, 'to_ids': 0})

    def test_invalid_filters_fail_before_account_access(self):
        for options in ({'last': 'secret'}, {'timestamp': '123,12'}, {'eventid': '-1'},
                        {'to_ids': 'perhaps'}, {'published': 'yes'}, {'tags': '*,x'},
                        {'to_ids': 'true', 'warninglist': 'false'}, {'category': 'a,,b'},
                        {'last': '1d', 'publish_timestamp': '2d'}, {'uuid': 'not-valid'},
                        {'resource': 'events', 'to_ids': '1'}, {'resource': 'events', 'warninglist': 'true'}):
            cmd = self.command()
            vars(cmd).update(options)
            with self.subTest(options=options), patch.object(read_commands, 'authorized_client') as load:
                status, = read_commands.execute(cmd)
                self.assertEqual(status['mispfuse_reason'], 'invalid_filter')
                self.assertNotIn('secret', str(cmd.write_error.call_args))
                load.assert_not_called()

    def test_flattened_context_and_field_union(self):
        cmd = self.command()
        item = {'uuid': 'id', 'value': 'a.test', 'type': 'domain', 'category': 'Network activity',
                'to_ids': False, 'Tag': [{'name': 'foo'}], 'timestamp': '1',
                'Event': {'id': '3', 'uuid': 'e', 'info': 'test', 'published': True,
                          'Tag': [{'name': 'foo'}, {'name': 'bar'}], 'publish_timestamp': '2'}}
        with patch.object(read_commands, 'authorized_client') as get:
            get.return_value.search_page.side_effect = [SearchPage([item], 100), SearchPage([], 10)]
            data, status = read_commands.execute(cmd)
        self.assertEqual(data['mispfuse_tags'], ['foo', 'bar'])
        self.assertFalse(data['mispfuse_to_ids'])
        self.assertTrue(data['mispfuse_published'])
        self.assertEqual(data['mispfuse_event_uuid'], 'e')
        self.assertEqual(data['mispfuse_publish_timestamp'], '2')
        self.assertEqual(set(status), set(data))

    def test_enrichment_preserves_exact_indicator_and_filters(self):
        cmd = self.command()
        cmd.published, cmd.to_ids, cmd.last = 'true', 'true', '30d'
        with patch.object(read_commands, 'authorized_client') as get:
            get.return_value.search_page.side_effect = [SearchPage([], 10), SearchPage([], 10)]
            data, status = read_commands.execute(cmd, [{'ioc': ['X.TEST', 'x.test', '?']}])
            requests = get.return_value.search_page.call_args_list
        self.assertEqual(len(requests), 2)
        payload = requests[0][0][1]
        self.assertEqual((payload['type'], payload['value'], payload['last']), ('domain', 'x.test', '30d'))
        self.assertTrue(payload['published'] and payload['to_ids'] and payload['enforceWarninglist'])
        self.assertEqual(data['mispfuse_lookup_status'], ['no_match', 'no_match', 'invalid'])
        self.assertEqual(data['mispfuse_match_count'], 0)
        self.assertEqual(status['mispfuse_status'], 'complete')

    def test_acl_failure_never_creates_client_or_fetches(self):
        with patch.object(read_commands, 'authorized_client', side_effect=AccessDenied()), patch.object(read_commands, 'retrieve') as fetch:
            rows = list(read_commands.execute(self.command()))
        self.assertEqual(rows[0]['mispfuse_reason'], 'access_denied')
        fetch.assert_not_called()

    def test_terminal_partial_follows_data(self):
        result = ReadResult(records=[{'account': 'lab', 'uuid': 'a', 'event_uuid': 'e', 'data': {'type': 'domain', 'value': 'x.org'}}], status='partial', reason='page_limit')
        with patch.object(read_commands, 'authorized_client'), patch.object(read_commands, 'retrieve', return_value=result):
            rows = list(read_commands.execute(self.command()))
        self.assertEqual([r['mispfuse_record_type'] for r in rows], ['data', 'status'])
        self.assertEqual(rows[-1]['mispfuse_status'], 'partial')
        self.assertEqual(set(rows[0]), set(rows[-1]))

    def test_actual_sdk_commands_load_and_chunks_share_bounded_input(self):
        with patch.dict(sys.modules, {'import_declare_test': types.ModuleType('import_declare_test')}):
            module = importlib.import_module('mispfuseenrich')
            get = importlib.import_module('mispfuseget')
        self.assertFalse(get.MispFuseGetCommand()._configuration.distributed)
        command = module.MispFuseEnrichCommand()
        command.maxrecords = 1
        command._finished = False
        self.assertEqual(list(command.transform([{'ioc': 'one'}])), [])
        command._finished = True
        with patch.object(module, 'execute', return_value=iter([{'done': True}])) as execute:
            self.assertEqual(list(command.transform([{'ioc': 'two'}])), [{'done': True}])
        self.assertEqual(execute.call_args[0][1], [{'ioc': 'one'}])
        self.assertEqual(command._input_stop, 'input_limit')

    def test_dashboard_tokens_are_search_escaped(self):
        tree = ET.parse(ROOT / 'package/default/data/ui/views/mispfuse_investigate.xml')
        query = tree.find("./search[@id='intelligence']/query").text
        for token in ('account', 'resource', 'value', 'kind', 'eventid', 'last', 'timestamp',
                      'tags', 'category', 'published', 'to_ids', 'warninglist'):
            self.assertIn('$' + token + '|s$', query)
        self.assertIn('mispfuse_record_type="status"', ''.join(tree.getroot().itertext()))


if __name__ == '__main__':
    unittest.main()
