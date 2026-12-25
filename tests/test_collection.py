import copy
import sys
import unittest
from pathlib import Path
from unittest.mock import patch
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'package/bin'))
from mispfuse_lib.collection import CollectionError, SnapshotStore
from mispfuse_lib.intelligence import ReadResult


class Data:
    def __init__(self):
        self.rows = {}
        self.fail_uuid = None

    def insert(self, row):
        if row['_key'] in self.rows:
            raise RuntimeError('duplicate key')
        if row.get('record', {}).get('uuid') == self.fail_uuid and self.fail_uuid:
            raise RuntimeError('injected interruption')
        self.rows[row['_key']] = copy.deepcopy(row)

    def query(self, query, limit):
        return [copy.deepcopy(r) for r in self.rows.values()
                if all(r.get(k) == v for k, v in query.items())][:limit]

    def update(self, key, row):
        self.rows[key] = copy.deepcopy(row)

    def delete_by_id(self, key):
        del self.rows[key]


def result(*ids, status='complete'):
    return ReadResult(records=[{'uuid': x, 'account': 'lab'} for x in ids], status=status)


class CollectionTests(unittest.TestCase):
    def test_complete_snapshot_and_expiry(self):
        data = Data()
        now = [100]
        store = SnapshotStore(data, 'lab', clock=lambda: now[0])
        with patch('mispfuse_lib.collection.retrieve', return_value=result('a')):
            self.assertTrue(store.refresh(None, ttl_seconds=60)['checkpoint_advanced'])
        self.assertEqual(store.current()['status'], 'fresh')
        now[0] = 161
        self.assertEqual(store.current()['status'], 'stale')

    def test_partial_does_not_replace_current_or_advance_checkpoint(self):
        data = Data()
        store = SnapshotStore(data, 'lab')
        with patch('mispfuse_lib.collection.retrieve', return_value=result('a')):
            store.refresh(None)
        before = copy.deepcopy(data.rows['active'])
        with patch('mispfuse_lib.collection.retrieve', return_value=result('b', status='partial')):
            self.assertFalse(store.refresh(None)['checkpoint_advanced'])
        self.assertEqual(data.rows['active'], before)
        self.assertEqual(store.current()['records'][0]['uuid'], 'a')

    def test_interrupted_write_retains_previous_generation(self):
        data = Data()
        store = SnapshotStore(data, 'lab')
        with patch('mispfuse_lib.collection.retrieve', return_value=result('old')):
            store.refresh(None)
        data.fail_uuid = 'b'
        with patch('mispfuse_lib.collection.retrieve', return_value=result('a', 'b')):
            with self.assertRaises(RuntimeError):
                store.refresh(None)
        self.assertEqual(store.current()['records'][0]['uuid'], 'old')

    def test_full_reconciliation_removes_no_longer_visible_from_active_view(self):
        data = Data()
        store = SnapshotStore(data, 'lab')
        with patch('mispfuse_lib.collection.retrieve', return_value=result('a', 'b')):
            store.refresh(None)
        with patch('mispfuse_lib.collection.retrieve', return_value=result('a')):
            store.refresh(None)
        self.assertEqual([r['uuid'] for r in store.current()['records']], ['a'])

    def test_lock_prevents_second_writer_and_is_not_stolen(self):
        data = Data()
        data.insert({'_key': 'writer_lock', 'owner': 'other', 'started': 0})
        with self.assertRaises(CollectionError):
            SnapshotStore(data, 'lab').refresh(None)
        self.assertEqual(data.rows['writer_lock']['owner'], 'other')

    def test_account_mismatch_is_rejected(self):
        data = Data()
        data.insert({'_key': 'active', 'account': 'other'})
        with self.assertRaises(CollectionError):
            SnapshotStore(data, 'lab').current()


if __name__ == '__main__':
    unittest.main()
