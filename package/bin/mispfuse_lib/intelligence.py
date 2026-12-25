"""Bounded, read-only intelligence services; no Splunk/UI dependency.

Callers must authorize the account before constructing a client. Results carry
terminal status separately from rows, including when no rows can be returned.
"""
from __future__ import annotations

import copy
import ipaddress
import json
import math
import re
import time
from dataclasses import dataclass, field
from typing import Any

from urllib3.exceptions import HTTPError

from .client import MAX_RESPONSE_BYTES, MispApiError, ResponseLimitError

FILTERS = frozenset((
    'value', 'type', 'category', 'eventid', 'uuid', 'tags', 'last',
    'timestamp', 'publish_timestamp', 'to_ids', 'published',
    'enforceWarninglist',
))


def _encoded_size(value):
    return len(json.dumps(value, ensure_ascii=False, separators=(',', ':'),
                          allow_nan=False).encode('utf-8'))


@dataclass(frozen=True)
class ReadLimits:
    page_size: int = 100
    max_pages: int = 100
    max_records: int = 1000
    max_response_bytes: int = MAX_RESPONSE_BYTES
    max_total_bytes: int = 16 * 1024 * 1024
    max_output_bytes: int = 16 * 1024 * 1024
    max_seconds: float = 30.0

    def __post_init__(self):
        ceilings = {
            'page_size': 1000, 'max_pages': 1000, 'max_records': 10000,
            'max_response_bytes': MAX_RESPONSE_BYTES,
            'max_total_bytes': 64 * 1024 * 1024,
            'max_output_bytes': 64 * 1024 * 1024,
        }
        for name, ceiling in ceilings.items():
            value = getattr(self, name)
            if type(value) is not int or not 0 < value <= ceiling:
                raise ValueError('Invalid read limit: ' + name)
        if (isinstance(self.max_seconds, bool)
                or not isinstance(self.max_seconds, (int, float))
                or not math.isfinite(self.max_seconds)
                or not 0 < self.max_seconds <= 300):
            raise ValueError('Invalid read limit: max_seconds')


@dataclass
class ReadResult:
    records: list[dict[str, Any]] = field(default_factory=list)
    status: str = 'complete'
    reason: str = 'end_of_results'
    pages: int = 0
    response_bytes: int = 0


class _Budget:
    def __init__(self, limits, clock):
        self.deadline = clock() + limits.max_seconds
        self.pages = 0
        self.response_bytes = 0
        self.records = 0
        self.output_bytes = 0

    def exhausted(self, limits, clock):
        if clock() >= self.deadline:
            return 'time_limit'
        if self.pages >= limits.max_pages:
            return 'page_limit'
        if self.response_bytes >= limits.max_total_bytes:
            return 'response_byte_limit'
        if self.records >= limits.max_records:
            return 'record_limit'
        return None


def _validate(account, resource, filters):
    if not isinstance(account, str) or not account.strip():
        raise ValueError('An authorized source account label is required.')
    if resource not in ('attributes', 'events'):
        raise ValueError('Unsupported intelligence resource.')
    if not isinstance(filters, dict) or set(filters) - FILTERS:
        raise ValueError('Unsupported search filter.')
    try:
        if _encoded_size(filters) > 16384:
            raise ValueError('Search filters exceed the size limit.')
    except (TypeError, RecursionError):
        raise ValueError('Search filters must be JSON values.') from None


def _normalize(account, resource, item):
    if not isinstance(item, dict) or not isinstance(item.get('uuid'), str) or not item['uuid']:
        raise MispApiError('Missing source UUID.')
    if resource == 'attributes':
        if not all(isinstance(item.get(k), str) for k in ('type', 'value')):
            raise MispApiError('Invalid attribute type/value.')
        event = item.get('Event', {})
        if not isinstance(event, dict):
            raise MispApiError('Invalid attribute event context.')
        event_uuid = item.get('event_uuid') or event.get('uuid')
    else:
        event_uuid = item['uuid']
    return {
        'account': account, 'resource': resource, 'uuid': item['uuid'],
        'event_uuid': event_uuid, 'data': copy.deepcopy(item),
    }


def retrieve(client, account, resource='attributes', filters=None,
             limits=None, clock=time.monotonic):
    """Fetch bounded records. A non-complete result must never mean no-match."""
    limits = limits or ReadLimits()
    filters = {} if filters is None else filters
    _validate(account, resource, filters)
    return _retrieve(client, account, resource, filters, limits, clock,
                     _Budget(limits, clock))


