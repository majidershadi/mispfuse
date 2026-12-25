import copy
import sys
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'package/bin'))
from mispfuse_lib.contribution import Journal, preview, submit
from test_collection import Data

EVENT = '00000000-0000-4000-8000-000000000001'
OP = '00000000-0000-4000-8000-000000000002'


class ContributionTests(unittest.TestCase):
    def plan(self):
        return preview('lab', 'create', {'info': 'test', 'Attribute': [{'type': 'domain', 'value': 'example.org'}]})

    def test_preview_does_not_write_and_keeps_original_unchanged(self):
        payload = {'info': 'test', 'Attribute': [{'type': 'domain', 'value': 'example.org'}]}
        original = copy.deepcopy(payload)
        plan = preview('lab', 'create', payload)
        self.assertEqual(payload, original)
        self.assertEqual(plan['payload']['distribution'], 0)
        self.assertEqual(len(plan['confirmation']), 64)

    def test_changed_payload_is_not_submitted(self):
        client = Mock()
        plan = self.plan()
        plan['payload']['info'] = 'changed'
        with self.assertRaises(ValueError):
            submit(client, Journal(Data()), plan, plan['confirmation'], OP)
        client.add_event.assert_not_called()

    def test_repeat_operation_does_not_replay_write(self):
        client = Mock()
        client.add_event.return_value = SimpleNamespace(id='1', uuid=EVENT)
        journal = Journal(Data())
        plan = self.plan()
        first = submit(client, journal, plan, plan['confirmation'], OP)
        second = submit(client, journal, plan, plan['confirmation'], OP)
        self.assertEqual(first['status'], 'success')
        self.assertFalse(second['replayed'])
        client.add_event.assert_called_once()

    def test_timeout_retains_unknown_and_blocks_replay(self):
        client = Mock()
        client.add_event.side_effect = TimeoutError('secret')
        journal = Journal(Data())
        plan = self.plan()
        first = submit(client, journal, plan, plan['confirmation'], OP)
        second = submit(client, journal, plan, plan['confirmation'], OP)
        self.assertEqual(first['status'], 'delivery_unknown')
        self.assertEqual(second['status'], 'delivery_unknown')
        self.assertNotIn('secret', str(first))
        client.add_event.assert_called_once()

    def test_operation_id_cannot_be_reused_for_different_preview(self):
        client = Mock()
        client.add_event.return_value = SimpleNamespace(id='1', uuid=EVENT)
        journal = Journal(Data())
        plan = self.plan()
        submit(client, journal, plan, plan['confirmation'], OP)
        changed = preview('lab', 'publish', target=EVENT)
        with self.assertRaises(ValueError):
            submit(client, journal, changed, changed['confirmation'], OP)
        client.publish_event.assert_not_called()

    def test_publish_is_separate_from_create(self):
        with self.assertRaises(ValueError):
            preview('lab', 'create', {'info': 'x', 'published': True, 'Attribute': [{'type': 'domain', 'value': 'x'}]})
        client = Mock()
        plan = preview('lab', 'publish', target=EVENT)
        self.assertEqual(submit(client, Journal(Data()), plan, plan['confirmation'], OP)['status'], 'success')
        client.publish_event.assert_called_once_with(EVENT)
        client.add_event.assert_not_called()

    def test_sharing_group_and_object_relation_validation(self):
        payload = {'info': 'x', 'distribution': 4, 'Attribute': [{'type': 'domain', 'value': 'x'}]}
        with self.assertRaises(ValueError):
            preview('lab', 'create', payload)
        payload['sharing_group_id'] = 7
        self.assertEqual(preview('lab', 'create', payload)['payload']['sharing_group_id'], 7)
        with self.assertRaises(ValueError):
            preview('lab', 'append', {'Object': [{'name': 'file', 'Attribute': [{'type': 'sha256', 'value': 'a'}]}]}, EVENT)

    def test_sighting_types_and_targets(self):
        for kind in (0, 1, 2):
            client = Mock()
            plan = preview('lab', 'sighting', {'type': kind}, EVENT)
            self.assertEqual(submit(client, Journal(Data()), plan, plan['confirmation'], OP)['status'], 'success')
            client.add_sighting.assert_called_once()
        with self.assertRaises(ValueError):
            preview('lab', 'sighting', {'type': 7}, EVENT)
        with self.assertRaises(ValueError):
            preview('lab', 'append', {}, '../delete')


if __name__ == '__main__':
    unittest.main()
