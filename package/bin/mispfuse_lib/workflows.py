"""Authorized adapters for collection, library and reviewed contribution."""
import json
import re
import uuid

from .access import authorize, authorized_client
from .collection import SnapshotStore
from .contribution import Journal, preview, submit


def store(command, setting):
    policy = command.service.confs['mispfuse_access'][command.account].content
    name = policy.get(setting, '')
    if not re.fullmatch(r'mispfuse_[a-zA-Z0-9_]{1,80}', name):
        raise ValueError('An administrator must provision an account-scoped KV collection.')
    return command.service.kvstore[name].data


def run_collection(command, read_only=False):
    fields = ('mispfuse_record_type', 'mispfuse_account', 'mispfuse_freshness',
              'mispfuse_context', 'status', 'reason', 'refreshed_at', 'expires_at',
              'checkpoint_advanced', 'count')
    for record in _run_collection(command, read_only):
        yield dict(dict.fromkeys(fields), **record)


def _run_collection(command, read_only=False):
    try:
        authorize(command.service, command.account, 'read' if read_only else 'collect')
        snapshots = SnapshotStore(store(command, 'collection'), command.account)
        if read_only:
            state = snapshots.current()
            for row in state.pop('records'):
                yield {'mispfuse_record_type': 'data', 'mispfuse_account': command.account,
                       'mispfuse_freshness': state['status'],
                       'mispfuse_context': json.dumps(row, ensure_ascii=False)}
        else:
            state = snapshots.refresh(authorized_client(command, 'collect'),
                                      ttl_seconds=int(command.ttl))
        yield dict(state, mispfuse_record_type='status')
    except Exception:
        command.write_error('MISPFuse collection unavailable. Check permissions, account-scoped collection configuration, lock and KV Store health.')
        yield {'mispfuse_record_type': 'status', 'status': 'error',
               'reason': 'collection_unavailable', 'checkpoint_advanced': False}


def run_contribution(command):
    try:
        required = 'read' if command.mode == 'preview' else ('publish' if command.action == 'publish' else 'contribute')
        client = authorized_client(command, required)
        payload = {}
        if command.action in ('create', 'append'):
            if not isinstance(command.value, str) or command.value.strip() in ('', '-'):
                raise ValueError('An indicator value is required.')
            warning = client.validate_mapping(command.ioc_type, None)
            if warning:
                raise ValueError('Invalid MISP attribute type.')
            payload['Attribute'] = [{'type': command.ioc_type, 'value': command.value, 'to_ids': False}]
            if command.action == 'create':
                payload.update(info=command.title, distribution=int(command.distribution))
                if command.sharinggroup:
                    payload['sharing_group_id'] = command.sharinggroup
        elif command.action == 'sighting':
            payload = {'type': int(command.sightingtype), 'source': 'MISPFuse'}
        target = None if command.target in ('', '-') else command.target
        operation_id = '' if command.operationid in ('', '-') else command.operationid
        plan = preview(command.account, command.action, payload, target)
        operation = operation_id or str(uuid.uuid4())
        if command.mode == 'preview':
            yield {'mispfuse_record_type': 'preview', 'status': 'preview_only',
                   'payload': json.dumps(plan['payload'], ensure_ascii=False),
                   'target': plan['target'], 'action': plan['action'],
                   'confirmation': plan['confirmation'], 'operation_id': operation}
            return
        if not operation_id:
            raise ValueError('Operation ID from preview is required.')
        outcome = submit(client, Journal(store(command, 'journal')), plan,
                         command.confirmation, operation_id)
        yield dict(outcome, mispfuse_record_type='status', operation_id=operation)
        if outcome['status'] != 'success':
            command.write_warning('Delivery needs reconciliation; do not generate a new operation ID to retry.')
    except Exception:
        command.write_error('Contribution refused. Check permissions, preview confirmation, input and operation journal availability.')
        yield {'mispfuse_record_type': 'status', 'status': 'error', 'reason': 'contribution_refused'}