def _retrieve(client, account, resource, filters, limits, clock, budget):
    result = ReadResult()
    start_pages, start_bytes = budget.pages, budget.response_bytes
    seen = set()
    page_number = 1
    probe_empty = False

    def stop(reason, failure=False):
        result.status = 'error' if failure and not result.records else 'partial'
        result.reason = reason

    while True:
        reason = budget.exhausted(limits, clock)
        if reason:
            stop(reason)
            break
        payload = copy.deepcopy(filters)
        payload.update(page=page_number, limit=limits.page_size)
        model = 'Attribute' if resource == 'attributes' else 'Event'
        payload['order'] = model + '.id asc'
        if resource == 'attributes':
            payload.update(includeEventUuid=True, includeEventTags=True, includeContext=True)
            if probe_empty:
                # MISP may discard warning-list hits AFTER paging. Probe the
                # same offset for existence only; never emit these records.
                payload['enforceWarninglist'] = False
        remaining = budget.deadline - clock()
        if remaining <= 0:
            stop('time_limit')
            break
        budget.pages += 1
        try:
            page = client.search_page(
                resource, payload,
                max_bytes=min(limits.max_response_bytes,
                              limits.max_total_bytes - budget.response_bytes),
                timeout_seconds=remaining,
            )
            budget.response_bytes += page.response_bytes
            if clock() >= budget.deadline:
                stop('time_limit')
                break
            if not page.items:
                if resource == 'attributes' and payload.get('enforceWarninglist'):
                    probe_empty = True
                    continue
                break
            if len(page.items) > limits.page_size:
                stop('page_size_not_honored')
                break
            if probe_empty:
                probe_empty = False
                page_number += 1
                continue
            if resource == 'attributes' and 'to_ids' in filters:
                expected = (True, 1, '1', 'true') if filters['to_ids'] else (False, 0, '0', 'false')
                if any(item.get('to_ids') not in expected for item in page.items):
                    stop('ids_filter_not_honored', failure=True)
                    break
            if 'published' in filters:
                expected = (True, 1, '1', 'true') if filters['published'] else (False, 0, '0', 'false')
                events = (item if resource == 'events' else item.get('Event', {}) for item in page.items)
                if any(not isinstance(event, dict) or event.get('published') not in expected for event in events):
                    stop('publication_filter_not_honored', failure=True)
                    break
            normalized = [_normalize(account, resource, item) for item in page.items]
            identities = [item['uuid'] for item in normalized]
            if len(set(identities)) != len(identities) or seen.intersection(identities):
                stop('overlapping_page')
                break
            seen.update(identities)
            for record in normalized:
                size = _encoded_size(record)
                if budget.records >= limits.max_records:
                    stop('record_limit')
                    break
                if budget.output_bytes + size > limits.max_output_bytes:
                    stop('output_byte_limit')
                    break
                result.records.append(record)
                budget.records += 1
                budget.output_bytes += size
            if result.status != 'complete':
                break
            page_number += 1
        except ResponseLimitError as exc:
            budget.response_bytes += exc.response_bytes
            stop('response_byte_limit')
            break
        except MispApiError as exc:
            budget.response_bytes += exc.response_bytes
            # Do not forward response text, request URLs, keys or proxy secrets.
            reason = {401: 'unauthorized', 403: 'forbidden',
                      429: 'rate_limited'}.get(exc.status, 'api_or_schema_error')
            stop(reason, failure=True)
            break
        except HTTPError:
            stop('transport_error', failure=True)
            break
        except (ValueError, TypeError, RecursionError):
            stop('api_or_schema_error', failure=True)
            break
    result.pages = budget.pages - start_pages
    result.response_bytes = budget.response_bytes - start_bytes
    return result


