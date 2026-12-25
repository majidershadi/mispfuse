"""Restricted read calls. Neither credentials nor configurable URLs cross this boundary."""
import json
import math

from .access import AccessDenied, authorize, configured_client
from .client import MAX_RESPONSE_BYTES, MispApiError, ResponseLimitError, SearchPage
from .intelligence import FILTERS


class ReadClient:
    def __init__(self, service, account):
        self.service = service
        self.account = account

    def _post(self, **data):
        data['account'] = self.account
        try:
            response = self.service.post(
                '/servicesNS/nobody/mispfuse/mispfuse_read',
                headers=[('Content-Type', 'application/json')],
                body=json.dumps(data, allow_nan=False).encode('utf-8'), output_mode='json')
            result = json.loads(response.body.read())
        except Exception as exc:
            if getattr(exc, 'status', None) == 403:
                raise AccessDenied() from None
            raise MispApiError('Read service unavailable.') from None
        if result.get('error') == 'limit':
            raise ResponseLimitError('Response limit exceeded.', response_bytes=result['size'])
        if 'error' in result:
            raise MispApiError('Read request failed.', status=result.get('status'), response_bytes=result['size'])
        return result

    def search_page(self, resource, payload, max_bytes=MAX_RESPONSE_BYTES, timeout_seconds=30):
        data = self._post(resource=resource, payload=payload, max_bytes=max_bytes,
                          timeout=timeout_seconds)
        return SearchPage(data['items'], data['size'])

    def validate_mapping(self, type_, category):
        if category is not None:
            raise ValueError('Only type validation is supported.')
        return None if self._post(check_type=type_)['valid'] else 'Invalid MISP type.'


def _page(resource, payload):
    if resource not in ('attributes', 'events') or not isinstance(payload, dict):
        raise ValueError()
    # Build order/context here, never forward an arbitrary MISP request.
    extras = {'page', 'limit', 'order', 'includeEventUuid', 'includeEventTags', 'includeContext'}
    if set(payload) - FILTERS - extras:
        raise ValueError()
    page, limit = payload['page'], payload['limit']
    if type(page) is not int or not 1 <= page <= 1000 or type(limit) is not int or not 1 <= limit <= 1000:
        raise ValueError()
    body = {key: payload[key] for key in FILTERS.intersection(payload)}
    for key, value in body.items():
        if key in ('to_ids', 'published', 'enforceWarninglist'):
            if type(value) not in (int, bool) or value not in (0, 1):
                raise ValueError()
        else:
            parts = value if isinstance(value, list) else [value]
            if not 1 <= len(parts) <= 32 or not all(isinstance(v, str) and 0 < len(v) <= 2048 for v in parts):
                raise ValueError()
    if resource == 'attributes':
        body.update(order='Attribute.id asc', includeEventUuid=True, includeEventTags=True, includeContext=True)
    else:
        if 'to_ids' in body or body.get('enforceWarninglist'):
            raise ValueError()
        body.update(order='Event.id asc')
    return dict(body, page=page, limit=limit)


def handle_read(caller, system, raw):
    if not isinstance(raw, str) or len(raw.encode('utf-8')) > 32768:
        raise ValueError()
    request = json.loads(raw)
    if not isinstance(request, dict):
        raise ValueError()
    account = request.pop('account')
    authorize(caller, account, 'read')
    if set(request) == {'check_type'}:
        name = request['check_type']
        if not isinstance(name, str) or not 1 <= len(name) <= 255:
            raise ValueError()
        return {'valid': not configured_client(system, account).validate_mapping(name, None)}
    if set(request) != {'resource', 'payload', 'max_bytes', 'timeout'}:
        raise ValueError()
    resource, size, timeout = request['resource'], request['max_bytes'], request['timeout']
    if type(size) is not int or not 0 < size <= MAX_RESPONSE_BYTES:
        raise ValueError()
    if type(timeout) not in (float, int) or not math.isfinite(timeout) or not 0 < timeout <= 30:
        raise ValueError()
    body = _page(resource, request['payload'])
    client = configured_client(system, account)
    try:
        page = client.search_page(resource, body, max_bytes=size, timeout_seconds=timeout)
    except MispApiError as exc:
        if exc.status in (401, 403, 429):
            return {'error': 'read', 'status': exc.status, 'size': exc.response_bytes}
        return {'error': 'limit' if isinstance(exc, ResponseLimitError) else 'read', 'size': exc.response_bytes}
    # IDS pagination can probe unfiltered offsets for existence only.
    probe = body.get('to_ids') and not body.get('enforceWarninglist')
    return {'items': [{}] if probe and page.items else page.items, 'size': page.response_bytes}
