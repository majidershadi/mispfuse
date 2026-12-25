"""Preview-bound contribution with a durable, non-replaying operation journal.

Authorization belongs to the adapter; this internal module exposes no endpoint.
"""
import copy
import hashlib
import json
import uuid


def _canonical(value):
    return json.dumps(value, sort_keys=True, separators=(',', ':'), ensure_ascii=False, allow_nan=False)


def preview(account, action, payload=None, target=None):
    if not account or action not in ('create', 'append', 'publish', 'sighting'):
        raise ValueError('Invalid contribution operation.')
    payload = copy.deepcopy(payload or {})
    target = str(uuid.UUID(str(target))) if target else None
    if action != 'create' and not target:
        raise ValueError('Target UUID is required.')
    if action in ('create', 'append'):
        if payload.get('published'):
            raise ValueError('Publication is a separate reviewed operation.')
        allowed = {'Attribute', 'Object'}
        if action == 'create':
            allowed |= {'info', 'distribution', 'sharing_group_id', 'threat_level_id', 'analysis', 'Tag', 'published'}
            if not isinstance(payload.get('info'), str) or not payload['info'].strip():
                raise ValueError('Event title is required.')
            for key, default, choices in (('distribution', 0, range(5)), ('analysis', 0, range(3)), ('threat_level_id', 4, range(1, 5))):
                value = payload.get(key, default)
                if type(value) is not int or value not in choices:
                    raise ValueError('Invalid event option: ' + key)
                payload[key] = value
            group = str(payload.get('sharing_group_id', ''))
            if payload['distribution'] == 4 and (not group.isascii() or not group.isdigit() or int(group) < 1):
                raise ValueError('Sharing-group distribution requires a group ID.')
        if set(payload) - allowed:
            raise ValueError('Unsupported event field.')
        attributes = payload.get('Attribute', [])
        objects = payload.get('Object', [])
        if not isinstance(attributes, list) or not isinstance(objects, list) or len(objects) > 100:
            raise ValueError('Invalid attribute/object list.')
        count = len(attributes)
        for obj in objects:
            if not isinstance(obj, dict) or not obj.get('name') or not isinstance(obj.get('Attribute'), list):
                raise ValueError('Invalid object.')
            for attr in obj['Attribute']:
                if not isinstance(attr, dict) or not attr.get('object_relation'):
                    raise ValueError('Object attributes need explicit relations.')
            attributes = attributes + obj['Attribute']
            count += len(obj['Attribute'])
        if not 0 < count <= 5000:
            raise ValueError('Event must contain 1–5000 attributes.')
        for attr in attributes:
            if not isinstance(attr, dict) or not isinstance(attr.get('type'), str) or not isinstance(attr.get('value'), str) or not attr['value'].strip():
                raise ValueError('Invalid attribute.')
            if 'to_ids' in attr and type(attr['to_ids']) is not bool:
                raise ValueError('to_ids must be boolean.')
    elif action == 'publish' and payload:
        raise ValueError('Publication has no editable payload.')
    elif action == 'sighting':
        if set(payload) - {'type', 'timestamp', 'source'}:
            raise ValueError('Unsupported sighting field.')
        if type(payload.get('type', 0)) is not int or payload.get('type', 0) not in (0, 1, 2):
            raise ValueError('Invalid sighting type.')
        if 'timestamp' in payload and (type(payload['timestamp']) is not int or payload['timestamp'] < 0):
            raise ValueError('Invalid sighting timestamp.')
        if 'source' in payload and (not isinstance(payload['source'], str) or not payload['source'].strip() or len(payload['source']) > 255):
            raise ValueError('Invalid sighting source.')
    plan = {'account': account, 'action': action, 'target': target, 'payload': payload}
    encoded = _canonical(plan).encode('utf-8')
    if len(encoded) > 1024 * 1024:
        raise ValueError('Contribution exceeds the 1 MiB payload limit.')
    plan['confirmation'] = hashlib.sha256(encoded).hexdigest()
    return plan


class Journal:
    """Uses a dedicated, ACL-protected KV collection supplied by the adapter."""
    def __init__(self, data):
        self.data = data

    def claim(self, key, digest):
        try:
            self.data.insert({'_key': key, 'digest': digest, 'status': 'delivery_unknown'})
            return None
        except Exception:
            rows = self.data.query(query={'_key': key}, limit=2)
            if len(rows) != 1 or rows[0].get('digest') != digest:
                raise ValueError('Operation ID conflict or journal unavailable.') from None
            return rows[0]

    def finish(self, key, digest, outcome):
        self.data.update(key, dict(outcome, _key=key, digest=digest))


def submit(client, journal, plan, confirmation, operation_id):
    verified = preview(plan['account'], plan['action'], plan['payload'], plan['target'])
    if confirmation != verified['confirmation'] or plan.get('confirmation') != confirmation:
        raise ValueError('Preview has changed; review it again before submitting.')
    operation_id = str(uuid.UUID(str(operation_id)))
    key = hashlib.sha256((plan['account'] + ':' + operation_id).encode()).hexdigest()
    prior = journal.claim(key, confirmation)
    if prior is not None:
        return {'status': prior['status'], 'replayed': False,
                'event_uuid': prior.get('event_uuid')}
    try:
        action, payload, target = plan['action'], plan['payload'], plan['target']
        if action == 'create':
            event = client.add_event(payload)
            outcome = {'status': 'success', 'event_uuid': event.uuid, 'event_id': event.id}
        elif action == 'append':
            client.append_event(target, payload.get('Attribute', []), payload.get('Object', []))
            outcome = {'status': 'success', 'event_uuid': target}
        elif action == 'publish':
            client.publish_event(target)
            outcome = {'status': 'success', 'event_uuid': target}
        else:
            client.add_sighting(target, payload.get('type', 0), payload.get('timestamp'), payload.get('source', 'MISPFuse'))
            outcome = {'status': 'success', 'attribute_uuid': target}
        journal.finish(key, confirmation, outcome)
        return outcome
    except Exception:
        # A request may have succeeded before a timeout or journal-write failure.
        # Keep the claim; automatic resubmission would risk duplicate evidence.
        return {'status': 'delivery_unknown', 'reason': 'reconcile_before_retry'}