def normalize_indicator(value, type_):
    """Exact, type-aware subset only; no wildcard/composite/fuzzy semantics."""
    if not isinstance(value, str) or len(value) > 2048:
        raise ValueError('Indicator must be a bounded string.')
    value = value.strip()
    if not value:
        raise ValueError('Indicator is empty.')
    if type_ in ('ip-src', 'ip-dst'):
        if '%' in value or '/' in value:
            raise ValueError('Use an individual IP address without a zone.')
        return str(ipaddress.ip_address(value))
    if type_ in ('domain', 'hostname'):
        domain = value.rstrip('.').encode('idna').decode('ascii').lower()
        if len(domain) > 253 or not all(
            re.fullmatch(r'[a-z0-9](?:[a-z0-9-]{0,61}[a-z0-9])?', label)
            for label in domain.split('.')
        ):
            raise ValueError('Invalid domain name.')
        return domain
    lengths = {'md5': 32, 'sha1': 40, 'sha256': 64, 'sha512': 128}
    if type_ in lengths and re.fullmatch(r'[0-9a-fA-F]{%d}' % lengths[type_], value):
        return value.lower()
    raise ValueError('Unsupported indicator type or invalid value.')


def enrich(client, account, rows, field_name, type_, limits=None,
           clock=time.monotonic, filters=None):
    """Return source rows plus structured lookups; cache lives only in this call.

    Bounds apply across all values, not once per row. Output is an envelope so
    source field names cannot collide with enrichment metadata.
    """
    limits = limits or ReadLimits()
    filters = {} if filters is None else filters
    _validate(account, 'attributes', filters)
    if 'value' in filters or 'type' in filters:
        raise ValueError('Enrichment sets the indicator value and type.')
    if not isinstance(field_name, str) or not field_name:
        raise ValueError('Source field is required.')
    if type_ not in ('ip-src', 'ip-dst', 'domain', 'hostname', 'md5', 'sha1', 'sha256', 'sha512'):
        raise ValueError('Unsupported enrichment type.')
    budget = _Budget(limits, clock)
    result = ReadResult(reason='rows_processed')
    cache = {}
    output_bytes = 0
    for row in rows:
        if len(result.records) >= limits.max_records or clock() >= budget.deadline:
            result.status, result.reason = 'partial', 'input_or_time_limit'
            break
        if not isinstance(row, dict):
            raise ValueError('Source rows must be mappings.')
        # Bound source data before copying it or expanding a multivalue field.
        row_bytes = _encoded_size(row)
        if row_bytes + output_bytes > limits.max_output_bytes:
            result.status, result.reason = 'partial', 'output_byte_limit'
            break
        values = row.get(field_name)
        values = values if isinstance(values, list) else [values]
        if len(values) > 100:
            result.status, result.reason = 'partial', 'multivalue_limit'
            break
        lookups = []
        # Reserve envelope punctuation; account before expanding repeated matches.
        envelope_bytes = row_bytes + 64
        oversized = False
        for value in values or [None]:
            try:
                normalized = normalize_indicator(value, type_)
            except (ValueError, UnicodeError):
                invalid = {'status': 'invalid', 'matches': []}
                envelope_bytes += _encoded_size(invalid) + 1
                if output_bytes + envelope_bytes > limits.max_output_bytes:
                    oversized = True
                    break
                lookups.append(invalid)
                continue
            if normalized not in cache:
                found = _retrieve(client, account, 'attributes',
                                  dict(filters, value=normalized, type=type_),
                                  limits, clock, budget)
                matches = []
                for item in found.records:
                    try:
                        data = item['data']
                        if data['type'] == type_ and normalize_indicator(data['value'], type_) == normalized:
                            matches.append(item)
                    except (ValueError, UnicodeError):
                        continue
                state = ('match' if matches else 'no_match') if found.status == 'complete' else found.status
                cache[normalized] = {'value': normalized, 'status': state,
                                     'reason': found.reason, 'matches': matches}
            lookup = cache[normalized]
            if lookup['status'] in ('partial', 'error'):
                result.status, result.reason = 'partial', 'lookup_incomplete'
            envelope_bytes += _encoded_size(lookup) + 1
            if output_bytes + envelope_bytes > limits.max_output_bytes:
                oversized = True
                break
            lookups.append(lookup)
        if oversized:
            result.status, result.reason = 'partial', 'output_byte_limit'
            break
        envelope = {'source': row, 'lookups': lookups}
        size = _encoded_size(envelope)
        if output_bytes + size > limits.max_output_bytes:
            result.status, result.reason = 'partial', 'output_byte_limit'
            break
        result.records.append(copy.deepcopy(envelope))
        output_bytes += size
    result.pages, result.response_bytes = budget.pages, budget.response_bytes
    if clock() >= budget.deadline:
        result.status, result.reason = 'partial', 'time_limit'
    return result
