import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'package/bin'))
from mispfuse_lib import workflows
from mispfuse_lib.contribution import preview


class WorkflowTests(unittest.TestCase):
    def command(self, **overrides):
        values = dict(account='lab', mode='preview', action='create', ioc_type='domain',
                      value='example.test', title='Lab', distribution=0, sharinggroup='',
                      target='-', operationid='-', confirmation='-', sightingtype=0,
                      write_error=Mock(), write_warning=Mock(), service=Mock())
        values.update(overrides)
        return SimpleNamespace(**values)

    def test_preview_authorized_without_journal_or_write(self):
        client = Mock()
        client.validate_mapping.return_value = None
        with patch.object(workflows, 'authorized_client', return_value=client) as auth, patch.object(workflows, 'store') as store:
            rows = list(workflows.run_contribution(self.command()))
        auth.assert_called_once()
        self.assertEqual(auth.call_args[0][1], 'read')
        store.assert_not_called()
        client.add_event.assert_not_called()
        self.assertEqual(rows[0]['status'], 'preview_only')
        self.assertEqual(len(rows[0]['confirmation']), 64)

    def test_denied_contribution_never_opens_journal(self):
        command = self.command(mode='submit', action='publish')
        with patch.object(workflows, 'authorized_client', side_effect=ValueError('secret')) as auth, patch.object(workflows, 'store') as store:
            rows = list(workflows.run_contribution(command))
        self.assertEqual(auth.call_args[0][1], 'publish')
        store.assert_not_called()
        self.assertEqual(rows[0]['status'], 'error')
        self.assertNotIn('secret', str(rows) + str(command.write_error.call_args))

    def test_submit_without_preview_id_refused(self):
        client = Mock()
        client.validate_mapping.return_value = None
        with patch.object(workflows, 'authorized_client', return_value=client), patch.object(workflows, 'submit') as submit:
            rows = list(workflows.run_contribution(self.command(mode='submit')))
        submit.assert_not_called()
        self.assertEqual(rows[0]['status'], 'error')

    def test_default_placeholder_is_not_an_indicator(self):
        with patch.object(workflows, 'authorized_client'), patch.object(workflows, 'preview') as preview_mock:
            rows = list(workflows.run_contribution(self.command(value='-')))
        preview_mock.assert_not_called()
        self.assertEqual(rows[0]['status'], 'error')

    def test_collection_denied_before_kv_access(self):
        with patch.object(workflows, 'authorize', side_effect=ValueError('secret')), patch.object(workflows, 'store') as store:
            rows = list(workflows.run_collection(self.command(), read_only=True))
        store.assert_not_called()
        self.assertEqual(rows[-1]['status'], 'error')

    def test_library_preserves_terminal_csv_columns(self):
        state = {'status': 'fresh', 'records': [{'uuid': 'x'}], 'refreshed_at': 10, 'expires_at': 20}
        with patch.object(workflows, 'authorize'), patch.object(workflows, 'store'), patch.object(workflows, 'SnapshotStore') as snapshot:
            snapshot.return_value.current.return_value = state
            rows = list(workflows.run_collection(self.command(), read_only=True))
        self.assertEqual(set(rows[0]), set(rows[-1]))
        self.assertEqual(rows[-1]['status'], 'fresh')

    def test_account_collection_name_validation(self):
        command = self.command()
        command.service.confs = {'mispfuse_access': {'lab': SimpleNamespace(content={'collection': '../other'})}}
        with self.assertRaises(ValueError):
            workflows.store(command, 'collection')

    def test_sighting_invalid_values_rejected_in_preview(self):
        target = '00000000-0000-4000-8000-000000000001'
        for payload in ({'timestamp': -1}, {'timestamp': True}, {'source': 3}, {'source': ''}):
            with self.assertRaises(ValueError):
                preview('lab', 'sighting', payload, target)

    def test_zero_sharing_group_is_not_valid(self):
        with self.assertRaises(ValueError):
            preview('lab', 'create', {'info': 'Lab', 'distribution': 4, 'sharing_group_id': 0,
                                    'Attribute': [{'type': 'domain', 'value': 'example.test'}]})


if __name__ == '__main__':
    unittest.main()
