"""Full-snapshot collection with an atomic active-generation pointer.

Uses an administrator-provisioned, account-scoped Splunk KV collection. A crash
can leave an orphan generation/lock, never a partially committed active view.
"""
import hashlib
import json
import time
import uuid

from .intelligence import ReadLimits, retrieve


class CollectionError(Exception):
    pass


class SnapshotStore:
    def __init__(self, data, account, clock=time.time):
        self.data, self.account, self.clock = data, account, clock

    def _one(self, key):
        rows = self.data.query(query={'_key': key}, limit=2)
        if len(rows) > 1:
            raise CollectionError('Invalid store state.')
        return rows[0] if rows else None

    def current(self):
        head = self._one('active')
        if not head:
            return {'status': 'empty', 'records': [], 'refreshed_at': None}
        if head.get('account') != self.account:
            raise CollectionError('Collection account mismatch.')
        rows = self.data.query(query={'generation': head['generation'], 'kind': 'record'}, limit=10001)
        if len(rows) != head['count'] or len(rows) > 10000:
            raise CollectionError('Incomplete stored snapshot.')
        for row in rows:
            if row['record']['account'] != self.account:
                raise CollectionError('Collection account mismatch.')
        stale = self.clock() >= head['expires_at']
        return {'status': 'stale' if stale else 'fresh',
                'records': [row['record'] for row in rows],
                'refreshed_at': head['refreshed_at'], 'expires_at': head['expires_at']}

    def refresh(self, client, filters=None, limits=None, ttl_seconds=3600):
        if type(ttl_seconds) is not int or not 60 <= ttl_seconds <= 604800:
            raise ValueError('TTL must be 60 seconds to seven days.')
        run_id = str(uuid.uuid4())
        # insert (not upsert) makes the lock unique, including across processes.
        # Never steal an expired lock: a paused worker could still be running.
        try:
            self.data.insert({'_key': 'writer_lock', 'owner': run_id, 'started': self.clock()})
        except Exception:
            raise CollectionError('Collection locked or KV Store unavailable.') from None
        try:
            old = self._one('active')
            if old and old.get('account') != self.account:
                raise CollectionError('Collection account mismatch.')
            result = retrieve(client, self.account, filters=filters,
                              limits=limits or ReadLimits())
            if result.status != 'complete':
                return {'status': result.status, 'reason': result.reason,
                        'checkpoint_advanced': False, 'count': len(result.records)}
            for record in result.records:
                key = hashlib.sha256((run_id + record['uuid']).encode()).hexdigest()
                self.data.insert({'_key': key, 'kind': 'record', 'generation': run_id, 'record': record})
            # Verify a durable complete generation before changing the pointer.
            stored = self.data.query(query={'generation': run_id, 'kind': 'record'}, limit=10001)
            expected = {r['uuid']: r for r in result.records}
            if (len(stored) != len(expected)
                    or {r['record']['uuid']: r['record'] for r in stored} != expected):
                raise CollectionError('Snapshot verification failed.')
            now = self.clock()
            head = {'_key': 'active', 'generation': run_id, 'account': self.account,
                    'count': len(result.records), 'refreshed_at': now,
                    'expires_at': now + ttl_seconds}
            if old:
                self.data.update('active', head)
            else:
                self.data.insert(head)
            return {'status': 'complete', 'reason': 'snapshot_committed',
                    'checkpoint_advanced': True, 'count': len(result.records)}
        finally:
            # On transport ambiguity a lock may remain; recovery is an explicit
            # administrator operation after verifying no collector is alive.
            lock = self._one('writer_lock')
            if lock and lock.get('owner') == run_id:
                self.data.delete_by_id('writer_lock')
